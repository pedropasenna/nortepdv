"""Aplicação FastAPI principal do NortePDV (Offline-First)."""

from __future__ import annotations

import math
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.auth import seed_default_users
from app.config import CORS_ORIGINS, ENABLE_DOCS, IS_PRODUCTION, SEED_DEFAULT_USERS, STATIC_DIR, ensure_directories
from app.database import SessionLocal, init_db
from app.routes import (
    accountant,
    audit,
    auth,
    cash,
    customer,
    dashboard,
    expiry,
    finance,
    fiscal,
    nfe,
    product,
    settings,
    tax,
    traceability,
)
from app.services.settings_service import seed_store_and_fiscal_defaults


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_directories()
    init_db()
    db = SessionLocal()
    try:
        if SEED_DEFAULT_USERS:
            seed_default_users(db)
        seed_store_and_fiscal_defaults(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="NortePDV — PDV Próprio (Offline-First)",
    description="NortePDV: Sistema completo de Frente de Caixa, Estoque FEFO, Validade, Financeiro/DRE, NF-e XML, Impostos, Fiscal Focus NFe e Auditoria.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if (ENABLE_DOCS and not IS_PRODUCTION) else None,
    redoc_url="/redoc" if (ENABLE_DOCS and not IS_PRODUCTION) else None,
    openapi_url="/openapi.json" if (ENABLE_DOCS and not IS_PRODUCTION) else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


def _sanitize_json_value(val: Any) -> Any:
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return str(val)
    if isinstance(val, BaseException):
        return str(val)
    if isinstance(val, dict):
        return {k: _sanitize_json_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_sanitize_json_value(v) for v in val]
    if isinstance(val, (str, int, float, bool)) or val is None:
        return val
    return str(val)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError):
    """Sanitiza NaN/Infinity em erros de validação Pydantic para retornar 422 limpo (sem crash 500)."""
    return JSONResponse(
        status_code=422,
        content={"detail": _sanitize_json_value(exc.errors())},
    )


@app.get("/health", tags=["Sistema"])
def health():
    return {"status": "ok", "app": "NortePDV"}


# Registro das rotas de todas as seções
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(cash.router)
app.include_router(customer.router)
app.include_router(product.router)
app.include_router(expiry.router)
app.include_router(finance.router)
app.include_router(nfe.router)
app.include_router(tax.router)
app.include_router(fiscal.router)
app.include_router(accountant.router)
app.include_router(settings.router)
app.include_router(audit.router)
app.include_router(traceability.router)

# Frontend HTML/CSS/JS puro servido em / e /static
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/sw.js", include_in_schema=False)
def serve_service_worker():
    sw_file = STATIC_DIR / "sw.js"
    return FileResponse(
        str(sw_file),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


@app.get("/", include_in_schema=False)
def serve_index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"message": "NortePDV API ativa. Consulte /docs ou /health."}
