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
from app.models.customer import CreditPayment
from app.models.finance import Expense, Payable, PayableStatus, Supplier
from app.models.payroll import AccountingPeriodClose
from app.models.product import StockMovement, StockMovementType
from app.services.payroll_service import get_payroll_summary, serialize_period_close
from app.services.settings_service import get_or_create_store_settings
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

    # Folha individual + encargos + provisões (férias, 1/3 e 13º) — Erro #9 Relatório 1
    payroll = get_payroll_summary(db, include_inactive=False)
    custo_folha_total = round(float(payroll["custo_total_folha"]), 2)
    if custo_folha_total > 0:
        despesas_por_categoria["Folha + Encargos + Provisões (Férias/13º)"] = round(
            despesas_por_categoria["Folha + Encargos + Provisões (Férias/13º)"] + custo_folha_total,
            2,
        )

    # Perdas de estoque por descarte/validade no mês — Relatório 1
    loss_movs = (
        db.query(StockMovement)
        .filter(
            StockMovement.tipo == StockMovementType.PERDA.value,
            StockMovement.data >= dt_inicio,
            StockMovement.data <= dt_fim,
        )
        .all()
    )
    perdas_validade = round(sum(abs(m.quantidade) * float(m.custo_unitario or 0.0) for m in loss_movs), 2)
    if perdas_validade > 0:
        despesas_por_categoria["Perdas por Vencimento / Descarte"] = round(
            despesas_por_categoria["Perdas por Vencimento / Descarte"] + perdas_validade,
            2,
        )

    despesas_total = round(sum(despesas_por_categoria.values()), 2)
    lucro_bruto = round(receita_total - cmv, 2)

    # Apuração de impostos respeitando o regime configurado da loja
    st = get_or_create_store_settings(db)
    regime = (st.regime_tributario or "SIMPLES").strip().upper()
    if receita_total > 0:
        from app.services.tax_intelligence_service import get_monthly_tax_apuration

        apur = get_monthly_tax_apuration(db, ano=ano, mes=mes)
        impostos = round(float(apur["total_imposto_mes_estimado"]), 2)
    else:
        impostos = 0.0

    # Ajuste / comentário do contador no fechamento do mês
    close_rec = (
        db.query(AccountingPeriodClose)
        .filter(AccountingPeriodClose.ano == ano, AccountingPeriodClose.mes == mes)
        .first()
    )
    ajuste_contador = round(float(close_rec.ajuste_dre_valor), 2) if close_rec else 0.0

    lucro_liquido = round(lucro_bruto - despesas_total - impostos + ajuste_contador, 2)
    margem_bruta_pct = round((lucro_bruto / receita_total) * 100.0, 2) if receita_total > 0 else 0.0
    margem_liquida_pct = round((lucro_liquido / receita_total) * 100.0, 2) if receita_total > 0 else 0.0

    # Critério transparente de Distribuição de Lucros (Relatório 1 + Lei 15.270/2025)
    limite_presumido_isento = round(max(0.0, (receita_total * 0.08) - impostos), 2) if receita_total > 0 else 0.0
    lucro_contabil_disponivel = round(max(0.0, lucro_liquido), 2)
    if lucro_liquido > 0:
        criterio_dist = "Com escrituração contábil regular, o lucro contábil apurado pode ser distribuído."
        pode_distribuir_isento = lucro_contabil_disponivel
    elif limite_presumido_isento > 0:
        criterio_dist = (
            "Resultado contábil negativo/zerado no mês: com escrituração completa o distribuível isento é R$ 0,00. "
            "Na ausência de contabilidade completa, a Receita admite o limite presumido (8% da receita − tributos federais)."
        )
        pode_distribuir_isento = 0.0
    else:
        criterio_dist = "Sem lucro distribuível no período."
        pode_distribuir_isento = 0.0

    alerta_lei_15270 = pode_distribuir_isento > 50_000.0

    return {
        "ano": ano,
        "mes": mes,
        "regime": regime,
        "receita_total": receita_total,
        "cmv": cmv,
        "despesas_total": despesas_total,
        "despesas_por_categoria": dict(despesas_por_categoria),
        "perdas_validade": perdas_validade,
        "custo_folha_total": custo_folha_total,
        "folha_detalhe": {
            "qtd_clt": payroll["qtd_clt_ativos"],
            "qtd_socios": payroll["qtd_socios_ativos"],
            "salarios_clt": payroll["total_salarios_clt"],
            "pro_labore": payroll["total_pro_labore"],
            "encargos": payroll["total_encargos"],
            "provisoes_ferias_13": payroll["total_provisoes_ferias_13"],
            "vale_transporte": payroll["total_vale_transporte"],
        },
        "lucro_bruto": lucro_bruto,
        "impostos": impostos,
        "ajuste_contador": ajuste_contador,
        "lucro_liquido": lucro_liquido,
        "margem_bruta_pct": margem_bruta_pct,
        "margem_liquida_pct": margem_liquida_pct,
        "quantidade_vendas": len(sales),
        "distribuicao_lucros": {
            "limite_presumido_isento": limite_presumido_isento,
            "lucro_contabil_disponivel": lucro_contabil_disponivel,
            "pode_distribuir_isento_contabil": pode_distribuir_isento,
            "alerta_ir_dividendos_lei_15270": alerta_lei_15270,
            "criterio_explicacao": criterio_dist,
        },
        "fechamento_contabil": serialize_period_close(close_rec, ano=ano, mes=mes),
    }


def _compute_prior_cash_balance(db: Session, d_ini: date) -> float:
    """Calcula o saldo acumulado de todas as entradas e saídas estritamente anteriores a d_ini."""
    dt_ini = datetime.combine(d_ini, time.min)
    saldo = 0.0

    prev_sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data < dt_ini)
        .all()
    )
    for s in prev_sales:
        # Exclui parcela fiado ainda não recebida do caixa efetivo
        fiado_val = sum(p.valor for p in s.payments if p.forma.upper() == "FIADO")
        saldo = round(saldo + max(0.0, s.total - fiado_val), 2)

    prev_fiado_pays = db.query(CreditPayment).filter(CreditPayment.data_pagamento < dt_ini).all()
    for fp in prev_fiado_pays:
        saldo = round(saldo + fp.valor, 2)

    prev_movs = db.query(CashMovement).filter(CashMovement.data < dt_ini).all()
    for m in prev_movs:
        is_in = m.tipo == CashMovementType.SUPRIMENTO.value
        saldo = round(saldo + (m.valor if is_in else -m.valor), 2)

    prev_payables = (
        db.query(Payable)
        .filter(Payable.data_pagamento.is_not(None), Payable.data_pagamento < d_ini, Payable.valor_pago > 0)
        .all()
    )
    for pay in prev_payables:
        saldo = round(saldo - pay.valor_pago, 2)

    prev_exps = (
        db.query(Expense)
        .filter(Expense.data_pagamento.is_not(None), Expense.data_pagamento < d_ini)
        .all()
    )
    for exp in prev_exps:
        if not exp.payables:
            saldo = round(saldo - exp.valor, 2)

    return round(saldo, 2)


def get_livro_caixa(
    db: Session,
    *,
    data_inicio: date | None = None,
    data_fim: date | None = None,
) -> dict[str, Any]:
    """Monta o Livro Caixa cronológico com saldo anterior transportado, vendas, fiado recebido, caixa e pagamentos."""
    hoje = date.today()
    d_ini = data_inicio or date(hoje.year, hoje.month, 1)
    d_fim = data_fim or hoje
    dt_ini = datetime.combine(d_ini, time.min)
    dt_fim = datetime.combine(d_fim, time.max)

    saldo_anterior = _compute_prior_cash_balance(db, d_ini)
    lancamentos: list[dict[str, Any]] = []

    # 1. Entradas de vendas concluídas (descontando parcela em FIADO, que entra no recebimento)
    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .all()
    )
    for sale in sales:
        fiado_val = round(sum(p.valor for p in sale.payments if p.forma.upper() == "FIADO"), 2)
        valor_caixa = round(max(0.0, sale.total - fiado_val), 2)
        if valor_caixa <= 0:
            continue
        formas = ", ".join(sorted({p.forma for p in sale.payments if p.forma.upper() != "FIADO"}))
        lancamentos.append(
            {
                "data": sale.data.isoformat(),
                "tipo": "ENTRADA",
                "origem": "VENDA",
                "descricao": f"Venda #{sale.id} ({formas or 'CAIXA'})",
                "valor": valor_caixa,
                "signed_valor": valor_caixa,
            }
        )

    # 1b. Recebimentos de fiado
    fiado_pays = (
        db.query(CreditPayment)
        .filter(CreditPayment.data_pagamento >= dt_ini, CreditPayment.data_pagamento <= dt_fim)
        .all()
    )
    for fp in fiado_pays:
        cli_nome = fp.customer.nome if fp.customer else f"Cliente #{fp.customer_id}"
        lancamentos.append(
            {
                "data": fp.data_pagamento.isoformat(),
                "tipo": "ENTRADA",
                "origem": "RECEBIMENTO_FIADO",
                "descricao": f"Recebimento fiado - {cli_nome} ({fp.forma_pagamento})",
                "valor": round(fp.valor, 2),
                "signed_valor": round(fp.valor, 2),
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

    saldo = saldo_anterior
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
        "saldo_anterior": saldo_anterior,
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
