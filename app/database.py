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
        ("products", "vendido_por_peso", "BOOLEAN NOT NULL DEFAULT 0"),
        ("products", "codigo_balanca", "VARCHAR(10)"),
        ("sales", "customer_id", "INTEGER REFERENCES customers(id)"),
        ("sales", "client_sale_id", "VARCHAR(80)"),
        ("sale_items", "descricao_avulsa", "VARCHAR(200)"),
        ("fiscal_documents", "motivo_recusa", "VARCHAR(255)"),
        ("fiscal_groups", "aliquota_zero_pis_cofins", "BOOLEAN NOT NULL DEFAULT 0"),
        ("fiscal_groups", "reducao_base_icms_pct", "REAL NOT NULL DEFAULT 0.0"),
        ("fiscal_groups", "regime_alvo", "VARCHAR(30) NOT NULL DEFAULT 'SIMPLES'"),
        ("fiscal_groups", "ibs_cbs_beneficio", "VARCHAR(40) NOT NULL DEFAULT 'PADRAO'"),
        ("users", "manager_card_hash", "VARCHAR(128)"),
        ("users", "manager_card_hint", "VARCHAR(32)"),
        ("users", "token_version", "INTEGER NOT NULL DEFAULT 1"),
        ("users", "failed_login_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("users", "locked_until", "DATETIME"),
        ("products", "cest", "VARCHAR(12)"),
        ("products", "origem", "VARCHAR(2) NOT NULL DEFAULT '0'"),
        ("products", "ibs_cbs_cst", "VARCHAR(10)"),
        ("products", "c_class_trib", "VARCHAR(20)"),
        ("store_settings", "certificado_arquivo", "VARCHAR(255)"),
        ("store_settings", "certificado_senha_definida", "BOOLEAN NOT NULL DEFAULT 0"),
        ("store_settings", "csc_id", "VARCHAR(20)"),
        ("store_settings", "csc_token", "VARCHAR(120)"),
        ("store_settings", "opcao_ibs_cbs_2027", "VARCHAR(30) NOT NULL DEFAULT 'NAO_OPTANTE'"),
        ("sales", "revisao_pendente", "BOOLEAN NOT NULL DEFAULT 0"),
        ("sales", "revisao_motivo", "VARCHAR(255)"),
        ("fiscal_documents", "tp_emis", "VARCHAR(4) NOT NULL DEFAULT '1'"),
        ("fiscal_documents", "prazo_contingencia", "DATETIME"),
        ("fiscal_documents", "cfop_operacao", "VARCHAR(10)"),
        ("fiscal_documents", "numero_inicial", "INTEGER"),
        ("cash_sessions", "recontagem_solicitada", "BOOLEAN NOT NULL DEFAULT 0"),
        ("users", "manager_pin_hash", "VARCHAR(255)"),
        ("sale_items", "ncm_avulso", "VARCHAR(10)"),
        ("sale_items", "fiscal_group_id_avulso", "INTEGER"),
        ("fiscal_groups", "isencao_icms_simples", "BOOLEAN NOT NULL DEFAULT 0"),
    ]
    with eng.begin() as conn:
        for table, column, col_def in migrations:
            existing_cols = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}
            if existing_cols and column not in existing_cols:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")
        conn.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_sales_client_sale_id_unique "
            "ON sales (client_sale_id) WHERE client_sale_id IS NOT NULL"
        )


def init_db() -> None:
    """Cria todas as tabelas registradas em Base.metadata e garante colunas novas em bancos existentes."""
    # Importa todos os modelos para registrá-los na metadata
    import app.models  # noqa: F401

    ensure_directories()
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
