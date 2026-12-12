"""Modelos ORM do Módulo Financeiro: Fornecedores, Despesas e Contas a Pagar (Seção 5)."""

from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class PayableStatus(str, enum.Enum):
    ABERTO = "ABERTO"
    PARCIAL = "PARCIAL"
    PAGO = "PAGO"
    VENCIDO = "VENCIDO"
    CANCELADO = "CANCELADO"


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    cnpj: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    nome: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    contato: Mapped[str | None] = mapped_column(String(150), nullable=True)
    prazo_pagamento: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    expenses: Mapped[list["Expense"]] = relationship("Expense", back_populates="supplier")


class Expense(Base):
    __tablename__ = "expenses"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    descricao: Mapped[str] = mapped_column(String(255), nullable=False)
    categoria: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    valor: Mapped[float] = mapped_column(Float, nullable=False)
    data_vencimento: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    data_pagamento: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    fornecedor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("suppliers.id"), nullable=True, index=True)
    recorrente: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    periodicidade: Mapped[str | None] = mapped_column(String(30), nullable=True)

    supplier: Mapped["Supplier | None"] = relationship("Supplier", back_populates="expenses")
    payables: Mapped[list["Payable"]] = relationship("Payable", back_populates="expense", cascade="all, delete-orphan")


class Payable(Base):
    __tablename__ = "payables"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    expense_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("expenses.id"), nullable=True, index=True)
    fornecedor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("suppliers.id"), nullable=True, index=True)
    numero_documento: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    valor_original: Mapped[float] = mapped_column(Float, nullable=False)
    valor_pago: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_vencimento: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    data_pagamento: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=PayableStatus.ABERTO.value, index=True)

    expense: Mapped["Expense | None"] = relationship("Expense", back_populates="payables")
    payments: Mapped[list["PayablePayment"]] = relationship(
        "PayablePayment", back_populates="payable", cascade="all, delete-orphan"
    )


class PayablePayment(Base):
    """Registro individual de cada baixa (parcial ou integral) de uma conta a pagar."""

    __tablename__ = "payable_payments"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    payable_id: Mapped[int] = mapped_column(Integer, ForeignKey("payables.id"), nullable=False, index=True)
    valor_pago: Mapped[float] = mapped_column(Float, nullable=False)
    data_pagamento: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    payable: Mapped["Payable"] = relationship("Payable", back_populates="payments")
