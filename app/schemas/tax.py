"""Schemas Pydantic do Motor de Impostos (Seção 7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class TaxCalculateRequest(BaseModel):
    regime: Literal["MEI", "SIMPLES", "PRESUMIDO", "REAL"]
    receita_mes: float = Field(..., ge=0)
    faturamento_12m: float = Field(default=0.0, ge=0)
    anexo: Literal["I", "II", "III", "IV", "V"] = "I"
    atividade: Literal["COMERCIO", "INDUSTRIA", "SERVICOS", "COMERCIO_SERVICOS"] = "COMERCIO"
    despesas_dedutiveis: float = Field(default=0.0, ge=0)
    creditos_pis_cofins: float = Field(default=0.0, ge=0)


class TaxCompareRequest(BaseModel):
    receita_mes: float = Field(..., ge=0)
    faturamento_12m: float = Field(..., ge=0)
    anexo: Literal["I", "II", "III", "IV", "V"] = "I"
    atividade: Literal["COMERCIO", "INDUSTRIA", "SERVICOS", "COMERCIO_SERVICOS"] = "COMERCIO"
    despesas_dedutiveis: float = Field(default=0.0, ge=0)
    creditos_pis_cofins: float = Field(default=0.0, ge=0)
