"""Schemas Pydantic de Validade e Promoções (Seção 4)."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.auth import ManagerAuthFields


class ExpiryAlertOut(BaseModel):
    batch_id: int
    produto_id: int
    produto_nome: str
    tipo_produto: str
    codigo_lote: str
    quantidade: float
    data_validade: date
    dias_restantes: int
    status: str
    custo_unitario: float
    preco_venda: float
    preco_promocional: float | None
    promocao_ativa: bool
    acao_sugerida: str  # "PROMOCAO" ou "DESCARTE"


class CheckExpiryResponse(BaseModel):
    data_referencia: date
    promocoes_ativadas: int
    promocoes_encerradas: int
    marcados_descarte: int
    esgotados: int
    alertas: list[ExpiryAlertOut]


class DiscardBatchRequest(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    motivo: str = Field(default="Descarte por proximidade/vencimento de validade", min_length=3, max_length=255)
    quantidade: float | None = Field(default=None, gt=0, le=1e9)
