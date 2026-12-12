"""Schemas Pydantic de Produtos, Lotes, Ajuste e Kardex (Seção 3)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.auth import ManagerAuthFields


class BatchCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    codigo_lote: str = Field(..., min_length=1, max_length=80)
    quantidade: float = Field(..., gt=0, le=1e9)
    data_validade: date
    custo_unitario: float = Field(..., ge=0, le=1e9)


class BatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    produto_id: int
    codigo_lote: str
    quantidade: float
    data_validade: date
    custo_unitario: float | None = None
    preco_promocional: float | None
    promocao_ativa: bool
    status: str
    data_inicio_promocao: datetime | None
    data_fim_promocao: datetime | None


class ProductCreate(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str = Field(..., min_length=1, max_length=200)
    ean: str | None = Field(default=None, max_length=32)
    codigo_interno: str | None = Field(default=None, max_length=50)
    ncm: str | None = Field(default=None, max_length=20)
    cest: str | None = Field(default=None, max_length=12)
    origem: str = Field(default="0", max_length=2)
    ibs_cbs_cst: str | None = Field(default=None, max_length=10)
    c_class_trib: str | None = Field(default=None, max_length=20)
    custo_atual: float = Field(default=0.0, ge=0, le=1e9)
    preco_venda: float = Field(..., ge=0, le=1e9)
    preco_promocional: float | None = Field(default=None, gt=0, le=1e9)
    fator_piso: float = Field(default=0.7, gt=0, le=2.0)
    categoria: str = Field(default="Geral", max_length=100)
    unidade: str = Field(default="UN", max_length=20)
    estoque_minimo: float = Field(default=0.0, ge=0, le=1e9)
    estoque_atual: float = Field(default=0.0, ge=0, le=1e9)
    tipo_produto: Literal["CONSUMO_IMEDIATO", "PREPARO"] = "CONSUMO_IMEDIATO"
    status: Literal["ATIVO", "PENDENTE_REVISAO", "INATIVO"] = "ATIVO"
    fiscal_group_id: int | None = None
    vendido_por_peso: bool = False
    codigo_balanca: str | None = Field(default=None, max_length=10)
    data_validade_inicial: date | None = None
    codigo_lote_inicial: str | None = None
    confirmar_abaixo_custo: bool = False
    motivo_preco: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _validate_promo_price(self):
        if self.preco_promocional is not None and self.preco_promocional >= self.preco_venda:
            raise ValueError("Preço promocional deve ser menor que o preço de venda normal.")
        return self


class ProductUpdate(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    nome: str | None = Field(default=None, min_length=1, max_length=200)
    ean: str | None = Field(default=None, max_length=32)
    codigo_interno: str | None = Field(default=None, max_length=50)
    ncm: str | None = Field(default=None, max_length=20)
    cest: str | None = Field(default=None, max_length=12)
    origem: str | None = Field(default=None, max_length=2)
    ibs_cbs_cst: str | None = Field(default=None, max_length=10)
    c_class_trib: str | None = Field(default=None, max_length=20)
    custo_atual: float | None = Field(default=None, ge=0, le=1e9)
    preco_venda: float | None = Field(default=None, ge=0, le=1e9)
    preco_promocional: float | None = Field(default=None, gt=0, le=1e9)
    fator_piso: float | None = Field(default=None, gt=0, le=2.0)
    categoria: str | None = Field(default=None, max_length=100)
    unidade: str | None = Field(default=None, max_length=20)
    estoque_minimo: float | None = Field(default=None, ge=0, le=1e9)
    tipo_produto: Literal["CONSUMO_IMEDIATO", "PREPARO"] | None = None
    status: Literal["ATIVO", "PENDENTE_REVISAO", "INATIVO"] | None = None
    fiscal_group_id: int | None = None
    vendido_por_peso: bool | None = None
    codigo_balanca: str | None = Field(default=None, max_length=10)
    confirmar_abaixo_custo: bool = False
    motivo_preco: str | None = Field(default=None, max_length=255)
    forcar_ajuste_custo: bool = False
    motivo_ajuste_custo: str | None = Field(default=None, max_length=255)


class ProductFiscalUpdate(BaseModel):
    """Permite ao Contador (e Gerente/Admin) editar exclusivamente campos fiscais do produto (sem preço/custo/estoque)."""

    model_config = ConfigDict(allow_inf_nan=False)

    ncm: str | None = Field(default=None, max_length=20)
    cest: str | None = Field(default=None, max_length=12)
    origem: str | None = Field(default=None, max_length=2)
    fiscal_group_id: int | None = None
    ibs_cbs_cst: str | None = Field(default=None, max_length=10)
    c_class_trib: str | None = Field(default=None, max_length=20)


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nome: str
    ean: str | None
    codigo_interno: str | None
    ncm: str | None
    cest: str | None = None
    origem: str = "0"
    ibs_cbs_cst: str | None = None
    c_class_trib: str | None = None
    custo_atual: float | None
    preco_venda: float
    preco_promocional: float | None
    preco_efetivo: float = 0.0
    fator_piso: float
    margem: float | None
    markup: float | None = None
    categoria: str
    unidade: str
    estoque_minimo: float
    estoque_atual: float
    estoque_disponivel: float = 0.0
    estoque_vencido: float = 0.0
    tipo_produto: str
    status: str
    fiscal_group_id: int | None = None
    vendido_por_peso: bool = False
    codigo_balanca: str | None = None
    batches: list[BatchOut] = []


class StockAdjustmentRequest(ManagerAuthFields):
    model_config = ConfigDict(allow_inf_nan=False)

    quantidade: float = Field(..., ge=-1e9, le=1e9, description="Delta positivo (entrada) ou negativo (saída)")
    motivo: str = Field(..., min_length=3, max_length=255)
    batch_id: int | None = None
    custo_unitario: float | None = Field(default=None, ge=0, le=1e9)


class KardexEntryOut(BaseModel):
    id: int
    data: datetime
    tipo: str
    batch_id: int | None
    quantidade: float
    delta: float
    custo_unitario: float
    motivo: str | None
    referencia: str | None
    saldo_anterior: float
    saldo_acumulado: float


class KardexResponse(BaseModel):
    produto_id: int
    produto_nome: str
    estoque_atual: float
    movimentacoes: list[KardexEntryOut]


class PriceLookupOut(BaseModel):
    id: int
    nome: str
    ean: str | None
    codigo_interno: str | None
    preco_venda: float
    preco_promocional: float | None
    preco_efetivo: float
    promocao_ativa: bool
    estoque_atual: float
    unidade: str
    categoria: str
    vendido_por_peso: bool = False
    codigo_balanca: str | None = None
