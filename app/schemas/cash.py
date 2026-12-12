"""Schemas Pydantic do Módulo de Caixa / Balcão (Seção 2)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.auth import ManagerAuthFields

ALLOWED_PAYMENT_FORMS = {"DINHEIRO", "PIX", "DEBITO", "CREDITO", "VALE"}


class OpenCashRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    valor_inicial: float = Field(..., ge=0, le=1e9)
    operador: str | None = None


class CloseCashRequest(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    valor_contado: float = Field(..., ge=0, le=1e9)
    sessao_id: int | None = None
    confirmar_diferenca: bool = False


class CashSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    operador: str
    abertura: datetime
    fechamento: datetime | None
    valor_inicial: float
    valor_contado: float | None
    valor_esperado: float | None
    diferenca: float | None
    status: str


class CloseCashResponse(CashSessionOut):
    vendas_dinheiro: float | None = None
    total_suprimentos: float | None = None
    total_sangrias: float | None = None
    total_vendas: float | None = None
    quantidade_vendas: int
    por_forma_pagamento: dict[str, float]
    fechamento_cego: bool = False


class SaleItemIn(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    produto_id: int | None = None
    descricao_avulsa: str | None = Field(default=None, max_length=200)
    ncm_avulso: str | None = Field(default=None, max_length=20)
    fiscal_group_id_avulso: int | None = None
    custo_unitario_avulso: float | None = Field(default=None, ge=0, le=1e9)
    quantidade: float = Field(..., gt=0, le=1e6)
    preco_unitario: float | None = Field(default=None, ge=0, le=1e9)
    desconto_item: float = Field(default=0.0, ge=0, le=1e9)


class SalePaymentIn(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    forma: str = Field(..., min_length=1, max_length=30)
    valor: float = Field(..., gt=0, le=1e9)
    parcelas: int = Field(default=1, ge=1, le=24)

    @field_validator("forma")
    @classmethod
    def validate_forma(cls, v: str) -> str:
        clean = (v or "").strip().upper()
        if clean == "FIADO":
            raise ValueError("Venda no FIADO está desabilitada. Utilize PIX, DINHEIRO, DEBITO, CREDITO ou VALE.")
        if clean not in ALLOWED_PAYMENT_FORMS:
            raise ValueError(
                f"Forma de pagamento inválida ('{v}'). Permitidas: {', '.join(sorted(ALLOWED_PAYMENT_FORMS))}."
            )
        return clean


class SaleCreateRequest(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    sessao_id: int | None = None
    customer_id: int | None = None
    client_sale_id: str | None = Field(default=None, max_length=80)
    data_offline: datetime | None = None
    itens: list[SaleItemIn] = Field(..., min_length=1)
    desconto_geral_pct: float = Field(default=0.0, ge=0, le=100)
    pagamentos: list[SalePaymentIn] = Field(..., min_length=1)


class SaleItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sale_id: int
    produto_id: int
    produto_nome: str | None = None
    batch_id: int | None
    quantidade: float
    preco_unitario: float
    custo_unitario: float | None = None
    desconto_item: float
    cancelado: bool
    motivo_cancelamento: str | None


class SalePaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sale_id: int
    forma: str
    valor: float
    parcelas: int


class SaleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sessao_id: int
    customer_id: int | None = None
    customer_nome: str | None = None
    data: datetime
    subtotal: float
    desconto_geral_pct: float
    desconto_total: float = 0.0
    total: float
    troco: float = 0.0
    status: str
    motivo_cancelamento: str | None
    client_sale_id: str | None = None
    revisao_pendente: bool = False
    revisao_motivo: str | None = None
    itens: list[SaleItemOut] = []
    pagamentos: list[SalePaymentOut] = []


class OfflineSyncBatchRequest(BaseModel):
    vendas: list[SaleCreateRequest] = Field(..., min_length=1, max_length=200)
    abrir_caixa_se_fechado: bool = True


class OfflineSyncItemResult(BaseModel):
    client_sale_id: str | None = None
    status: str  # SINCRONIZADA | JA_SINCRONIZADA | ERRO
    sale_id: int | None = None
    total: float | None = None
    erro: str | None = None


class OfflineSyncBatchResponse(BaseModel):
    total_recebidas: int
    sincronizadas: int
    ja_sincronizadas: int
    com_erro: int
    resultados: list[OfflineSyncItemResult]


class CancelReasonRequest(ManagerAuthFields):
    motivo: str = Field(..., min_length=5, max_length=255)


class CartCancelItemIn(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    produto_id: int | None = None
    produto_nome: str = Field(..., min_length=1, max_length=200)
    quantidade: float = Field(default=1.0, gt=0, le=1e6)
    valor: float = Field(default=0.0, ge=0, le=1e9)


class CartCancelAuditRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    tipo: str = Field(default="ITEM", pattern="^(ITEM|CARRINHO)$")
    motivo: str = Field(..., min_length=3, max_length=255)
    produto_id: int | None = None
    produto_nome: str | None = Field(default=None, max_length=200)
    quantidade: float | None = Field(default=None, gt=0, le=1e6)
    valor: float | None = Field(default=None, ge=0, le=1e9)
    itens: list[CartCancelItemIn] = Field(default_factory=list)


class CashMovementRequest(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    valor: float = Field(..., gt=0, le=1e9)
    motivo: str = Field(..., min_length=3, max_length=255)
    sessao_id: int | None = None


class CashMovementOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sessao_id: int
    tipo: str
    valor: float
    motivo: str
    operador: str
    data: datetime
