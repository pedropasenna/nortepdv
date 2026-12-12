"""Fixtures isoladas de teste com banco SQLite temporário por teste."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.auth as auth_mod
import app.config as config_mod
import app.database as db_mod
import app.main as main_mod
import app.services.audit_service as audit_svc
import app.services.fiscal_service as fiscal_svc
import app.services.nfe_service as nfe_svc
from app.auth import seed_default_users
from app.database import Base, get_db
from app.main import app as fastapi_app


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_pdv.db"
    xml_dir = tmp_path / "xml"
    danfe_dir = tmp_path / "danfe"
    backups_dir = tmp_path / "backups"
    for d in (xml_dir, danfe_dir, backups_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Garante isolamento do rate-limiter em memória entre testes
    auth_mod._CARD_FAIL_TRACKER.clear()

    # Redireciona caminhos de artefatos gerados para tmp_path
    monkeypatch.setattr(config_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "DB_PATH", db_file)
    monkeypatch.setattr(config_mod, "XML_DIR", xml_dir)
    monkeypatch.setattr(config_mod, "DANFE_DIR", danfe_dir)
    monkeypatch.setattr(config_mod, "BACKUPS_DIR", backups_dir)
    monkeypatch.setattr(audit_svc, "DB_PATH", db_file)
    monkeypatch.setattr(audit_svc, "BACKUPS_DIR", backups_dir)
    monkeypatch.setattr(fiscal_svc, "XML_DIR", xml_dir)
    monkeypatch.setattr(fiscal_svc, "DANFE_DIR", danfe_dir)
    monkeypatch.setattr(fiscal_svc, "FOCUS_NFE_TOKEN", "")
    monkeypatch.setattr(nfe_svc, "XML_DIR", xml_dir)

    engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(engine, "connect")
    def _fk(conn, _rec):
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    TestingSessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)

    import app.models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    seed_default_users(db)
    db.close()

    def override_get_db():
        session = TestingSessionLocal()
        try:
            yield session
        finally:
            session.close()

    monkeypatch.setattr(db_mod, "engine", engine)
    monkeypatch.setattr(db_mod, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(main_mod, "SessionLocal", TestingSessionLocal)
    fastapi_app.dependency_overrides[get_db] = override_get_db

    with TestClient(fastapi_app) as client:
        yield {
            "client": client,
            "db_file": db_file,
            "xml_dir": xml_dir,
            "danfe_dir": danfe_dir,
            "backups_dir": backups_dir,
            "session_factory": TestingSessionLocal,
        }

    fastapi_app.dependency_overrides.clear()
    engine.dispose()


def login_headers(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}
