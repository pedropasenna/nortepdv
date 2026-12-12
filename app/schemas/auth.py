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
    manager_card_hint: str | None = None
    tem_pin_gerente: bool = False
    criado_em: datetime


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    permissoes: list[str]


class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=80)
    nome: str = Field(..., min_length=1, max_length=120)
    password: str = Field(..., min_length=8, max_length=120)
    role: Literal["OPERADOR", "GERENTE", "CONTADOR", "ADMIN"] = "OPERADOR"
    manager_card_code: str | None = Field(default=None, max_length=80)


class UserUpdate(BaseModel):
    username: str | None = Field(default=None, min_length=3, max_length=80)
    nome: str | None = Field(default=None, min_length=1, max_length=120)
    password: str | None = Field(default=None, max_length=120)
    role: Literal["OPERADOR", "GERENTE", "CONTADOR", "ADMIN"] | None = None
    ativo: bool | None = None


class ManagerCardUpdateRequest(BaseModel):
    card_code: str | None = Field(default=None, max_length=80)
    gerar_automatico: bool = False
    manager_pin: str | None = Field(default=None, max_length=12)
    remover_pin: bool = False
    remover_cartao: bool = False


class ManagerCardPdfRequest(BaseModel):
    card_code: str = Field(..., min_length=4, max_length=80)


class ManagerAuthorizeRequest(BaseModel):
    permission: str = Field(default="DESCONTO_ACIMA_LIMITE", min_length=2, max_length=60)
    manager_username: str | None = None
    manager_password: str | None = None
    manager_card_code: str | None = None
    manager_pin: str | None = Field(default=None, max_length=12)


class ManagerAuthorizeResponse(BaseModel):
    auth_token: str
    manager_username: str
    manager_nome: str
    metodo: Literal["SENHA", "CARTAO"]
    uso_unico: bool = True
    expira_em: datetime


class ManagerAuthFields(BaseModel):
    manager_username: str | None = None
    manager_password: str | None = None
    manager_card_code: str | None = None
    manager_pin: str | None = Field(default=None, max_length=12)
    manager_auth_tokens: list[str] = Field(default_factory=list)
