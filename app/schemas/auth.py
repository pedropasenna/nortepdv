"""Schemas de autenticação e usuários (Seção 9)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    nome: str
    role: str
    ativo: bool
    criado_em: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    permissoes: list[str]


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=80)
    nome: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=4, max_length=120)
    role: Literal["OPERADOR", "GERENTE", "CONTADOR", "ADMIN"] = "OPERADOR"


class ManagerAuthFields(BaseModel):
    manager_username: str | None = None
    manager_password: str | None = None
