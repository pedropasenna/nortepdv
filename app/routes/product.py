"""Rotas de Produtos, Estoque, Ajuste Manual e Kardex (Seção 3)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.database import get_db
from app.models.product import Batch, Product, ProductStatus, StockMovement, StockMovementType
from app.models.user import User, UserRole
from app.schemas.product import (
    BatchCreate,
    BatchOut,
    KardexResponse,
    PriceLookupOut,
    ProductCreate,
    ProductFiscalUpdate,
    ProductOut,
    ProductUpdate,
    StockAdjustmentRequest,
)
from app.services.audit_service import log_audit
from app.services.stock_service import (
    add_batch,
    adjust_stock,
    calculate_margin,
    calculate_markup,
    create_product,
    get_effective_price,
    get_expired_or_discard_stock,
    get_kardex,
    get_sellable_stock,
)
from app.validators import is_valid_cest, is_valid_ncm, only_digits
from app.models.settings import FiscalGroup

router = APIRouter(prefix="/produtos", tags=["Estoque & Produtos"])


def _serialize_product(product: Product, can_view_cost: bool) -> ProductOut:
    preco_efetivo, _ = get_effective_price(product)
    estoque_disp = get_sellable_stock(product)
    estoque_venc = get_expired_or_discard_stock(product)
    margem_real = calculate_margin(product.preco_venda, product.custo_atual)
    markup_real = calculate_markup(product.preco_venda, product.custo_atual)
    return ProductOut(
        id=product.id,
        nome=product.nome,
        ean=product.ean,
        codigo_interno=product.codigo_interno,
        ncm=product.ncm,
        cest=product.cest,
        origem=str(product.origem or "0"),
        ibs_cbs_cst=product.ibs_cbs_cst,
        c_class_trib=product.c_class_trib,
        custo_atual=product.custo_atual if can_view_cost else None,
        preco_venda=product.preco_venda,
        preco_promocional=product.preco_promocional,
        preco_efetivo=preco_efetivo,
        fator_piso=product.fator_piso,
        margem=margem_real if can_view_cost else None,
        markup=markup_real if can_view_cost else None,
        categoria=product.categoria,
        unidade=product.unidade,
        estoque_minimo=product.estoque_minimo,
        estoque_atual=estoque_disp,
        estoque_disponivel=estoque_disp,
        estoque_vencido=estoque_venc,
        tipo_produto=product.tipo_produto,
        status=product.status,
        fiscal_group_id=product.fiscal_group_id,
        vendido_por_peso=bool(product.vendido_por_peso or (product.unidade or "").upper() in ("KG", "G")),
        codigo_balanca=product.codigo_balanca,
        batches=[
            BatchOut.model_validate(b).model_copy(update={"custo_unitario": b.custo_unitario if can_view_cost else None})
            for b in product.batches
        ],
    )


@router.get("", response_model=list[ProductOut])
def list_products(
    q: str | None = Query(default=None, description="Busca por nome, EAN ou código interno"),
    categoria: str | None = Query(default=None),
    status_filtro: str | None = Query(default=None, alias="status"),
    tipo_produto: str | None = Query(default=None),
    estoque_filtro: str | None = Query(default=None, description="todos | baixo | zerado"),
    fiscal_group_id: int | None = Query(default=None),
    sem_cest: bool = Query(default=False, description="Filtra apenas produtos com ST sem CEST"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Product).filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
    if sem_cest:
        st_group_ids = [g.id for g in db.query(FiscalGroup).filter(FiscalGroup.st_recolhida.is_(True)).all()]
        if st_group_ids:
            query = query.filter(Product.fiscal_group_id.in_(st_group_ids))
            if not status_filtro:
                query = query.filter(Product.status == ProductStatus.ATIVO.value)
        else:
            return []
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
    if estoque_filtro == "baixo":
        query = query.filter(Product.estoque_atual > 0, Product.estoque_atual <= Product.estoque_minimo)
    elif estoque_filtro == "zerado":
        query = query.filter(Product.estoque_atual <= 0)
    if fiscal_group_id is not None:
        if fiscal_group_id == 0:
            query = query.filter(Product.fiscal_group_id.is_(None))
        else:
            query = query.filter(Product.fiscal_group_id == fiscal_group_id)

    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    products = query.order_by(Product.nome.asc()).all()
    if sem_cest:
        products = [p for p in products if not is_valid_cest(p.cest)]
    return [_serialize_product(p, can_view_cost) for p in products]


@router.get("/resumo-estoque")
@require_permission("GESTAO_OPERACAO")
def stock_summary_and_movements(
    incluir_vendas: bool = Query(default=False),
    limit: int = Query(default=60, ge=1, le=300),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """KPIs de estoque (ativos, abaixo do mínimo, zerados, valor a venda e a custo) + movimentações recentes."""
    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    products = (
        db.query(Product)
        .filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
        .all()
    )
    ativos = [p for p in products if p.status == ProductStatus.ATIVO.value]
    abaixo_minimo = sum(1 for p in ativos if 0 < get_sellable_stock(p) <= p.estoque_minimo)
    sem_estoque = sum(1 for p in ativos if get_sellable_stock(p) <= 0)
    valor_venda = round(sum(get_sellable_stock(p) * p.preco_venda for p in ativos), 2)
    valor_custo = round(sum(get_sellable_stock(p) * p.custo_atual for p in ativos), 2) if can_view_cost else None

    mov_query = db.query(StockMovement).join(Product, StockMovement.produto_id == Product.id)
    if not incluir_vendas:
        mov_query = mov_query.filter(StockMovement.tipo != StockMovementType.SAIDA_VENDA.value)
    movs = mov_query.order_by(StockMovement.data.desc(), StockMovement.id.desc()).limit(limit).all()

    return {
        "kpis": {
            "produtos_ativos": len(ativos),
            "abaixo_minimo": abaixo_minimo,
            "sem_estoque": sem_estoque,
            "valor_total_venda": valor_venda,
            "valor_total_custo": valor_custo,
        },
        "movimentacoes": [
            {
                "id": m.id,
                "data": m.data.isoformat(),
                "produto_id": m.produto_id,
                "produto_nome": m.product.nome if m.product else f"Produto #{m.produto_id}",
                "ean": m.product.ean if m.product else None,
                "unidade": m.product.unidade if m.product else "UN",
                "tipo": m.tipo,
                "quantidade": m.quantidade,
                "custo_unitario": m.custo_unitario if can_view_cost else None,
                "motivo": m.motivo,
                "referencia": m.referencia,
            }
            for m in movs
        ],
    }


@router.get("/estoque-baixo", response_model=list[ProductOut])
@require_permission("GESTAO_OPERACAO")
def low_stock_alerts(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    can_view_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    products = (
        db.query(Product)
        .filter(
            or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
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
                estoque_atual=get_sellable_stock(p),
                unidade=p.unidade,
                categoria=p.categoria,
                vendido_por_peso=bool(p.vendido_por_peso or (p.unidade or "").upper() in ("KG", "G")),
                codigo_balanca=p.codigo_balanca,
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


def _validate_product_fiscal_fields(db: Session, ncm: str | None, cest: str | None, fiscal_group_id: int | None) -> tuple[str | None, str | None]:
    clean_ncm = None
    if ncm is not None and str(ncm).strip():
        if not is_valid_ncm(ncm):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"NCM inválido ('{ncm}'). Informe exatamente 8 dígitos numéricos de um capítulo NCM válido (01 a 97).",
            )
        clean_ncm = only_digits(ncm)

    clean_cest = None
    if cest is not None and str(cest).strip():
        if not is_valid_cest(cest):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"CEST inválido ('{cest}'). Informe exatamente 7 dígitos numéricos.",
            )
        clean_cest = only_digits(cest)

    if fiscal_group_id is not None:
        grp = db.query(FiscalGroup).filter(FiscalGroup.id == fiscal_group_id).first()
        if grp is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupo fiscal não encontrado.")
    return clean_ncm, clean_cest


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
@require_permission("GERENCIAR_PRODUTOS")
def post_product(
    payload: ProductCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = payload.model_dump(
        exclude={
            "confirmar_abaixo_custo",
            "motivo_preco",
            "manager_username",
            "manager_password",
            "manager_card_code",
            "manager_pin",
            "manager_auth_tokens",
        }
    )
    custo_in = float(data.get("custo_atual") or 0.0)
    preco_in = float(data.get("preco_venda") or 0.0)
    preco_promo_in = data.get("preco_promocional")
    abaixo_custo_create = custo_in > 0 and (
        preco_in < custo_in or (preco_promo_in is not None and float(preco_promo_in) < custo_in)
    )
    if abaixo_custo_create:
        if not payload.confirmar_abaixo_custo or not (payload.motivo_preco and len(payload.motivo_preco.strip()) >= 5):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Preço de venda/promocional (R$ {min(preco_in, float(preco_promo_in)) if preco_promo_in is not None else preco_in:.2f}) "
                    f"está abaixo do custo (R$ {custo_in:.2f}). "
                    "Confirme explicitamente e informe um motivo (mínimo 5 caracteres) para cadastrar abaixo do custo."
                ),
            )
    clean_ncm, clean_cest = _validate_product_fiscal_fields(db, data.get("ncm"), data.get("cest"), data.get("fiscal_group_id"))
    if data.get("ncm"):
        data["ncm"] = clean_ncm
    if data.get("cest"):
        data["cest"] = clean_cest
    product = create_product(db, data)
    if abaixo_custo_create:
        log_audit(
            db,
            acao="ALTERACAO_PRECO",
            detalhes={
                "produto_id": product.id,
                "produto_nome": product.nome,
                "preco_anterior": None,
                "preco_novo": preco_in,
                "preco_promocional": preco_promo_in,
                "custo_atual": custo_in,
                "abaixo_do_custo": True,
                "motivo": (payload.motivo_preco or "").strip(),
            },
            user_id=current_user.id,
            username=current_user.username,
            autorizado_por=getattr(current_user, "_authorized_by", None),
        )
        db.commit()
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

    updates = payload.model_dump(
        exclude_unset=True,
        exclude={
            "confirmar_abaixo_custo",
            "motivo_preco",
            "forcar_ajuste_custo",
            "motivo_ajuste_custo",
            "manager_username",
            "manager_password",
            "manager_card_code",
            "manager_pin",
            "manager_auth_tokens",
        },
    )

    # Proteção de integridade do CMV: custo médio vem das entradas (NF-e / planilha / lotes) e não pode ser editado livremente
    custo_anterior = float(product.custo_atual or 0.0)
    custo_alterado = False
    if "custo_atual" in updates and updates["custo_atual"] is not None:
        novo_custo = round(float(updates["custo_atual"]), 4)
        if abs(novo_custo - custo_anterior) > 0.001:
            if current_user.role != UserRole.ADMIN.value or not payload.forcar_ajuste_custo:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "O custo médio do produto é atualizado automaticamente pelas entradas de NF-e, planilha ou lotes "
                        "e não pode ser digitado diretamente (protege margem e CMV)."
                    ),
                )
            if not payload.motivo_ajuste_custo or len(payload.motivo_ajuste_custo.strip()) < 5:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Informe um motivo (mínimo 5 caracteres) para o ajuste excepcional de custo.",
                )
            custo_alterado = True
        else:
            updates.pop("custo_atual", None)

    if "ncm" in updates and updates["ncm"] is not None:
        if str(updates["ncm"]).strip():
            clean_ncm, _ = _validate_product_fiscal_fields(db, updates["ncm"], None, None)
            updates["ncm"] = clean_ncm
        else:
            updates["ncm"] = None
    if "cest" in updates and updates["cest"] is not None:
        if str(updates["cest"]).strip():
            _, clean_cest = _validate_product_fiscal_fields(db, None, updates["cest"], None)
            updates["cest"] = clean_cest
        else:
            updates["cest"] = None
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

    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Product, updates)

    if "fiscal_group_id" in updates and updates["fiscal_group_id"] is not None:
        fg_exists = db.query(FiscalGroup).filter(FiscalGroup.id == updates["fiscal_group_id"]).first()
        if fg_exists is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupo fiscal não encontrado.")

    preco_anterior = float(product.preco_venda or 0.0)
    promo_anterior = product.preco_promocional
    novo_preco_venda = float(updates.get("preco_venda", product.preco_venda))
    novo_preco_promo = updates.get("preco_promocional", product.preco_promocional)
    custo_efetivo = float(updates.get("custo_atual", product.custo_atual) or 0.0)

    if novo_preco_promo is not None and novo_preco_promo >= novo_preco_venda:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Preço promocional deve ser menor que o preço de venda normal.",
        )

    preco_mudou = "preco_venda" in updates and abs(novo_preco_venda - preco_anterior) > 0.001
    promo_mudou = "preco_promocional" in updates and novo_preco_promo != promo_anterior
    abaixo_do_custo = custo_efetivo > 0 and (
        (preco_mudou and novo_preco_venda < custo_efetivo)
        or (promo_mudou and novo_preco_promo is not None and float(novo_preco_promo) < custo_efetivo)
    )
    if abaixo_do_custo:
        if not payload.confirmar_abaixo_custo or not (payload.motivo_preco and len(payload.motivo_preco.strip()) >= 5):
            alvo_p = float(novo_preco_promo) if (promo_mudou and novo_preco_promo is not None and float(novo_preco_promo) < custo_efetivo) else novo_preco_venda
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Atenção: o novo preço de venda/promocional (R$ {alvo_p:.2f}) está abaixo do custo atual "
                    f"(R$ {custo_efetivo:.2f}). Confirme explicitamente e informe o motivo (mínimo 5 caracteres)."
                ),
            )

    for field, value in updates.items():
        setattr(product, field, value)
    if (product.unidade or "").upper() in ("KG", "G") and "vendido_por_peso" not in updates:
        product.vendido_por_peso = True

    product.margem = calculate_margin(product.preco_venda, product.custo_atual)

    if preco_mudou or promo_mudou:
        log_audit(
            db,
            acao="ALTERACAO_PRECO",
            detalhes={
                "produto_id": product.id,
                "produto_nome": product.nome,
                "preco_anterior": round(preco_anterior, 2),
                "preco_novo": round(novo_preco_venda, 2),
                "preco_promocional_anterior": promo_anterior,
                "preco_promocional_novo": novo_preco_promo,
                "custo_atual": round(custo_efetivo, 2),
                "abaixo_do_custo": abaixo_do_custo,
                "motivo": (payload.motivo_preco or "").strip() or None,
            },
            user_id=current_user.id,
            username=current_user.username,
            autorizado_por=getattr(current_user, "_authorized_by", None),
        )

    if custo_alterado:
        log_audit(
            db,
            acao="AJUSTE_CUSTO",
            detalhes={
                "produto_id": product.id,
                "produto_nome": product.nome,
                "custo_anterior": round(custo_anterior, 4),
                "custo_novo": round(float(product.custo_atual), 4),
                "motivo": (payload.motivo_ajuste_custo or "").strip(),
            },
            user_id=current_user.id,
            username=current_user.username,
        )

    db.commit()
    db.refresh(product)
    return _serialize_product(product, True)


@router.put("/{produto_id}/fiscal", response_model=ProductOut)
@require_permission("EDITAR_FISCAL_PRODUTO")
def update_product_fiscal_only(
    produto_id: int,
    payload: ProductFiscalUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Permite ao Contador (e Gerente/Admin) corrigir NCM, CEST, Origem, Grupo Fiscal e IBS/CBS sem alterar preço/custo/estoque."""
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")

    updates = payload.model_dump(exclude_unset=True)
    from app.validators import reject_null_for_not_null_columns

    reject_null_for_not_null_columns(Product, updates)
    if "ncm" in updates and updates["ncm"] is not None:
        if str(updates["ncm"]).strip():
            clean_ncm, _ = _validate_product_fiscal_fields(db, updates["ncm"], None, None)
            updates["ncm"] = clean_ncm
        else:
            updates["ncm"] = None
    if "cest" in updates and updates["cest"] is not None:
        if str(updates["cest"]).strip():
            _, clean_cest = _validate_product_fiscal_fields(db, None, updates["cest"], None)
            updates["cest"] = clean_cest
        else:
            updates["cest"] = None
    if "fiscal_group_id" in updates and updates["fiscal_group_id"] is not None:
        grp = db.query(FiscalGroup).filter(FiscalGroup.id == updates["fiscal_group_id"]).first()
        if grp is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupo fiscal não encontrado.")

    antes = {
        "ncm": product.ncm,
        "cest": product.cest,
        "origem": product.origem,
        "fiscal_group_id": product.fiscal_group_id,
        "ibs_cbs_cst": product.ibs_cbs_cst,
        "c_class_trib": product.c_class_trib,
    }
    for field, value in updates.items():
        setattr(product, field, value)

    log_audit(
        db,
        acao="ATUALIZAR_FISCAL_PRODUTO",
        detalhes={
            "produto_id": product.id,
            "produto_nome": product.nome,
            "campos": sorted(updates.keys()),
            "antes": antes,
            "depois": {k: getattr(product, k) for k in antes},
        },
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(product)
    return _serialize_product(product, user_has_permission(current_user, "VISUALIZAR_CUSTO"))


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
@require_permission("GESTAO_OPERACAO")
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
        "quantidade": round(payload.quantidade, 4),
        "motivo": movement.motivo,
    }


@router.get("/{produto_id}/kardex", response_model=KardexResponse)
@require_permission("GESTAO_OPERACAO")
def get_product_kardex(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    product = db.query(Product).filter(Product.id == produto_id).first()
    if product is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    return get_kardex(db, product)
