"""Rotas de Validade, Promoções Automáticas e Descarte (Seção 4)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.config import IS_PRODUCTION
from app.database import get_db
from app.models.user import User
from app.schemas.expiry import CheckExpiryResponse, DiscardBatchRequest, ExpiryAlertOut
from app.services.expiry_service import (
    apply_batch_promotion,
    check_expiry,
    confirm_batch_discard,
    deactivate_batch_promotion,
    get_expiry_alerts,
    get_expiry_summary,
)

router = APIRouter(prefix="/validade", tags=["Validade & Promoções (FEFO)"])


class ApplyPromoRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    preco_promocional: float = Field(..., gt=0, le=1e9)


@router.get("/resumo")
@require_permission("GESTAO_OPERACAO")
def validade_resumo(
    janela_dias: int | None = Query(default=None, ge=1, le=180),
    data_referencia: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_expiry_summary(db, janela_dias=janela_dias, referencia_data=data_referencia)


@router.post("/lotes/{batch_id}/promocao")
@require_permission("GERENCIAR_PRODUTOS")
def validade_aplicar_promocao(
    batch_id: int,
    payload: ApplyPromoRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return apply_batch_promotion(
        db,
        batch_id,
        preco_promocional=payload.preco_promocional,
        user_id=current_user.id,
        username=current_user.username,
    )


@router.delete("/lotes/{batch_id}/promocao")
@require_permission("GERENCIAR_PRODUTOS")
def validade_encerrar_promocao(
    batch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return deactivate_batch_promotion(
        db,
        batch_id,
        user_id=current_user.id,
        username=current_user.username,
    )


@router.get("/alertas", response_model=list[ExpiryAlertOut])
@require_permission("GESTAO_OPERACAO")
def validade_alertas(
    data_referencia: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_expiry_alerts(db, referencia_data=data_referencia, auto_check=False)


@router.post("/verificar", response_model=CheckExpiryResponse)
@require_permission("GESTAO_OPERACAO")
def validade_verificar(
    data_referencia: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ref = date.today() if IS_PRODUCTION else data_referencia
    return check_expiry(db, referencia_data=ref)


@router.post("/lotes/{batch_id}/descartar")
@require_permission("DESCARTE_LOTE")
def validade_descartar_lote(
    batch_id: int,
    payload: DiscardBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return confirm_batch_discard(
        db,
        batch_id,
        motivo=payload.motivo,
        quantidade=payload.quantidade,
        user_id=current_user.id,
        username=current_user.username,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )
