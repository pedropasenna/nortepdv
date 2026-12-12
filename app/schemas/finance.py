"""Schemas Pydantic do Módulo Financeiro (Seção 5)."""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class SupplierCreate(BaseModel):
    cnpj: str = Field(..., min_length=11, max_length=20)
    nome: str = Field(..., min_length=2, max_length=200)
    contato: str | None = Field(default=None, max_length=150)
    prazo_pagamento: int = Field(default=30, ge=0, le=365)


class SupplierUpdate(BaseModel):
    nome: str | None = Field(default=None, min_length=2, max_length=200)
    contato: str | None = Field(default=None, max_length=150)
    prazo_pagamento: int | None = Field(default=None, ge=0, le=365)


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    cnpj: str
    nome: str
    contato: str | None
    prazo_pagamento: int
    criado_em: datetime


class ExpenseCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    descricao: str = Field(..., min_length=2, max_length=255)
    categoria: str = Field(..., min_length=2, max_length=100)
    valor: float = Field(..., gt=0, le=1e9)
    data_vencimento: date
    data_pagamento: date | None = None
    fornecedor_id: int | None = None
    recorrente: bool = False
    periodicidade: str | None = Field(default=None, max_length=30)
    gerar_conta_pagar: bool = True
    numero_documento: str | None = None


class ExpenseUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    descricao: str | None = Field(default=None, min_length=2, max_length=255)
    categoria: str | None = Field(default=None, min_length=2, max_length=100)
    valor: float | None = Field(default=None, gt=0, le=1e9)
    data_vencimento: date | None = None
    data_pagamento: date | None = None
    fornecedor_id: int | None = None
    recorrente: bool | None = None
    periodicidade: str | None = None


class ExpenseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    descricao: str
    categoria: str
    valor: float
    data_vencimento: date
    data_pagamento: date | None
    fornecedor_id: int | None
    recorrente: bool
    periodicidade: str | None


class PayableCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    expense_id: int | None = None
    fornecedor_id: int | None = None
    numero_documento: str = Field(..., min_length=1, max_length=80)
    valor_original: float = Field(..., gt=0, le=1e9)
    data_vencimento: date


class PayablePayRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    valor_pago: float | None = Field(default=None, gt=0, le=1e9)
    data_pagamento: date | None = None


class PayableOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    expense_id: int | None
    fornecedor_id: int | None
    numero_documento: str
    valor_original: float
    valor_pago: float
    data_vencimento: date
    data_pagamento: date | None
    status: str
