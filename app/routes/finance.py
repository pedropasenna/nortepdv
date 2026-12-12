"""Rotas do Módulo Financeiro (Seção 5): Fornecedores, Despesas, Contas a Pagar, DRE e Livro Caixa."""

from __future__ import annotations

import calendar
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, update
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.finance import Expense, Payable, PayablePayment, PayableStatus, Supplier
from app.models.nfe import ImportedNFe
from app.models.payroll import AccountingPeriodClose, Employee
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
@require_permission("FINANCEIRO")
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
    updates = payload.model_dump(exclude_unset=True)
    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Supplier, updates)
    for field, val in updates.items():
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
    has_exp = db.query(Expense).filter(Expense.fornecedor_id == supplier_id).first() is not None
    has_pay = db.query(Payable).filter(Payable.fornecedor_id == supplier_id).first() is not None
    has_nfe = db.query(ImportedNFe).filter(ImportedNFe.fornecedor_id == supplier_id).first() is not None
    if has_exp or has_pay or has_nfe:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Não é possível excluir este fornecedor porque existem despesas, contas a pagar ou NF-es vinculadas.",
        )
    db.delete(supplier)
    db.commit()


# --- DESPESAS ---
@router.get("/despesas", response_model=list[ExpenseOut])
@require_permission("FINANCEIRO")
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
    if payload.data_pagamento is not None:
        assert_period_open(db, payload.data_pagamento, "pagamento de despesa")
    if payload.fornecedor_id is not None:
        sup = db.query(Supplier).filter(Supplier.id == payload.fornecedor_id).first()
        if sup is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fornecedor não encontrado.")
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
        db.flush()
        if is_paid and payload.data_pagamento is not None:
            db.add(
                PayablePayment(
                    payable_id=payable.id,
                    valor_pago=expense.valor,
                    data_pagamento=payload.data_pagamento,
                )
            )

    db.commit()
    db.refresh(expense)
    return expense


def _assert_expense_periods_open(db: Session, expense: Expense, operacao: str) -> None:
    assert_period_open(db, expense.data_vencimento, operacao)
    if expense.data_pagamento is not None:
        assert_period_open(db, expense.data_pagamento, operacao)
    for pay in db.query(Payable).filter(Payable.expense_id == expense.id).all():
        assert_period_open(db, pay.data_vencimento, operacao)
        if pay.data_pagamento is not None:
            assert_period_open(db, pay.data_pagamento, operacao)
        for pp in db.query(PayablePayment).filter(PayablePayment.payable_id == pay.id).all():
            assert_period_open(db, pp.data_pagamento, f"{operacao} (baixa vinculada em competência fechada)")


def _assert_payroll_periods_open(db: Session, admissao: date | None, operacao: str) -> None:
    ref_adm = admissao or date.today()
    assert_period_open(db, ref_adm, operacao)
    assert_period_open(db, date.today(), operacao)
    closed_rows = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.fechado.is_(True)).all()
    for cl in closed_rows:
        last_day = calendar.monthrange(cl.ano, cl.mes)[1]
        if date(cl.ano, cl.mes, last_day) >= ref_adm:
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=(
                    f"Operação bloqueada ({operacao}): alteraria retroativamente a folha/DRE da competência "
                    f"fechada {cl.mes:02d}/{cl.ano}. Reabra o mês na área do Contador antes de modificar."
                ),
            )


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
    _assert_expense_periods_open(db, expense, "alteração de despesa")
    updates = payload.model_dump(exclude_unset=True)
    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Expense, updates)
    if updates.get("fornecedor_id") is not None:
        sup = db.query(Supplier).filter(Supplier.id == updates["fornecedor_id"]).first()
        if sup is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fornecedor não encontrado.")
    if updates.get("data_vencimento") is not None:
        assert_period_open(db, updates["data_vencimento"], "alteração de despesa")
    if updates.get("data_pagamento") is not None:
        assert_period_open(db, updates["data_pagamento"], "pagamento de despesa")
    for field, val in updates.items():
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
    _assert_expense_periods_open(db, expense, "exclusão de despesa")
    db.delete(expense)
    db.commit()


# --- CONTAS A PAGAR ---
@router.get("/contas-pagar", response_model=list[PayableOut])
@require_permission("FINANCEIRO")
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
    assert_period_open(db, payload.data_vencimento, "conta a pagar")
    if payload.fornecedor_id is not None:
        sup = db.query(Supplier).filter(Supplier.id == payload.fornecedor_id).first()
        if sup is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fornecedor não encontrado.")
    if payload.expense_id is not None:
        exp_ref = db.query(Expense).filter(Expense.id == payload.expense_id).first()
        if exp_ref is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Despesa vinculada não encontrada.")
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
    if payable.status == PayableStatus.CANCELADO.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conta cancelada não pode receber baixa.")

    restante = round(payable.valor_original - payable.valor_pago, 2)
    valor_baixar = round(payload.valor_pago, 2) if payload.valor_pago is not None else restante
    if valor_baixar <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Valor da baixa deve ser positivo.")
    if valor_baixar > restante + 0.01:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Valor da baixa (R$ {valor_baixar:.2f}) excede o saldo em aberto (R$ {restante:.2f}).",
        )
    data_pgto = payload.data_pagamento or date.today()
    assert_period_open(db, data_pgto, "baixa de conta a pagar")

    # UPDATE condicional atômico no banco evita TOCTOU / dupla baixa concorrente no Livro Caixa
    novo_valor_expr = func.round(
        case(
            (Payable.valor_pago + valor_baixar > Payable.valor_original, Payable.valor_original),
            else_=Payable.valor_pago + valor_baixar,
        ),
        2,
    )
    novo_status_expr = case(
        (novo_valor_expr + 0.01 >= Payable.valor_original, PayableStatus.PAGO.value),
        else_=PayableStatus.PARCIAL.value,
    )
    res_upd = db.execute(
        update(Payable)
        .where(
            Payable.id == payable.id,
            Payable.status.notin_([PayableStatus.PAGO.value, PayableStatus.CANCELADO.value]),
            (Payable.valor_original - Payable.valor_pago) + 0.01 >= valor_baixar,
        )
        .values(
            valor_pago=novo_valor_expr,
            data_pagamento=data_pgto,
            status=novo_status_expr,
        )
    )
    if (res_upd.rowcount or 0) != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saldo desta conta a pagar foi alterado por outra operação concorrente. Atualize a tela e tente novamente.",
        )

    db.add(
        PayablePayment(
            payable_id=payable.id,
            valor_pago=valor_baixar,
            data_pagamento=data_pgto,
        )
    )
    db.flush()
    db.refresh(payable)
    if payable.status == PayableStatus.PAGO.value and payable.expense is not None:
        payable.expense.data_pagamento = data_pgto

    db.commit()
    db.refresh(payable)
    return payable


# --- DRE E LIVRO CAIXA ---
@router.get("/dre")
@require_permission("FINANCEIRO")
def dre_mensal(
    ano: int | None = Query(default=None, ge=2000, le=2100),
    mes: int | None = Query(default=None, ge=1, le=12),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    hoje = date.today()
    return get_dre(db, ano=ano if ano is not None else hoje.year, mes=mes if mes is not None else hoje.month)


@router.get("/livro-caixa")
@require_permission("FINANCEIRO")
def livro_caixa(
    data_inicio: date | None = Query(default=None),
    data_fim: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_livro_caixa(db, data_inicio=data_inicio, data_fim=data_fim)


# --- FOLHA DE PAGAMENTO INDIVIDUAL (FUNCIONÁRIOS CLT + PRÓ-LABORE) ---
class EmployeeCreateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str = Field(..., min_length=2, max_length=160)
    cargo: str = Field(default="Operador", max_length=120)
    tipo: Literal["CLT", "PRO_LABORE"] = "CLT"
    salario_bruto: float = Field(..., ge=0, le=1e9)
    vale_transporte: float = Field(default=0.0, ge=0, le=1e9)
    data_admissao: date | None = None


class EmployeeUpdateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str | None = Field(default=None, min_length=2, max_length=160)
    cargo: str | None = Field(default=None, max_length=120)
    tipo: Literal["CLT", "PRO_LABORE"] | None = None
    salario_bruto: float | None = Field(default=None, ge=0, le=1e9)
    vale_transporte: float | None = Field(default=None, ge=0, le=1e9)
    data_admissao: date | None = None
    ativo: bool | None = None


@router.get("/funcionarios")
@require_permission("FINANCEIRO")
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
    data_adm = payload.data_admissao or date.today()
    _assert_payroll_periods_open(db, data_adm, "cadastro de funcionário/sócio na folha")
    emp = Employee(
        nome=payload.nome.strip(),
        cargo=payload.cargo.strip() or "Operador",
        tipo=payload.tipo,
        salario_bruto=round(payload.salario_bruto, 2),
        vale_transporte=round(payload.vale_transporte, 2),
        data_admissao=data_adm,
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
    _assert_payroll_periods_open(db, emp.data_admissao, "alteração de funcionário/sócio na folha")
    updates = payload.model_dump(exclude_unset=True)
    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Employee, updates)
    if updates.get("data_admissao") is not None:
        _assert_payroll_periods_open(db, updates["data_admissao"], "alteração da data de admissão na folha")
    for field, val in updates.items():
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
    _assert_payroll_periods_open(db, emp.data_admissao, "desativação de funcionário/sócio na folha")
    emp.ativo = False
    db.commit()
    return get_payroll_summary(db, include_inactive=True)
