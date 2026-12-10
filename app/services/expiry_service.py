"""Serviço de Validade, Promoção Automática e Descarte Diferenciado (Seção 4)."""

from __future__ import annotations

from datetime import date, datetime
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
    user_id: int | None = None,
    username: str | None = None,
    autorizado_por: str | None = None,
) -> dict[str, Any]:
    """Confirma o descarte de um lote, zerando seu saldo e gerando StockMovement tipo PERDA."""
    batch = db.query(Batch).filter(Batch.id == batch_id).first()
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado.")
    if batch.status == BatchStatus.DESCARTADO.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lote já foi descartado.")
    if batch.quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Lote não possui saldo para descarte.")

    product = batch.product
    qtd_descartada = batch.quantidade
    custo_perda = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual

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

    log_audit(
        db,
        acao="DESCARTE_LOTE",
        detalhes={
            "batch_id": batch.id,
            "codigo_lote": batch.codigo_lote,
            "produto_id": product.id,
            "produto_nome": product.nome,
            "quantidade_descartada": qtd_descartada,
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
        "valor_perda": round(qtd_descartada * custo_perda, 2),
        "movement_id": movement.id,
        "estoque_atual_produto": product.estoque_atual,
    }
