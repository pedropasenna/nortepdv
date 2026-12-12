"""Modelos ORM de Produtos, Lotes (Batch) e Movimentação de Estoque (Seções 3 e 4)."""

from __future__ import annotations

import enum
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.config import DEFAULT_FATOR_PISO
from app.database import Base


class ProductType(str, enum.Enum):
    CONSUMO_IMEDIATO = "CONSUMO_IMEDIATO"
    PREPARO = "PREPARO"


class ProductStatus(str, enum.Enum):
    ATIVO = "ATIVO"
    PENDENTE_REVISAO = "PENDENTE_REVISAO"


class BatchStatus(str, enum.Enum):
    ATIVO = "ATIVO"
    PROMOCAO = "PROMOCAO"
    DESCARTAR = "DESCARTAR"
    DESCARTADO = "DESCARTADO"
    ESGOTADO = "ESGOTADO"


class StockMovementType(str, enum.Enum):
    ENTRADA = "ENTRADA"
    SAIDA_VENDA = "SAIDA_VENDA"
    AJUSTE = "AJUSTE"
    PERDA = "PERDA"
    DEVOLUCAO = "DEVOLUCAO"


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    nome: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    ean: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True, index=True)
    codigo_interno: Mapped[str | None] = mapped_column(String(50), unique=True, nullable=True, index=True)
    ncm: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cest: Mapped[str | None] = mapped_column(String(12), nullable=True)
    origem: Mapped[str] = mapped_column(String(2), nullable=False, default="0")
    ibs_cbs_cst: Mapped[str | None] = mapped_column(String(10), nullable=True)
    c_class_trib: Mapped[str | None] = mapped_column(String(20), nullable=True)
    custo_atual: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preco_venda: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preco_promocional: Mapped[float | None] = mapped_column(Float, nullable=True)
    fator_piso: Mapped[float] = mapped_column(Float, nullable=False, default=DEFAULT_FATOR_PISO)
    margem: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    categoria: Mapped[str] = mapped_column(String(100), nullable=False, default="Geral")
    unidade: Mapped[str] = mapped_column(String(20), nullable=False, default="UN")
    estoque_minimo: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    estoque_atual: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    tipo_produto: Mapped[str] = mapped_column(
        String(30), nullable=False, default=ProductType.CONSUMO_IMEDIATO.value
    )
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, default=ProductStatus.ATIVO.value, index=True
    )
    fiscal_group_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("fiscal_groups.id"), nullable=True, index=True
    )
    vendido_por_peso: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    codigo_balanca: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    atualizado_em: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now, onupdate=datetime.now
    )

    batches: Mapped[list["Batch"]] = relationship(
        "Batch", back_populates="product", cascade="all, delete-orphan", order_by="Batch.data_validade.asc()"
    )
    movements: Mapped[list["StockMovement"]] = relationship(
        "StockMovement", back_populates="product", cascade="all, delete-orphan"
    )


class Batch(Base):
    __tablename__ = "batches"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    produto_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    codigo_lote: Mapped[str] = mapped_column(String(80), nullable=False)
    quantidade: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_validade: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    custo_unitario: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preco_promocional: Mapped[float | None] = mapped_column(Float, nullable=True)
    promocao_ativa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=BatchStatus.ATIVO.value, index=True)
    data_inicio_promocao: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    data_fim_promocao: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    product: Mapped["Product"] = relationship("Product", back_populates="batches")


class StockMovement(Base):
    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    produto_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("batches.id"), nullable=True, index=True)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    quantidade: Mapped[float] = mapped_column(Float, nullable=False)
    custo_unitario: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    motivo: Mapped[str | None] = mapped_column(String(255), nullable=True)
    referencia: Mapped[str | None] = mapped_column(String(100), nullable=True)
    data: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)

    product: Mapped["Product"] = relationship("Product", back_populates="movements")
