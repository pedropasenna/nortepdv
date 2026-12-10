"""Modelos ORM de Clientes e Fiado (Crediário de Loja)."""

from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class ReceivableStatus(str, enum.Enum):
    ABERTO = "ABERTO"
    PARCIAL = "PARCIAL"
    PAGO = "PAGO"
    CANCELADO = "CANCELADO"


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    nome: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    cpf_cnpj: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    telefone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    email: Mapped[str | None] = mapped_column(String(120), nullable=True)
    endereco: Mapped[str | None] = mapped_column(String(255), nullable=True)
    limite_credito: Mapped[float] = mapped_column(Float, nullable=False, default=500.0)
    prazo_dias: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    observacoes: Mapped[str | None] = mapped_column(String(400), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    receivables: Mapped[list["CreditReceivable"]] = relationship(
        "CreditReceivable", back_populates="customer", cascade="all, delete-orphan"
    )
    payments: Mapped[list["CreditPayment"]] = relationship(
        "CreditPayment", back_populates="customer", cascade="all, delete-orphan"
    )


class CreditReceivable(Base):
    """Lançamento de fiado vinculado a uma venda ou registro manual."""

    __tablename__ = "credit_receivables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("customers.id"), nullable=False, index=True)
    sale_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("sales.id"), nullable=True, index=True)
    descricao: Mapped[str] = mapped_column(String(255), nullable=False)
    valor_original: Mapped[float] = mapped_column(Float, nullable=False)
    valor_pago: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_emissao: Mapped[date] = mapped_column(Date, nullable=False, default=date.today)
    data_vencimento: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ReceivableStatus.ABERTO.value, index=True
    )
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    customer: Mapped["Customer"] = relationship("Customer", back_populates="receivables")
    payments: Mapped[list["CreditPayment"]] = relationship(
        "CreditPayment", back_populates="receivable", cascade="all, delete-orphan"
    )


class CreditPayment(Base):
    """Pagamento (total ou parcial) recebido de um fiado — entra automaticamente no Livro Caixa."""

    __tablename__ = "credit_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    receivable_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("credit_receivables.id"), nullable=False, index=True
    )
    customer_id: Mapped[int] = mapped_column(Integer, ForeignKey("customers.id"), nullable=False, index=True)
    valor: Mapped[float] = mapped_column(Float, nullable=False)
    juros_cobrado: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    forma_pagamento: Mapped[str] = mapped_column(String(30), nullable=False, default="DINHEIRO")
    observacao: Mapped[str | None] = mapped_column(String(255), nullable=True)
    operador: Mapped[str] = mapped_column(String(80), nullable=False, default="sistema")
    data_pagamento: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)

    receivable: Mapped["CreditReceivable"] = relationship("CreditReceivable", back_populates="payments")
    customer: Mapped["Customer"] = relationship("Customer", back_populates="payments")
