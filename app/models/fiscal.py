"""Modelo ORM de Documentos Fiscais NFC-e / NF-e (Seção 8)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class FiscalDocStatus(str, enum.Enum):
    AUTORIZADO = "AUTORIZADO"
    CANCELADO = "CANCELADO"
    INUTILIZADO = "INUTILIZADO"
    ERRO = "ERRO"


class FiscalDocument(Base):
    __tablename__ = "fiscal_documents"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    sale_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("sales.id"), nullable=True, index=True)
    ref: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    modelo: Mapped[str] = mapped_column(String(10), nullable=False, default="65")  # 65=NFC-e, 55=NF-e
    numero_inicial: Mapped[int | None] = mapped_column(Integer, nullable=True)  # Faixa de inutilização (início)
    numero: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    serie: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chave_acesso: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    cpf_cnpj: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=FiscalDocStatus.AUTORIZADO.value, index=True)
    modo: Mapped[str] = mapped_column(String(20), nullable=False, default="SIMULADOR")
    protocolo: Mapped[str | None] = mapped_column(String(80), nullable=True)
    xml_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    danfe_path: Mapped[str | None] = mapped_column(String(300), nullable=True)
    justificativa_cancelamento: Mapped[str | None] = mapped_column(String(255), nullable=True)
    motivo_recusa: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tp_emis: Mapped[str] = mapped_column(String(4), nullable=False, default="1")  # 1=Normal, 9=Contingência offline
    prazo_contingencia: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cfop_operacao: Mapped[str | None] = mapped_column(String(10), nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
