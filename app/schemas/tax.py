"""Schemas Pydantic do Motor de Impostos (Seção 7)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TaxCalculateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    regime: Literal["MEI", "SIMPLES", "PRESUMIDO", "REAL"]
    receita_mes: float = Field(..., ge=0, le=1e11)
    faturamento_12m: float = Field(default=0.0, ge=0, le=1e12)
    anexo: Literal["I", "II", "III", "IV", "V"] = "I"
    atividade: Literal["COMERCIO", "INDUSTRIA", "SERVICOS", "COMERCIO_SERVICOS"] = "COMERCIO"
    despesas_dedutiveis: float = Field(default=0.0, ge=0, le=1e11)
    creditos_pis_cofins: float = Field(default=0.0, ge=0, le=1e11)
    base_compras_creditaveis: float | None = Field(default=None, ge=0, le=1e11)
    ano: int | None = Field(default=None, ge=2024, le=2035)


class TaxCompareRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    receita_mes: float = Field(..., ge=0, le=1e11)
    faturamento_12m: float = Field(..., ge=0, le=1e12)
    anexo: Literal["I", "II", "III", "IV", "V"] = "I"
    atividade: Literal["COMERCIO", "INDUSTRIA", "SERVICOS", "COMERCIO_SERVICOS"] = "COMERCIO"
    despesas_dedutiveis: float = Field(default=0.0, ge=0, le=1e11)
    creditos_pis_cofins: float = Field(default=0.0, ge=0, le=1e11)
    base_compras_creditaveis: float | None = Field(default=None, ge=0, le=1e11)
    folha_mensal: float | None = Field(default=None, ge=0, le=1e11)
    aliquota_icms_liquida_pct: float = Field(default=6.0, ge=0, le=25)
    pct_monofasico_zero: float | None = Field(default=None, ge=0, le=100)
    pct_st: float | None = Field(default=None, ge=0, le=100)
    ano: int | None = Field(default=None, ge=2024, le=2035)
