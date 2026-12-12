"""Serviço de Estoque, Produtos, Kardex e Baixa FEFO (Seções 3 e 4)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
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
        from app.services.payroll_service import assert_period_open

        assert_period_open(db, date.today(), "entrada de estoque inicial no cadastro de produto")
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
    from app.services.payroll_service import assert_period_open

    assert_period_open(db, date.today(), "entrada manual de lote de estoque")
    # Se o produto possuía saldo inicial sem lote, migra esse saldo para um lote inicial antes de incluir o novo lote
    existing_batches_count = db.query(Batch).filter(Batch.produto_id == product.id).count()
    if existing_batches_count == 0 and float(product.estoque_atual or 0.0) > 1e-9:
        init_batch = Batch(
            produto_id=product.id,
            codigo_lote=f"LOTE-INICIAL-{product.id}",
            quantidade=round(float(product.estoque_atual), 4),
            data_validade=date.today() + timedelta(days=365),
            custo_unitario=float(product.custo_atual or 0.0),
            status=BatchStatus.ATIVO.value,
        )
        db.add(init_batch)
        db.flush()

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
    """Executa ajuste manual de estoque com motivo obrigatório, trava contábil e sincronia com lotes."""
    from app.services.payroll_service import assert_period_open

    assert_period_open(db, date.today(), "ajuste de estoque")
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

    hoje = date.today()
    if batch_id is not None:
        batch = db.query(Batch).filter(Batch.id == batch_id, Batch.produto_id == product.id).first()
        if batch is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lote não encontrado para este produto.")
        if quantidade > 0 and batch.status in (BatchStatus.DESCARTADO.value, BatchStatus.DESCARTAR.value):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Não é permitido adicionar estoque em lote com status {batch.status}. Crie um novo lote válido.",
            )
        nova_qtd_lote = round(batch.quantidade + quantidade, 4)
        if nova_qtd_lote < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ajuste resultaria em quantidade negativa no lote.")
        batch.quantidade = nova_qtd_lote
        if batch.quantidade == 0 and batch.status in (BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value):
            batch.status = BatchStatus.ESGOTADO.value
            batch.promocao_ativa = False
            batch.data_fim_promocao = datetime.now()
        elif batch.quantidade > 0 and batch.status == BatchStatus.ESGOTADO.value and batch.data_validade >= hoje:
            batch.status = BatchStatus.ATIVO.value
    else:
        # Se o produto usa lotes, sincroniza o ajuste com os lotes para evitar saldo preso ou fantasma
        has_any_batches = db.query(Batch).filter(Batch.produto_id == product.id).count() > 0
        if has_any_batches:
            if quantidade > 0:
                target_batch = (
                    db.query(Batch)
                    .filter(
                        Batch.produto_id == product.id,
                        Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value, BatchStatus.ESGOTADO.value]),
                        Batch.data_validade >= hoje,
                    )
                    .order_by(Batch.data_validade.desc(), Batch.id.desc())
                    .first()
                )
                if target_batch is None:
                    target_batch = Batch(
                        produto_id=product.id,
                        codigo_lote=f"AJUSTE-{product.id}-{hoje.strftime('%Y%m%d')}",
                        quantidade=round(quantidade, 4),
                        data_validade=hoje + timedelta(days=365),
                        custo_unitario=custo_unitario if custo_unitario is not None else product.custo_atual,
                        status=BatchStatus.ATIVO.value,
                    )
                    db.add(target_batch)
                    db.flush()
                else:
                    target_batch.quantidade = round(target_batch.quantidade + quantidade, 4)
                    if target_batch.status == BatchStatus.ESGOTADO.value:
                        target_batch.status = BatchStatus.ATIVO.value
                batch_id = target_batch.id
            else:
                # Ajuste negativo: abate em ordem FEFO dos lotes ativos/em promoção
                restante_baixa = abs(quantidade)
                active_batches = (
                    db.query(Batch)
                    .filter(
                        Batch.produto_id == product.id,
                        Batch.status.in_([BatchStatus.ATIVO.value, BatchStatus.PROMOCAO.value]),
                        Batch.quantidade > 0,
                    )
                    .order_by(Batch.data_validade.asc(), Batch.id.asc())
                    .all()
                )
                total_em_lotes = sum(b.quantidade for b in active_batches)
                if total_em_lotes + 1e-6 < restante_baixa:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Saldo nos lotes ativos ({round(total_em_lotes, 3)}) insuficiente para ajuste negativo de {restante_baixa}.",
                    )
                multi_batch_deductions: list[tuple[int, float]] = []
                for b in active_batches:
                    if restante_baixa <= 1e-9:
                        break
                    abater = min(b.quantidade, restante_baixa)
                    b.quantidade = round(b.quantidade - abater, 4)
                    if b.quantidade <= 1e-9:
                        b.quantidade = 0.0
                        b.status = BatchStatus.ESGOTADO.value
                        b.promocao_ativa = False
                        b.data_fim_promocao = datetime.now()
                    multi_batch_deductions.append((b.id, round(abater, 4)))
                    restante_baixa = round(restante_baixa - abater, 4)

    estoque_anterior = product.estoque_atual
    product.estoque_atual = novo_estoque
    sync_product_promo_price(db, product)

    custo_mov = custo_unitario if custo_unitario is not None else product.custo_atual
    now_dt = datetime.now()
    if "multi_batch_deductions" in locals() and len(multi_batch_deductions) > 0:
        first_mov = None
        for b_id_ded, qty_ded in multi_batch_deductions:
            mov_item = StockMovement(
                produto_id=product.id,
                batch_id=b_id_ded,
                tipo=StockMovementType.AJUSTE.value,
                quantidade=-abs(qty_ded),
                custo_unitario=custo_mov,
                motivo=motivo.strip(),
                referencia=f"AJUSTE-{product.id}",
                data=now_dt,
            )
            db.add(mov_item)
            if first_mov is None:
                first_mov = mov_item
        movement = first_mov
        batch_id = multi_batch_deductions[0][0]
    else:
        movement = StockMovement(
            produto_id=product.id,
            batch_id=batch_id,
            tipo=StockMovementType.AJUSTE.value,
            quantidade=quantidade,
            custo_unitario=custo_mov,
            motivo=motivo.strip(),
            referencia=f"AJUSTE-{product.id}",
            data=now_dt,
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
    *,
    reserved_by_batch: dict[int, float] | None = None,
    reserved_non_batch: dict[int, float] | None = None,
) -> list[dict[str, Any]]:
    """Planeja a alocação FEFO por lote, mantendo a promoção restrita APENAS às unidades do lote promocional e respeitando reservas no mesmo carrinho."""
    if quantidade <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Quantidade deve ser positiva.")

    hoje = date.today()
    total_any_batches = db.query(Batch).filter(Batch.produto_id == product.id).count()
    if total_any_batches == 0:
        ja_reservado = (reserved_non_batch or {}).get(product.id, 0.0)
        disp_sem_lote = round(max(0.0, float(product.estoque_atual or 0.0) - ja_reservado), 4)
        if disp_sem_lote + 1e-6 < quantidade:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Estoque insuficiente para '{product.nome}'. Disponível: {disp_sem_lote}, solicitado: {quantidade}.",
            )
        if reserved_non_batch is not None:
            reserved_non_batch[product.id] = round(ja_reservado + quantidade, 4)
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
    res_map = reserved_by_batch if reserved_by_batch is not None else {}
    disponivel_lotes = sum(max(0.0, b.quantidade - res_map.get(b.id, 0.0)) for b in eligible_batches)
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
        saldo_lote = round(max(0.0, batch.quantidade - res_map.get(batch.id, 0.0)), 4)
        if saldo_lote <= 1e-9:
            continue
        consumido = min(saldo_lote, restante)
        if reserved_by_batch is not None:
            reserved_by_batch[batch.id] = round(reserved_by_batch.get(batch.id, 0.0) + consumido, 4)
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
                batch.status = (
                    BatchStatus.DESCARTAR.value
                    if batch.data_validade < date.today()
                    else BatchStatus.ATIVO.value
                )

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
