"""Configuração SQLAlchemy 2.x e SQLite offline-first."""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import DATABASE_URL, ensure_directories

ensure_directories()


class Base(DeclarativeBase):
    """Classe base declarativa para todos os modelos ORM."""


def _make_engine(url: str):
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    eng = create_engine(url, connect_args=connect_args, future=True)

    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return eng


engine = _make_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    """Dependency FastAPI para fornecer uma sessão SQLAlchemy por requisição."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema_migrations(target_engine=None) -> None:
    """Aplica migrações aditivas seguras (ALTER TABLE ADD COLUMN) em bancos SQLite já existentes."""
    eng = target_engine or engine
    if not str(eng.url).startswith("sqlite"):
        return
    migrations: list[tuple[str, str, str]] = [
        ("products", "fiscal_group_id", "INTEGER REFERENCES fiscal_groups(id)"),
        ("sales", "customer_id", "INTEGER REFERENCES customers(id)"),
        ("sale_items", "descricao_avulsa", "VARCHAR(200)"),
        ("fiscal_documents", "motivo_recusa", "VARCHAR(255)"),
    ]
    with eng.begin() as conn:
        for table, column, col_def in migrations:
            existing_cols = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}
            if existing_cols and column not in existing_cols:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def init_db() -> None:
    """Cria todas as tabelas registradas em Base.metadata e garante colunas novas em bancos existentes."""
    # Importa todos os modelos para registrá-los na metadata
    import app.models  # noqa: F401

    ensure_directories()
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
