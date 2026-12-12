"""Rotas de Cadastro de Clientes e Histórico de Compras."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_any_permission, require_permission, user_has_permission
from app.database import get_db
from app.models.customer import Customer
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.customer_service import (
    get_customer_sales_history,
    get_customers_summary,
    list_customers,
)
from app.validators import format_cpf_cnpj, is_valid_cpf_or_cnpj, only_digits

router = APIRouter(prefix="/clientes", tags=["Clientes"])


class CustomerCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str = Field(..., min_length=2, max_length=200)
    cpf_cnpj: str | None = Field(default=None, max_length=20)
    telefone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    endereco: str | None = Field(default=None, max_length=255)
    limite_credito: float = Field(default=0.0, ge=0, le=1e12)
    prazo_dias: int = Field(default=0, ge=0, le=365)
    observacoes: str | None = Field(default=None, max_length=400)


class CustomerUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str | None = Field(default=None, min_length=2, max_length=200)
    cpf_cnpj: str | None = Field(default=None, max_length=20)
    telefone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    endereco: str | None = Field(default=None, max_length=255)
    limite_credito: float | None = Field(default=None, ge=0, le=1e12)
    prazo_dias: int | None = Field(default=None, ge=0, le=365)
    ativo: bool | None = None
    observacoes: str | None = Field(default=None, max_length=400)


def _validate_and_normalize_customer_doc(db: Session, raw_doc: str | None, exclude_id: int | None = None) -> str | None:
    if not raw_doc or not raw_doc.strip():
        return None
    digits = only_digits(raw_doc)
    if not is_valid_cpf_or_cnpj(digits):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CPF ou CNPJ inválido (dígitos verificadores não conferem).",
        )
    formatted = format_cpf_cnpj(digits)
    # Verifica duplicidade comparando apenas os dígitos
    existing_all = db.query(Customer).filter(Customer.cpf_cnpj.is_not(None)).all()
    for c in existing_all:
        if exclude_id is not None and c.id == exclude_id:
            continue
        if only_digits(c.cpf_cnpj) == digits:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Já existe um cliente cadastrado com o CPF/CNPJ {formatted} ({c.nome}).",
            )
    return formatted


@router.get("/resumo")
@require_permission("GESTAO_OPERACAO")
def clientes_resumo(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_customers_summary(db)


@router.get("")
@require_any_permission("OPERAR_CAIXA", "GESTAO_OPERACAO")
def get_clientes(
    q: str | None = Query(default=None, description="Busca por nome, telefone ou CPF/CNPJ"),
    filtro: str = Query(default="ativos", description="ativos | arquivados | todos"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = list_customers(db, q=q, filtro=filtro)
    # Operador de caixa não pode baixar base completa de CPFs/endereços dos clientes (LGPD/segurança)
    if not user_has_permission(current_user, "GESTAO_OPERACAO"):
        if not q or len(q.strip()) < 2:
            return []
        sanitized = []
        for r in rows[:15]:
            doc = only_digits(r.get("cpf_cnpj"))
            masked = f"•••.•••.{doc[-5:-2]}-{doc[-2:]}" if len(doc) == 11 else (f"••.•••.•••/{doc[-6:-2]}-{doc[-2:]}" if len(doc) == 14 else None)
            sanitized.append(
                {
                    "id": r["id"],
                    "nome": r["nome"],
                    "cpf_cnpj": masked,
                    "ativo": r["ativo"],
                }
            )
        return sanitized
    return rows


@router.post("", status_code=status.HTTP_201_CREATED)
@require_permission("GESTAO_OPERACAO")
def post_cliente(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc_clean = _validate_and_normalize_customer_doc(db, payload.cpf_cnpj)
    customer = Customer(
        nome=payload.nome.strip(),
        cpf_cnpj=doc_clean,
        telefone=payload.telefone.strip() if payload.telefone else None,
        email=payload.email.strip() if payload.email else None,
        endereco=payload.endereco.strip() if payload.endereco else None,
        limite_credito=round(payload.limite_credito, 2),
        prazo_dias=payload.prazo_dias,
        observacoes=payload.observacoes,
        ativo=True,
    )
    db.add(customer)
    db.flush()
    log_audit(
        db,
        acao="CRIAR_CLIENTE",
        detalhes={"customer_id": customer.id, "nome": customer.nome},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(customer)
    return {
        "id": customer.id,
        "nome": customer.nome,
        "cpf_cnpj": customer.cpf_cnpj,
        "telefone": customer.telefone,
        "limite_credito": customer.limite_credito,
        "prazo_dias": customer.prazo_dias,
        "ativo": customer.ativo,
    }


@router.put("/{customer_id}")
@require_permission("GESTAO_OPERACAO")
def put_cliente(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado.")
    updates = payload.model_dump(exclude_unset=True)
    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Customer, updates)
    if "cpf_cnpj" in updates:
        updates["cpf_cnpj"] = _validate_and_normalize_customer_doc(db, updates["cpf_cnpj"], exclude_id=customer_id)
    for field, val in updates.items():
        setattr(customer, field, val)
    db.commit()
    db.refresh(customer)
    return {
        "id": customer.id,
        "nome": customer.nome,
        "cpf_cnpj": customer.cpf_cnpj,
        "telefone": customer.telefone,
        "limite_credito": customer.limite_credito,
        "prazo_dias": customer.prazo_dias,
        "ativo": customer.ativo,
    }


@router.post("/{customer_id}/arquivar")
@require_permission("GESTAO_OPERACAO")
def toggle_archive_cliente(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado.")
    customer.ativo = not customer.ativo
    db.commit()
    return {"id": customer.id, "ativo": customer.ativo}


@router.get("/{customer_id}/compras")
@require_permission("GESTAO_OPERACAO")
def get_cliente_compras(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_customer_sales_history(db, customer_id)
