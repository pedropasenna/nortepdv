"""Rotas do Módulo de Caixa / Balcão (Seção 2)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.database import get_db
from app.models.cash import CashMovementType, CashSession, CashSessionStatus, Sale
from app.models.product import Product
from app.models.user import User
from app.schemas.cash import (
    CancelReasonRequest,
    CartCancelAuditRequest,
    CashMovementOut,
    CashMovementRequest,
    CashSessionOut,
    CloseCashRequest,
    CloseCashResponse,
    OfflineSyncBatchRequest,
    OfflineSyncBatchResponse,
    OpenCashRequest,
    SaleCreateRequest,
    SaleOut,
)
from app.schemas.product import PriceLookupOut
from app.services.audit_service import log_audit
from app.services.cash_service import (
    cancel_sale,
    cancel_sale_item,
    close_cash_session_blind,
    create_sale,
    get_daily_cash_report,
    get_registers_panel,
    open_cash_session,
    parse_scale_barcode,
    register_cash_movement,
    serialize_sale,
    sync_offline_sales,
)
from app.services.stock_service import get_effective_price, get_sellable_stock

router = APIRouter(tags=["Caixa & Balcão (PDV)"])


@router.post("/caixa/abrir", response_model=CashSessionOut, status_code=status.HTTP_201_CREATED)
@require_permission("OPERAR_CAIXA")
def post_abrir_caixa(
    payload: OpenCashRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if user_has_permission(current_user, "GESTAO_OPERACAO") and payload.operador:
        operador = payload.operador.strip() or current_user.username
    else:
        operador = current_user.username
    return open_cash_session(db, operador=operador, valor_inicial=payload.valor_inicial, user=current_user)


@router.get("/caixa/sessao-atual")
@require_permission("OPERAR_CAIXA")
def get_sessao_atual(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna a sessão aberta atual sem expor o valor esperado (preserva fechamento cego e isolamento por operador)."""
    q = db.query(CashSession).filter(CashSession.status == CashSessionStatus.ABERTO.value)
    if not user_has_permission(current_user, "GESTAO_OPERACAO"):
        q = q.filter(CashSession.operador == current_user.username)
    session = q.order_by(CashSession.id.desc()).first()
    if session is None:
        return {"aberta": False, "sessao": None}
    return {
        "aberta": True,
        "sessao": {
            "id": session.id,
            "operador": session.operador,
            "abertura": session.abertura,
            "valor_inicial": session.valor_inicial,
            "status": session.status,
        },
    }


@router.get("/caixa/sessoes", response_model=list[CashSessionOut])
@require_permission("OPERAR_CAIXA")
def list_sessoes(
    limit: int = Query(default=30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(CashSession)
    is_manager = user_has_permission(current_user, "GESTAO_OPERACAO")
    if not is_manager:
        # Operador vê apenas suas próprias sessões e sem ver valor_esperado/diferenca
        query = query.filter(CashSession.operador == current_user.username)
    rows = query.order_by(CashSession.id.desc()).limit(limit).all()
    if is_manager:
        return rows
    return [
        CashSessionOut(
            id=s.id,
            operador=s.operador,
            abertura=s.abertura,
            fechamento=s.fechamento,
            valor_inicial=s.valor_inicial,
            valor_contado=s.valor_contado,
            valor_esperado=None,
            diferenca=None,
            status=s.status,
        )
        for s in rows
    ]


@router.post("/caixa/fechar", response_model=CloseCashResponse)
@require_permission("OPERAR_CAIXA")
def post_fechar_caixa(
    payload: CloseCashRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return close_cash_session_blind(
        db,
        valor_contado=payload.valor_contado,
        user=current_user,
        sessao_id=payload.sessao_id,
        confirmar_diferenca=payload.confirmar_diferenca,
        manager_username=payload.manager_username,
        manager_password=payload.manager_password,
        manager_card_code=payload.manager_card_code,
        manager_pin=payload.manager_pin,
        manager_auth_tokens=payload.manager_auth_tokens,
    )


@router.post("/venda", response_model=SaleOut, status_code=status.HTTP_201_CREATED)
@require_permission("OPERAR_CAIXA")
def post_venda(
    payload: SaleCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return create_sale(db, payload, current_user)


@router.post("/caixa/sincronizar-offline", response_model=OfflineSyncBatchResponse)
@require_permission("OPERAR_CAIXA")
def post_sincronizar_offline(
    payload: OfflineSyncBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Sincroniza lote de vendas feitas offline no Caixa com idempotência por client_sale_id."""
    return sync_offline_sales(db, payload, current_user)


@router.get("/vendas", response_model=list[SaleOut])
@require_permission("OPERAR_CAIXA")
def list_vendas(
    sessao_id: int | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Sale)
    if not user_has_permission(current_user, "GESTAO_OPERACAO"):
        open_sess = (
            db.query(CashSession)
            .filter(
                CashSession.status == CashSessionStatus.ABERTO.value,
                CashSession.operador == current_user.username,
            )
            .order_by(CashSession.id.desc())
            .first()
        )
        if open_sess is None:
            return []
        query = query.filter(Sale.sessao_id == open_sess.id)
    elif sessao_id is not None:
        query = query.filter(Sale.sessao_id == sessao_id)
    sales = query.order_by(Sale.id.desc()).limit(limit).all()
    include_cost = user_has_permission(current_user, "VISUALIZAR_CUSTO")
    return [serialize_sale(db, s, include_cost=include_cost) for s in sales]


@router.get("/venda/{sale_id}", response_model=SaleOut)
@require_permission("OPERAR_CAIXA")
def get_venda(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    sale = db.query(Sale).filter(Sale.id == sale_id).first()
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Venda não encontrada.")
    if not user_has_permission(current_user, "GESTAO_OPERACAO"):
        sess = db.query(CashSession).filter(CashSession.id == sale.sessao_id).first()
        if (
            sess is None
            or sess.status != CashSessionStatus.ABERTO.value
            or sess.operador != current_user.username
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Operador só pode consultar vendas da sua própria sessão de caixa aberta.",
            )
    return serialize_sale(db, sale, include_cost=user_has_permission(current_user, "VISUALIZAR_CUSTO"))


@router.post("/venda/{sale_id}/cancelar", response_model=SaleOut)
@require_permission("CANCELAR_VENDA")
def post_cancelar_venda(
    sale_id: int,
    payload: CancelReasonRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return cancel_sale(
        db,
        sale_id,
        motivo=payload.motivo,
        user=current_user,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )


@router.post("/venda/{sale_id}/itens/{item_id}/cancelar", response_model=SaleOut)
@require_permission("CANCELAR_ITEM")
def post_cancelar_item(
    sale_id: int,
    item_id: int,
    payload: CancelReasonRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return cancel_sale_item(
        db,
        sale_id,
        item_id,
        motivo=payload.motivo,
        user=current_user,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )


@router.post("/sangria", response_model=CashMovementOut, status_code=status.HTTP_201_CREATED)
@require_permission("SANGRIA")
def post_sangria(
    payload: CashMovementRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return register_cash_movement(
        db,
        tipo=CashMovementType.SANGRIA,
        valor=payload.valor,
        motivo=payload.motivo,
        user=current_user,
        sessao_id=payload.sessao_id,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )


@router.post("/suprimento", response_model=CashMovementOut, status_code=status.HTTP_201_CREATED)
@require_permission("SUPRIMENTO")
def post_suprimento(
    payload: CashMovementRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return register_cash_movement(
        db,
        tipo=CashMovementType.SUPRIMENTO,
        valor=payload.valor,
        motivo=payload.motivo,
        user=current_user,
        sessao_id=payload.sessao_id,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )


@router.get("/caixa/relatorio-dia")
@require_permission("GESTAO_OPERACAO")
def get_relatorio_dia(
    data: date | None = Query(default=None, description="AAAA-MM-DD (padrão: hoje)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_daily_cash_report(db, target_date=data)


@router.get("/caixa/consulta-preco", response_model=list[PriceLookupOut])
@require_permission("OPERAR_CAIXA")
def caixa_consulta_preco(
    q: str = Query(..., min_length=1, description="EAN, código interno ou nome"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Consulta rápida de preço no balcão sem iniciar venda."""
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
        .limit(15)
        .all()
    )
    out: list[PriceLookupOut] = []
    for p in products:
        preco_efetivo, promo_ativa = get_effective_price(p)
        out.append(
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
    return out


@router.get("/caixa/mais-vendidos")
@require_permission("OPERAR_CAIXA")
def caixa_mais_vendidos(
    limit: int = Query(default=8, ge=1, le=20),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna produtos mais vendidos para atalho de 1 toque no Balcão (com fallback para catálogo ativo)."""
    from sqlalchemy import func
    from app.models.cash import SaleItem, SaleStatus
    from app.models.product import ProductStatus

    ranked = (
        db.query(SaleItem.produto_id, func.sum(SaleItem.quantidade).label("qtd_vendida"))
        .join(Sale, SaleItem.sale_id == Sale.id)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, SaleItem.cancelado.is_(False))
        .group_by(SaleItem.produto_id)
        .order_by(func.sum(SaleItem.quantidade).desc())
        .limit(limit)
        .all()
    )
    ranked_ids = [r[0] for r in ranked]
    qty_map = {r[0]: float(r[1]) for r in ranked}

    products: list[Product] = []
    if ranked_ids:
        by_id = {
            p.id: p
            for p in db.query(Product)
            .filter(
                Product.id.in_(ranked_ids),
                or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
            )
            .all()
        }
        products = [by_id[pid] for pid in ranked_ids if pid in by_id]

    if len(products) < limit:
        existing_ids = {p.id for p in products}
        extras = (
            db.query(Product)
            .filter(
                Product.status == ProductStatus.ATIVO.value,
                or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
                ~Product.id.in_(existing_ids) if existing_ids else True,
            )
            .order_by(Product.estoque_atual.desc(), Product.nome.asc())
            .limit(limit - len(products))
            .all()
        )
        products.extend(extras)

    result = []
    for p in products:
        preco_efetivo, promo_ativa = get_effective_price(p)
        result.append(
            {
                "id": p.id,
                "nome": p.nome,
                "ean": p.ean,
                "codigo_interno": p.codigo_interno,
                "preco_venda": p.preco_venda,
                "preco_efetivo": preco_efetivo,
                "promocao_ativa": promo_ativa,
                "estoque_atual": get_sellable_stock(p),
                "unidade": p.unidade,
                "categoria": p.categoria,
                "vendido_por_peso": bool(p.vendido_por_peso or (p.unidade or "").upper() in ("KG", "G")),
                "codigo_balanca": p.codigo_balanca,
                "qtd_vendida": round(qty_map.get(p.id, 0.0), 2),
            }
        )
    return result


@router.get("/caixa/painel-caixas")
@require_permission("GESTAO_OPERACAO")
def get_painel_caixas(
    data: date | None = Query(default=None, description="Data no formato AAAA-MM-DD (padrão: hoje)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Painel de caixas abertos/fechados e quebra de caixa por operador (Relatório 2 #5)."""
    return get_registers_panel(db, target_date=data)


@router.get("/caixa/ler-etiqueta")
@require_permission("OPERAR_CAIXA")
def ler_etiqueta_balanca(
    codigo: str = Query(..., min_length=13, max_length=20, description="Código de barras EAN-13 da balança (inicia com 2)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Interpreta etiqueta de balança (peso em g ou preço em centavos) para lançamento imediato no Caixa."""
    parsed = parse_scale_barcode(db, codigo)
    if parsed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Etiqueta de balança não reconhecida ou código PLU não vinculado a um produto por peso.",
        )
    return parsed


@router.post("/caixa/auditar-cancelamento-carrinho", status_code=status.HTTP_201_CREATED)
@require_permission("OPERAR_CAIXA")
def post_auditar_cancelamento_carrinho(
    payload: CartCancelAuditRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Registra na trilha de auditoria o cancelamento de item ou carrinho no Caixa (sem exigir gerente)."""
    if payload.tipo == "CARRINHO":
        itens_list = [
            {
                "produto_id": it.produto_id,
                "produto_nome": it.produto_nome,
                "quantidade": it.quantidade,
                "valor": round(it.valor, 2),
            }
            for it in payload.itens
        ]
        total_val = round(sum(it["valor"] for it in itens_list), 2) if itens_list else round(payload.valor or 0.0, 2)
        log_audit(
            db,
            acao="CANCELAR_CARRINHO",
            detalhes={
                "motivo": payload.motivo.strip(),
                "total": total_val,
                "qtd_itens": len(itens_list),
                "itens": itens_list[:6],
            },
            user_id=current_user.id,
            username=current_user.username,
        )
    else:
        log_audit(
            db,
            acao="CANCELAR_ITEM_CARRINHO",
            detalhes={
                "produto_id": payload.produto_id,
                "produto_nome": payload.produto_nome or "Item do carrinho",
                "quantidade": payload.quantidade or 1.0,
                "valor_item": round(payload.valor or 0.0, 2),
                "motivo": payload.motivo.strip(),
            },
            user_id=current_user.id,
            username=current_user.username,
        )
    db.commit()
    return {"ok": True}
