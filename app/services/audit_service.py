"""Serviço de Auditoria e Backup seguro do SQLite (Seção 9)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import BACKUPS_DIR, DB_PATH, ensure_directories
from app.models.audit import AuditLog


def log_audit(
    db: Session,
    *,
    acao: str,
    detalhes: dict[str, Any] | str,
    user_id: int | None = None,
    username: str | None = None,
    autorizado_por: str | None = None,
) -> AuditLog:
    """Registra um evento imutável na trilha de auditoria."""
    detalhes_str = json.dumps(detalhes, ensure_ascii=False, default=str) if isinstance(detalhes, dict) else str(detalhes)
    entry = AuditLog(
        user_id=user_id,
        username=username,
        acao=acao,
        detalhes=detalhes_str,
        autorizado_por=autorizado_por,
        data=datetime.now(),
    )
    db.add(entry)
    db.flush()
    return entry


def list_audit_logs(
    db: Session,
    *,
    data_inicio: date | None = None,
    data_fim: date | None = None,
    acao: str | None = None,
    user_id: int | None = None,
    limit: int = 500,
) -> list[AuditLog]:
    """Lista registros de auditoria filtrados por período, ação e usuário."""
    query = db.query(AuditLog)
    if data_inicio is not None:
        query = query.filter(AuditLog.data >= datetime.combine(data_inicio, time.min))
    if data_fim is not None:
        query = query.filter(AuditLog.data <= datetime.combine(data_fim, time.max))
    if acao:
        query = query.filter(AuditLog.acao == acao)
    if user_id is not None:
        query = query.filter(AuditLog.user_id == user_id)
    return query.order_by(AuditLog.data.desc(), AuditLog.id.desc()).limit(limit).all()


def create_sqlite_backup(
    db_path: Path | None = None,
    backups_dir: Path | None = None,
) -> dict[str, Any]:
    """Cria cópia segura online do banco SQLite usando sqlite3.Connection.backup."""
    ensure_directories()
    source_path = Path(db_path) if db_path is not None else DB_PATH
    target_dir = Path(backups_dir) if backups_dir is not None else BACKUPS_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    filename = f"backup_{timestamp}.db"
    dest_path = target_dir / filename
    counter = 1
    while dest_path.exists():
        filename = f"backup_{timestamp}_{counter}.db"
        dest_path = target_dir / filename
        counter += 1

    src_conn = sqlite3.connect(str(source_path))
    dst_conn = sqlite3.connect(str(dest_path))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    return {
        "arquivo": filename,
        "caminho": str(dest_path),
        "tamanho_bytes": dest_path.stat().st_size,
        "data": datetime.now().isoformat(),
    }
