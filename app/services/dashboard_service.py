"""Serviço do Painel Gerencial com Gráficos e Busca Global (Ctrl+K)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.cash import Sale, SaleStatus
from app.models.customer import Customer
from app.models.finance import Payable, PayableStatus, Supplier
from app.models.fiscal import FiscalDocument
from app.models.product import Batch, BatchStatus, Product, ProductStatus
from app.services.customer_service import get_customers_summary
from app.services.settings_service import get_or_create_store_settings


def _resolve_period(periodo: str, hoje: date) -> tuple[date, date, date, date, str]:
    p = (periodo or "30d").strip().lower()
    if p == "7d":
        ini = hoje - timedelta(days=6)
        fim = hoje
        span = 7
        label = "Últimos 7 dias"
    elif p == "90d":
        ini = hoje - timedelta(days=89)
        fim = hoje
        span = 90
        label = "Últimos 90 dias"
    elif p == "mes":
        ini = date(hoje.year, hoje.month, 1)
        fim = hoje
        span = (fim - ini).days + 1
        label = "Mês atual"
    elif p == "ano":
        ini = date(hoje.year, 1, 1)
        fim = hoje
        span = (fim - ini).days + 1
        label = f"Ano de {hoje.year}"
    else:
        ini = hoje - timedelta(days=29)
        fim = hoje
        span = 30
        label = "Últimos 30 dias"

    prev_fim = ini - timedelta(days=1)
    prev_ini = prev_fim - timedelta(days=span - 1)
    return ini, fim, prev_ini, prev_fim, label


def _pct_delta(atual: float, anterior: float) -> float | None:
    if anterior <= 0:
        return 100.0 if atual > 0 else 0.0
    return round(((atual - anterior) / anterior) * 100.0, 1)


def get_dashboard_data(db: Session, periodo: str = "30d") -> dict[str, Any]:
    """Calcula KPIs com variação vs período anterior, gráficos por dia/pagamento/hora e alertas."""
    hoje = date.today()
    ini, fim, prev_ini, prev_fim, label = _resolve_period(periodo, hoje)

    dt_ini = datetime.combine(ini, time.min)
    dt_fim = datetime.combine(fim, time.max)
    prev_dt_ini = datetime.combine(prev_ini, time.min)
    prev_dt_fim = datetime.combine(prev_fim, time.max)

    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .all()
    )
    prev_sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= prev_dt_ini, Sale.data <= prev_dt_fim)
        .all()
    )

    faturado = round(sum(s.total for s in sales), 2)
    qtd_vendas = len(sales)
    ticket_medio = round(faturado / qtd_vendas, 2) if qtd_vendas > 0 else 0.0

    prev_faturado = round(sum(s.total for s in prev_sales), 2)
    prev_qtd = len(prev_sales)
    prev_ticket = round(prev_faturado / prev_qtd, 2) if prev_qtd > 0 else 0.0

    # Faturamento por dia
    day_totals: dict[date, float] = defaultdict(float)
    day_counts: dict[date, int] = defaultdict(int)
    hour_totals: dict[int, float] = defaultdict(float)
    hour_counts: dict[int, int] = defaultdict(int)
    pay_totals: dict[str, float] = defaultdict(float)
    pay_counts: dict[str, int] = defaultdict(int)

    for s in sales:
        d = s.data.date()
        h = s.data.hour
        day_totals[d] = round(day_totals[d] + s.total, 2)
        day_counts[d] += 1
        hour_totals[h] = round(hour_totals[h] + s.total, 2)
        hour_counts[h] += 1

        total_pago = sum(p.valor for p in s.payments)
        troco_restante = max(0.0, round(total_pago - s.total, 2))
        for p in s.payments:
            forma = p.forma.upper()
            val = p.valor
            if forma == "DINHEIRO" and troco_restante > 0:
                abatido = min(val, troco_restante)
                val = round(val - abatido, 2)
                troco_restante = round(troco_restante - abatido, 2)
            pay_totals[forma] = round(pay_totals[forma] + val, 2)
            pay_counts[forma] += 1

    # Série diária contínua (limita a no máximo 31 pontos visuais agrupando se for 'ano' ou '90d')
    faturamento_por_dia: list[dict[str, Any]] = []
    total_days = (fim - ini).days + 1
    if total_days <= 45:
        cur = ini
        while cur <= fim:
            faturamento_por_dia.append(
                {
                    "data": cur.isoformat(),
                    "label": cur.strftime("%d/%m"),
                    "valor": round(day_totals.get(cur, 0.0), 2),
                    "vendas": day_counts.get(cur, 0),
                }
            )
            cur += timedelta(days=1)
    else:
        # Agrupa por semana ou mês para gráfico legível
        bucket_vals: dict[str, float] = defaultdict(float)
        bucket_cnts: dict[str, int] = defaultdict(int)
        cur = ini
        while cur <= fim:
            key = cur.strftime("%m/%Y") if total_days > 120 else f"S{cur.isocalendar().week:02d}"
            bucket_vals[key] = round(bucket_vals[key] + day_totals.get(cur, 0.0), 2)
            bucket_cnts[key] += day_counts.get(cur, 0)
            cur += timedelta(days=1)
        for k, v in bucket_vals.items():
            faturamento_por_dia.append({"data": k, "label": k, "valor": v, "vendas": bucket_cnts[k]})

    total_pagamentos = sum(pay_totals.values())
    por_forma = [
        {
            "forma": forma,
            "valor": round(val, 2),
            "quantidade": pay_counts[forma],
            "percentual": round((val / total_pagamentos) * 100.0, 1) if total_pagamentos > 0 else 0.0,
        }
        for forma, val in sorted(pay_totals.items(), key=lambda kv: -kv[1])
    ]

    movimento_por_hora = [
        {
            "hora": h,
            "label": f"{h:02d}h",
            "valor": round(hour_totals.get(h, 0.0), 2),
            "vendas": hour_counts.get(h, 0),
        }
        for h in range(6, 23)
    ]

    st = get_or_create_store_settings(db)

    # Alertas operacionais rápidos e valor em estoque
    active_prods = (
        db.query(Product)
        .filter(
            or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
            Product.status == ProductStatus.ATIVO.value,
        )
        .all()
    )
    estoque_baixo = sum(1 for p in active_prods if 0 < p.estoque_atual <= p.estoque_minimo)
    estoque_zerado = sum(1 for p in active_prods if p.estoque_atual <= 0)
    valor_estoque_venda = round(sum(max(0.0, p.estoque_atual) * p.preco_venda for p in active_prods), 2)
    valor_estoque_custo = round(sum(max(0.0, p.estoque_atual) * p.custo_atual for p in active_prods), 2)

    limite_val = hoje + timedelta(days=st.dias_aviso_validade)
    lotes_alerta = (
        db.query(Batch)
        .filter(
            Batch.quantidade > 0,
            Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value, BatchStatus.DESCARTAR.value]),
            Batch.data_validade <= limite_val,
        )
        .count()
    )
    contas_vencidas = (
        db.query(Payable)
        .filter(
            Payable.status.in_([PayableStatus.ABERTO.value, PayableStatus.VENCIDO.value]),
            Payable.data_vencimento < hoje,
        )
        .count()
    )

    # DRE único do mês atual + projeção inteligente (<7 dias usa média histórica dos últimos 3 meses — Relatórios 1 e 2)
    import calendar as _cal
    from app.services.finance_service import get_dre
    from app.services.tax_intelligence_service import get_rbt12_and_regime_alerts

    dre_atual = get_dre(db, ano=hoje.year, mes=hoje.month)
    dias_no_mes = _cal.monthrange(hoje.year, hoje.month)[1]
    dia_atual = hoje.day

    # Calcula média mensal dos últimos 3 meses fechados
    hist_totais: list[float] = []
    cur_y, cur_m = hoje.year, hoje.month
    for _ in range(3):
        cur_m -= 1
        if cur_m == 0:
            cur_m = 12
            cur_y -= 1
        m_last = _cal.monthrange(cur_y, cur_m)[1]
        m_sales = (
            db.query(Sale)
            .filter(
                Sale.status == SaleStatus.CONCLUIDA.value,
                Sale.data >= datetime(cur_y, cur_m, 1, 0, 0, 0),
                Sale.data <= datetime(cur_y, cur_m, m_last, 23, 59, 59, 999999),
            )
            .all()
        )
        m_total = round(sum(s.total for s in m_sales), 2)
        if m_total > 0:
            hist_totais.append(m_total)

    usou_media_hist = False
    if dia_atual < 7:
        if hist_totais:
            faturamento_projetado = round(sum(hist_totais) / len(hist_totais), 2)
            usou_media_hist = True
            nota_projecao = (
                f"Início do mês (dia {dia_atual}): projeção baseada na média dos últimos {len(hist_totais)} mês(es) "
                f"para evitar distorção com poucos dias de venda."
            )
        else:
            faturamento_projetado = dre_atual["receita_total"]
            nota_projecao = (
                f"Início do mês (dia {dia_atual}, menos de 7 dias de dados): projeção linear pausada até o 7º dia."
            )
    else:
        faturamento_projetado = round((dre_atual["receita_total"] / dia_atual) * dias_no_mes, 2)
        nota_projecao = f"Ritmo atual em {dia_atual} de {dias_no_mes} dias do mês."

    rbt12_info = get_rbt12_and_regime_alerts(db, st, referencia=hoje)

    return {
        "periodo": periodo,
        "periodo_label": label,
        "data_inicio": ini.isoformat(),
        "data_fim": fim.isoformat(),
        "kpis": {
            "faturado": faturado,
            "faturado_anterior": prev_faturado,
            "variacao_faturado_pct": _pct_delta(faturado, prev_faturado),
            "vendas": qtd_vendas,
            "vendas_anterior": prev_qtd,
            "variacao_vendas_pct": _pct_delta(qtd_vendas, prev_qtd),
            "ticket_medio": ticket_medio,
            "ticket_anterior": prev_ticket,
            "variacao_ticket_pct": _pct_delta(ticket_medio, prev_ticket),
            "valor_estoque_venda": valor_estoque_venda,
            "valor_estoque_custo": valor_estoque_custo,
            "total_produtos_ativos": len(active_prods),
            "lucro_liquido_dre_mes": dre_atual["lucro_liquido"],
            "receita_dre_mes": dre_atual["receita_total"],
        },
        "projecao_mes": {
            "dia_atual": dia_atual,
            "dias_no_mes": dias_no_mes,
            "receita_mes_atual": dre_atual["receita_total"],
            "faturamento_projetado": faturamento_projetado,
            "lucro_liquido_dre_atual": dre_atual["lucro_liquido"],
            "usou_media_historica": usou_media_hist,
            "poucos_dias": dia_atual < 7,
            "nota": nota_projecao,
        },
        "rbt12": rbt12_info,
        "faturamento_por_dia": faturamento_por_dia,
        "por_forma_pagamento": por_forma,
        "movimento_por_hora": movimento_por_hora,
        "alertas_rapidos": {
            "estoque_baixo": estoque_baixo,
            "estoque_zerado": estoque_zerado,
            "lotes_validade": lotes_alerta,
            "contas_vencidas": contas_vencidas,
        },
    }


def global_search(db: Session, q: str) -> dict[str, Any]:
    """Busca global rápida para a paleta Ctrl+K (produtos, clientes, fornecedores e notas fiscais)."""
    term = (q or "").strip()
    if not term:
        return {"produtos": [], "clientes": [], "fornecedores": [], "notas": []}

    like = f"%{term}%"
    prods = (
        db.query(Product)
        .filter(
            or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
            or_(
                Product.nome.ilike(like),
                Product.ean.ilike(like),
                Product.codigo_interno.ilike(like),
                Product.categoria.ilike(like),
            ),
        )
        .order_by(Product.nome.asc())
        .limit(8)
        .all()
    )
    customers = (
        db.query(Customer)
        .filter(
            or_(
                Customer.nome.ilike(like),
                Customer.cpf_cnpj.ilike(like),
                Customer.telefone.ilike(like),
            )
        )
        .order_by(Customer.nome.asc())
        .limit(8)
        .all()
    )
    suppliers = (
        db.query(Supplier)
        .filter(or_(Supplier.nome.ilike(like), Supplier.cnpj.ilike(like)))
        .order_by(Supplier.nome.asc())
        .limit(6)
        .all()
    )
    notes = (
        db.query(FiscalDocument)
        .filter(
            or_(
                FiscalDocument.ref.ilike(like),
                FiscalDocument.chave_acesso.ilike(like),
                FiscalDocument.cpf_cnpj.ilike(like),
            )
        )
        .order_by(FiscalDocument.id.desc())
        .limit(6)
        .all()
    )

    return {
        "produtos": [
            {
                "id": p.id,
                "nome": p.nome,
                "ean": p.ean or p.codigo_interno,
                "preco_venda": p.preco_venda,
                "estoque_atual": p.estoque_atual,
                "unidade": p.unidade,
            }
            for p in prods
        ],
        "clientes": [
            {
                "id": c.id,
                "nome": c.nome,
                "cpf_cnpj": c.cpf_cnpj,
                "telefone": c.telefone,
                "ativo": c.ativo,
            }
            for c in customers
        ],
        "fornecedores": [
            {"id": s.id, "nome": s.nome, "cnpj": s.cnpj}
            for s in suppliers
        ],
        "notas": [
            {"id": n.id, "modelo": n.modelo, "numero": n.numero, "serie": n.serie, "status": n.status}
            for n in notes
        ],
    }
