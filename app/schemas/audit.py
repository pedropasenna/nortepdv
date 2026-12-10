"""Schemas de auditoria e backup (Seção 9)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None
    username: str | None
    acao: str
    detalhes: str
    autorizado_por: str | None
    data: datetime


class BackupResponse(BaseModel):
    arquivo: str
    caminho: str
    tamanho_bytes: int
    data: str
