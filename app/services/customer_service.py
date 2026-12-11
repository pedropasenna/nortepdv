"""Serviço de Clientes e Fiado (Crediário de Loja com cálculo de juros e baixa)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.customer import CreditPayment, CreditReceivable, Customer, ReceivableStatus
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.settings_service import get_or_create_store_settings


def _calc_receivable_metrics(
    rec: CreditReceivable,
    *,
    hoje: date,
    juros_mensal_pct: float,
) -> dict[str, Any]:
    saldo_principal = max(0.0, round(rec.valor_original - rec.valor_pago, 2))
    dias_atraso = 0
    juros_acumulados = 0.0
    if saldo_principal > 0 and rec.status in (ReceivableStatus.ABERTO.value, ReceivableStatus.PARCIAL.value):
        if hoje > rec.data_vencimento:
            dias_atraso = (hoje - rec.data_vencimento).days
            if juros_mensal_pct > 0:
                taxa_mensal = juros_mensal_pct / 100.0
                fator = ((1.0 + taxa_mensal) ** (dias_atraso / 30.0)) - 1.0
                juros_acumulados = round(saldo_principal * fator, 2)
    return {
        "id": rec.id,
        "customer_id": rec.customer_id,
        "sale_id": rec.sale_id,
        "descricao": rec.descricao,
        "valor_original": round(rec.valor_original, 2),
        "valor_pago": round(rec.valor_pago, 2),
        "saldo_principal": saldo_principal,
        "juros_acumulados": juros_acumulados,
        "total_atualizado": round(saldo_principal + juros_acumulados, 2),
        "data_emissao": rec.data_emissao.isoformat(),
        "data_vencimento": rec.data_vencimento.isoformat(),
        "dias_atraso": dias_atraso,
        "em_atraso": dias_atraso > 0,
        "status": rec.status,
    }


def _summarize_customer(customer: Customer, *, hoje: date, juros_mensal_pct: float) -> dict[str, Any]:
    saldo_principal = 0.0
    juros_total = 0.0
    max_atraso = 0
    parcelas_abertas = 0

    for rec in customer.receivables:
        if rec.status in (ReceivableStatus.ABERTO.value, ReceivableStatus.PARCIAL.value):
            m = _calc_receivable_metrics(rec, hoje=hoje, juros_mensal_pct=juros_mensal_pct)
            if m["saldo_principal"] > 0:
                parcelas_abertas += 1
                saldo_principal = round(saldo_principal + m["saldo_principal"], 2)
                juros_total = round(juros_total + m["juros_acumulados"], 2)
                max_atraso = max(max_atraso, m["dias_atraso"])

    total_devido = round(saldo_principal + juros_total, 2)
    if max_atraso > 0:
        situacao = f"{max_atraso} dia(s) de atraso"
    elif saldo_principal > 0:
        situacao = "Em aberto (no prazo)"
    else:
        situacao = "Em dia"

    return {
        "id": customer.id,
        "nome": customer.nome,
        "cpf_cnpj": customer.cpf_cnpj,
        "telefone": customer.telefone,
        "email": customer.email,
        "endereco": customer.endereco,
        "limite_credito": round(customer.limite_credito, 2),
        "prazo_dias": customer.prazo_dias,
        "ativo": customer.ativo,
        "observacoes": customer.observacoes,
        "saldo_devedor": saldo_principal,
        "juros_acumulados": juros_total,
        "total_com_juros": total_devido,
        "dias_atraso": max_atraso,
        "parcelas_abertas": parcelas_abertas,
        "situacao": situacao,
    }


def list_customers(
    db: Session,
    *,
    q: str | None = None,
    filtro: str = "ativos",
) -> list[dict[str, Any]]:
    """Lista clientes ordenados por maior dívida / maior atraso primeiro (como no balcão de cobrança)."""
    st = get_or_create_store_settings(db)
    hoje = date.today()

    query = db.query(Customer)
    if filtro == "arquivados":
        query = query.filter(Customer.ativo.is_(False))
    elif filtro != "todos":
        query = query.filter(Customer.ativo.is_(True))

    customers = query.all()
    if q and q.strip():
        term = q.strip().lower()
        term_digits = "".join(c for c in term if c.isdigit())
        filtered: list[Customer] = []
        for c in customers:
            hay_name = (c.nome or "").lower()
            hay_phone = "".join(ch for ch in (c.telefone or "") if ch.isdigit())
            hay_doc = "".join(ch for ch in (c.cpf_cnpj or "") if ch.isdigit())
            if term in hay_name or (term_digits and (term_digits in hay_phone or term_digits in hay_doc)):
                filtered.append(c)
        customers = filtered

    rows = [_summarize_customer(c, hoje=hoje, juros_mensal_pct=st.juros_fiado_mensal_pct) for c in customers]
    if filtro == "inadimplentes":
        rows = [r for r in rows if r["dias_atraso"] > 0]
    elif filtro == "devendo":
        rows = [r for r in rows if r["saldo_devedor"] > 0]

    # 4. Ordena alfabeticamente pelo nome
    rows.sort(key=lambda r: r["nome"].lower())
    return rows


def get_customers_summary(db: Session) -> dict[str, Any]:
    """Retorna KPIs do cadastro de clientes da loja."""
    all_customers = db.query(Customer).all()
    ativos = [c for c in all_customers if c.ativo]
    arquivados = [c for c in all_customers if not c.ativo]
    com_doc = sum(1 for c in ativos if (c.cpf_cnpj or "").strip())
    com_tel = sum(1 for c in ativos if (c.telefone or "").strip())

    return {
        "total_cadastrados": len(ativos),
        "arquivados": len(arquivados),
        "com_documento": com_doc,
        "com_telefone": com_tel,
    }


def get_customer_sales_history(db: Session, customer_id: int) -> dict[str, Any]:
    """Retorna os dados do cliente e o histórico de compras vinculadas a ele."""
    from app.models.cash import Sale

    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado.")

    sales = (
        db.query(Sale)
        .filter(Sale.customer_id == customer_id)
        .order_by(Sale.data.desc())
        .limit(50)
        .all()
    )
    total_gasto = round(sum(s.total for s in sales if s.status == "CONCLUIDA"), 2)
    return {
        "cliente": {
            "id": customer.id,
            "nome": customer.nome,
            "cpf_cnpj": customer.cpf_cnpj,
            "telefone": customer.telefone,
            "email": customer.email,
            "endereco": customer.endereco,
            "observacoes": customer.observacoes,
            "ativo": customer.ativo,
        },
        "total_compras": sum(1 for s in sales if s.status == "CONCLUIDA"),
        "total_gasto": total_gasto,
        "vendas": [
            {
                "id": s.id,
                "data": s.data.isoformat(),
                "total": round(s.total, 2),
                "status": s.status,
                "formas": ", ".join(sorted({p.forma for p in s.payments})) or "-",
            }
            for s in sales
        ],
    }


def get_customer_statement(db: Session, customer_id: int) -> dict[str, Any]:
    customer = db.query(Customer).filter(Customer.id == customer_id).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente não encontrado.")
    st = get_or_create_store_settings(db)
    hoje = date.today()
    summary = _summarize_customer(customer, hoje=hoje, juros_mensal_pct=st.juros_fiado_mensal_pct)

    receivables = sorted(customer.receivables, key=lambda r: (r.status == ReceivableStatus.PAGO.value, r.data_vencimento))
    payments = sorted(customer.payments, key=lambda p: p.data_pagamento, reverse=True)

    return {
        "cliente": summary,
        "juros_mensal_pct": st.juros_fiado_mensal_pct,
        "fiados": [_calc_receivable_metrics(r, hoje=hoje, juros_mensal_pct=st.juros_fiado_mensal_pct) for r in receivables],
        "pagamentos": [
            {
                "id": p.id,
                "receivable_id": p.receivable_id,
                "valor": round(p.valor, 2),
                "juros_cobrado": round(p.juros_cobrado, 2),
                "forma_pagamento": p.forma_pagamento,
                "observacao": p.observacao,
                "operador": p.operador,
                "data_pagamento": p.data_pagamento.isoformat(),
            }
            for p in payments
        ],
    }


def create_fiado_receivable(
    db: Session,
    *,
    customer_id: int,
    valor: float,
    descricao: str,
    sale_id: int | None = None,
    data_vencimento: date | None = None,
) -> CreditReceivable:
    customer = db.query(Customer).filter(Customer.id == customer_id, Customer.ativo.is_(True)).first()
    if customer is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente ativo não encontrado para fiado.")
    st = get_or_create_store_settings(db)
    prazo = customer.prazo_dias or st.prazo_fiado_padrao_dias or 30
    venc = data_vencimento or (date.today() + timedelta(days=prazo))
    rec = CreditReceivable(
        customer_id=customer.id,
        sale_id=sale_id,
        descricao=descricao,
        valor_original=round(valor, 2),
        valor_pago=0.0,
        data_emissao=date.today(),
        data_vencimento=venc,
        status=ReceivableStatus.ABERTO.value,
    )
    db.add(rec)
    db.flush()
    return rec


def receive_fiado_payment(
    db: Session,
    receivable_id: int,
    *,
    valor: float,
    forma_pagamento: str,
    cobrar_juros: bool,
    observacao: str | None,
    user: User,
) -> dict[str, Any]:
    rec = db.query(CreditReceivable).filter(CreditReceivable.id == receivable_id).first()
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lançamento de fiado não encontrado.")
    if rec.status in (ReceivableStatus.PAGO.value, ReceivableStatus.CANCELADO.value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Este lançamento já foi quitado ou cancelado.")

    st = get_or_create_store_settings(db)
    hoje = date.today()
    metrics = _calc_receivable_metrics(rec, hoje=hoje, juros_mensal_pct=st.juros_fiado_mensal_pct)

    juros = metrics["juros_acumulados"] if cobrar_juros else 0.0
    max_recebivel = round(metrics["saldo_principal"] + juros, 2)
    valor_recebido = round(valor, 2)
    if valor_recebido <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Informe um valor positivo para recebimento.")
    if valor_recebido > max_recebivel + 0.01:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Valor recebido (R$ {valor_recebido:.2f}) excede o saldo atualizado (R$ {max_recebivel:.2f}).",
        )

    juros_pago = min(juros, valor_recebido)
    principal_amortizado = round(valor_recebido - juros_pago, 2)
    rec.valor_pago = round(min(rec.valor_original, rec.valor_pago + principal_amortizado), 2)

    if rec.valor_original - rec.valor_pago <= 0.01:
        rec.valor_pago = rec.valor_original
        rec.status = ReceivableStatus.PAGO.value
    else:
        rec.status = ReceivableStatus.PARCIAL.value

    payment = CreditPayment(
        receivable_id=rec.id,
        customer_id=rec.customer_id,
        valor=valor_recebido,
        juros_cobrado=round(juros_pago, 2),
        forma_pagamento=forma_pagamento.strip().upper(),
        observacao=observacao,
        operador=user.username,
        data_pagamento=datetime.now(),
    )
    db.add(payment)
    db.flush()

    log_audit(
        db,
        acao="RECEBIMENTO_FIADO",
        detalhes={
            "receivable_id": rec.id,
            "customer_id": rec.customer_id,
            "valor": valor_recebido,
            "juros_cobrado": round(juros_pago, 2),
            "forma_pagamento": payment.forma_pagamento,
            "status_final": rec.status,
        },
        user_id=user.id,
        username=user.username,
    )
    db.commit()
    db.refresh(rec)
    db.refresh(payment)

    return {
        "payment_id": payment.id,
        "receivable_id": rec.id,
        "valor_recebido": payment.valor,
        "juros_cobrado": payment.juros_cobrado,
        "forma_pagamento": payment.forma_pagamento,
        "status_fiado": rec.status,
        "saldo_restante": round(max(0.0, rec.valor_original - rec.valor_pago), 2),
    }
