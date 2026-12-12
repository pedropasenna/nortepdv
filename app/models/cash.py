"""Modelos ORM do Módulo de Caixa / Balcão (Seção 2)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class CashSessionStatus(str, enum.Enum):
    ABERTO = "ABERTO"
    FECHADO = "FECHADO"


class SaleStatus(str, enum.Enum):
    CONCLUIDA = "CONCLUIDA"
    CANCELADA = "CANCELADA"


class CashMovementType(str, enum.Enum):
    SANGRIA = "SANGRIA"
    SUPRIMENTO = "SUPRIMENTO"


class CashSession(Base):
    __tablename__ = "cash_sessions"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    operador: Mapped[str] = mapped_column(String(80), nullable=False)
    abertura: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
    fechamento: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    valor_inicial: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    valor_contado: Mapped[float | None] = mapped_column(Float, nullable=True)
    valor_esperado: Mapped[float | None] = mapped_column(Float, nullable=True)
    diferenca: Mapped[float | None] = mapped_column(Float, nullable=True)
    recontagem_solicitada: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=CashSessionStatus.ABERTO.value, index=True)

    sales: Mapped[list["Sale"]] = relationship("Sale", back_populates="session")
    movements: Mapped[list["CashMovement"]] = relationship("CashMovement", back_populates="session")


class Sale(Base):
    __tablename__ = "sales"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    sessao_id: Mapped[int] = mapped_column(Integer, ForeignKey("cash_sessions.id"), nullable=False, index=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("customers.id"), nullable=True, index=True)
    data: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
    subtotal: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    desconto_geral_pct: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=SaleStatus.CONCLUIDA.value, index=True)
    motivo_cancelamento: Mapped[str | None] = mapped_column(String(255), nullable=True)
    client_sale_id: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True, index=True)
    revisao_pendente: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revisao_motivo: Mapped[str | None] = mapped_column(String(255), nullable=True)

    session: Mapped["CashSession"] = relationship("CashSession", back_populates="sales")
    items: Mapped[list["SaleItem"]] = relationship("SaleItem", back_populates="sale", cascade="all, delete-orphan")
    payments: Mapped[list["SalePayment"]] = relationship("SalePayment", back_populates="sale", cascade="all, delete-orphan")


class SaleItem(Base):
    __tablename__ = "sale_items"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    sale_id: Mapped[int] = mapped_column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    produto_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    descricao_avulsa: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ncm_avulso: Mapped[str | None] = mapped_column(String(10), nullable=True)
    fiscal_group_id_avulso: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("batches.id"), nullable=True)
    quantidade: Mapped[float] = mapped_column(Float, nullable=False)
    preco_unitario: Mapped[float] = mapped_column(Float, nullable=False)
    custo_unitario: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    desconto_item: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cancelado: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    motivo_cancelamento: Mapped[str | None] = mapped_column(String(255), nullable=True)

    sale: Mapped["Sale"] = relationship("Sale", back_populates="items")


class SalePayment(Base):
    __tablename__ = "sale_payments"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    sale_id: Mapped[int] = mapped_column(Integer, ForeignKey("sales.id"), nullable=False, index=True)
    forma: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    valor: Mapped[float] = mapped_column(Float, nullable=False)
    parcelas: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    sale: Mapped["Sale"] = relationship("Sale", back_populates="payments")


class CashMovement(Base):
    __tablename__ = "cash_movements"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    sessao_id: Mapped[int] = mapped_column(Integer, ForeignKey("cash_sessions.id"), nullable=False, index=True)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    valor: Mapped[float] = mapped_column(Float, nullable=False)
    motivo: Mapped[str] = mapped_column(String(255), nullable=False)
    operador: Mapped[str] = mapped_column(String(80), nullable=False)
    data: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)

    session: Mapped["CashSession"] = relationship("CashSession", back_populates="movements")
