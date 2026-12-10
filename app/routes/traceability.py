"""Rota de Rastreabilidade dos 25 Pontos (Seção 11)."""

from __future__ import annotations

from fastapi import APIRouter

from app.services.traceability_service import get_traceability_matrix

router = APIRouter(tags=["Rastreabilidade (Seção 11)"])


@router.get("/rastreabilidade")
def rastreabilidade():
    return get_traceability_matrix()
