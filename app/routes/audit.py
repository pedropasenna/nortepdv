"""Rotas de Auditoria e Backup do SQLite (Seção 9)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.schemas.audit import AuditLogOut, BackupResponse
from app.services.audit_service import create_sqlite_backup, list_audit_logs, log_audit, serialize_audit_logs

router = APIRouter(tags=["Auditoria & Backup"])


@router.get("/auditoria", response_model=list[AuditLogOut])
@require_permission("AUDITORIA")
def get_auditoria(
    data_inicio: date | None = Query(default=None, description="AAAA-MM-DD"),
    data_fim: date | None = Query(default=None, description="AAAA-MM-DD"),
    acao: str | None = Query(default=None),
    user_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    logs = list_audit_logs(db, data_inicio=data_inicio, data_fim=data_fim, acao=acao, user_id=user_id)
    return serialize_audit_logs(db, logs)


@router.post("/backup", response_model=BackupResponse)
@require_permission("BACKUP")
def post_backup(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Resolve o caminho real do SQLite atualmente conectado na sessão (suporta testes com DB temporário)
    bind_url = db.get_bind().url
    db_file = None
    if bind_url.drivername.startswith("sqlite") and bind_url.database and bind_url.database != ":memory:":
        db_file = bind_url.database

    result = create_sqlite_backup(db_path=db_file)
    log_audit(
        db,
        acao="BACKUP_SQLITE",
        detalhes=result,
        user_id=current_user.id,
        username=current_user.username,
        autorizado_por=getattr(current_user, "_authorized_by", None),
    )
    db.commit()
    return BackupResponse(**result)
