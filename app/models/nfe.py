"""Modelos ORM de Importação de NF-e XML e De/Para Fornecedor-Produto (Seção 6)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ImportedNFe(Base):
    __tablename__ = "imported_nfes"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    chave_acesso: Mapped[str] = mapped_column(String(60), unique=True, nullable=False, index=True)
    numero: Mapped[str | None] = mapped_column(String(30), nullable=True)
    serie: Mapped[str | None] = mapped_column(String(10), nullable=True)
    fornecedor_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("suppliers.id"), nullable=True)
    cnpj_emitente: Mapped[str] = mapped_column(String(20), nullable=False)
    nome_emitente: Mapped[str] = mapped_column(String(200), nullable=False)
    valor_total: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_emissao: Mapped[str | None] = mapped_column(String(40), nullable=True)
    data_importacao: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    xml_path: Mapped[str | None] = mapped_column(String(300), nullable=True)


class ProductSupplierMapping(Base):
    __tablename__ = "product_supplier_mappings"
    __table_args__ = (
        UniqueConstraint("fornecedor_cnpj", "codigo_fornecedor", name="uq_fornecedor_codigo"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    fornecedor_cnpj: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    codigo_fornecedor: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    produto_id: Mapped[int] = mapped_column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
