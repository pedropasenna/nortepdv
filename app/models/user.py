"""Modelo ORM de usuários e papéis de acesso (Seção 9)."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class UserRole(str, enum.Enum):
    OPERADOR = "OPERADOR"
    GERENTE = "GERENTE"
    CONTADOR = "CONTADOR"
    ADMIN = "ADMIN"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    nome: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default=UserRole.OPERADOR.value)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    manager_card_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    manager_card_hint: Mapped[str | None] = mapped_column(String(32), nullable=True)
    manager_pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)

    @property
    def tem_pin_gerente(self) -> bool:
        return bool(self.manager_pin_hash)


class ManagerAuthGrant(Base):
    """Autorização pontual de gerente/admin de uso único (por login+senha ou cartão escaneado)."""

    __tablename__ = "manager_auth_grants"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    token: Mapped[str] = mapped_column(String(96), unique=True, nullable=False, index=True)
    manager_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    manager_username: Mapped[str] = mapped_column(String(80), nullable=False)
    requested_by_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)
    permission: Mapped[str] = mapped_column(String(60), nullable=False, default="DESCONTO_ACIMA_LIMITE")
    metodo: Mapped[str] = mapped_column(String(20), nullable=False, default="SENHA")
    usado: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    usado_em: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    criado_em: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.now)
    expira_em: Mapped[datetime] = mapped_column(DateTime, nullable=False)
