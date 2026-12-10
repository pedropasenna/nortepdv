"""Rotas do Motor de Impostos (Seção 7)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.schemas.tax import TaxCalculateRequest, TaxCompareRequest
from app.services.tax_service import TaxCalculator

router = APIRouter(prefix="/impostos", tags=["Motor de Impostos"])
calculator = TaxCalculator()


@router.post("/calcular")
@require_permission("ACESSAR_GESTAO")
def calcular_imposto(
    payload: TaxCalculateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        if payload.regime == "MEI":
            return calculator.calcular_mei(receita_mes=payload.receita_mes, atividade=payload.atividade)
        if payload.regime == "SIMPLES":
            return calculator.calcular_simples(
                faturamento_12m=payload.faturamento_12m,
                anexo=payload.anexo,
                receita_mes=payload.receita_mes,
            )
        if payload.regime == "PRESUMIDO":
            return calculator.calcular_presumido(receita_mes=payload.receita_mes, atividade=payload.atividade)
        if payload.regime == "REAL":
            return calculator.calcular_real(
                receita_mes=payload.receita_mes,
                despesas_dedutiveis=payload.despesas_dedutiveis,
                creditos_pis_cofins=payload.creditos_pis_cofins,
            )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Regime tributário inválido.")


@router.post("/comparar")
@require_permission("ACESSAR_GESTAO")
def comparar_regimes(
    payload: TaxCompareRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return calculator.comparar_regimes(
        receita_mes=payload.receita_mes,
        faturamento_12m=payload.faturamento_12m,
        anexo=payload.anexo,
        atividade=payload.atividade,
        despesas_dedutiveis=payload.despesas_dedutiveis,
        creditos_pis_cofins=payload.creditos_pis_cofins,
    )
