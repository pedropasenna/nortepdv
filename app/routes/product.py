"""Rotas de Produtos, Estoque, Ajuste Manual e Kardex (Seção 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.database import get_db
from app.models.product import Batch, Product, ProductStatus
from app.models.user import User
from app.schemas.product import (
    BatchCreate,
    BatchOut,
    KardexResponse,
    PriceLookupOut,
    ProductCreate,
    ProductOut,
    ProductUpdate,
    StockAdjustmentRequest,
)
from app.services.stock_service import (
    add_batch,
    adjust_stock,
    calculate_margin,
    create_product,
    get_effective_price,
    get_kardex,
)

router = APIRouter(prefix="/produtos", tags=["Estoque & Produtos"])


def _serialize_product(product: Product, can_view_cost: bool) -> ProductOut:
    preco_efetivo, _ = get_effective_price(product)
    return ProductOut(
        id=product.id,
        nome=product.nome,
        ean=product.ean,
        codigo_interno=product.codigo_interno,
        ncm=product.ncm,
        custo_atual=product.custo_atual if can_view_cost else None,
        preco_venda=product.preco_venda,
        preco_promocional=product.preco_promocional,
        preco_efetivo=preco_efetivo,
        fator_piso=product.fator_piso,
        margem=product.margem if can_view_cost else None,
        categoria=product.categoria,
        unidade=product.unidade,
        estoque_minimo=product.estoque_minimo,
        estoque_atual=product.estoque_atual,
        tipo_produto=product.tipo_produto,
        status=product.status,
        batches=[BatchOut.model_validate(b) for b in product.batches],
    )


@router.get("", response_model=list[ProductOut])
def list_products(
    q: str | None = Query(default=None, description="Busca por nome, EAN ou código interno"),
    categoria: str | None = Query(default=None),
    status_filtro: str | None = Query(default=None, alias="status"),
    tipo_produto: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Product)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Product.nome.ilike(like),
                Product.ean.ilike(like),
                Product.codigo_interno.ilike(like),
            )
        )
    if categoria:
        query = query.filter(Product.categoria == categoria)
    if status_filtro:
        query = query.filter(Product.status == status_filtro)
    if tipo_produto:
        query = query.filter(Product.tipo_produto == tipo_produto)

    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    products = query.order_by(Product.nome.asc()).all()
    return [_serialize_product(p, can_view_cost) for p in products]


@router.get("/estoque-baixo", response_model=list[ProductOut])
def low_stock_alerts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    products = (
        db.query(Product)
        .filter(
            Product.status == ProductStatus.ATIVO.value,
            Product.estoque_atual <= Product.estoque_minimo,
        )
        .order_by((Product.estoque_atual - Product.estoque_minimo).asc())
        .all()
    )
    return [_serialize_product(p, can_view_cost) for p in products]


@router.get("/consulta-preco", response_model=list[PriceLookupOut])
def lookup_price(
    q: str = Query(..., min_length=1, description="EAN, código interno ou nome"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    term = q.strip()
    like = f"%{term}%"
    products = (
        db.query(Product)
        .filter(
            or_(
                Product.ean == term,
                Product.codigo_interno == term,
                Product.nome.ilike(like),
            )
        )
        .order_by(Product.nome.asc())
        .limit(20)
        .all()
    )
    result: list[PriceLookupOut] = []
    for p in products:
        preco_efetivo, promo_ativa = get_effective_price(p)
        result.append(
            PriceLookupOut(
                id=p.id,
                nome=p.nome,
                ean=p.ean,
                codigo_interno=p.codigo_interno,
                preco_venda=p.preco_venda,
                preco_promocional=p.preco_promocional,
                preco_efetivo=preco_efetivo,
                promocao_ativa=promo_ativa,
                estoque_atual=p.estoque_atual,
                unidade=p.unidade,
                categoria=p.categoria,
            )
        )
    return result


@router.get("/{produto_id}", response_model=ProductOut)
def get_product(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    return _serialize_product(product, can_view_cost)


@router.get("/{produto_id}/custo")
@require_permission("VISUALIZAR_CUSTO")
def get_product_cost(
    produto_id: int,
    manager_username: str | None = Query(default=None),
    manager_password: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    return {
        "produto_id": product.id,
        "nome": product.nome,
        "custo_atual": product.custo_atual,
        "preco_venda": product.preco_venda,
        "margem": product.margem,
        "fator_piso": product.fator_piso,
    }


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
@require_permission("GERENCIAR_PRODUTOS")
def post_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = create_product(db, payload.model_dump())
    return _serialize_product(product, True)


@router.put("/{produto_id}", response_model=ProductOut)
@require_permission("GERENCIAR_PRODUTOS")
def update_product(
    produto_id: int,
    payload: ProductUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")

    updates = payload.model_dump(exclude_unset=True)
    if "ean" in updates and updates["ean"]:
        dup = db.query(Product).filter(Product.ean == updates["ean"], Product.id != produto_id).first()
        if dup:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="EAN já utilizado por outro produto.")
    if "codigo_interno" in updates and updates["codigo_interno"]:
        dup = (
            db.query(Product)
            .filter(Product.codigo_interno == updates["codigo_interno"], Product.id != produto_id)
            .first()
        )
        if dup:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Código interno já utilizado.")

    for field, value in updates.items():
        setattr(product, field, value)

    product.margem = calculate_margin(product.preco_venda, product.custo_atual)
    db.commit()
    db.refresh(product)
    return _serialize_product(product, True)


@router.post("/{produto_id}/lotes", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
@require_permission("GERENCIAR_PRODUTOS")
def post_batch(
    produto_id: int,
    payload: BatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    batch = add_batch(
        db,
        product,
        codigo_lote=payload.codigo_lote,
        quantidade=payload.quantidade,
        data_validade=payload.data_validade,
        custo_unitario=payload.custo_unitario,
    )
    db.commit()
    db.refresh(batch)
    return batch


@router.get("/{produto_id}/lotes", response_model=list[BatchOut])
def list_batches(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    return (
        db.query(Batch)
        .filter(Batch.produto_id == produto_id)
        .order_by(Batch.data_validade.asc(), Batch.id.asc())
        .all()
    )


@router.post("/{produto_id}/ajuste")
@require_permission("AJUSTE_ESTOQUE")
def post_stock_adjustment(
    produto_id: int,
    payload: StockAdjustmentRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    movement = adjust_stock(
        db,
        product,
        quantidade=payload.quantidade,
        motivo=payload.motivo,
        batch_id=payload.batch_id,
        custo_unitario=payload.custo_unitario,
        user_id=current_user.id,
        username=current_user.username,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )
    return {
        "movement_id": movement.id,
        "produto_id": product.id,
        "estoque_atual": product.estoque_atual,
        "quantidade": movement.quantidade,
        "motivo": movement.motivo,
    }


@router.get("/{produto_id}/kardex", response_model=KardexResponse)
def get_product_kardex(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    return get_kardex(db, product)
