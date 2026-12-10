"""Rotas do Painel Gerencial com Gráficos e Busca Global (Ctrl+K)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.services.dashboard_service import get_dashboard_data, global_search

router = APIRouter(tags=["Painel Gerencial & Busca Global"])


@router.get("/painel")
@require_permission("ACESSAR_GESTAO")
def get_painel(
    periodo: str = Query(default="30d", description="7d | 30d | 90d | mes | ano"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_dashboard_data(db, periodo=periodo)


@router.get("/busca-global")
@require_permission("ACESSAR_GESTAO")
def get_busca_global(
    q: str = Query(default="", description="Termo de busca para Ctrl+K"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return global_search(db, q=q)
