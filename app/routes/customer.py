"""Rotas de Clientes e Fiado (Crediário de Loja)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.customer import Customer
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.customer_service import (
    create_fiado_receivable,
    get_customer_statement,
    get_customers_summary,
    list_customers,
    receive_fiado_payment,
)

router = APIRouter(prefix="/clientes", tags=["Clientes & Fiado"])


class CustomerCreate(BaseModel):
    nome: str = Field(..., min_length=2, max_length=200)
    cpf_cnpj: str | None = Field(default=None, max_length=20)
    telefone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    endereco: str | None = Field(default=None, max_length=255)
    limite_credito: float = Field(default=500.0, ge=0)
    prazo_dias: int = Field(default=30, ge=1, le=365)
    observacoes: str | None = Field(default=None, max_length=400)


class CustomerUpdate(BaseModel):
    nome: str | None = Field(default=None, min_length=2, max_length=200)
    cpf_cnpj: str | None = Field(default=None, max_length=20)
    telefone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    endereco: str | None = Field(default=None, max_length=255)
    limite_credito: float | None = Field(default=None, ge=0)
    prazo_dias: int | None = Field(default=None, ge=1, le=365)
    ativo: bool | None = None
    observacoes: str | None = Field(default=None, max_length=400)


class ManualFiadoRequest(BaseModel):
    valor: float = Field(..., gt=0)
    descricao: str = Field(..., min_length=2, max_length=255)
    data_vencimento: date | None = None


class ReceiveFiadoRequest(BaseModel):
    valor: float = Field(..., gt=0)
    forma_pagamento: str = Field(default="DINHEIRO", min_length=1, max_length=30)
    cobrar_juros: bool = True
    observacao: str | None = Field(default=None, max_length=255)


@router.get("/resumo")
@require_permission("ACESSAR_GESTAO")
def clientes_resumo(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_customers_summary(db)


@router.get("")
def get_clientes(
    q: str | None = Query(default=None, description="Busca por nome, telefone ou CPF/CNPJ"),
    filtro: str = Query(default="ativos", description="ativos | arquivados | inadimplentes | devendo | todos"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_customers(db, q=q, filtro=filtro)


@router.post("", status_code=status.HTTP_201_CREATED)
@require_permission("ACESSAR_GESTAO")
def post_cliente(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    customer = Customer(
        nome=payload.nome.strip(),
        cpf_cnpj=payload.cpf_cnpj.strip() if payload.cpf_cnpj else None,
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
@require_permission("ACESSAR_GESTAO")
def put_cliente(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado.")
    for field, val in payload.model_dump(exclude_unset=True).items():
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
@require_permission("FINANCEIRO")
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


@router.get("/{customer_id}/fiado")
@require_permission("ACESSAR_GESTAO")
def get_cliente_fiado(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_customer_statement(db, customer_id)


@router.post("/{customer_id}/fiado", status_code=status.HTTP_201_CREATED)
@require_permission("ACESSAR_GESTAO")
def post_cliente_fiado_manual(
    customer_id: int,
    payload: ManualFiadoRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rec = create_fiado_receivable(
        db,
        customer_id=customer_id,
        valor=payload.valor,
        descricao=payload.descricao,
        data_vencimento=payload.data_vencimento,
    )
    log_audit(
        db,
        acao="LANCAMENTO_FIADO",
        detalhes={"receivable_id": rec.id, "customer_id": customer_id, "valor": rec.valor_original},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(rec)
    return {
        "id": rec.id,
        "customer_id": rec.customer_id,
        "descricao": rec.descricao,
        "valor_original": rec.valor_original,
        "data_vencimento": rec.data_vencimento.isoformat(),
        "status": rec.status,
    }


@router.post("/fiado/{receivable_id}/receber")
@require_permission("ACESSAR_GESTAO")
def post_receber_fiado(
    receivable_id: int,
    payload: ReceiveFiadoRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return receive_fiado_payment(
        db,
        receivable_id,
        valor=payload.valor,
        forma_pagamento=payload.forma_pagamento,
        cobrar_juros=payload.cobrar_juros,
        observacao=payload.observacao,
        user=current_user,
    )
