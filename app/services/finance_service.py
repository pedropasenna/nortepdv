"""Serviço Financeiro: Fornecedores, Despesas, Contas a Pagar, DRE e Livro Caixa (Seção 5)."""

from __future__ import annotations

import calendar
from collections import defaultdict
from datetime import date, datetime, time
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import EMPRESA_ANEXO_PADRAO
from app.models.cash import CashMovement, CashMovementType, Sale, SaleStatus
from app.models.finance import Expense, Payable, PayableStatus, Supplier
from app.services.tax_service import TaxCalculator


def normalize_cnpj(cnpj: str) -> str:
    return "".join(ch for ch in cnpj if ch.isdigit())


def get_dre(db: Session, ano: int, mes: int) -> dict[str, Any]:
    """Calcula a DRE mensal: receita_total, cmv, despesas_total, despesas_por_categoria, lucro_bruto, impostos, lucro_liquido."""
    if mes < 1 or mes > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mês deve estar entre 1 e 12.")

    ultimo_dia = calendar.monthrange(ano, mes)[1]
    dt_inicio = datetime(ano, mes, 1, 0, 0, 0)
    dt_fim = datetime(ano, mes, ultimo_dia, 23, 59, 59, 999999)
    d_inicio = date(ano, mes, 1)
    d_fim = date(ano, mes, ultimo_dia)

    sales = (
        db.query(Sale)
        .filter(
            Sale.status == SaleStatus.CONCLUIDA.value,
            Sale.data >= dt_inicio,
            Sale.data <= dt_fim,
        )
        .all()
    )

    receita_total = round(sum(s.total for s in sales), 2)
    cmv = 0.0
    for sale in sales:
        for item in sale.items:
            if not item.cancelado:
                cmv += item.quantidade * item.custo_unitario
    cmv = round(cmv, 2)

    expenses = (
        db.query(Expense)
        .filter(Expense.data_vencimento >= d_inicio, Expense.data_vencimento <= d_fim)
        .all()
    )
    despesas_por_categoria: dict[str, float] = defaultdict(float)
    for exp in expenses:
        despesas_por_categoria[exp.categoria] = round(despesas_por_categoria[exp.categoria] + exp.valor, 2)
    despesas_total = round(sum(despesas_por_categoria.values()), 2)

    lucro_bruto = round(receita_total - cmv, 2)

    # Estimativa de impostos (Simples Nacional Anexo padrão sobre faturamento mensal projetado)
    if receita_total > 0:
        calc = TaxCalculator()
        tax_res = calc.calcular_simples(
            faturamento_12m=max(receita_total * 12.0, receita_total),
            anexo=EMPRESA_ANEXO_PADRAO,
            receita_mes=receita_total,
        )
        impostos = tax_res["imposto"]
    else:
        impostos = 0.0

    lucro_liquido = round(lucro_bruto - despesas_total - impostos, 2)
    margem_bruta_pct = round((lucro_bruto / receita_total) * 100.0, 2) if receita_total > 0 else 0.0
    margem_liquida_pct = round((lucro_liquido / receita_total) * 100.0, 2) if receita_total > 0 else 0.0

    return {
        "ano": ano,
        "mes": mes,
        "receita_total": receita_total,
        "cmv": cmv,
        "despesas_total": despesas_total,
        "despesas_por_categoria": dict(despesas_por_categoria),
        "lucro_bruto": lucro_bruto,
        "impostos": impostos,
        "lucro_liquido": lucro_liquido,
        "margem_bruta_pct": margem_bruta_pct,
        "margem_liquida_pct": margem_liquida_pct,
        "quantidade_vendas": len(sales),
    }


def get_livro_caixa(
    db: Session,
    *,
    data_inicio: date | None = None,
    data_fim: date | None = None,
) -> dict[str, Any]:
    """Monta o Livro Caixa cronológico consolidando vendas, movimentações de caixa e pagamentos."""
    hoje = date.today()
    d_ini = data_inicio or date(hoje.year, hoje.month, 1)
    d_fim = data_fim or hoje
    dt_ini = datetime.combine(d_ini, time.min)
    dt_fim = datetime.combine(d_fim, time.max)

    lancamentos: list[dict[str, Any]] = []

    # 1. Entradas de vendas concluídas
    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .all()
    )
    for sale in sales:
        formas = ", ".join(sorted({p.forma for p in sale.payments}))
        lancamentos.append(
            {
                "data": sale.data.isoformat(),
                "tipo": "ENTRADA",
                "origem": "VENDA",
                "descricao": f"Venda #{sale.id} ({formas})",
                "valor": round(sale.total, 2),
                "signed_valor": round(sale.total, 2),
            }
        )

    # 2. Sangrias e Suprimentos
    cash_movs = db.query(CashMovement).filter(CashMovement.data >= dt_ini, CashMovement.data <= dt_fim).all()
    for mov in cash_movs:
        is_in = mov.tipo == CashMovementType.SUPRIMENTO.value
        lancamentos.append(
            {
                "data": mov.data.isoformat(),
                "tipo": "ENTRADA" if is_in else "SAIDA",
                "origem": mov.tipo,
                "descricao": f"{mov.tipo}: {mov.motivo} ({mov.operador})",
                "valor": round(mov.valor, 2),
                "signed_valor": round(mov.valor if is_in else -mov.valor, 2),
            }
        )

    # 3. Contas a pagar baixadas no período
    paid_payables = (
        db.query(Payable)
        .filter(
            Payable.data_pagamento.is_not(None),
            Payable.data_pagamento >= d_ini,
            Payable.data_pagamento <= d_fim,
            Payable.valor_pago > 0,
        )
        .all()
    )
    for pay in paid_payables:
        desc = f"Pgto Doc {pay.numero_documento}"
        if pay.expense is not None:
            desc += f" - {pay.expense.descricao}"
        lancamentos.append(
            {
                "data": datetime.combine(pay.data_pagamento, time(12, 0)).isoformat(),
                "tipo": "SAIDA",
                "origem": "CONTA_PAGAR",
                "descricao": desc,
                "valor": round(pay.valor_pago, 2),
                "signed_valor": round(-pay.valor_pago, 2),
            }
        )

    # 4. Despesas pagas diretamente sem Payable vinculado
    paid_expenses_no_payable = (
        db.query(Expense)
        .filter(
            Expense.data_pagamento.is_not(None),
            Expense.data_pagamento >= d_ini,
            Expense.data_pagamento <= d_fim,
        )
        .all()
    )
    for exp in paid_expenses_no_payable:
        if not exp.payables:
            lancamentos.append(
                {
                    "data": datetime.combine(exp.data_pagamento, time(12, 0)).isoformat(),
                    "tipo": "SAIDA",
                    "origem": "DESPESA",
                    "descricao": f"Despesa ({exp.categoria}): {exp.descricao}",
                    "valor": round(exp.valor, 2),
                    "signed_valor": round(-exp.valor, 2),
                }
            )

    lancamentos.sort(key=lambda item: item["data"])

    saldo = 0.0
    total_entradas = 0.0
    total_saidas = 0.0
    for item in lancamentos:
        if item["signed_valor"] >= 0:
            total_entradas = round(total_entradas + item["valor"], 2)
        else:
            total_saidas = round(total_saidas + item["valor"], 2)
        saldo = round(saldo + item["signed_valor"], 2)
        item["saldo_acumulado"] = saldo
        del item["signed_valor"]

    return {
        "data_inicio": d_ini.isoformat(),
        "data_fim": d_fim.isoformat(),
        "total_entradas": total_entradas,
        "total_saidas": total_saidas,
        "saldo_final": saldo,
        "lancamentos": lancamentos,
    }


def refresh_overdue_payables(db: Session) -> None:
    """Atualiza status de contas em aberto com vencimento passado para VENCIDO."""
    hoje = date.today()
    overdue = (
        db.query(Payable)
        .filter(Payable.status == PayableStatus.ABERTO.value, Payable.data_vencimento < hoje)
        .all()
    )
    for p in overdue:
        p.status = PayableStatus.VENCIDO.value
    if overdue:
        db.commit()
