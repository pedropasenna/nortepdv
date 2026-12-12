"""Serviço de Estoque, Produtos, Kardex e Baixa FEFO (Seções 3 e 4)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.product import (
    Batch,
    BatchStatus,
    Product,
    StockMovement,
    StockMovementType,
)
from app.services.audit_service import log_audit


def calculate_margin(preco_venda: float, custo_atual: float) -> float:
    """Calcula margem bruta percentual sobre o preço de venda: (venda - custo) / venda * 100."""
    if preco_venda <= 0:
        return 0.0
    return round(((preco_venda - custo_atual) / preco_venda) * 100.0, 2)


def calculate_markup(preco_venda: float, custo_atual: float) -> float:
    """Calcula markup percentual sobre o custo: (venda - custo) / custo * 100."""
    if custo_atual <= 0:
        return 0.0
    return round(((preco_venda - custo_atual) / custo_atual) * 100.0, 2)


def get_sellable_stock(product: Product) -> float:
    """Retorna estoque efetivamente disponível para venda (exclui lotes vencidos ou marcados para descarte)."""
    total = float(product.estoque_atual or 0.0)
    if not product.batches:
        return round(max(0.0, total), 4)
    blocked = get_expired_or_discard_stock(product)
    return round(max(0.0, total - blocked), 4)


def get_expired_or_discard_stock(product: Product) -> float:
    """Retorna quantidade em lotes vencidos ou aguardando descarte (fora do estoque vendável)."""
    if not product.batches:
        return 0.0
    hoje = date.today()
    qty = sum(
        float(b.quantidade or 0.0)
        for b in product.batches
        if b.quantidade > 0
        and (b.status == BatchStatus.DESCARTAR.value or b.data_validade < hoje)
    )
    return round(max(0.0, qty), 4)


def get_effective_price(product: Product) -> tuple[float, bool]:
    """Determina o preço efetivo considerando promoção ativa no lote FEFO válido (ou promoção manual sem lotes)."""
    hoje = date.today()
    if product.batches:
        active_promo_batches = [
            b
            for b in product.batches
            if (
                b.promocao_ativa
                and b.status == BatchStatus.PROMOCAO.value
                and b.quantidade > 0
                and b.preco_promocional is not None
                and b.data_validade >= hoje
            )
        ]
        if active_promo_batches:
            active_promo_batches.sort(key=lambda b: (b.data_validade, b.id))
            return round(active_promo_batches[0].preco_promocional, 2), True
        # Produto com lotes controlados sem lote promocional ativo volta sempre ao preço normal
        return round(product.preco_venda, 2), False

    if product.preco_promocional is not None and product.preco_promocional > 0:
        return round(product.preco_promocional, 2), True

    return round(product.preco_venda, 2), False


def sync_product_promo_price(db: Session, product: Product) -> None:
    """Sincroniza product.preco_promocional com o lote FEFO em promoção ativa (encerra imediatamente ao esgotar)."""
    db.flush()
    hoje = date.today()
    promo_batch = (
        db.query(Batch)
        .filter(
            Batch.produto_id == product.id,
            Batch.promocao_ativa.is_(True),
            Batch.status == BatchStatus.PROMOCAO.value,
            Batch.quantidade > 0,
            Batch.data_validade >= hoje,
        )
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .first()
    )
    if promo_batch is not None:
        product.preco_promocional = promo_batch.preco_promocional
    else:
        has_any_batches = db.query(Batch).filter(Batch.produto_id == product.id).count() > 0
        if has_any_batches:
            product.preco_promocional = None


def create_product(db: Session, data: dict[str, Any]) -> Product:
    """Cria um produto e registra entrada inicial (e lote inicial, se informado)."""
    ean = data.get("ean") or None
    codigo_interno = data.get("codigo_interno") or None
    if ean and db.query(Product).filter(Product.ean == ean).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"EAN '{ean}' já cadastrado.")
    if codigo_interno and db.query(Product).filter(Product.codigo_interno == codigo_interno).first():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Código interno '{codigo_interno}' já cadastrado.",
        )

    custo = float(data.get("custo_atual", 0.0))
    preco = float(data.get("preco_venda", 0.0))
    estoque_inicial = float(data.get("estoque_atual", 0.0))
    data_validade_inicial: date | None = data.pop("data_validade_inicial", None)
    codigo_lote_inicial: str | None = data.pop("codigo_lote_inicial", None)

    unidade_val = str(data.get("unidade", "UN") or "UN").strip().upper()
    vendido_por_peso = bool(data.get("vendido_por_peso", False)) or unidade_val in ("KG", "G")
    codigo_balanca = (str(data.get("codigo_balanca") or "").strip() or None)

    product = Product(
        nome=data["nome"],
        ean=ean,
        codigo_interno=codigo_interno,
        ncm=data.get("ncm"),
        cest=data.get("cest"),
        origem=str(data.get("origem") or "0")[:2],
        ibs_cbs_cst=data.get("ibs_cbs_cst"),
        c_class_trib=data.get("c_class_trib"),
        custo_atual=custo,
        preco_venda=preco,
        preco_promocional=data.get("preco_promocional"),
        fator_piso=float(data.get("fator_piso", 0.7)),
        margem=calculate_margin(preco, custo),
        categoria=data.get("categoria", "Geral"),
        unidade=unidade_val,
        estoque_minimo=float(data.get("estoque_minimo", 0.0)),
        estoque_atual=estoque_inicial,
        tipo_produto=data.get("tipo_produto", "CONSUMO_IMEDIATO"),
        status=data.get("status", "ATIVO"),
        fiscal_group_id=data.get("fiscal_group_id"),
        vendido_por_peso=vendido_por_peso,
        codigo_balanca=codigo_balanca,
    )
    db.add(product)
    db.flush()

    batch_id = None
    if estoque_inicial > 0:
        if data_validade_inicial is not None:
            batch = Batch(
                produto_id=product.id,
                codigo_lote=codigo_lote_inicial or f"LOTE-INIT-{product.id}",
                quantidade=estoque_inicial,
                data_validade=data_validade_inicial,
                custo_unitario=custo,
                status=BatchStatus.ATIVO.value,
            )
            db.add(batch)
            db.flush()
            batch_id = batch.id

        db.add(
            StockMovement(
                produto_id=product.id,
                batch_id=batch_id,
                tipo=StockMovementType.ENTRADA.value,
                quantidade=estoque_inicial,
                custo_unitario=custo,
                motivo="Estoque inicial no cadastro",
                referencia=f"PROD-{product.id}",
                data=datetime.now(),
            )
        )

    db.commit()
    db.refresh(product)
    return product


def add_batch(
    db: Session,
    product: Product,
    *,
    codigo_lote: str,
    quantidade: float,
    data_validade: date,
    custo_unitario: float,
    referencia: str | None = None,
    motivo: str = "Entrada manual de lote",
    update_weighted_cost: bool = True,
) -> Batch:
    """Adiciona um novo lote ao produto, atualiza estoque e custo médio ponderado."""
    if update_weighted_cost and (max(product.estoque_atual, 0.0) + quantidade) > 0:
        estoque_base = max(product.estoque_atual, 0.0)
        novo_custo = (estoque_base * product.custo_atual + quantidade * custo_unitario) / (estoque_base + quantidade)
        product.custo_atual = round(novo_custo, 4)
        product.margem = calculate_margin(product.preco_venda, product.custo_atual)

    batch = Batch(
        produto_id=product.id,
        codigo_lote=codigo_lote,
        quantidade=quantidade,
        data_validade=data_validade,
        custo_unitario=custo_unitario,
        status=BatchStatus.ATIVO.value,
    )
    db.add(batch)
    db.flush()

    product.estoque_atual = round(product.estoque_atual + quantidade, 4)
    db.add(
        StockMovement(
            produto_id=product.id,
            batch_id=batch.id,
            tipo=StockMovementType.ENTRADA.value,
            quantidade=quantidade,
            custo_unitario=custo_unitario,
            motivo=motivo,
            referencia=referencia or f"LOTE-{codigo_lote}",
            data=datetime.now(),
        )
    )
    return batch


def adjust_stock(
    db: Session,
    product: Product,
    *,
    quantidade: float,
    motivo: str,
    batch_id: int | None = None,
    custo_unitario: float | None = None,
    user_id: int | None = None,
    username: str | None = None,
    autorizado_por: str | None = None,
) -> StockMovement:
    """Executa ajuste manual de estoque com motivo obrigatório e trilha de auditoria."""
    if quantidade == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Quantidade do ajuste deve ser diferente de zero.")
    if not motivo or len(motivo.strip()) < 3:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Motivo do ajuste é obrigatório.")

    novo_estoque = round(product.estoque_atual + quantidade, 4)
    if novo_estoque < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ajuste resultaria em estoque negativo ({novo_estoque}).",
        )

    if batch_id is not None:
        batch = db.query(Batch).filter(Batch.id == batch_id, Batch.produto_id == product.id).first()
        if batch is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado para este produto.")
        nova_qtd_lote = round(batch.quantidade + quantidade, 4)
        if nova_qtd_lote < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ajuste resultaria em quantidade negativa no lote.")
        batch.quantidade = nova_qtd_lote
        if batch.quantidade == 0 and batch.status in (BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value):
            batch.status = BatchStatus.ESGOTADO.value
            batch.promocao_ativa = False
            batch.data_fim_promocao = datetime.now()

    estoque_anterior = product.estoque_atual
    product.estoque_atual = novo_estoque

    movement = StockMovement(
        produto_id=product.id,
        batch_id=batch_id,
        tipo=StockMovementType.AJUSTE.value,
        quantidade=quantidade,
        custo_unitario=custo_unitario if custo_unitario is not None else product.custo_atual,
        motivo=motivo.strip(),
        referencia=f"AJUSTE-{product.id}",
        data=datetime.now(),
    )
    db.add(movement)
    db.flush()

    log_audit(
        db,
        acao="AJUSTE_ESTOQUE",
        detalhes={
            "produto_id": product.id,
            "produto_nome": product.nome,
            "batch_id": batch_id,
            "estoque_anterior": estoque_anterior,
            "quantidade_ajuste": quantidade,
            "estoque_novo": novo_estoque,
            "motivo": motivo.strip(),
        },
        user_id=user_id,
        username=username,
        autorizado_por=autorizado_por,
    )
    db.commit()
    db.refresh(movement)
    return movement


def plan_fefo_lot_pricing(
    db: Session,
    product: Product,
    quantidade: float,
) -> list[dict[str, Any]]:
    """Planeja a alocação FEFO por lote, mantendo a promoção restrita APENAS às unidades do lote promocional."""
    if quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Quantidade deve ser positiva.")

    hoje = date.today()
    total_any_batches = db.query(Batch).filter(Batch.produto_id == product.id).count()
    if total_any_batches == 0:
        if product.estoque_atual + 1e-6 < quantidade:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Estoque insuficiente para '{product.nome}'. Disponível: {product.estoque_atual}, solicitado: {quantidade}.",
            )
        preco_unit, is_promo = get_effective_price(product)
        return [
            {
                "batch_id": None,
                "quantidade": round(quantidade, 4),
                "preco_unitario": round(preco_unit, 2),
                "custo_unitario": float(product.custo_atual or 0.0),
                "promocao_lote": is_promo,
            }
        ]

    eligible_batches = (
        db.query(Batch)
        .filter(
            Batch.produto_id == product.id,
            Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value]),
            Batch.quantidade > 0,
            Batch.data_validade >= hoje,
        )
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )
    disponivel_lotes = sum(b.quantidade for b in eligible_batches)
    if disponivel_lotes + 1e-6 < quantidade:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Estoque disponível em lotes válidos insuficiente para '{product.nome}'. "
                f"Disponível: {round(disponivel_lotes, 3)}, solicitado: {quantidade}."
            ),
        )

    plan: list[dict[str, Any]] = []
    restante = quantidade
    for batch in eligible_batches:
        if restante <= 1e-9:
            break
        consumido = min(batch.quantidade, restante)
        is_promo = (
            bool(batch.promocao_ativa)
            and batch.status == BatchStatus.PROMOCAO.value
            and batch.preco_promocional is not None
            and batch.preco_promocional > 0
        )
        preco_lote = round(batch.preco_promocional, 2) if is_promo else round(product.preco_venda, 2)
        custo_lote = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual
        plan.append(
            {
                "batch_id": batch.id,
                "quantidade": round(consumido, 4),
                "preco_unitario": preco_lote,
                "custo_unitario": float(custo_lote),
                "promocao_lote": is_promo,
            }
        )
        restante = round(restante - consumido, 4)
    return plan


def consume_stock_fefo(
    db: Session,
    product: Product,
    quantidade: float,
    *,
    referencia: str,
    motivo: str = "Baixa de venda (FEFO)",
) -> tuple[int | None, float, list[tuple[int | None, float, float]]]:
    """Consome estoque usando FEFO (First Expired, First Out).

    Retorna (primary_batch_id, weighted_unit_cost, allocations[(batch_id, qty, unit_cost)]).
    Lotes com status DESCARTAR/DESCARTADO/ESGOTADO nunca são consumidos.
    """
    if quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Quantidade deve ser positiva.")

    hoje = date.today()
    eligible_batches = (
        db.query(Batch)
        .filter(
            Batch.produto_id == product.id,
            Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value]),
            Batch.quantidade > 0,
            Batch.data_validade >= hoje,
        )
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )

    total_any_batches = db.query(Batch).filter(Batch.produto_id == product.id).count()
    allocations: list[tuple[int | None, float, float]] = []

    if total_any_batches > 0:
        disponivel_lotes = sum(b.quantidade for b in eligible_batches)
        if disponivel_lotes + 1e-6 < quantidade:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Estoque disponível em lotes válidos insuficiente para '{product.nome}'. "
                    f"Disponível: {round(disponivel_lotes, 3)}, solicitado: {quantidade}."
                ),
            )
        restante = quantidade
        for batch in eligible_batches:
            if restante <= 1e-9:
                break
            consumido = min(batch.quantidade, restante)
            batch.quantidade = round(batch.quantidade - consumido, 4)
            if batch.quantidade <= 1e-9:
                batch.quantidade = 0.0
                batch.status = BatchStatus.ESGOTADO.value
                if batch.promocao_ativa:
                    batch.promocao_ativa = False
                    batch.data_fim_promocao = datetime.now()

            custo_lote = batch.custo_unitario if batch.custo_unitario > 0 else product.custo_atual
            allocations.append((batch.id, round(consumido, 4), custo_lote))
            db.add(
                StockMovement(
                    produto_id=product.id,
                    batch_id=batch.id,
                    tipo=StockMovementType.SAIDA_VENDA.value,
                    quantidade=round(consumido, 4),
                    custo_unitario=custo_lote,
                    motivo=motivo,
                    referencia=referencia,
                    data=datetime.now(),
                )
            )
            restante = round(restante - consumido, 4)

        product.estoque_atual = round(max(0.0, product.estoque_atual - quantidade), 4)
        sync_product_promo_price(db, product)
    else:
        # Produto sem lotes controlados: baixa direta do estoque_atual
        if product.estoque_atual + 1e-6 < quantidade:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Estoque insuficiente para '{product.nome}'. Disponível: {product.estoque_atual}, solicitado: {quantidade}.",
            )
        product.estoque_atual = round(product.estoque_atual - quantidade, 4)
        custo = product.custo_atual
        allocations.append((None, quantidade, custo))
        db.add(
            StockMovement(
                produto_id=product.id,
                batch_id=None,
                tipo=StockMovementType.SAIDA_VENDA.value,
                quantidade=quantidade,
                custo_unitario=custo,
                motivo=motivo,
                referencia=referencia,
                data=datetime.now(),
            )
        )

    total_cost = sum(q * c for _, q, c in allocations)
    weighted_cost = round(total_cost / quantidade, 4) if quantidade > 0 else product.custo_atual
    primary_batch_id = allocations[0][0] if allocations else None
    return primary_batch_id, weighted_cost, allocations


def restore_stock_return(
    db: Session,
    product: Product,
    quantidade: float,
    *,
    batch_id: int | None,
    custo_unitario: float,
    referencia: str,
    motivo: str,
) -> StockMovement:
    """Estorna estoque no cancelamento de item/venda (StockMovement tipo DEVOLUCAO)."""
    if batch_id is not None:
        batch = db.query(Batch).filter(Batch.id == batch_id).first()
        if batch is not None:
            batch.quantidade = round(batch.quantidade + quantidade, 4)
            if batch.status == BatchStatus.ESGOTADO.value and batch.quantidade > 0:
                batch.status = BatchStatus.ATIVO.value

    product.estoque_atual = round(product.estoque_atual + quantidade, 4)
    movement = StockMovement(
        produto_id=product.id,
        batch_id=batch_id,
        tipo=StockMovementType.DEVOLUCAO.value,
        quantidade=quantidade,
        custo_unitario=custo_unitario,
        motivo=motivo,
        referencia=referencia,
        data=datetime.now(),
    )
    db.add(movement)
    db.flush()
    return movement


def get_kardex(db: Session, product: Product) -> dict[str, Any]:
    """Calcula a ficha Kardex cronológica com saldo anterior e saldo acumulado."""
    movements = (
        db.query(StockMovement)
        .filter(StockMovement.produto_id == product.id)
        .order_by(StockMovement.data.asc(), StockMovement.id.asc())
        .all()
    )

    saldo = 0.0
    entries: list[dict[str, Any]] = []
    for mov in movements:
        saldo_anterior = round(saldo, 4)
        if mov.tipo in (StockMovementType.ENTRADA.value, StockMovementType.DEVOLUCAO.value):
            delta = abs(mov.quantidade)
        elif mov.tipo in (StockMovementType.SAIDA_VENDA.value, StockMovementType.PERDA.value):
            delta = -abs(mov.quantidade)
        else:  # AJUSTE mantém o sinal informado
            delta = mov.quantidade

        saldo = round(saldo + delta, 4)
        entries.append(
            {
                "id": mov.id,
                "data": mov.data,
                "tipo": mov.tipo,
                "batch_id": mov.batch_id,
                "quantidade": mov.quantidade,
                "delta": round(delta, 4),
                "custo_unitario": mov.custo_unitario,
                "motivo": mov.motivo,
                "referencia": mov.referencia,
                "saldo_anterior": saldo_anterior,
                "saldo_acumulado": saldo,
            }
        )

    return {
        "produto_id": product.id,
        "produto_nome": product.nome,
        "estoque_atual": product.estoque_atual,
        "movimentacoes": entries,
    }
