"""Serviço de Validade, Promoção Automática e Descarte Diferenciado (Seção 4)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.config import (
    CONSUMO_IMEDIATO_DIAS_PROMOCAO,
    DEFAULT_FATOR_PISO,
    PREPARO_DIAS_DESCARTE,
)
from app.models.product import (
    Batch,
    BatchStatus,
    Product,
    ProductType,
    StockMovement,
    StockMovementType,
)
from app.services.audit_service import log_audit
from app.services.settings_service import get_or_create_store_settings
from app.services.stock_service import sync_product_promo_price


def calculate_promo_price(custo_unitario: float, fator_piso: float | None) -> float:
    """Regra da Seção 4: preco_promocional = round(max(custo_unitario * fator_piso, custo_unitario * 0.7), 2)."""
    fator = fator_piso if fator_piso is not None else DEFAULT_FATOR_PISO
    return round(max(custo_unitario * fator, custo_unitario * 0.7), 2)


def _build_alert(batch: Batch, product: Product, hoje: date) -> dict[str, Any] | None:
    dias_restantes = (batch.data_validade - hoje).days

    if batch.status == BatchStatus.PROMOCAO.value and batch.promocao_ativa and batch.quantidade > 0:
        return {
            "batch_id": batch.id,
            "produto_id": product.id,
            "produto_nome": product.nome,
            "tipo_produto": product.tipo_produto,
            "codigo_lote": batch.codigo_lote,
            "quantidade": batch.quantidade,
            "data_validade": batch.data_validade,
            "dias_restantes": dias_restantes,
            "status": batch.status,
            "custo_unitario": batch.custo_unitario,
            "preco_venda": product.preco_venda,
            "preco_promocional": batch.preco_promocional,
            "promocao_ativa": batch.promocao_ativa,
            "acao_sugerida": "PROMOCAO",
        }

    if batch.status == BatchStatus.DESCARTAR.value and batch.quantidade > 0:
        return {
            "batch_id": batch.id,
            "produto_id": product.id,
            "produto_nome": product.nome,
            "tipo_produto": product.tipo_produto,
            "codigo_lote": batch.codigo_lote,
            "quantidade": batch.quantidade,
            "data_validade": batch.data_validade,
            "dias_restantes": dias_restantes,
            "status": batch.status,
            "custo_unitario": batch.custo_unitario,
            "preco_venda": product.preco_venda,
            "preco_promocional": None,
            "promocao_ativa": False,
            "acao_sugerida": "DESCARTE",
        }

    return None


def check_expiry(db: Session, referencia_data: date | None = None) -> dict[str, Any]:
    """Executa a verificação de validade com regra diferenciada (CONSUMO_IMEDIATO vs PREPARO)."""
    hoje = referencia_data or date.today()
    now = datetime.now()

    promocoes_ativadas = 0
    promocoes_encerradas = 0
    marcados_descarte = 0
    esgotados = 0
    produtos_afetados: set[int] = set()

    batches = (
        db.query(Batch)
        .join(Product, Batch.produto_id == Product.id)
        .filter(Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value, BatchStatus.DESCARTAR.value]))
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )

    for batch in batches:
        product = batch.product
        dias_restantes = (batch.data_validade - hoje).days

        # 1. Encerra lotes sem saldo
        if batch.quantidade <= 0:
            if batch.promocao_ativa:
                batch.promocao_ativa = False
                batch.data_fim_promocao = now
                promocoes_encerradas += 1
            if batch.status != BatchStatus.ESGOTADO.value:
                batch.status = BatchStatus.ESGOTADO.value
                esgotados += 1
                produtos_afetados.add(product.id)
            continue

        # 2. Lote já vencido (validade < hoje): encerra promoção e marca DESCARTAR
        if dias_restantes < 0:
            if batch.promocao_ativa:
                batch.promocao_ativa = False
                batch.data_fim_promocao = now
                promocoes_encerradas += 1
            batch.preco_promocional = None
            if batch.status != BatchStatus.DESCARTAR.value:
                batch.status = BatchStatus.DESCARTAR.value
                marcados_descarte += 1
                produtos_afetados.add(product.id)
            continue

        # 3. Regra diferenciada por tipo_produto
        if product.tipo_produto == ProductType.CONSUMO_IMEDIATO.value:
            if dias_restantes <= CONSUMO_IMEDIATO_DIAS_PROMOCAO:
                custo_base = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual
                preco_promo = calculate_promo_price(custo_base, product.fator_piso)
                if not batch.promocao_ativa or batch.status != BatchStatus.PROMOCAO.value:
                    batch.promocao_ativa = True
                    batch.status = BatchStatus.PROMOCAO.value
                    batch.data_inicio_promocao = batch.data_inicio_promocao or now
                    batch.data_fim_promocao = None
                    promocoes_ativadas += 1
                batch.preco_promocional = preco_promo
                produtos_afetados.add(product.id)
        elif product.tipo_produto == ProductType.PREPARO.value:
            if dias_restantes <= PREPARO_DIAS_DESCARTE:
                # Bloqueia promoção e marca para descarte obrigatório
                if batch.promocao_ativa:
                    batch.promocao_ativa = False
                    batch.data_fim_promocao = now
                    promocoes_encerradas += 1
                batch.preco_promocional = None
                if batch.status != BatchStatus.DESCARTAR.value:
                    batch.status = BatchStatus.DESCARTAR.value
                    marcados_descarte += 1
                    produtos_afetados.add(product.id)

    for prod_id in produtos_afetados:
        prod = db.query(Product).filter(Product.id == prod_id).first()
        if prod is not None:
            sync_product_promo_price(db, prod)

    db.commit()

    alertas = get_expiry_alerts(db, referencia_data=hoje, auto_check=False)
    return {
        "data_referencia": hoje,
        "promocoes_ativadas": promocoes_ativadas,
        "promocoes_encerradas": promocoes_encerradas,
        "marcados_descarte": marcados_descarte,
        "esgotados": esgotados,
        "alertas": alertas,
    }


def get_expiry_alerts(
    db: Session,
    *,
    referencia_data: date | None = None,
    auto_check: bool = True,
) -> list[dict[str, Any]]:
    """Retorna alertas ativos de validade com ação sugerida (PROMOCAO ou DESCARTE)."""
    hoje = referencia_data or date.today()
    if auto_check:
        check_expiry(db, referencia_data=hoje)

    batches = (
        db.query(Batch)
        .join(Product, Batch.produto_id == Product.id)
        .filter(
            Batch.status.in_([BatchStatus.PROMOCAO.value, BatchStatus.DESCARTAR.value]),
            Batch.quantidade > 0,
        )
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )
    alerts: list[dict[str, Any]] = []
    for batch in batches:
        alert = _build_alert(batch, batch.product, hoje)
        if alert is not None:
            alerts.append(alert)
    return alerts


def confirm_batch_discard(
    db: Session,
    batch_id: int,
    *,
    motivo: str,
    quantidade: float | None = None,
    user_id: int | None = None,
    username: str | None = None,
    autorizado_por: str | None = None,
) -> dict[str, Any]:
    """Confirma descarte total ou parcial de um lote, gerando StockMovement PERDA e nota fiscal de baixa (CFOP 5927)."""
    from app.services.payroll_service import assert_period_open

    assert_period_open(db, date.today(), "descarte de lote")
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado.")
    if batch.status == BatchStatus.DESCARTADO.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lote já foi descartado.")
    if batch.quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lote não possui saldo para descarte.")

    product = batch.product
    if quantidade is not None:
        qtd_descartada = round(float(quantidade), 4)
        if qtd_descartada <= 0 or qtd_descartada > batch.quantidade + 1e-6:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Quantidade para descarte ({qtd_descartada}) deve estar entre 0 e o saldo do lote ({batch.quantidade}).",
            )
    else:
        qtd_descartada = round(float(batch.quantidade), 4)

    custo_perda = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual
    saldo_restante = round(max(0.0, batch.quantidade - qtd_descartada), 4)
    batch.quantidade = saldo_restante
    if saldo_restante <= 1e-9:
        batch.quantidade = 0.0
        batch.status = BatchStatus.DESCARTADO.value
        batch.promocao_ativa = False
        batch.preco_promocional = None
        batch.data_fim_promocao = datetime.now()

    product.estoque_atual = round(max(0.0, product.estoque_atual - qtd_descartada), 4)
    sync_product_promo_price(db, product)

    movement = StockMovement(
        produto_id=product.id,
        batch_id=batch.id,
        tipo=StockMovementType.PERDA.value,
        quantidade=qtd_descartada,
        custo_unitario=custo_perda,
        motivo=motivo.strip(),
        referencia=f"DESCARTE-LOTE-{batch.id}",
        data=datetime.now(),
    )
    db.add(movement)
    db.flush()

    # Emite registro de nota fiscal de baixa de estoque por perda/deterioração (CFOP 5927) em savepoint isolado
    nota_baixa_id = None
    nota_perda_numero = None
    try:
        from app.services.fiscal_service import FiscalService

        with db.begin_nested():
            f_doc = FiscalService().emitir_baixa_perda(
                db,
                product=product,
                batch=batch,
                quantidade=qtd_descartada,
                custo_unitario=custo_perda,
                motivo=motivo.strip(),
                username=username or "sistema",
            )
            nota_baixa_id = f_doc.id
            nota_perda_numero = f_doc.numero
    except Exception:
        nota_baixa_id = None
        nota_perda_numero = None

    log_audit(
        db,
        acao="DESCARTE_LOTE",
        detalhes={
            "batch_id": batch.id,
            "codigo_lote": batch.codigo_lote,
            "produto_id": product.id,
            "produto_nome": product.nome,
            "quantidade_descartada": qtd_descartada,
            "saldo_restante_lote": batch.quantidade,
            "parcial": saldo_restante > 1e-9,
            "nota_baixa_cfop_5927_id": nota_baixa_id,
            "valor_perda_custo": round(qtd_descartada * custo_perda, 2),
            "motivo": motivo.strip(),
        },
        user_id=user_id,
        username=username,
        autorizado_por=autorizado_por,
    )
    db.commit()
    db.refresh(batch)

    return {
        "batch_id": batch.id,
        "produto_id": product.id,
        "codigo_lote": batch.codigo_lote,
        "status": batch.status,
        "quantidade_descartada": qtd_descartada,
        "saldo_restante_lote": batch.quantidade,
        "parcial": saldo_restante > 1e-9,
        "valor_perda": round(qtd_descartada * custo_perda, 2),
        "movement_id": movement.id,
        "nota_baixa_cfop_5927_id": nota_baixa_id,
        "nota_perda_numero": nota_perda_numero,
        "estoque_atual_produto": product.estoque_atual,
    }


def get_expiry_summary(
    db: Session,
    *,
    janela_dias: int | None = None,
    referencia_data: date | None = None,
) -> dict[str, Any]:
    """Retorna visão gerencial somente leitura da validade com 4 KPIs financeiros e lotes ordenados por vencimento."""
    hoje = referencia_data or date.today()
    st = get_or_create_store_settings(db)
    janela = janela_dias if (janela_dias is not None and janela_dias > 0) else st.dias_aviso_validade
    limite = hoje + timedelta(days=janela)

    batches = (
        db.query(Batch)
        .join(Product, Batch.produto_id == Product.id)
        .filter(
            Batch.quantidade > 0,
            Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value, BatchStatus.DESCARTAR.value]),
            Batch.data_validade <= limite,
        )
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )

    from sqlalchemy import func
    from app.models.cash import Sale, SaleItem, SaleStatus

    # Calcula venda média diária (últimos 30 dias) para cruzar giro x dias restantes (Relatórios 1 e 2)
    dt_30d_ini = datetime.combine(hoje - timedelta(days=29), datetime.min.time())
    dt_30d_fim = datetime.combine(hoje, datetime.max.time())
    vel_rows = (
        db.query(SaleItem.produto_id, func.coalesce(func.sum(SaleItem.quantidade), 0.0))
        .join(Sale, SaleItem.sale_id == Sale.id)
        .filter(
            Sale.status == SaleStatus.CONCLUIDA.value,
            SaleItem.cancelado.is_(False),
            Sale.data >= dt_30d_ini,
            Sale.data <= dt_30d_fim,
        )
        .group_by(SaleItem.produto_id)
        .all()
    )
    daily_velocity: dict[int, float] = {int(pid): round(float(qty) / 30.0, 3) for pid, qty in vel_rows}

    ja_vencidos = 0
    dinheiro_em_risco = 0.0
    volta_com_promocao = 0.0
    rows: list[dict[str, Any]] = []
    consumed_demand_by_prod: dict[int, float] = {}

    for b in batches:
        prod = b.product
        dias_rest = (b.data_validade - hoje).days
        custo_unit = b.custo_unitario if b.custo_unitario > 0 else prod.custo_atual
        valor_total_lote = round(b.quantidade * custo_unit, 2)
        vencido = dias_rest < 0
        if vencido:
            ja_vencidos += 1

        venda_media_dia = daily_velocity.get(prod.id, 0.0)
        # Avalia se o lote é não-vendável (vencido ou DESCARTAR) ANTES de consumir demanda acumulada de lotes ATIVOS
        is_descarte_lote = vencido or (b.status == BatchStatus.DESCARTAR.value) or (prod.tipo_produto == ProductType.PREPARO.value and dias_rest <= PREPARO_DIAS_DESCARTE)
        dias_uteis_venda = max(1, dias_rest + 1) if not is_descarte_lote else 0
        demanda_acum_ate_vencer = venda_media_dia * dias_uteis_venda
        demanda_ja_consumida = consumed_demand_by_prod.get(prod.id, 0.0)
        demanda_disponivel_lote = max(0.0, demanda_acum_ate_vencer - demanda_ja_consumida)
        qtd_vendavel_est = round(min(b.quantidade, demanda_disponivel_lote), 3) if not is_descarte_lote else 0.0
        if not is_descarte_lote:
            consumed_demand_by_prod[prod.id] = round(demanda_ja_consumida + qtd_vendavel_est, 4)
        qtd_sobra_est = round(max(0.0, b.quantidade - qtd_vendavel_est), 3)
        ultimo_dia = dias_rest == 0

        # Dinheiro em risco REAL: apenas a quantidade que tende a sobrar (ou o lote todo se vencido / DESCARTAR)
        qtd_em_risco = b.quantidade if is_descarte_lote else qtd_sobra_est
        valor_risco = round(qtd_em_risco * custo_unit, 2)
        dinheiro_em_risco = round(dinheiro_em_risco + valor_risco, 2)

        pode_promo = (not vencido) and (prod.tipo_produto == ProductType.CONSUMO_IMEDIATO.value) and (b.status != BatchStatus.DESCARTAR.value)
        sobra_pct = (qtd_sobra_est / b.quantidade) if b.quantidade > 0 else 0.0
        promocao_desnecessaria = bool(
            b.promocao_ativa
            and not vencido
            and qtd_sobra_est <= 0
            and (b.preco_promocional is not None and b.preco_promocional < custo_unit)
        )
        precisa_promocao = pode_promo and (
            (b.promocao_ativa and not promocao_desnecessaria)
            or (venda_media_dia <= 0 and dias_rest <= 5)
            or (qtd_sobra_est > 0 and sobra_pct >= 0.15)
        )
        if pode_promo:
            if b.preco_promocional is not None and b.promocao_ativa:
                preco_sugerido = round(prod.preco_venda, 2) if promocao_desnecessaria else round(b.preco_promocional, 2)
                acao = "ENCERRAR_PROMO" if promocao_desnecessaria else "PROMOCAO"
            elif precisa_promocao:
                # Só sugere desconto proporcional à sobra, com piso no custo (exceto último dia com sobra relevante)
                piso_custo = round(max(custo_unit, calculate_promo_price(custo_unit, prod.fator_piso)), 2)
                if ultimo_dia and sobra_pct >= 0.25:
                    preco_sugerido = round(max(custo_unit * 0.7, calculate_promo_price(custo_unit, prod.fator_piso)), 2)
                else:
                    # Desconto suave proporcional à fração que vai sobrar, sem dar prejuízo desnecessário
                    desconto_frac = min(0.30, max(0.05, sobra_pct * 0.35))
                    preco_sugerido = round(max(piso_custo, prod.preco_venda * (1.0 - desconto_frac)), 2)
                acao = "PROMOCAO"
            else:
                # Tende a escoar normalmente (ou sobra irrisória < 15%): não sugerir queima!
                preco_sugerido = round(prod.preco_venda, 2)
                acao = "ACOMPANHAR"
            volta_lote = round(qtd_em_risco * preco_sugerido, 2) if qtd_em_risco > 0 else 0.0
            if acao == "PROMOCAO":
                volta_com_promocao = round(volta_com_promocao + volta_lote, 2)
        else:
            preco_sugerido = None
            volta_lote = 0.0
            acao = "DESCARTE"

        if vencido:
            alerta_giro = "Lote vencido — venda bloqueada no caixa; confirme o descarte."
        elif promocao_desnecessaria:
            alerta_giro = (
                f"⚠ Promoção ativa abaixo do custo (R$ {b.preco_promocional:.2f} < custo R$ {custo_unit:.2f}) "
                f"em lote que tende a escoar (~{venda_media_dia:g} {prod.unidade}/dia). Encerre a promoção para evitar prejuízo."
            )
        elif venda_media_dia <= 0:
            alerta_giro = f"Sem histórico de venda nos últimos 30d ({b.quantidade:g} {prod.unidade} em risco)."
        elif qtd_sobra_est > 0:
            alerta_giro = (
                f"Vende ~{venda_media_dia:g} {prod.unidade}/dia · em {dias_uteis_venda}d vende ~{qtd_vendavel_est:g} "
                f"· risco de sobrar {qtd_sobra_est:g} {prod.unidade}."
                + (" Último dia: considere queima abaixo do custo." if ultimo_dia and pode_promo else "")
            )
        else:
            alerta_giro = f"Giro saudável (~{venda_media_dia:g} {prod.unidade}/dia): tende a escoar antes do vencimento."

        rows.append(
            {
                "batch_id": b.id,
                "produto_id": prod.id,
                "produto_nome": prod.nome,
                "tipo_produto": prod.tipo_produto,
                "unidade": prod.unidade,
                "codigo_lote": b.codigo_lote,
                "quantidade": round(b.quantidade, 3),
                "data_validade": b.data_validade.isoformat(),
                "dias_restantes": dias_rest,
                "vencido": vencido,
                "ultimo_dia_abaixo_custo": ultimo_dia and pode_promo,
                "status": b.status,
                "custo_unitario": round(custo_unit, 2),
                "valor_total_lote": valor_total_lote,
                "valor_em_risco": valor_risco,
                "preco_venda": round(prod.preco_venda, 2),
                "preco_promocional": round(b.preco_promocional, 2) if b.preco_promocional is not None else None,
                "preco_sugerido": preco_sugerido,
                "volta_estimada": volta_lote,
                "venda_media_diaria": venda_media_dia,
                "qtd_vendavel_estimada": qtd_vendavel_est,
                "qtd_sobra_estimada": qtd_sobra_est,
                "alerta_giro": alerta_giro,
                "promocao_ativa": b.promocao_ativa,
                "promocao_desnecessaria": promocao_desnecessaria,
                "pode_promocao": pode_promo,
                "acao_sugerida": acao,
            }
        )

    return {
        "data_referencia": hoje.isoformat(),
        "janela_dias": janela,
        "regra_loja_dias": st.dias_aviso_validade,
        "kpis": {
            "lotes_a_vencer": len(rows),
            "ja_vencidos": ja_vencidos,
            "dinheiro_em_risco": dinheiro_em_risco,
            "volta_com_promocao": volta_com_promocao,
        },
        "lotes": rows,
    }


def apply_batch_promotion(
    db: Session,
    batch_id: int,
    *,
    preco_promocional: float,
    user_id: int | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """Aplica ou ajusta manualmente o preço promocional de um lote de CONSUMO_IMEDIATO antes do vencimento."""
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado.")
    product = batch.product
    if product.tipo_produto == ProductType.PREPARO.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Produtos do tipo PREPARO não podem entrar em promoção de validade (regra sanitária: descarte obrigatório).",
        )
    if batch.data_validade < date.today() or batch.status == BatchStatus.DESCARTAR.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Lote vencido ou marcado para descarte não pode ser colocado em promoção.",
        )
    if batch.quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lote sem saldo.")

    custo_base = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual
    piso = calculate_promo_price(custo_base, product.fator_piso)
    novo_preco = round(float(preco_promocional), 2)
    if novo_preco <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Preço promocional deve ser maior que zero.")
    if product.preco_venda > 0 and novo_preco >= product.preco_venda:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Preço promocional (R$ {novo_preco:.2f}) deve ser menor que o preço normal (R$ {product.preco_venda:.2f}).",
        )

    batch.preco_promocional = novo_preco
    batch.promocao_ativa = True
    batch.status = BatchStatus.PROMOCAO.value
    batch.data_inicio_promocao = batch.data_inicio_promocao or datetime.now()
    batch.data_fim_promocao = None

    sync_product_promo_price(db, product)
    log_audit(
        db,
        acao="APLICAR_PROMOCAO_LOTE",
        detalhes={
            "batch_id": batch.id,
            "produto_id": product.id,
            "produto_nome": product.nome,
            "preco_promocional": novo_preco,
            "piso_calculado": piso,
            "abaixo_piso": novo_preco < piso,
        },
        user_id=user_id,
        username=username,
    )
    db.commit()
    return {
        "batch_id": batch.id,
        "produto_id": product.id,
        "preco_promocional": novo_preco,
        "piso_sugerido": piso,
        "abaixo_piso": novo_preco < piso,
        "status": batch.status,
    }


def deactivate_batch_promotion(
    db: Session,
    batch_id: int,
    *,
    user_id: int | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """Encerra a promoção de validade de um lote, restaurando o preço normal do produto."""
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado.")
    product = batch.product
    batch.promocao_ativa = False
    batch.preco_promocional = None
    batch.data_fim_promocao = datetime.now()
    if batch.status == BatchStatus.PROMOCAO.value and batch.quantidade > 0:
        batch.status = BatchStatus.DESCARTAR.value if batch.data_validade < date.today() else BatchStatus.ATIVO.value
    sync_product_promo_price(db, product)
    log_audit(
        db,
        acao="DESATIVAR_PROMOCAO_LOTE",
        detalhes={
            "batch_id": batch.id,
            "codigo_lote": batch.codigo_lote,
            "produto_id": product.id,
            "produto_nome": product.nome,
        },
        user_id=user_id,
        username=username,
    )
    db.commit()
    db.refresh(batch)
    return {
        "batch_id": batch.id,
        "produto_id": product.id,
        "promocao_ativa": False,
        "preco_venda": product.preco_venda,
        "status": batch.status,
    }
