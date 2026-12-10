"""Modelo ORM de registro de auditoria (Seção 9)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(80), nullable=True)
    acao: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    detalhes: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    autorizado_por: Mapped[str | None] = mapped_column(String(80), nullable=True)
    data: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now, index=True)
