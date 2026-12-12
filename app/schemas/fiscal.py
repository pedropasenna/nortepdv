"""Schemas Pydantic do Módulo Fiscal (Seção 8)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class FiscalEmitRequest(BaseModel):
    sale_id: int
    cpf_cnpj: str | None = Field(default=None, max_length=20)
    modelo: str = Field(default="65", description="'65'/nfce ou '55'/nfe")
    contingencia_offline: bool = False


class FiscalCancelRequest(BaseModel):
    fiscal_id: int | None = None
    ref: str | None = None
    justificativa: str = Field(..., min_length=15, max_length=255)
    cancelar_venda: bool = True


class FiscalInutilizarRequest(BaseModel):
    modelo: str = Field(default="65")
    serie: int = Field(default=1, ge=1)
    numero_inicial: int = Field(..., ge=1)
    numero_final: int = Field(..., ge=1)
    justificativa: str = Field(..., min_length=15, max_length=255)
    confirmar_salto: bool = False


class FiscalDocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sale_id: int | None
    ref: str
    modelo: str
    numero: int
    numero_inicial: int | None = None
    serie: int
    chave_acesso: str | None
    cpf_cnpj: str | None
    status: str
    modo: str
    protocolo: str | None
    xml_path: str | None
    danfe_path: str | None
    justificativa_cancelamento: str | None
    motivo_recusa: str | None = None
    tp_emis: str = "1"
    prazo_contingencia: datetime | None = None
    cfop_operacao: str | None = None
    venda_cancelada_junto: bool | None = None
    erro_cancelamento_venda: str | None = None
    criado_em: datetime
