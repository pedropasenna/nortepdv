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
from app.models.finance import Expense, Payable, PayablePayment, PayableStatus, Supplier
from app.models.payroll import AccountingPeriodClose
from app.models.product import StockMovement, StockMovementType
from app.services.payroll_service import get_payroll_summary, serialize_period_close
from app.services.settings_service import get_or_create_store_settings
from app.services.tax_service import TaxCalculator


def normalize_cnpj(cnpj: str) -> str:
    return "".join(ch for ch in cnpj if ch.isdigit())


_PURCHASE_EXPENSE_KEYWORDS = ("fornecedor", "compra", "mercadoria", "estoque", "nf-e", "nfe")
_PAYROLL_OR_LOSS_EXPENSE_KEYWORDS = ("folha", "salário", "salario", "pró-labore", "pro-labore", "perda", "descarte")


def _is_inventory_purchase_category(categoria: str | None) -> bool:
    low = (categoria or "").strip().lower()
    return any(kw in low for kw in _PURCHASE_EXPENSE_KEYWORDS)


def is_excluded_from_operational_expenses(categoria: str | None) -> bool:
    """Exclui categorias já contabilizadas em CMV, Folha Individual ou Perdas por Validade (evita dupla contagem no DRE e no LAIR)."""
    low = (categoria or "").strip().lower()
    return any(kw in low for kw in _PURCHASE_EXPENSE_KEYWORDS) or any(kw in low for kw in _PAYROLL_OR_LOSS_EXPENSE_KEYWORDS)


def get_dre(db: Session, ano: int, mes: int) -> dict[str, Any]:
    """Calcula a DRE mensal em formato legal em cascata (sem duplicação de compras, folha ou perdas)."""
    if mes < 1 or mes > 12:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mês deve estar entre 1 e 12.")

    hoje = date.today()
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    dt_inicio = datetime(ano, mes, 1, 0, 0, 0)
    dt_fim = datetime(ano, mes, ultimo_dia, 23, 59, 59, 999999)
    d_inicio = date(ano, mes, 1)
    d_fim = date(ano, mes, ultimo_dia)

    all_sales = (
        db.query(Sale)
        .filter(Sale.data >= dt_inicio, Sale.data <= dt_fim)
        .all()
    )
    sales = [s for s in all_sales if s.status == SaleStatus.CONCLUIDA.value]
    canceled_sales = [s for s in all_sales if s.status == SaleStatus.CANCELADA.value]

    receita_total = round(sum(s.total for s in sales), 2)
    deducao_cancelamentos = round(sum(s.total for s in canceled_sales), 2)

    # Descontos concedidos nas vendas concluídas (itens + desconto geral)
    deducao_descontos = 0.0
    cmv = 0.0
    for sale in sales:
        bruto_sale = 0.0
        for item in sale.items:
            if not item.cancelado:
                cmv += item.quantidade * item.custo_unitario
                bruto_sale += round(item.preco_unitario * item.quantidade, 2)
        deducao_descontos = round(deducao_descontos + max(0.0, round(bruto_sale - sale.total, 2)), 2)
    cmv = round(cmv, 2)
    receita_bruta = round(receita_total + deducao_descontos + deducao_cancelamentos, 2)

    # Despesas operacionais (EXCLUINDO compras de mercadoria/fornecedores que já entram via CMV!)
    expenses = (
        db.query(Expense)
        .filter(Expense.data_vencimento >= d_inicio, Expense.data_vencimento <= d_fim)
        .all()
    )
    despesas_operacionais_por_categoria: dict[str, float] = defaultdict(float)
    compras_excluidas_dre = 0.0
    for exp in expenses:
        if _is_inventory_purchase_category(exp.categoria):
            compras_excluidas_dre = round(compras_excluidas_dre + float(exp.valor or 0.0), 2)
            continue
        if is_excluded_from_operational_expenses(exp.categoria):
            continue
        despesas_operacionais_por_categoria[exp.categoria] = round(
            despesas_operacionais_por_categoria[exp.categoria] + float(exp.valor or 0.0), 2
        )

    despesas_operacionais_total = round(sum(despesas_operacionais_por_categoria.values()), 2)

    # Folha individual + encargos + provisões (férias, 1/3 e 13º) filtrada pela competência — somada UMA ÚNICA VEZ
    payroll = get_payroll_summary(db, include_inactive=False, competencia_ano=ano, competencia_mes=mes)
    custo_folha_total = round(float(payroll["custo_total_folha"]), 2)

    # Perdas de estoque por descarte/validade no mês — somada UMA ÚNICA VEZ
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

    # Mapa consolidado de despesas por categoria (para compatibilidade com testes e exibição detalhada sem dupla contagem)
    despesas_por_categoria = dict(despesas_operacionais_por_categoria)
    if custo_folha_total > 0:
        despesas_por_categoria["Folha + Encargos + Provisões (Férias/13º)"] = custo_folha_total
    if perdas_validade > 0:
        despesas_por_categoria["Perdas por Vencimento / Descarte"] = perdas_validade
    despesas_total = round(despesas_operacionais_total + custo_folha_total + perdas_validade, 2)

    # Apuração de impostos separando tributos sobre vendas (antes da Receita Líquida) e IRPJ/CSLL (após LAIR)
    st = get_or_create_store_settings(db)
    regime = (st.regime_tributario or "SIMPLES").strip().upper()
    das_parcela_irpj = 0.0
    tributos_sobre_vendas = 0.0
    irpj_csll_sobre_lucro = 0.0
    if receita_total > 0:
        from app.services.tax_intelligence_service import get_monthly_tax_apuration

        apur = get_monthly_tax_apuration(db, ano=ano, mes=mes)
        impostos = round(float(apur["total_imposto_mes_estimado"]), 2)
        tributos_sobre_vendas = round(float(apur.get("tributos_sobre_vendas", impostos)), 2)
        irpj_csll_sobre_lucro = round(float(apur.get("irpj_csll_mes", 0.0)), 2)
        das_parcela_irpj = round(float(apur.get("das_parcela_irpj") or 0.0), 2)
    else:
        impostos = 0.0

    # Formato legal em cascata (1 único cálculo):
    # Receita Bruta -> (-) Cancelamentos -> (-) Descontos -> (-) Tributos sobre vendas -> (=) Receita Líquida
    # -> (-) CMV -> (=) Lucro Bruto -> (-) Despesas Operacionais -> (-) Folha -> (-) Perdas -> (=) LAIR
    # -> (-) IRPJ/CSLL (Presumido/Real) -> (+/-) Ajuste -> (=) Lucro Líquido
    receita_liquida = round(receita_total - tributos_sobre_vendas, 2)
    lucro_bruto = round(receita_liquida - cmv, 2)

    close_rec = (
        db.query(AccountingPeriodClose)
        .filter(AccountingPeriodClose.ano == ano, AccountingPeriodClose.mes == mes)
        .first()
    )
    ajuste_contador = round(float(close_rec.ajuste_dre_valor), 2) if close_rec else 0.0

    lair = round(lucro_bruto - despesas_total, 2)
    lucro_liquido = round(lair - irpj_csll_sobre_lucro + ajuste_contador, 2)
    margem_bruta_pct = round((lucro_bruto / receita_liquida) * 100.0, 2) if receita_liquida > 0 else 0.0
    margem_liquida_pct = round((lucro_liquido / receita_liquida) * 100.0, 2) if receita_liquida > 0 else 0.0

    # Aviso de mês parcial (evita assustar o comerciante comparando 12 dias de venda com folha inteira do mês)
    mes_em_andamento = (ano == hoje.year and mes == hoje.month and hoje.day < ultimo_dia)
    dias_decorridos = hoje.day if mes_em_andamento else ultimo_dia
    aviso_mes_parcial = (
        f"Mês em andamento ({dias_decorridos} de {ultimo_dia} dias): a folha de pagamento e despesas fixas do mês inteiro "
        f"estão sendo comparadas contra apenas {dias_decorridos} dia(s) de vendas."
        if mes_em_andamento
        else None
    )

    # Lucro distribuível isento no Simples Nacional (Res. CGSN 140, art. 145, §1º):
    # Desconta APENAS a parcela de IRPJ do DAS (e não o DAS inteiro!).
    irpj_abatimento = das_parcela_irpj if regime == "SIMPLES" else round(receita_total * 0.08 * 0.15, 2)
    limite_presumido_isento = round(max(0.0, (receita_total * 0.08) - irpj_abatimento), 2) if receita_total > 0 else 0.0
    lucro_contabil_disponivel = round(max(0.0, lucro_liquido), 2)
    if lucro_liquido > 0:
        criterio_dist = "Com escrituração contábil regular, todo o lucro contábil apurado pode ser distribuído com isenção."
        pode_distribuir_isento = lucro_contabil_disponivel
    elif limite_presumido_isento > 0:
        criterio_dist = (
            f"Resultado contábil negativo/parcial no mês (com contabilidade completa: R$ 0,00). "
            f"Pela regra da presunção sem contabilidade (Res. CGSN 140, art. 145, §1º): 8% da receita − parcela IRPJ do DAS (R$ {irpj_abatimento:.2f}) = R$ {limite_presumido_isento:.2f}."
        )
        pode_distribuir_isento = 0.0
    else:
        criterio_dist = "Sem lucro distribuível no período."
        pode_distribuir_isento = 0.0

    alerta_lei_15270 = pode_distribuir_isento > 50_000.0

    cascata_dre = [
        {"linha": "Receita Bruta de Vendas", "valor": receita_bruta, "tipo": "positivo"},
        {"linha": "(-) Cancelamentos no período", "valor": -deducao_cancelamentos, "tipo": "deducao"},
        {"linha": "(-) Descontos concedidos", "valor": -deducao_descontos, "tipo": "deducao"},
        {"linha": "(=) Receita de Vendas Realizada", "valor": receita_total, "tipo": "subtotal"},
        {"linha": f"(-) Tributos sobre vendas ({regime})", "valor": -tributos_sobre_vendas, "tipo": "deducao"},
        {"linha": "(=) Receita Líquida", "valor": receita_liquida, "tipo": "subtotal"},
        {"linha": "(-) CMV (Custo das Mercadorias Vendidas)", "valor": -cmv, "tipo": "custo"},
        {"linha": "(=) Lucro Bruto", "valor": lucro_bruto, "tipo": "subtotal"},
        {"linha": "(-) Despesas Operacionais (sem compras de estoque)", "valor": -despesas_operacionais_total, "tipo": "despesa"},
        {"linha": "(-) Folha de Pagamento + Encargos + Provisões", "valor": -custo_folha_total, "tipo": "despesa"},
        {"linha": "(-) Perdas por Vencimento / Descarte", "valor": -perdas_validade, "tipo": "despesa"},
    ]
    if irpj_csll_sobre_lucro > 0 or regime in ("PRESUMIDO", "REAL"):
        cascata_dre.append({"linha": "(=) Resultado Operacional antes de IRPJ/CSLL (LAIR)", "valor": lair, "tipo": "subtotal"})
        cascata_dre.append({"linha": "(-) IRPJ + CSLL sobre o Lucro", "valor": -irpj_csll_sobre_lucro, "tipo": "deducao"})
    if ajuste_contador != 0:
        cascata_dre.append({"linha": "(+/-) Ajuste Contábil do Contador", "valor": ajuste_contador, "tipo": "ajuste"})
    cascata_dre.append({"linha": "(=) Lucro Líquido do Período", "valor": lucro_liquido, "tipo": "resultado"})

    return {
        "ano": ano,
        "mes": mes,
        "regime": regime,
        "mes_em_andamento": mes_em_andamento,
        "dias_decorridos": dias_decorridos,
        "dias_no_mes": ultimo_dia,
        "aviso_mes_parcial": aviso_mes_parcial,
        "receita_bruta": receita_bruta,
        "deducao_cancelamentos": deducao_cancelamentos,
        "deducao_descontos": deducao_descontos,
        "receita_total": receita_total,
        "impostos": impostos,
        "tributos_sobre_vendas": tributos_sobre_vendas,
        "irpj_csll_sobre_lucro": irpj_csll_sobre_lucro,
        "lair": lair,
        "receita_liquida": receita_liquida,
        "cmv": cmv,
        "lucro_bruto": lucro_bruto,
        "despesas_operacionais_total": despesas_operacionais_total,
        "despesas_operacionais_por_categoria": dict(despesas_operacionais_por_categoria),
        "compras_excluidas_dre_via_cmv": compras_excluidas_dre,
        "custo_folha_total": custo_folha_total,
        "perdas_validade": perdas_validade,
        "despesas_total": despesas_total,
        "despesas_e_impostos_total": round(despesas_total + impostos, 2),
        "despesas_por_categoria": despesas_por_categoria,
        "folha_detalhe": {
            "qtd_clt": payroll["qtd_clt_ativos"],
            "qtd_socios": payroll["qtd_socios_ativos"],
            "salarios_clt": payroll["total_salarios_clt"],
            "pro_labore": payroll["total_pro_labore"],
            "encargos": payroll["total_encargos"],
            "provisoes_ferias_13": payroll["total_provisoes_ferias_13"],
            "vale_transporte": payroll["total_vale_transporte"],
        },
        "ajuste_contador": ajuste_contador,
        "lucro_liquido": lucro_liquido,
        "margem_bruta_pct": margem_bruta_pct,
        "margem_liquida_pct": margem_liquida_pct,
        "quantidade_vendas": len(sales),
        "cascata_dre": cascata_dre,
        "distribuicao_lucros": {
            "limite_presumido_isento": limite_presumido_isento,
            "parcela_irpj_descontada": irpj_abatimento,
            "lucro_contabil_disponivel": lucro_contabil_disponivel,
            "pode_distribuir_isento_contabil": pode_distribuir_isento,
            "alerta_ir_dividendos_lei_15270": alerta_lei_15270,
            "criterio_explicacao": criterio_dist,
        },
        "fechamento_contabil": serialize_period_close(close_rec, ano=ano, mes=mes, db=db),
    }


def _split_sale_cash_and_bank(sale: Sale) -> tuple[float, float]:
    """Separa entrada líquida de uma venda entre Caixa Físico (DINHEIRO − troco) e Bancos/Recebíveis (PIX/Cartão/Vale)."""
    total_pago = sum(float(p.valor or 0.0) for p in sale.payments)
    troco = max(0.0, round(total_pago - float(sale.total or 0.0), 2))
    dinheiro_bruto = sum(float(p.valor or 0.0) for p in sale.payments if p.forma.upper() == "DINHEIRO")
    dinheiro_liq = max(0.0, round(dinheiro_bruto - troco, 2))
    banco_liq = round(
        sum(float(p.valor or 0.0) for p in sale.payments if p.forma.upper() not in ("DINHEIRO", "FIADO")),
        2,
    )
    return dinheiro_liq, banco_liq


def _compute_prior_cash_balance(db: Session, d_ini: date) -> tuple[float, float, float]:
    """Calcula saldo anterior separado: (saldo_total, saldo_caixa_fisico, saldo_bancos). Sangria é transferência (não reduz saldo total)."""
    dt_ini = datetime.combine(d_ini, time.min)
    saldo_caixa = 0.0
    saldo_bancos = 0.0

    prev_sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data < dt_ini)
        .all()
    )
    for s in prev_sales:
        c_liq, b_liq = _split_sale_cash_and_bank(s)
        saldo_caixa = round(saldo_caixa + c_liq, 2)
        saldo_bancos = round(saldo_bancos + b_liq, 2)

    prev_movs = db.query(CashMovement).filter(CashMovement.data < dt_ini).all()
    for m in prev_movs:
        if m.tipo == CashMovementType.SUPRIMENTO.value:
            saldo_caixa = round(saldo_caixa + m.valor, 2)
        elif m.tipo == CashMovementType.SANGRIA.value:
            # Sangria = transferência do caixa físico para cofre/banco (neutra no saldo consolidado!)
            saldo_caixa = round(saldo_caixa - m.valor, 2)
            saldo_bancos = round(saldo_bancos + m.valor, 2)

    # Contas a pagar baixadas antes do período: prioriza histórico individual (PayablePayment), com fallback legado
    payables_with_history = {
        row[0] for row in db.query(PayablePayment.payable_id).distinct().all()
    }
    prev_pp = (
        db.query(PayablePayment)
        .filter(PayablePayment.data_pagamento < d_ini, PayablePayment.valor_pago > 0)
        .all()
    )
    for pp in prev_pp:
        saldo_bancos = round(saldo_bancos - pp.valor_pago, 2)

    prev_payables = (
        db.query(Payable)
        .filter(Payable.data_pagamento.is_not(None), Payable.data_pagamento < d_ini, Payable.valor_pago > 0)
        .all()
    )
    for pay in prev_payables:
        if pay.id not in payables_with_history:
            saldo_bancos = round(saldo_bancos - pay.valor_pago, 2)

    prev_exps = (
        db.query(Expense)
        .filter(Expense.data_pagamento.is_not(None), Expense.data_pagamento < d_ini)
        .all()
    )
    for exp in prev_exps:
        if not exp.payables:
            saldo_bancos = round(saldo_bancos - exp.valor, 2)

    saldo_total = round(saldo_caixa + saldo_bancos, 2)
    return saldo_total, round(saldo_caixa, 2), round(saldo_bancos, 2)


def get_livro_caixa(
    db: Session,
    *,
    data_inicio: date | None = None,
    data_fim: date | None = None,
) -> dict[str, Any]:
    """Monta o Livro Caixa cronológico separando Caixa Físico (Dinheiro) e Bancos/Recebíveis (PIX/Cartão), com sangria como transferência."""
    hoje = date.today()
    d_ini = data_inicio or date(hoje.year, hoje.month, 1)
    d_fim = data_fim or hoje
    dt_ini = datetime.combine(d_ini, time.min)
    dt_fim = datetime.combine(d_fim, time.max)

    saldo_anterior, saldo_ant_caixa, saldo_ant_bancos = _compute_prior_cash_balance(db, d_ini)
    lancamentos: list[dict[str, Any]] = []

    # 1. Entradas de vendas separadas por conta (Caixa Físico vs Bancos/Recebíveis)
    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .all()
    )
    for sale in sales:
        c_liq, b_liq = _split_sale_cash_and_bank(sale)
        if c_liq > 0:
            lancamentos.append(
                {
                    "data": sale.data.isoformat(),
                    "tipo": "ENTRADA",
                    "conta": "CAIXA_FISICO",
                    "origem": "VENDA_DINHEIRO",
                    "descricao": f"Venda #{sale.id} (DINHEIRO)",
                    "valor": c_liq,
                    "signed_total": c_liq,
                    "signed_caixa": c_liq,
                    "signed_banco": 0.0,
                }
            )
        if b_liq > 0:
            formas_b = ", ".join(sorted({p.forma for p in sale.payments if p.forma.upper() not in ("DINHEIRO", "FIADO")}))
            lancamentos.append(
                {
                    "data": sale.data.isoformat(),
                    "tipo": "ENTRADA",
                    "conta": "BANCOS_RECEBIVEIS",
                    "origem": "VENDA_ELETRONICA",
                    "descricao": f"Venda #{sale.id} ({formas_b or 'ELETRÔNICO'})",
                    "valor": b_liq,
                    "signed_total": b_liq,
                    "signed_caixa": 0.0,
                    "signed_banco": b_liq,
                }
            )

    # 2. Suprimentos (entrada no caixa físico) e Sangrias (transferência Caixa -> Cofre/Banco)
    cash_movs = db.query(CashMovement).filter(CashMovement.data >= dt_ini, CashMovement.data <= dt_fim).all()
    for mov in cash_movs:
        if mov.tipo == CashMovementType.SUPRIMENTO.value:
            lancamentos.append(
                {
                    "data": mov.data.isoformat(),
                    "tipo": "ENTRADA",
                    "conta": "CAIXA_FISICO",
                    "origem": "SUPRIMENTO",
                    "descricao": f"Suprimento de caixa: {mov.motivo} ({mov.operador})",
                    "valor": round(mov.valor, 2),
                    "signed_total": round(mov.valor, 2),
                    "signed_caixa": round(mov.valor, 2),
                    "signed_banco": 0.0,
                }
            )
        else:
            # Sangria é transferência interna (sai do caixa físico, entra em cofre/banco — não reduz o patrimônio!)
            lancamentos.append(
                {
                    "data": mov.data.isoformat(),
                    "tipo": "TRANSFERENCIA",
                    "conta": "CAIXA_PARA_BANCO",
                    "origem": "SANGRIA",
                    "descricao": f"Transferência / Sangria (Caixa → Cofre/Banco): {mov.motivo} ({mov.operador})",
                    "valor": round(mov.valor, 2),
                    "signed_total": 0.0,
                    "signed_caixa": round(-mov.valor, 2),
                    "signed_banco": round(mov.valor, 2),
                }
            )

    # 3. Contas a pagar baixadas no período (saída bancária — respeita baixas parciais individuais em PayablePayment)
    payables_with_history = {
        row[0] for row in db.query(PayablePayment.payable_id).distinct().all()
    }
    period_pp = (
        db.query(PayablePayment)
        .filter(
            PayablePayment.data_pagamento >= d_ini,
            PayablePayment.data_pagamento <= d_fim,
            PayablePayment.valor_pago > 0,
        )
        .all()
    )
    for pp in period_pp:
        pay = pp.payable
        desc = f"Pgto Doc {pay.numero_documento}" if pay else f"Pgto Conta #{pp.payable_id}"
        if pay is not None and pay.expense is not None:
            desc += f" - {pay.expense.descricao}"
        lancamentos.append(
            {
                "data": datetime.combine(pp.data_pagamento, time(12, 0)).isoformat(),
                "tipo": "SAIDA",
                "conta": "BANCOS_RECEBIVEIS",
                "origem": "CONTA_PAGAR",
                "descricao": desc,
                "valor": round(pp.valor_pago, 2),
                "signed_total": round(-pp.valor_pago, 2),
                "signed_caixa": 0.0,
                "signed_banco": round(-pp.valor_pago, 2),
            }
        )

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
        if pay.id in payables_with_history:
            continue
        desc = f"Pgto Doc {pay.numero_documento}"
        if pay.expense is not None:
            desc += f" - {pay.expense.descricao}"
        lancamentos.append(
            {
                "data": datetime.combine(pay.data_pagamento, time(12, 0)).isoformat(),
                "tipo": "SAIDA",
                "conta": "BANCOS_RECEBIVEIS",
                "origem": "CONTA_PAGAR",
                "descricao": desc,
                "valor": round(pay.valor_pago, 2),
                "signed_total": round(-pay.valor_pago, 2),
                "signed_caixa": 0.0,
                "signed_banco": round(-pay.valor_pago, 2),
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
                    "conta": "BANCOS_RECEBIVEIS",
                    "origem": "DESPESA",
                    "descricao": f"Despesa ({exp.categoria}): {exp.descricao}",
                    "valor": round(exp.valor, 2),
                    "signed_total": round(-exp.valor, 2),
                    "signed_caixa": 0.0,
                    "signed_banco": round(-exp.valor, 2),
                }
            )

    lancamentos.sort(key=lambda item: item["data"])

    saldo = saldo_anterior
    saldo_caixa = saldo_ant_caixa
    saldo_bancos = saldo_ant_bancos
    total_entradas = 0.0
    total_saidas = 0.0
    total_transferencias = 0.0
    for item in lancamentos:
        if item["tipo"] == "TRANSFERENCIA":
            total_transferencias = round(total_transferencias + item["valor"], 2)
        elif item["signed_total"] >= 0:
            total_entradas = round(total_entradas + item["valor"], 2)
        else:
            total_saidas = round(total_saidas + item["valor"], 2)
        saldo = round(saldo + item["signed_total"], 2)
        saldo_caixa = round(saldo_caixa + item["signed_caixa"], 2)
        saldo_bancos = round(saldo_bancos + item["signed_banco"], 2)
        item["saldo_acumulado"] = saldo
        item["saldo_caixa_acumulado"] = saldo_caixa
        item["saldo_bancos_acumulado"] = saldo_bancos
        del item["signed_total"]
        del item["signed_caixa"]
        del item["signed_banco"]

    return {
        "data_inicio": d_ini.isoformat(),
        "data_fim": d_fim.isoformat(),
        "saldo_anterior": saldo_anterior,
        "saldo_anterior_caixa_fisico": saldo_ant_caixa,
        "saldo_anterior_bancos": saldo_ant_bancos,
        "total_entradas": total_entradas,
        "total_saidas": total_saidas,
        "total_transferencias_sangria": total_transferencias,
        "saldo_final": saldo,
        "saldo_final_caixa_fisico": saldo_caixa,
        "saldo_final_bancos": saldo_bancos,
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
