"""Rotas de Validade, Promoções Automáticas e Descarte (Seção 4)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.schemas.expiry import CheckExpiryResponse, DiscardBatchRequest, ExpiryAlertOut
from app.services.expiry_service import check_expiry, confirm_batch_discard, get_expiry_alerts

router = APIRouter(prefix="/validade", tags=["Validade & Promoções (FEFO)"])


@router.get("/alertas", response_model=list[ExpiryAlertOut])
def validade_alertas(
    data_referencia: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_expiry_alerts(db, referencia_data=data_referencia, auto_check=True)


@router.post("/verificar", response_model=CheckExpiryResponse)
def validade_verificar(
    data_referencia: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return check_expiry(db, referencia_data=data_referencia)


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
        user_id=current_user.id,
        username=current_user.username,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )
