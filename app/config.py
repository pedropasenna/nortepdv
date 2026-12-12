"""Configurações centrais do sistema NortePDV (Offline-First)."""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = Path(os.getenv("PDV_DATA_DIR", str(BASE_DIR / "data")))
XML_DIR: Path = DATA_DIR / "xml"
DANFE_DIR: Path = DATA_DIR / "danfe"
BACKUPS_DIR: Path = DATA_DIR / "backups"
STATIC_DIR: Path = BASE_DIR / "static"

DB_PATH: Path = Path(os.getenv("PDV_DB_PATH", str(DATA_DIR / "pdv.db")))
DATABASE_URL: str = os.getenv("PDV_DATABASE_URL", f"sqlite:///{DB_PATH.as_posix()}")

# Segurança e permissões
ENVIRONMENT: str = os.getenv("PDV_ENV", "development").strip().lower()
IS_PRODUCTION: bool = ENVIRONMENT in ("prod", "production")
SECRET_KEY: str = os.getenv("PDV_SECRET_KEY", "pdv-offline-first-local-secret-key-v1")
TOKEN_TTL_HOURS: int = int(os.getenv("PDV_TOKEN_TTL_HOURS", "24"))
MAX_OPERATOR_DISCOUNT_PCT: float = float(os.getenv("PDV_MAX_OPERATOR_DISCOUNT_PCT", "10.0"))
LOGIN_MAX_ATTEMPTS: int = int(os.getenv("PDV_LOGIN_MAX_ATTEMPTS", "5"))
LOGIN_LOCKOUT_MINUTES: int = int(os.getenv("PDV_LOGIN_LOCKOUT_MINUTES", "5"))
BLIND_CLOSE_RECOUNT_LIMIT: float = float(os.getenv("PDV_BLIND_CLOSE_RECOUNT_LIMIT", "50.0"))

# Regras de validade e promoções
DEFAULT_FATOR_PISO: float = 0.7
CONSUMO_IMEDIATO_DIAS_PROMOCAO: int = 1
PREPARO_DIAS_DESCARTE: int = 5

# Focus NFe (modo simulador local automático quando token não configurado)
FOCUS_NFE_TOKEN: str = os.getenv("FOCUS_NFE_TOKEN", "").strip()
FOCUS_NFE_ENV: str = os.getenv("FOCUS_NFE_ENV", "homologacao").strip().lower()
FOCUS_NFE_BASE_URL: str = (
    "https://api.focusnfe.com.br"
    if FOCUS_NFE_ENV == "producao"
    else "https://homologacao.focusnfe.com.br"
)

# Dados padrão da empresa emitente (para DANFE/XML simulado e DRE)
EMPRESA_NOME: str = os.getenv("PDV_EMPRESA_NOME", "NORTEPDV COMERCIO LTDA")
EMPRESA_CNPJ: str = os.getenv("PDV_EMPRESA_CNPJ", "12345678000199")
EMPRESA_ENDERECO: str = os.getenv("PDV_EMPRESA_ENDERECO", "Av. Principal, 1000 - Centro - Sao Paulo/SP")
EMPRESA_REGIME_PADRAO: str = os.getenv("PDV_REGIME_PADRAO", "SIMPLES")
EMPRESA_ANEXO_PADRAO: str = os.getenv("PDV_ANEXO_PADRAO", "I")


def ensure_directories() -> None:
    """Garante a existência das pastas locais de dados."""
    for folder in (DATA_DIR, XML_DIR, DANFE_DIR, BACKUPS_DIR):
        folder.mkdir(parents=True, exist_ok=True)
