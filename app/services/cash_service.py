"""Serviço do Módulo de Caixa / Balcão (Seção 2)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.auth import consume_manager_auth_tokens, user_has_permission, verify_permission
from app.config import BLIND_CLOSE_RECOUNT_LIMIT, MAX_OPERATOR_DISCOUNT_PCT
from app.models.cash import (
    CashMovement,
    CashMovementType,
    CashSession,
    CashSessionStatus,
    Sale,
    SaleItem,
    SalePayment,
    SaleStatus,
)
from app.models.customer import CreditReceivable, Customer, ReceivableStatus
from app.models.product import Product, ProductStatus, ProductType, StockMovement, StockMovementType
from app.models.user import User
from app.schemas.cash import SaleCreateRequest
from app.services.audit_service import log_audit
from app.services.stock_service import (
    consume_stock_fefo,
    get_effective_price,
    get_sellable_stock,
    plan_fefo_lot_pricing,
    restore_stock_return,
    sync_product_promo_price,
)
from app.schemas.cash import ALLOWED_PAYMENT_FORMS


def _get_or_create_diverso_product(db: Session) -> Product:
    """Garante registro interno para vendas rápidas de Produto Diverso (sem controle de estoque)."""
    prod = db.query(Product).filter(Product.codigo_interno == "__DIVERSO__").first()
    if prod is None:
        prod = Product(
            nome="Produto Diverso",
            codigo_interno="__DIVERSO__",
            custo_atual=0.0,
            preco_venda=0.0,
            margem=0.0,
            categoria="Avulso",
            unidade="UN",
            estoque_minimo=0.0,
            estoque_atual=0.0,
            tipo_produto=ProductType.CONSUMO_IMEDIATO.value,
            status=ProductStatus.ATIVO.value,
        )
        db.add(prod)
        db.flush()
    return prod


def get_open_session(db: Session, sessao_id: int | None = None) -> CashSession:
    """Retorna a sessão de caixa aberta (ou lança HTTP 400 se não houver)."""
    query = db.query(CashSession).filter(CashSession.status == CashSessionStatus.ABERTO.value)
    if sessao_id is not None:
        query = query.filter(CashSession.id == sessao_id)
    session = query.order_by(CashSession.id.desc()).first()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nenhum caixa aberto. Abra o caixa antes de registrar operações.",
        )
    return session


def open_cash_session(db: Session, *, operador: str, valor_inicial: float, user: User) -> CashSession:
    """Abre nova sessão de caixa, impedindo duas sessões abertas simultâneas ou abertura em mês fechado."""
    from app.services.payroll_service import assert_period_open

    assert_period_open(db, date.today(), "abertura de sessão de caixa")
    existing = db.query(CashSession).filter(CashSession.status == CashSessionStatus.ABERTO.value).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Já existe uma sessão de caixa aberta (#{existing.id}, operador {existing.operador}).",
        )
    session = CashSession(
        operador=operador,
        abertura=datetime.now(),
        valor_inicial=round(valor_inicial, 2),
        status=CashSessionStatus.ABERTO.value,
    )
    db.add(session)
    db.flush()
    log_audit(
        db,
        acao="ABERTURA_CAIXA",
        detalhes={"sessao_id": session.id, "operador": operador, "valor_inicial": session.valor_inicial},
        user_id=user.id,
        username=user.username,
    )
    db.commit()
    db.refresh(session)
    return session


def _net_cash_for_sale(sale: Sale) -> float:
    """Calcula a entrada líquida em DINHEIRO de uma venda (descontando troco devolvido)."""
    if sale.status != SaleStatus.CONCLUIDA.value:
        return 0.0
    total_pago = sum(p.valor for p in sale.payments)
    troco = max(0.0, round(total_pago - sale.total, 2))
    dinheiro_bruto = sum(p.valor for p in sale.payments if p.forma.upper() == "DINHEIRO")
    return max(0.0, round(dinheiro_bruto - troco, 2))


def compute_session_physical_cash(db: Session, session: CashSession) -> tuple[float, float, float, float]:
    """Calcula dinheiro físico disponível na sessão: (saldo_disponivel, vendas_dinheiro, suprimentos, sangrias)."""
    concluded_sales = (
        db.query(Sale)
        .filter(Sale.sessao_id == session.id, Sale.status == SaleStatus.CONCLUIDA.value)
        .all()
    )
    vendas_dinheiro = round(sum(_net_cash_for_sale(s) for s in concluded_sales), 2)
    movements = db.query(CashMovement).filter(CashMovement.sessao_id == session.id).all()
    total_suprimentos = round(sum(m.valor for m in movements if m.tipo == CashMovementType.SUPRIMENTO.value), 2)
    total_sangrias = round(sum(m.valor for m in movements if m.tipo == CashMovementType.SANGRIA.value), 2)
    saldo_disponivel = round(session.valor_inicial + vendas_dinheiro + total_suprimentos - total_sangrias, 2)
    return saldo_disponivel, vendas_dinheiro, total_suprimentos, total_sangrias


def close_cash_session_blind(
    db: Session,
    *,
    valor_contado: float,
    user: User,
    sessao_id: int | None = None,
    confirmar_diferenca: bool = False,
    manager_username: str | None = None,
    manager_password: str | None = None,
    manager_card_code: str | None = None,
    manager_pin: str | None = None,
    manager_auth_tokens: list[str] | None = None,
) -> dict[str, Any]:
    """Fechamento cego real: operador informa valor contado; diferenças acima do limite pedem recontagem e exigem gerente."""
    session = get_open_session(db, sessao_id=sessao_id)
    is_manager = user_has_permission(user, "GESTAO_OPERACAO")
    if not is_manager and session.operador != user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Operador só pode fechar a sua própria sessão de caixa aberta.",
        )

    concluded_sales = (
        db.query(Sale)
        .filter(Sale.sessao_id == session.id, Sale.status == SaleStatus.CONCLUIDA.value)
        .all()
    )
    total_vendas = round(sum(s.total for s in concluded_sales), 2)

    por_forma: dict[str, float] = defaultdict(float)
    for sale in concluded_sales:
        total_pago = sum(p.valor for p in sale.payments)
        troco = max(0.0, round(total_pago - sale.total, 2))
        troco_restante = troco
        for pay in sale.payments:
            forma = pay.forma.upper()
            val = pay.valor
            if forma == "DINHEIRO" and troco_restante > 0:
                abatido = min(val, troco_restante)
                val = round(val - abatido, 2)
                troco_restante = round(troco_restante - abatido, 2)
            por_forma[forma] = round(por_forma[forma] + val, 2)

    valor_esperado, vendas_dinheiro, total_suprimentos, total_sangrias = compute_session_physical_cash(db, session)
    diferenca = round(valor_contado - valor_esperado, 2)

    autorizado_por_fechamento: str | None = None
    recontagem_previa = bool(getattr(session, "recontagem_solicitada", False))
    precisa_trava_cego = (not is_manager) and (abs(diferenca) > BLIND_CLOSE_RECOUNT_LIMIT or recontagem_previa)
    if precisa_trava_cego:
        # 1ª tentativa sem confirmação e sem recontagem prévia: pede recontagem (HTTP 409) e registra trilha
        if not confirmar_diferenca and not recontagem_previa:
            session.recontagem_solicitada = True
            log_audit(
                db,
                acao="FECHAMENTO_CEGO_RECONTAGEM",
                detalhes={
                    "sessao_id": session.id,
                    "operador": session.operador,
                    "valor_contado": round(valor_contado, 2),
                },
                user_id=user.id,
                username=user.username,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Divergência relevante detectada na conferência do caixa. "
                    "Reconte o dinheiro físico; após a recontagem, a autorização do gerente é obrigatória para concluir."
                ),
            )
        # Após recontagem (independente do novo valor_contado — elimina oráculo de R$ 50) ou tentativa confirmada > R$ 50:
        # Persiste recontagem_solicitada=True ANTES de validar credencial de gerente, fechando o oráculo mesmo via token/senha fictícios
        if not session.recontagem_solicitada:
            session.recontagem_solicitada = True
            db.commit()
        has_mgr_cred = bool(
            (manager_card_code and manager_card_code.strip())
            or (manager_username and manager_password)
            or (manager_auth_tokens and len(manager_auth_tokens) > 0)
        )
        if not has_mgr_cred:
            log_audit(
                db,
                acao="FECHAMENTO_CEGO_BLOQUEADO",
                detalhes={
                    "sessao_id": session.id,
                    "operador": session.operador,
                    "valor_contado": round(valor_contado, 2),
                    "recontagem_previa": recontagem_previa,
                },
                user_id=user.id,
                username=user.username,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Fechamento cego requer autorização do gerente (crachá ou login e senha) para concluir após divergência."
                ),
            )
        try:
            if manager_auth_tokens:
                grants = consume_manager_auth_tokens(
                    db,
                    requester=user,
                    permission="GESTAO_OPERACAO",
                    tokens=manager_auth_tokens,
                    required_count=1,
                )
                autorizado_por_fechamento = grants[0].manager_username
            else:
                autorizado_por_fechamento = verify_permission(
                    db,
                    user,
                    "GESTAO_OPERACAO",
                    manager_username=manager_username,
                    manager_password=manager_password,
                    manager_card_code=manager_card_code,
                    manager_pin=manager_pin,
                )
        except HTTPException:
            log_audit(
                db,
                acao="FECHAMENTO_CEGO_BLOQUEADO",
                detalhes={
                    "sessao_id": session.id,
                    "operador": session.operador,
                    "valor_contado": round(valor_contado, 2),
                    "recontagem_previa": True,
                    "motivo": "Autorização de gerente inválida",
                },
                user_id=user.id,
                username=user.username,
            )
            db.commit()
            raise

    session.fechamento = datetime.now()
    session.valor_contado = round(valor_contado, 2)
    session.valor_esperado = valor_esperado
    session.diferenca = diferenca
    session.status = CashSessionStatus.FECHADO.value

    log_audit(
        db,
        acao="FECHAMENTO_CAIXA",
        detalhes={
            "sessao_id": session.id,
            "operador": session.operador,
            "valor_inicial": session.valor_inicial,
            "vendas_dinheiro": vendas_dinheiro,
            "total_suprimentos": total_suprimentos,
            "total_sangrias": total_sangrias,
            "valor_esperado": valor_esperado,
            "valor_contado": session.valor_contado,
            "diferenca": diferenca,
            "total_vendas": total_vendas,
            "quantidade_vendas": len(concluded_sales),
            "divergencia_acima_limite": abs(diferenca) > BLIND_CLOSE_RECOUNT_LIMIT,
        },
        user_id=user.id,
        username=user.username,
        autorizado_por=autorizado_por_fechamento,
    )
    db.commit()
    db.refresh(session)

    # Fechamento cego de verdade: operador não recebe valor esperado, diferença, DINHEIRO nem total_vendas (evita reconstruir dinheiro por subtração)
    por_forma_out = (
        dict(por_forma)
        if is_manager
        else {k: v for k, v in por_forma.items() if k != "DINHEIRO"}
    )
    return {
        "id": session.id,
        "operador": session.operador,
        "abertura": session.abertura,
        "fechamento": session.fechamento,
        "valor_inicial": session.valor_inicial,
        "valor_contado": session.valor_contado,
        "valor_esperado": session.valor_esperado if is_manager else None,
        "diferenca": session.diferenca if is_manager else None,
        "status": session.status,
        "vendas_dinheiro": vendas_dinheiro if is_manager else None,
        "total_suprimentos": total_suprimentos if is_manager else None,
        "total_sangrias": total_sangrias if is_manager else None,
        "total_vendas": total_vendas if is_manager else None,
        "quantidade_vendas": len(concluded_sales),
        "por_forma_pagamento": por_forma_out,
        "fechamento_cego": not is_manager,
    }


def serialize_sale(db: Session, sale: Sale, *, include_cost: bool = True) -> dict[str, Any]:
    prod_ids = [item.produto_id for item in sale.items]
    prod_map = {}
    if prod_ids:
        for p in db.query(Product).filter(Product.id.in_(prod_ids)).all():
            prod_map[p.id] = p.nome

    total_pago = sum(p.valor for p in sale.payments)
    troco = max(0.0, round(total_pago - sale.total, 2)) if sale.status == SaleStatus.CONCLUIDA.value else 0.0
    active_items = [it for it in sale.items if not it.cancelado]
    bruto_active = round(sum(round(it.preco_unitario * it.quantidade, 2) for it in active_items), 2)
    desconto_total = round(max(0.0, bruto_active - float(sale.total or 0.0)), 2) if sale.status == SaleStatus.CONCLUIDA.value else 0.0
    customer_nome = None
    if sale.customer_id is not None:
        cust = db.query(Customer).filter(Customer.id == sale.customer_id).first()
        customer_nome = cust.nome if cust else None

    return {
        "id": sale.id,
        "sessao_id": sale.sessao_id,
        "customer_id": sale.customer_id,
        "customer_nome": customer_nome,
        "data": sale.data,
        "subtotal": sale.subtotal,
        "desconto_geral_pct": sale.desconto_geral_pct,
        "desconto_total": desconto_total,
        "total": sale.total,
        "troco": troco,
        "status": sale.status,
        "motivo_cancelamento": sale.motivo_cancelamento,
        "client_sale_id": sale.client_sale_id,
        "revisao_pendente": bool(getattr(sale, "revisao_pendente", False)),
        "revisao_motivo": getattr(sale, "revisao_motivo", None),
        "itens": [
            {
                "id": it.id,
                "sale_id": it.sale_id,
                "produto_id": it.produto_id,
                "produto_nome": it.descricao_avulsa or prod_map.get(it.produto_id),
                "batch_id": it.batch_id,
                "quantidade": it.quantidade,
                "preco_unitario": it.preco_unitario,
                "custo_unitario": it.custo_unitario if include_cost else None,
                "desconto_item": it.desconto_item,
                "cancelado": it.cancelado,
                "motivo_cancelamento": it.motivo_cancelamento,
            }
            for it in sale.items
        ],
        "pagamentos": [
            {
                "id": pay.id,
                "sale_id": pay.sale_id,
                "forma": pay.forma,
                "valor": pay.valor,
                "parcelas": pay.parcelas,
            }
            for pay in sale.payments
        ],
    }


def create_sale(
    db: Session,
    payload: SaleCreateRequest,
    user: User,
    *,
    allow_auto_open_session: bool = False,
    from_offline_sync: bool = False,
) -> dict[str, Any]:
    """Registra venda no caixa com preço controlado pelo servidor, promoção presa ao lote FEFO, pagamento validado e auditoria."""
    from app.services.payroll_service import assert_period_open
    from app.services.settings_service import get_or_create_store_settings

    clean_client_id = payload.client_sale_id.strip() if payload.client_sale_id and payload.client_sale_id.strip() else None
    include_cost = user_has_permission(user, "VISUALIZAR_CUSTO")
    is_manager_op = user_has_permission(user, "GESTAO_OPERACAO")
    if clean_client_id:
        existing = db.query(Sale).filter(Sale.client_sale_id == clean_client_id).first()
        if existing is not None:
            existing_sess = db.query(CashSession).filter(CashSession.id == existing.sessao_id).first()
            if not is_manager_op and (existing_sess is None or existing_sess.operador != user.username):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Identificador de venda (client_sale_id) já utilizado em outra sessão.",
                )
            return serialize_sale(db, existing, include_cost=include_cost)

    try:
        session = get_open_session(db, sessao_id=payload.sessao_id)
    except HTTPException:
        if not allow_auto_open_session:
            raise
        session = open_cash_session(db, operador=user.username, valor_inicial=0.0, user=user)

    if not is_manager_op and session.operador != user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"A sessão de caixa aberta (#{session.id}) pertence a outro operador. Apenas o titular ou gerência pode registrar vendas nela.",
        )

    now = datetime.now()
    sale_dt = now
    revisao_pendente = False
    revisao_motivos: list[str] = []

    if payload.data_offline is not None:
        if not from_offline_sync:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="O campo data_offline é permitido exclusivamente na sincronização de vendas offline.",
            )
        raw_dt = payload.data_offline.replace(tzinfo=None)
        if raw_dt > now + timedelta(minutes=5):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A data offline da venda não pode estar no futuro.",
            )
        if raw_dt < session.abertura - timedelta(minutes=5):
            revisao_pendente = True
            revisao_motivos.append(
                f"Data offline ({raw_dt.strftime('%d/%m/%Y %H:%M')}) anterior à abertura do caixa atual; registrada na competência corrente."
            )
            sale_dt = now
        else:
            sale_dt = raw_dt

    try:
        assert_period_open(db, sale_dt.date(), "registro de venda")
    except HTTPException:
        if from_offline_sync and sale_dt.date() != now.date():
            # Só realoca para a competência corrente se a competência corrente estiver ABERTA
            assert_period_open(db, now.date(), "registro de venda offline")
            revisao_pendente = True
            revisao_motivos.append(
                f"Competência original ({sale_dt.strftime('%m/%Y')}) já fechada; venda offline aceita na competência corrente para revisão contábil."
            )
            sale_dt = now
        else:
            raise

    store_cfg = get_or_create_store_settings(db)
    margem_padrao_fator = max(0.05, min(0.95, 1.0 - (float(store_cfg.margem_padrao_pct or 35.0) / 100.0)))

    # 1. Pré-valida itens, aplica preço REAL do servidor por lote FEFO (1 linha por lote consumido)
    #    Ignora/bloqueia qualquer manipulação manual de preco_unitario pelo operador
    planned_lines: list[dict[str, Any]] = []
    reserved_by_batch: dict[int, float] = {}
    reserved_non_batch: dict[int, float] = {}
    subtotal = 0.0
    bruto_total = 0.0
    max_item_discount_pct = 0.0
    any_below_cost = False
    can_manage_discount = user_has_permission(user, "DESCONTO_ACIMA_LIMITE")

    for item_in in payload.itens:
        is_avulso = item_in.produto_id is None
        if is_avulso:
            if not item_in.descricao_avulsa or item_in.preco_unitario is None or item_in.preco_unitario <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Para produto diverso, informe descricao_avulsa e preco_unitario > 0.",
                )
            product = _get_or_create_diverso_product(db)
            preco_unit = round(float(item_in.preco_unitario), 2)
            desc_avulsa = item_in.descricao_avulsa.strip()
            ncm_av = None
            if item_in.ncm_avulso and str(item_in.ncm_avulso).strip():
                from app.validators import is_valid_ncm, only_digits as _only_digits

                if not is_valid_ncm(item_in.ncm_avulso):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"NCM inválido ('{item_in.ncm_avulso}') no item avulso '{desc_avulsa}'. Informe 8 dígitos válidos.",
                    )
                ncm_av = _only_digits(item_in.ncm_avulso)
            fg_av = item_in.fiscal_group_id_avulso
            if fg_av is not None:
                from app.models.settings import FiscalGroup

                if db.query(FiscalGroup).filter(FiscalGroup.id == fg_av).first() is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Grupo fiscal #{fg_av} não encontrado para item avulso.",
                    )
            can_view_cost = user_has_permission(user, "VISUALIZAR_CUSTO")
            if item_in.custo_unitario_avulso is not None and not can_view_cost:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Seu perfil não tem permissão para informar custo unitário avulso.",
                )
            custo_est = (
                round(float(item_in.custo_unitario_avulso), 4)
                if item_in.custo_unitario_avulso is not None
                else round(preco_unit * margem_padrao_fator, 4)
            )
            bruto_item = round(preco_unit * item_in.quantidade, 2)
            if item_in.desconto_item > bruto_item:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Desconto do item '{desc_avulsa}' excede o valor do item.",
                )
            if bruto_item > 0 and item_in.desconto_item > 0:
                max_item_discount_pct = max(max_item_discount_pct, (item_in.desconto_item / bruto_item) * 100.0)
            liquido_item = round(bruto_item - item_in.desconto_item, 2)
            bruto_total = round(bruto_total + bruto_item, 2)
            subtotal = round(subtotal + liquido_item, 2)
            planned_lines.append(
                {
                    "product": product,
                    "batch_id": None,
                    "quantidade": float(item_in.quantidade),
                    "preco_unitario": preco_unit,
                    "custo_unitario": custo_est,
                    "desconto_item": round(float(item_in.desconto_item), 2),
                    "descricao_avulsa": desc_avulsa,
                    "ncm_avulso": ncm_av,
                    "fiscal_group_id_avulso": fg_av,
                    "skip_stock": True,
                }
            )
            continue

        product = db.query(Product).filter(Product.id == item_in.produto_id).first()
        if product is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Produto ID {item_in.produto_id} não encontrado.",
            )
        if product.status == "INATIVO":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Produto '{product.nome}' está inativo e não pode ser vendido.",
            )

        skip_stock = product.codigo_interno == "__DIVERSO__"
        desc_avulsa = item_in.descricao_avulsa.strip() if item_in.descricao_avulsa else None
        ncm_av_branch: str | None = None
        fg_av_branch: int | None = None

        if skip_stock:
            if item_in.preco_unitario is None or item_in.preco_unitario <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Informe preco_unitario > 0 para Produto Diverso.",
                )
            if item_in.ncm_avulso is not None and str(item_in.ncm_avulso).strip():
                from app.validators import is_valid_ncm as _is_valid_ncm, only_digits as _only_digits

                if not _is_valid_ncm(item_in.ncm_avulso):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="NCM do item avulso inválido: informe 8 dígitos numéricos.",
                    )
                ncm_av_branch = _only_digits(item_in.ncm_avulso)
            if item_in.fiscal_group_id_avulso is not None:
                from app.models.settings import FiscalGroup

                if db.query(FiscalGroup).filter(FiscalGroup.id == item_in.fiscal_group_id_avulso).first() is None:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Grupo fiscal #{item_in.fiscal_group_id_avulso} não encontrado para item avulso.",
                    )
                fg_av_branch = item_in.fiscal_group_id_avulso
            preco_unit = round(float(item_in.preco_unitario), 2)
            can_view_cost = user_has_permission(user, "VISUALIZAR_CUSTO")
            if item_in.custo_unitario_avulso is not None and not can_view_cost:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Seu perfil não tem permissão para informar custo unitário avulso.",
                )
            custo_est = (
                round(float(item_in.custo_unitario_avulso), 4)
                if item_in.custo_unitario_avulso is not None
                else round(preco_unit * margem_padrao_fator, 4)
            )
            lot_allocs = [
                {
                    "batch_id": None,
                    "quantidade": float(item_in.quantidade),
                    "preco_unitario": preco_unit,
                    "custo_unitario": custo_est,
                    "promocao_lote": False,
                }
            ]
        else:
            lot_allocs = plan_fefo_lot_pricing(
                db,
                product,
                float(item_in.quantidade),
                reserved_by_batch=reserved_by_batch,
                reserved_non_batch=reserved_non_batch,
            )
            # Bloqueia manipulação manual de preco_unitario pelo operador/API
            if item_in.preco_unitario is not None:
                sent_p = round(float(item_in.preco_unitario), 2)
                allowed_prices = {round(a["preco_unitario"], 2) for a in lot_allocs} | {round(product.preco_venda, 2)}
                eff_p, _ = get_effective_price(product)
                allowed_prices.add(round(eff_p, 2))
                if not any(abs(sent_p - ap) <= 0.02 for ap in allowed_prices):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=(
                            f"Alteração manual de preço unitário não é permitida para '{product.nome}' "
                            f"(enviado R$ {sent_p:.2f}, preço oficial R$ {lot_allocs[0]['preco_unitario']:.2f}). "
                            "Aplique desconto com autorização do gerente."
                        ),
                    )

        total_bruto_produto = round(sum(round(a["preco_unitario"] * a["quantidade"], 2) for a in lot_allocs), 2)
        if item_in.desconto_item > total_bruto_produto + 0.01:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Desconto do item '{desc_avulsa or product.nome}' excede o valor do item.",
            )
        if total_bruto_produto > 0 and item_in.desconto_item > 0:
            max_item_discount_pct = max(max_item_discount_pct, (item_in.desconto_item / total_bruto_produto) * 100.0)

        # Rateia desconto do item proporcionalmente entre os lotes alocados (sem vazar promoção de um lote ao outro!)
        desc_restante = round(float(item_in.desconto_item), 2)
        for idx_l, alloc in enumerate(lot_allocs):
            bruto_lote = round(alloc["preco_unitario"] * alloc["quantidade"], 2)
            if desc_restante <= 0 or total_bruto_produto <= 0:
                desc_lote = 0.0
            elif idx_l == len(lot_allocs) - 1:
                desc_lote = min(desc_restante, bruto_lote)
            else:
                desc_lote = min(round(item_in.desconto_item * (bruto_lote / total_bruto_produto), 2), desc_restante, bruto_lote)
            desc_restante = round(desc_restante - desc_lote, 2)

            liquido_lote = round(bruto_lote - desc_lote, 2)
            unit_liq = (liquido_lote / alloc["quantidade"]) if alloc["quantidade"] > 0 else 0.0
            if alloc["custo_unitario"] > 0 and unit_liq + 0.005 < alloc["custo_unitario"]:
                any_below_cost = True

            bruto_total = round(bruto_total + bruto_lote, 2)
            subtotal = round(subtotal + liquido_lote, 2)
            planned_lines.append(
                {
                    "product": product,
                    "batch_id": alloc["batch_id"],
                    "quantidade": alloc["quantidade"],
                    "preco_unitario": alloc["preco_unitario"],
                    "custo_unitario": alloc["custo_unitario"],
                    "desconto_item": round(desc_lote, 2),
                    "descricao_avulsa": desc_avulsa,
                    "ncm_avulso": ncm_av_branch,
                    "fiscal_group_id_avulso": fg_av_branch,
                    "skip_stock": skip_stock,
                    "promocao_lote": alloc.get("promocao_lote", False),
                }
            )

    total = round(subtotal * (1.0 - payload.desconto_geral_pct / 100.0), 2)
    effective_total_discount_pct = (
        round(((bruto_total - total) / bruto_total) * 100.0, 4) if bruto_total > 0 else 0.0
    )

    # 2. Valida autorização pontual do gerente para QUALQUER desconto (> 0) quando aplicado por OPERADOR
    item_discounts_count = sum(1 for item_in in payload.itens if item_in.desconto_item > 0)
    general_discount_count = 1 if payload.desconto_geral_pct > 0 else 0
    total_discounts_count = item_discounts_count + general_discount_count
    has_any_discount = total_discounts_count > 0 or (bruto_total - total) > 0.009

    authorized_by: str | None = None
    auth_methods: list[str] = []
    if has_any_discount and not can_manage_discount:
        if payload.manager_auth_tokens:
            grants = consume_manager_auth_tokens(
                db,
                requester=user,
                permission="DESCONTO_ACIMA_LIMITE",
                tokens=payload.manager_auth_tokens,
                required_count=max(1, total_discounts_count),
            )
            authorized_by = grants[-1].manager_username
            auth_methods = sorted({g.metodo for g in grants})
        elif total_discounts_count <= 1 and (
            (payload.manager_card_code and payload.manager_card_code.strip())
            or (payload.manager_username and payload.manager_password)
        ):
            authorized_by = verify_permission(
                db,
                user,
                "DESCONTO_ACIMA_LIMITE",
                payload.manager_username,
                payload.manager_password,
                payload.manager_card_code,
                manager_pin=payload.manager_pin,
            )
            auth_methods = ["CARTAO" if (payload.manager_card_code and payload.manager_card_code.strip()) else "SENHA"]
        elif total_discounts_count > 1:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Cada desconto exige uma autorização individual do gerente (uso único). "
                    f"Esta venda possui {total_discounts_count} descontos."
                ),
            )
        else:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Desconto exige autorização do gerente (login e senha ou cartão do gerente).",
            )

    # 3. Valida pagamentos divididos (lista fechada)
    for pay in payload.pagamentos:
        f_up = (pay.forma or "").strip().upper()
        if f_up == "FIADO":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Venda no FIADO está desabilitada. Utilize PIX, DINHEIRO, DEBITO, CREDITO ou VALE.",
            )
        if f_up not in ALLOWED_PAYMENT_FORMS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Forma de pagamento inválida: '{pay.forma}'. Permitidas: DINHEIRO, PIX, DEBITO, CREDITO, VALE.",
            )

    total_pago = round(sum(p.valor for p in payload.pagamentos), 2)
    if total_pago + 0.01 < total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Pagamento insuficiente. Total: R$ {total:.2f}, recebido: R$ {total_pago:.2f}.",
        )
    troco = round(total_pago - total, 2)
    total_dinheiro = round(sum(p.valor for p in payload.pagamentos if p.forma.upper() == "DINHEIRO"), 2)
    if troco > 0.01 and total_dinheiro + 0.01 < troco:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Troco (R$ {troco:.2f}) excede o valor pago em DINHEIRO (R$ {total_dinheiro:.2f}). "
                f"Total da venda: R$ {total:.2f}, recebido: R$ {total_pago:.2f}."
            ),
        )

    if payload.customer_id is not None:
        cust = db.query(Customer).filter(Customer.id == payload.customer_id, Customer.ativo.is_(True)).first()
        if cust is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cliente ativo não encontrado.")

    # 4. Cria venda, executa baixa FEFO por lote e persiste um SaleItem por lote consumido
    sale = Sale(
        sessao_id=session.id,
        customer_id=payload.customer_id,
        data=sale_dt,
        subtotal=subtotal,
        desconto_geral_pct=payload.desconto_geral_pct,
        total=total,
        status=SaleStatus.CONCLUIDA.value,
        client_sale_id=clean_client_id,
        revisao_pendente=revisao_pendente,
        revisao_motivo=" ".join(revisao_motivos)[:255] if revisao_motivos else None,
    )
    db.add(sale)
    db.flush()

    # Agrupa quantidade total por produto para consumir FEFO em ordem e gravar cada lote como SaleItem próprio
    consumed_products: set[int] = set()
    from app.models.product import Batch, BatchStatus

    for line in planned_lines:
        product = line["product"]
        qty = line["quantidade"]
        batch_id = line["batch_id"]
        custo_unit = line["custo_unitario"]

        if not line["skip_stock"]:
            if batch_id is not None:
                batch = db.query(Batch).filter(Batch.id == batch_id).first()
                if batch is None or batch.quantidade + 1e-6 < qty:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Saldo do lote alterado durante a venda de '{product.nome}'. Tente novamente.",
                    )
                batch.quantidade = round(batch.quantidade - qty, 4)
                if batch.quantidade <= 1e-9:
                    batch.quantidade = 0.0
                    batch.status = BatchStatus.ESGOTADO.value
                    if batch.promocao_ativa:
                        batch.promocao_ativa = False
                        batch.data_fim_promocao = datetime.now()
                product.estoque_atual = round(max(0.0, product.estoque_atual - qty), 4)
                db.add(
                    StockMovement(
                        produto_id=product.id,
                        batch_id=batch.id,
                        tipo=StockMovementType.SAIDA_VENDA.value,
                        quantidade=round(qty, 4),
                        custo_unitario=custo_unit,
                        motivo=f"Venda #{sale.id} (FEFO)",
                        referencia=f"VENDA-{sale.id}",
                        data=sale_dt,
                    )
                )
                consumed_products.add(product.id)
            else:
                consume_stock_fefo(
                    db,
                    product,
                    qty,
                    referencia=f"VENDA-{sale.id}",
                    motivo=f"Venda #{sale.id}",
                )

        db.add(
            SaleItem(
                sale_id=sale.id,
                produto_id=product.id,
                descricao_avulsa=line["descricao_avulsa"],
                ncm_avulso=line.get("ncm_avulso"),
                fiscal_group_id_avulso=line.get("fiscal_group_id_avulso"),
                batch_id=batch_id,
                quantidade=qty,
                preco_unitario=line["preco_unitario"],
                custo_unitario=custo_unit,
                desconto_item=line["desconto_item"],
                cancelado=False,
            )
        )

    for pid in consumed_products:
        prod_obj = db.query(Product).filter(Product.id == pid).first()
        if prod_obj is not None:
            sync_product_promo_price(db, prod_obj)

    for pay in payload.pagamentos:
        db.add(
            SalePayment(
                sale_id=sale.id,
                forma=pay.forma.upper(),
                valor=round(pay.valor, 2),
                parcelas=pay.parcelas,
            )
        )

    if has_any_discount:
        itens_com_desconto = []
        itens_resumo = []
        for line in planned_lines:
            product = line["product"]
            nome_item = line["descricao_avulsa"] or product.nome
            if nome_item not in itens_resumo:
                itens_resumo.append(nome_item)
            if line["desconto_item"] > 0:
                bruto_item = round(line["preco_unitario"] * line["quantidade"], 2)
                pct_item = round((line["desconto_item"] / bruto_item) * 100.0, 2) if bruto_item > 0 else 0.0
                itens_com_desconto.append(
                    {
                        "produto_id": product.id,
                        "produto_nome": nome_item,
                        "quantidade": line["quantidade"],
                        "valor_bruto": bruto_item,
                        "desconto_valor": round(line["desconto_item"], 2),
                        "desconto_pct": pct_item,
                    }
                )
        log_audit(
            db,
            acao="DESCONTO_ACIMA_LIMITE",
            detalhes={
                "sale_id": sale.id,
                "subtotal": bruto_total,
                "subtotal_apos_itens": subtotal,
                "desconto_geral_pct": payload.desconto_geral_pct,
                "desconto_geral_valor": round(max(subtotal - total, 0.0), 2),
                "max_desconto_item_pct": round(max_item_discount_pct, 2),
                "itens_com_desconto": itens_com_desconto,
                "itens_resumo": itens_resumo[:5],
                "total": total,
                "qtd_descontos": total_discounts_count,
                "metodos_autorizacao": auth_methods,
                "abaixo_do_custo": any_below_cost,
            },
            user_id=user.id,
            username=user.username,
            autorizado_por=authorized_by,
        )

    db.commit()
    db.refresh(sale)
    return serialize_sale(db, sale, include_cost=include_cost)


def _restore_item_fefo_batches(
    db: Session,
    sale: Sale,
    item: SaleItem,
    product: Product,
    *,
    referencia: str,
    motivo: str,
) -> None:
    """Estorna exatamente os lotes consumidos na venda (suporta 1 item por lote e legado multi-lote)."""
    # Novo padrão: 1 SaleItem por lote consumido -> estorna direto no lote do item
    if item.batch_id is not None:
        restore_stock_return(
            db,
            product,
            item.quantidade,
            batch_id=item.batch_id,
            custo_unitario=item.custo_unitario,
            referencia=referencia,
            motivo=motivo,
        )
        return

    sale_movs = (
        db.query(StockMovement)
        .filter(
            StockMovement.referencia == f"VENDA-{sale.id}",
            StockMovement.produto_id == item.produto_id,
            StockMovement.tipo == StockMovementType.SAIDA_VENDA.value,
        )
        .order_by(StockMovement.id.asc())
        .all()
    )
    if len(sale_movs) > 1:
        restante = round(float(item.quantidade), 4)
        for mov in sale_movs:
            if restante <= 1e-9:
                break
            devolver = min(round(float(mov.quantidade), 4), restante)
            restore_stock_return(
                db,
                product,
                devolver,
                batch_id=mov.batch_id,
                custo_unitario=mov.custo_unitario or item.custo_unitario,
                referencia=referencia,
                motivo=motivo,
            )
            restante = round(restante - devolver, 4)
        if restante > 1e-9:
            restore_stock_return(
                db,
                product,
                restante,
                batch_id=item.batch_id,
                custo_unitario=item.custo_unitario,
                referencia=referencia,
                motivo=motivo,
            )
        return

    restore_stock_return(
        db,
        product,
        item.quantidade,
        batch_id=item.batch_id,
        custo_unitario=item.custo_unitario,
        referencia=referencia,
        motivo=motivo,
    )


def _assert_can_cancel_sale(db: Session, sale: Sale, user: User, *, allow_fiscal_role: bool = False) -> None:
    """Valida trava de período contábil e restrição de sessão aberta para operador."""
    from app.services.payroll_service import assert_period_open

    assert_period_open(
        db,
        sale.data.date(),
        "cancelamento retroativo de venda (registre estorno/devolução na competência corrente)",
    )
    has_elevated = user_has_permission(user, "GESTAO_OPERACAO") or (
        allow_fiscal_role and user_has_permission(user, "NOTAS_FISCAIS")
    )
    if not has_elevated:
        sess = db.query(CashSession).filter(CashSession.id == sale.sessao_id).first()
        if (
            sess is None
            or sess.status != CashSessionStatus.ABERTO.value
            or sess.operador != user.username
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Operador só pode cancelar vendas da sua própria sessão de caixa aberta atual. Solicite ao gerente.",
            )


def cancel_sale(
    db: Session,
    sale_id: int,
    *,
    motivo: str,
    user: User,
    autorizado_por: str | None = None,
    skip_fiscal_check: bool = False,
) -> dict[str, Any]:
    """Cancela venda integral com motivo obrigatório, trava de período/sessão/fiscal, estorno FEFO e AuditLog."""
    if not motivo or len(motivo.strip()) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Motivo do cancelamento é obrigatório (mínimo 5 caracteres).",
        )
    sale = db.query(Sale).filter(Sale.id == sale_id).first()
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Venda não encontrada.")
    if sale.status == SaleStatus.CANCELADA.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Venda já está cancelada.")
    _assert_can_cancel_sale(db, sale, user, allow_fiscal_role=skip_fiscal_check)

    if not skip_fiscal_check:
        from app.models.fiscal import FiscalDocStatus, FiscalDocument

        auth_doc = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.sale_id == sale.id,
                FiscalDocument.status == FiscalDocStatus.AUTORIZADO.value,
            )
            .first()
        )
        if auth_doc is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Esta venda possui documento fiscal autorizado (#{auth_doc.numero}/{auth_doc.serie}). "
                    "Cancele pela tela de Notas Fiscais para estornar venda e NFC-e/NF-e juntos."
                ),
            )

    # Trava atômica condicional contra race condition de duplo cancelamento/estorno
    updated_sale = (
        db.query(Sale)
        .filter(Sale.id == sale.id, Sale.status != SaleStatus.CANCELADA.value)
        .update(
            {"status": SaleStatus.CANCELADA.value, "motivo_cancelamento": motivo.strip()},
            synchronize_session=False,
        )
    )
    if updated_sale != 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Venda já está cancelada.")
    sale.status = SaleStatus.CANCELADA.value
    sale.motivo_cancelamento = motivo.strip()

    itens_cancelados = []
    for item in sale.items:
        if not item.cancelado:
            product = db.query(Product).filter(Product.id == item.produto_id).first()
            if product is not None and product.codigo_interno != "__DIVERSO__":
                _restore_item_fefo_batches(
                    db,
                    sale,
                    item,
                    product,
                    referencia=f"CANCEL-VENDA-{sale.id}",
                    motivo=f"Cancelamento venda #{sale.id}: {motivo.strip()}",
                )
            valor_item = round(item.preco_unitario * item.quantidade - item.desconto_item, 2)
            itens_cancelados.append(
                {
                    "produto_id": item.produto_id,
                    "produto_nome": item.descricao_avulsa or (product.nome if product else f"Produto #{item.produto_id}"),
                    "quantidade": item.quantidade,
                    "valor": valor_item,
                }
            )
            item.cancelado = True
            item.motivo_cancelamento = motivo.strip()

    # Cancela fiado vinculado à venda se ainda em aberto
    for rec in db.query(CreditReceivable).filter(CreditReceivable.sale_id == sale.id).all():
        if rec.status in (ReceivableStatus.ABERTO.value, ReceivableStatus.PARCIAL.value):
            rec.status = ReceivableStatus.CANCELADO.value

    log_audit(
        db,
        acao="CANCELAR_VENDA",
        detalhes={
            "sale_id": sale.id,
            "total": sale.total,
            "itens": itens_cancelados,
            "motivo": motivo.strip(),
        },
        user_id=user.id,
        username=user.username,
        autorizado_por=autorizado_por,
    )
    db.commit()
    db.refresh(sale)
    return serialize_sale(db, sale, include_cost=user_has_permission(user, "VISUALIZAR_CUSTO"))


def cancel_sale_item(
    db: Session,
    sale_id: int,
    item_id: int,
    *,
    motivo: str,
    user: User,
    autorizado_por: str | None = None,
) -> dict[str, Any]:
    """Cancela um item específico da venda com motivo obrigatório, trava de período/sessão/fiscal e estorno."""
    if not motivo or len(motivo.strip()) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Motivo do cancelamento é obrigatório (mínimo 5 caracteres).",
        )
    sale = db.query(Sale).filter(Sale.id == sale_id).first()
    if sale is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Venda não encontrada.")
    if sale.status == SaleStatus.CANCELADA.value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Venda já foi cancelada integralmente.")
    _assert_can_cancel_sale(db, sale, user)

    from app.models.fiscal import FiscalDocStatus, FiscalDocument

    auth_doc = (
        db.query(FiscalDocument)
        .filter(
            FiscalDocument.sale_id == sale.id,
            FiscalDocument.status == FiscalDocStatus.AUTORIZADO.value,
        )
        .first()
    )
    if auth_doc is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Não é permitido cancelar item isolado de venda com documento fiscal autorizado (#{auth_doc.numero}/{auth_doc.serie}). "
                "Realize o cancelamento integral da nota fiscal."
            ),
        )

    item = next((i for i in sale.items if i.id == item_id), None)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item não encontrado nesta venda.")
    if item.cancelado:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Item já está cancelado.")

    # Trava atômica condicional contra duplo estorno de item
    updated_item = (
        db.query(SaleItem)
        .filter(SaleItem.id == item.id, SaleItem.cancelado.is_(False))
        .update({"cancelado": True, "motivo_cancelamento": motivo.strip()}, synchronize_session=False)
    )
    if updated_item != 1:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Item já está cancelado.")
    item.cancelado = True
    item.motivo_cancelamento = motivo.strip()

    product = db.query(Product).filter(Product.id == item.produto_id).first()
    if product is not None and product.codigo_interno != "__DIVERSO__":
        _restore_item_fefo_batches(
            db,
            sale,
            item,
            product,
            referencia=f"CANCEL-ITEM-{item.id}",
            motivo=f"Cancelamento item #{item.id} da venda #{sale.id}: {motivo.strip()}",
        )

    # Recalcula subtotal, total e ajusta SalePayment proporcionalmente ao novo total (evita distorção no caixa/Livro Caixa)
    old_total = float(sale.total or 0.0)
    active_items = [i for i in sale.items if not i.cancelado]
    if not active_items:
        sale.subtotal = 0.0
        sale.total = 0.0
        sale.status = SaleStatus.CANCELADA.value
        sale.motivo_cancelamento = f"Todos os itens cancelados ({motivo.strip()})"
        for pay in sale.payments:
            pay.valor = 0.0
    else:
        sale.subtotal = round(sum(i.preco_unitario * i.quantidade - i.desconto_item for i in active_items), 2)
        sale.total = round(sale.subtotal * (1.0 - sale.desconto_geral_pct / 100.0), 2)
        if old_total > 0 and sale.payments:
            ratio = max(0.0, sale.total / old_total)
            total_pago_orig = sum(float(p.valor or 0.0) for p in sale.payments)
            troco_orig = max(0.0, round(total_pago_orig - old_total, 2))
            troco_rem = troco_orig
            net_pays: list[tuple[SalePayment, float]] = []
            for p in sale.payments:
                v = float(p.valor or 0.0)
                if p.forma.upper() == "DINHEIRO" and troco_rem > 0:
                    abat = min(v, troco_rem)
                    v = round(v - abat, 2)
                    troco_rem = round(troco_rem - abat, 2)
                net_pays.append((p, v))
            restante_target = sale.total
            for idx_p, (p, net_v) in enumerate(net_pays):
                if idx_p == len(net_pays) - 1:
                    p.valor = round(max(0.0, restante_target), 2)
                else:
                    novo_v = round(net_v * ratio, 2)
                    p.valor = novo_v
                    restante_target = round(restante_target - novo_v, 2)

    valor_item_cancelado = round(item.preco_unitario * item.quantidade - item.desconto_item, 2)
    nome_item_cancelado = item.descricao_avulsa or (product.nome if product else f"Produto #{item.produto_id}")
    log_audit(
        db,
        acao="CANCELAR_ITEM",
        detalhes={
            "sale_id": sale.id,
            "item_id": item.id,
            "produto_id": item.produto_id,
            "produto_nome": nome_item_cancelado,
            "quantidade": item.quantidade,
            "preco_unitario": item.preco_unitario,
            "valor_item": valor_item_cancelado,
            "novo_total_venda": sale.total,
            "motivo": motivo.strip(),
        },
        user_id=user.id,
        username=user.username,
        autorizado_por=autorizado_por,
    )
    db.commit()
    db.refresh(sale)
    return serialize_sale(db, sale, include_cost=user_has_permission(user, "VISUALIZAR_CUSTO"))


def register_cash_movement(
    db: Session,
    *,
    tipo: CashMovementType,
    valor: float,
    motivo: str,
    user: User,
    sessao_id: int | None = None,
    autorizado_por: str | None = None,
) -> CashMovement:
    """Registra sangria ou suprimento no caixa aberto com motivo obrigatório."""
    from app.services.payroll_service import assert_period_open

    assert_period_open(db, date.today(), f"registro de {tipo.value.lower()} no caixa")
    if not motivo or len(motivo.strip()) < 3:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Motivo é obrigatório.")
    session = get_open_session(db, sessao_id=sessao_id)
    if not user_has_permission(user, "GESTAO_OPERACAO") and session.operador != user.username:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"A sessão de caixa aberta (#{session.id}) pertence a outro operador. Apenas o titular ou gerência pode movimentá-la.",
        )
    if tipo == CashMovementType.SANGRIA:
        saldo_fisico, _, _, _ = compute_session_physical_cash(db, session)
        if round(valor, 2) > saldo_fisico + 0.01:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Sangria de R$ {valor:.2f} excede o dinheiro físico disponível no caixa "
                    f"(saldo disponível: R$ {max(0.0, saldo_fisico):.2f})."
                ),
            )
    movement = CashMovement(
        sessao_id=session.id,
        tipo=tipo.value,
        valor=round(valor, 2),
        motivo=motivo.strip(),
        operador=user.username,
        data=datetime.now(),
    )
    db.add(movement)
    db.flush()
    log_audit(
        db,
        acao=tipo.value,
        detalhes={
            "sessao_id": session.id,
            "movement_id": movement.id,
            "valor": movement.valor,
            "motivo": movement.motivo,
        },
        user_id=user.id,
        username=user.username,
        autorizado_por=autorizado_por,
    )
    db.commit()
    db.refresh(movement)
    return movement


def get_daily_cash_report(db: Session, target_date: date | None = None) -> dict[str, Any]:
    """Gera relatório diário do caixa agrupado por forma de pagamento."""
    dia = target_date or date.today()
    inicio = datetime.combine(dia, time.min)
    fim = datetime.combine(dia, time.max)

    sales = db.query(Sale).filter(Sale.data >= inicio, Sale.data <= fim).all()
    concluded = [s for s in sales if s.status == SaleStatus.CONCLUIDA.value]
    canceled = [s for s in sales if s.status == SaleStatus.CANCELADA.value]

    por_forma: dict[str, dict[str, Any]] = {}
    for sale in concluded:
        total_pago = sum(p.valor for p in sale.payments)
        troco_restante = max(0.0, round(total_pago - sale.total, 2))
        for pay in sale.payments:
            forma = pay.forma.upper()
            val = pay.valor
            if forma == "DINHEIRO" and troco_restante > 0:
                abatido = min(val, troco_restante)
                val = round(val - abatido, 2)
                troco_restante = round(troco_restante - abatido, 2)
            if forma not in por_forma:
                por_forma[forma] = {"forma": forma, "quantidade": 0, "total": 0.0}
            por_forma[forma]["quantidade"] += 1
            por_forma[forma]["total"] = round(por_forma[forma]["total"] + val, 2)

    movements = db.query(CashMovement).filter(CashMovement.data >= inicio, CashMovement.data <= fim).all()
    total_sangrias = round(sum(m.valor for m in movements if m.tipo == CashMovementType.SANGRIA.value), 2)
    total_suprimentos = round(sum(m.valor for m in movements if m.tipo == CashMovementType.SUPRIMENTO.value), 2)

    sessions = db.query(CashSession).filter(CashSession.abertura >= inicio, CashSession.abertura <= fim).all()

    return {
        "data": dia.isoformat(),
        "total_vendas": round(sum(s.total for s in concluded), 2),
        "quantidade_vendas": len(concluded),
        "ticket_medio": round(sum(s.total for s in concluded) / len(concluded), 2) if concluded else 0.0,
        "vendas_canceladas": len(canceled),
        "total_cancelado": round(sum(s.total for s in canceled), 2),
        "total_sangrias": total_sangrias,
        "total_suprimentos": total_suprimentos,
        "por_forma_pagamento": list(por_forma.values()),
        "por_forma_mapa": {k: v["total"] for k, v in por_forma.items()},
        "sessoes": [
            {
                "id": s.id,
                "operador": s.operador,
                "status": s.status,
                "abertura": s.abertura.isoformat(),
                "fechamento": s.fechamento.isoformat() if s.fechamento else None,
                "valor_inicial": s.valor_inicial,
                "valor_contado": s.valor_contado,
                "valor_esperado": s.valor_esperado,
                "diferenca": s.diferenca,
            }
            for s in sessions
        ],
    }


def get_registers_panel(db: Session, target_date: date | None = None) -> dict[str, Any]:
    """Painel consolidado de Caixas e Operadores (Relatório 2 #5 — controle para loja pequena e grande)."""
    dia = target_date or date.today()
    inicio = datetime.combine(dia, time.min)
    fim = datetime.combine(dia, time.max)

    sessions = (
        db.query(CashSession)
        .filter(
            (CashSession.status == CashSessionStatus.ABERTO.value)
            | ((CashSession.abertura >= inicio) & (CashSession.abertura <= fim))
        )
        .order_by(CashSession.status.asc(), CashSession.abertura.desc())
        .all()
    )

    caixas: list[dict[str, Any]] = []
    por_operador: dict[str, dict[str, Any]] = {}
    total_vendido_dia = 0.0
    total_cancelado_dia = 0.0
    total_quebra_dia = 0.0
    abertos = 0
    fechados = 0

    for s in sessions:
        sales = db.query(Sale).filter(Sale.sessao_id == s.id).all()
        concluded = [v for v in sales if v.status == SaleStatus.CONCLUIDA.value]
        canceled = [v for v in sales if v.status == SaleStatus.CANCELADA.value]
        movs = db.query(CashMovement).filter(CashMovement.sessao_id == s.id).all()

        v_vendido = round(sum(v.total for v in concluded), 2)
        v_cancelado = round(sum(v.total for v in canceled), 2)
        v_sangrias = round(sum(m.valor for m in movs if m.tipo == CashMovementType.SANGRIA.value), 2)
        v_suprimentos = round(sum(m.valor for m in movs if m.tipo == CashMovementType.SUPRIMENTO.value), 2)
        v_quebra = round(float(s.diferenca or 0.0), 2)

        if s.status == CashSessionStatus.ABERTO.value:
            abertos += 1
        else:
            fechados += 1
            total_quebra_dia = round(total_quebra_dia + v_quebra, 2)

        total_vendido_dia = round(total_vendido_dia + v_vendido, 2)
        total_cancelado_dia = round(total_cancelado_dia + v_cancelado, 2)

        caixas.append({
            "sessao_id": s.id,
            "operador": s.operador,
            "status": s.status,
            "abertura": s.abertura.isoformat(),
            "fechamento": s.fechamento.isoformat() if s.fechamento else None,
            "valor_inicial": round(s.valor_inicial, 2),
            "vendas_qtd": len(concluded),
            "vendas_total": v_vendido,
            "cancelamentos_qtd": len(canceled),
            "cancelamentos_total": v_cancelado,
            "sangrias": v_sangrias,
            "suprimentos": v_suprimentos,
            "valor_esperado": round(s.valor_esperado, 2) if s.valor_esperado is not None else None,
            "valor_contado": round(s.valor_contado, 2) if s.valor_contado is not None else None,
            "quebra_caixa": v_quebra if s.status == CashSessionStatus.FECHADO.value else None,
        })

        op = por_operador.setdefault(
            s.operador,
            {
                "operador": s.operador,
                "sessoes": 0,
                "vendas_qtd": 0,
                "vendas_total": 0.0,
                "cancelamentos_qtd": 0,
                "quebra_acumulada": 0.0,
            },
        )
        op["sessoes"] += 1
        op["vendas_qtd"] += len(concluded)
        op["vendas_total"] = round(op["vendas_total"] + v_vendido, 2)
        op["cancelamentos_qtd"] += len(canceled)
        if s.status == CashSessionStatus.FECHADO.value:
            op["quebra_acumulada"] = round(op["quebra_acumulada"] + v_quebra, 2)

    return {
        "data": dia.isoformat(),
        "resumo": {
            "caixas_abertos": abertos,
            "caixas_fechados": fechados,
            "total_vendido": total_vendido_dia,
            "total_cancelado": total_cancelado_dia,
            "quebra_liquida_dia": total_quebra_dia,
        },
        "caixas": caixas,
        "por_operador": sorted(por_operador.values(), key=lambda x: -x["vendas_total"]),
    }


def _check_ean13_digit(digits: str) -> tuple[bool, int, int]:
    """Valida dígito verificador EAN-13 (módulo 10)."""
    soma = sum(int(digits[i]) * (1 if i % 2 == 0 else 3) for i in range(12))
    esperado = (10 - (soma % 10)) % 10
    lido = int(digits[12])
    return esperado == lido, esperado, lido


def parse_scale_barcode(db: Session, codigo: str) -> dict[str, Any] | None:
    """Interpreta etiqueta de balança padrão brasileiro (EAN-13 começando com '2') com validação de dígito verificador e estoque.

    Formatos suportados (13 dígitos):
    - 2 + CCCCC (5 dígitos código balança) + PPPPP (5 dígitos peso em gramas ou preço em centavos) + D
    - 2 + CCCC (4 dígitos código) + 0 + PPPPP (5 dígitos peso em gramas) + D
    - 2 + CCCCCC (6 dígitos código) + PPPPP (5 dígitos) + D
    Prefixo '21' opcionalmente indica valor em reais (centavos); demais prefixos '20'/'2' indicam peso em gramas (g -> kg).
    """
    digits = "".join(ch for ch in (codigo or "") if ch.isdigit())
    if len(digits) != 13 or not digits.startswith("2"):
        return None

    digito_ok, dig_esperado, dig_lido = _check_ean13_digit(digits)
    if not digito_ok:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Etiqueta de balança inválida: dígito verificador EAN-13 incorreto "
                f"(esperado {dig_esperado}, lido {dig_lido}). Passe a etiqueta novamente ou confira o código."
            ),
        )

    # Tenta localizar o produto por codigo_balanca ou codigo_interno usando fatias comuns (prefixos 20/21 e 2+PLU)
    candidates: list[tuple[str, str]] = [
        (digits[2:7], digits[7:12]),  # 20/21 + 5 PLU + 5 valor/peso + 1 DV
        (digits[2:6], digits[7:12]),  # 20/21 + 4 PLU + 1 pad + 5 valor/peso + 1 DV
        (digits[1:7], digits[7:12]),  # 2 + 6 + 5 + 1
        (digits[1:6], digits[7:12]),  # 2 + 5 + 1 + 5 + 1 (padrão Toledo/Filizola)
        (digits[1:5], digits[7:12]),  # 2 + 4 + 2 + 5 + 1
        (digits[1:6], digits[6:11]),  # 2 + 5 + 5 + 2
        (digits[1:5], digits[6:11]),  # 2 + 4 + 1 + 5 + 2
    ]

    products = (
        db.query(Product)
        .filter(
            Product.status == ProductStatus.ATIVO.value,
            (Product.codigo_balanca.is_not(None)) | (Product.vendido_por_peso.is_(True)) | (Product.unidade == "KG"),
        )
        .all()
    )
    by_code: dict[str, Product] = {}
    for p in products:
        for raw_c in (p.codigo_balanca, p.codigo_interno):
            if raw_c:
                c_digits = "".join(ch for ch in str(raw_c) if ch.isdigit())
                if c_digits:
                    by_code[c_digits] = p
                    by_code[c_digits.lstrip("0") or "0"] = p

    for code_slice, val_slice in candidates:
        prod = by_code.get(code_slice) or by_code.get(code_slice.lstrip("0") or "0")
        if prod is None:
            continue
        preco_efetivo, promo_ativa = get_effective_price(prod)
        raw_val = int(val_slice)
        if raw_val <= 0:
            continue
        # Prefixo 21 = etiqueta por preço total (centavos); caso contrário peso em gramas (kg = g / 1000)
        if digits.startswith("21"):
            if preco_efetivo <= 0:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Etiqueta por preço (prefixo 21) recusada: '{prod.nome}' está sem preço de venda configurado.",
                )
            valor_etiqueta = round(raw_val / 100.0, 2)
            peso_kg = round(valor_etiqueta / preco_efetivo, 3)
            modo = "PRECO"
        else:
            peso_kg = round(raw_val / 1000.0, 3)
            valor_etiqueta = round(peso_kg * preco_efetivo, 2)
            modo = "PESO"
        if peso_kg <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Etiqueta de balança inválida: peso calculado igual a zero.",
            )
        estoque_disp = get_sellable_stock(prod)
        if peso_kg > estoque_disp + 1e-6:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Etiqueta de balança recusada: peso lido ({peso_kg:.3f} kg) excede o estoque disponível "
                    f"de '{prod.nome}' ({estoque_disp:.3f} kg). Confira se a etiqueta foi impressa corretamente."
                ),
            )
        return {
            "etiqueta_balanca": True,
            "codigo_lido": digits,
            "modo": modo,
            "produto_id": prod.id,
            "nome": prod.nome,
            "unidade": prod.unidade,
            "preco_venda": prod.preco_venda,
            "preco_efetivo": preco_efetivo,
            "promocao_ativa": promo_ativa,
            "quantidade_kg": peso_kg,
            "valor_calculado": valor_etiqueta,
            "estoque_atual": estoque_disp,
        }
    return None


def sync_offline_sales(db: Session, payload: Any, user: User) -> dict[str, Any]:
    """Sincroniza lote de vendas feitas offline no Caixa com idempotência total por client_sale_id."""
    resultados: list[dict[str, Any]] = []
    sincronizadas = 0
    ja_sincronizadas = 0
    com_erro = 0
    valor_sincronizado = 0.0

    is_manager_op = user_has_permission(user, "GESTAO_OPERACAO")
    for venda_in in payload.vendas:
        cid = venda_in.client_sale_id.strip() if venda_in.client_sale_id and venda_in.client_sale_id.strip() else None
        if cid:
            existing = db.query(Sale).filter(Sale.client_sale_id == cid).first()
            if existing is not None:
                existing_sess = db.query(CashSession).filter(CashSession.id == existing.sessao_id).first()
                if not is_manager_op and (existing_sess is None or existing_sess.operador != user.username):
                    com_erro += 1
                    resultados.append(
                        {
                            "client_sale_id": cid,
                            "status": "ERRO",
                            "sale_id": None,
                            "total": 0.0,
                            "erro": "Identificador de venda já utilizado em outra sessão.",
                        }
                    )
                    continue
                ja_sincronizadas += 1
                resultados.append(
                    {
                        "client_sale_id": cid,
                        "status": "JA_SINCRONIZADA",
                        "sale_id": existing.id,
                        "total": existing.total,
                        "erro": None,
                    }
                )
                continue

        try:
            created = create_sale(
                db,
                venda_in,
                user,
                allow_auto_open_session=bool(payload.abrir_caixa_se_fechado),
                from_offline_sync=True,
            )
            sincronizadas += 1
            valor_sincronizado = round(valor_sincronizado + float(created.get("total", 0.0)), 2)
            resultados.append(
                {
                    "client_sale_id": cid,
                    "status": "SINCRONIZADA",
                    "sale_id": created["id"],
                    "total": created["total"],
                    "erro": None,
                }
            )
        except HTTPException as exc:
            db.rollback()
            com_erro += 1
            resultados.append(
                {
                    "client_sale_id": cid,
                    "status": "ERRO",
                    "sale_id": None,
                    "total": None,
                    "erro": str(exc.detail),
                }
            )
        except Exception as exc:
            db.rollback()
            com_erro += 1
            resultados.append(
                {
                    "client_sale_id": cid,
                    "status": "ERRO",
                    "sale_id": None,
                    "total": None,
                    "erro": str(exc),
                }
            )

    if sincronizadas > 0:
        log_audit(
            db,
            acao="SINCRONIZACAO_OFFLINE",
            detalhes={
                "sincronizadas": sincronizadas,
                "ja_sincronizadas": ja_sincronizadas,
                "com_erro": com_erro,
                "valor_total": valor_sincronizado,
            },
            user_id=user.id,
            username=user.username,
        )
        db.commit()

    return {
        "total_recebidas": len(payload.vendas),
        "sincronizadas": sincronizadas,
        "ja_sincronizadas": ja_sincronizadas,
        "com_erro": com_erro,
        "resultados": resultados,
    }
