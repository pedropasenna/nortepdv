"""Rotas do Módulo Financeiro (Seção 5): Fornecedores, Despesas, Contas a Pagar, DRE e Livro Caixa."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.finance import Expense, Payable, PayableStatus, Supplier
from app.models.payroll import Employee
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.payroll_service import assert_period_open, get_payroll_summary
from app.schemas.finance import (
    ExpenseCreate,
    ExpenseOut,
    ExpenseUpdate,
    PayableCreate,
    PayableOut,
    PayablePayRequest,
    SupplierCreate,
    SupplierOut,
    SupplierUpdate,
)
from app.services.finance_service import (
    get_dre,
    get_livro_caixa,
    normalize_cnpj,
    refresh_overdue_payables,
)

router = APIRouter(prefix="/financeiro", tags=["Financeiro (Despesas, DRE & Livro Caixa)"])


# --- FORNECEDORES ---
@router.get("/fornecedores", response_model=list[SupplierOut])
@require_permission("ACESSAR_GESTAO")
def list_suppliers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return db.query(Supplier).order_by(Supplier.nome.asc()).all()


@router.post("/fornecedores", response_model=SupplierOut, status_code=status.HTTP_201_CREATED)
@require_permission("FINANCEIRO")
def create_supplier(
    payload: SupplierCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cnpj = normalize_cnpj(payload.cnpj)
    if db.query(Supplier).filter(Supplier.cnpj == cnpj).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"CNPJ '{cnpj}' já cadastrado.")
    supplier = Supplier(
        cnpj=cnpj,
        nome=payload.nome,
        contato=payload.contato,
        prazo_pagamento=payload.prazo_pagamento,
    )
    db.add(supplier)
    db.commit()
    db.refresh(supplier)
    return supplier


@router.put("/fornecedores/{supplier_id}", response_model=SupplierOut)
@require_permission("FINANCEIRO")
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    supplier = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fornecedor não encontrado.")
    for field, val in payload.model_dump(exclude_unset=True).items():
        setattr(supplier, field, val)
    db.commit()
    db.refresh(supplier)
    return supplier


@router.delete("/fornecedores/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
@require_permission("FINANCEIRO")
def delete_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    supplier = db.query(Supplier).filter(Supplier.id == supplier_id).first()
    if supplier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fornecedor não encontrado.")
    db.delete(supplier)
    db.commit()


# --- DESPESAS ---
@router.get("/despesas", response_model=list[ExpenseOut])
@require_permission("ACESSAR_GESTAO")
def list_expenses(
    categoria: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Expense)
    if categoria:
        query = query.filter(Expense.categoria == categoria)
    return query.order_by(Expense.data_vencimento.desc(), Expense.id.desc()).all()


@router.post("/despesas", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
@require_permission("FINANCEIRO")
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    assert_period_open(db, payload.data_vencimento, "despesa")
    expense = Expense(
        descricao=payload.descricao,
        categoria=payload.categoria,
        valor=round(payload.valor, 2),
        data_vencimento=payload.data_vencimento,
        data_pagamento=payload.data_pagamento,
        fornecedor_id=payload.fornecedor_id,
        recorrente=payload.recorrente,
        periodicidade=payload.periodicidade,
    )
    db.add(expense)
    db.flush()

    if payload.gerar_conta_pagar:
        is_paid = payload.data_pagamento is not None
        payable = Payable(
            expense_id=expense.id,
            fornecedor_id=payload.fornecedor_id,
            numero_documento=payload.numero_documento or f"DESP-{expense.id}",
            valor_original=expense.valor,
            valor_pago=expense.valor if is_paid else 0.0,
            data_vencimento=payload.data_vencimento,
            data_pagamento=payload.data_pagamento,
            status=PayableStatus.PAGO.value if is_paid else PayableStatus.ABERTO.value,
        )
        db.add(payable)

    db.commit()
    db.refresh(expense)
    return expense


@router.put("/despesas/{expense_id}", response_model=ExpenseOut)
@require_permission("FINANCEIRO")
def update_expense(
    expense_id: int,
    payload: ExpenseUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    expense = db.query(Expense).filter(Expense.id == expense_id).first()
    if expense is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Despesa não encontrada.")
    for field, val in payload.model_dump(exclude_unset=True).items():
        setattr(expense, field, val)
    db.commit()
    db.refresh(expense)
    return expense


@router.delete("/despesas/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
@require_permission("FINANCEIRO")
def delete_expense(
    expense_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    expense = db.query(Expense).filter(Expense.id == expense_id).first()
    if expense is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Despesa não encontrada.")
    db.delete(expense)
    db.commit()


# --- CONTAS A PAGAR ---
@router.get("/contas-pagar", response_model=list[PayableOut])
@require_permission("ACESSAR_GESTAO")
def list_payables(
    status_filtro: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    refresh_overdue_payables(db)
    query = db.query(Payable)
    if status_filtro:
        query = query.filter(Payable.status == status_filtro)
    return query.order_by(Payable.data_vencimento.asc(), Payable.id.desc()).all()


@router.post("/contas-pagar", response_model=PayableOut, status_code=status.HTTP_201_CREATED)
@require_permission("FINANCEIRO")
def create_payable(
    payload: PayableCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    payable = Payable(
        expense_id=payload.expense_id,
        fornecedor_id=payload.fornecedor_id,
        numero_documento=payload.numero_documento,
        valor_original=round(payload.valor_original, 2),
        valor_pago=0.0,
        data_vencimento=payload.data_vencimento,
        status=PayableStatus.ABERTO.value,
    )
    db.add(payable)
    db.commit()
    db.refresh(payable)
    return payable


@router.post("/contas-pagar/{payable_id}/baixar", response_model=PayableOut)
@require_permission("FINANCEIRO")
def pay_payable(
    payable_id: int,
    payload: PayablePayRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    payable = db.query(Payable).filter(Payable.id == payable_id).first()
    if payable is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conta a pagar não encontrada.")
    if payable.status == PayableStatus.PAGO.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conta já quitada.")

    restante = round(payable.valor_original - payable.valor_pago, 2)
    valor_baixar = round(payload.valor_pago, 2) if payload.valor_pago is not None else restante
    data_pgto = payload.data_pagamento or date.today()

    payable.valor_pago = round(payable.valor_pago + valor_baixar, 2)
    payable.data_pagamento = data_pgto
    if payable.valor_pago + 0.01 >= payable.valor_original:
        payable.status = PayableStatus.PAGO.value
        if payable.expense is not None:
            payable.expense.data_pagamento = data_pgto
    else:
        payable.status = PayableStatus.PARCIAL.value

    db.commit()
    db.refresh(payable)
    return payable


# --- DRE E LIVRO CAIXA ---
@router.get("/dre")
@require_permission("ACESSAR_GESTAO")
def dre_mensal(
    ano: int = Query(default=date.today().year, ge=2000, le=2100),
    mes: int = Query(default=date.today().month, ge=1, le=12),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_dre(db, ano=ano, mes=mes)


@router.get("/livro-caixa")
@require_permission("ACESSAR_GESTAO")
def livro_caixa(
    data_inicio: date | None = Query(default=None),
    data_fim: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_livro_caixa(db, data_inicio=data_inicio, data_fim=data_fim)


# --- FOLHA DE PAGAMENTO INDIVIDUAL (FUNCIONÁRIOS CLT + PRÓ-LABORE) ---
class EmployeeCreateRequest(BaseModel):
    nome: str = Field(..., min_length=2, max_length=160)
    cargo: str = Field(default="Operador", max_length=120)
    tipo: Literal["CLT", "PRO_LABORE"] = "CLT"
    salario_bruto: float = Field(..., ge=0)
    vale_transporte: float = Field(default=0.0, ge=0)
    data_admissao: date | None = None


class EmployeeUpdateRequest(BaseModel):
    nome: str | None = Field(default=None, min_length=2, max_length=160)
    cargo: str | None = Field(default=None, max_length=120)
    tipo: Literal["CLT", "PRO_LABORE"] | None = None
    salario_bruto: float | None = Field(default=None, ge=0)
    vale_transporte: float | None = Field(default=None, ge=0)
    data_admissao: date | None = None
    ativo: bool | None = None


@router.get("/funcionarios")
@require_permission("ACESSAR_GESTAO")
def list_employees_and_payroll(
    incluir_inativos: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_payroll_summary(db, include_inactive=incluir_inativos)


@router.post("/funcionarios", status_code=status.HTTP_201_CREATED)
@require_permission("FINANCEIRO")
def create_employee(
    payload: EmployeeCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    emp = Employee(
        nome=payload.nome.strip(),
        cargo=payload.cargo.strip() or "Operador",
        tipo=payload.tipo,
        salario_bruto=round(payload.salario_bruto, 2),
        vale_transporte=round(payload.vale_transporte, 2),
        data_admissao=payload.data_admissao or date.today(),
        ativo=True,
    )
    db.add(emp)
    db.flush()
    log_audit(
        db,
        acao="CADASTRAR_FUNCIONARIO",
        detalhes={"employee_id": emp.id, "nome": emp.nome, "tipo": emp.tipo, "salario_bruto": emp.salario_bruto},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    return get_payroll_summary(db, include_inactive=True)


@router.put("/funcionarios/{employee_id}")
@require_permission("FINANCEIRO")
def update_employee(
    employee_id: int,
    payload: EmployeeUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if emp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Funcionário/sócio não encontrado.")
    for field, val in payload.model_dump(exclude_unset=True).items():
        setattr(emp, field, val)
    log_audit(
        db,
        acao="ATUALIZAR_FUNCIONARIO",
        detalhes={"employee_id": emp.id, "nome": emp.nome, "ativo": emp.ativo},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    return get_payroll_summary(db, include_inactive=True)


@router.delete("/funcionarios/{employee_id}")
@require_permission("FINANCEIRO")
def deactivate_employee(
    employee_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if emp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Funcionário/sócio não encontrado.")
    emp.ativo = False
    db.commit()
    return get_payroll_summary(db, include_inactive=True)
