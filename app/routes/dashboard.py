"""Rotas do Painel Gerencial com Gráficos e Busca Global (Ctrl+K)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.database import get_db
from app.models.user import User
from app.services.dashboard_service import get_dashboard_data, global_search

router = APIRouter(tags=["Painel Gerencial & Busca Global"])


@router.get("/painel")
@require_permission("GESTAO_OPERACAO")
def get_painel(
    periodo: str = Query(default="30d", description="7d | 30d | 90d | mes | ano"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    data = get_dashboard_data(db, periodo=periodo)
    if not user_has_permission(current_user, "FINANCEIRO"):
        if isinstance(data.get("kpis"), dict):
            data["kpis"]["lucro_liquido_dre_mes"] = None
            data["kpis"]["receita_dre_mes"] = None
        if isinstance(data.get("projecao_mes"), dict):
            data["projecao_mes"]["lucro_liquido_dre_atual"] = None
        if isinstance(data.get("alertas_rapidos"), dict):
            data["alertas_rapidos"]["contas_vencidas"] = 0
        data["dre_mes"] = None
    if not user_has_permission(current_user, "TRIBUTACAO"):
        data["rbt12"] = None
    return data


@router.get("/busca-global")
@require_permission("ACESSAR_GESTAO")
def get_busca_global(
    q: str = Query(default="", description="Termo de busca para Ctrl+K"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    res = global_search(db, q=q)
    if not user_has_permission(current_user, "GESTAO_OPERACAO"):
        res["clientes"] = []
    if not user_has_permission(current_user, "CONSULTAR_PRODUTO"):
        res["produtos"] = []
    if not user_has_permission(current_user, "FINANCEIRO"):
        res["fornecedores"] = []
    return res
