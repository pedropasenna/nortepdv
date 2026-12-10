"""Rotas da Área do Contador: Pacote Mensal ZIP, Livro de Inventário e Livro Caixa PDF/CSV."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.user import User
from app.services.accountant_service import (
    build_monthly_accountant_zip,
    calculate_inventory_book,
    render_inventory_csv,
    render_inventory_pdf,
    render_livro_caixa_csv,
    render_livro_caixa_pdf,
)

router = APIRouter(prefix="/contador", tags=["Área do Contador"])


@router.get("/pacote-zip")
@require_permission("FISCAL")
def download_pacote_zip(
    ano: int = Query(default_factory=lambda: date.today().year, ge=2000, le=2100),
    mes: int = Query(default_factory=lambda: date.today().month, ge=1, le=12),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    content, filename, _meta = build_monthly_accountant_zip(db, ano=ano, mes=mes)
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/inventario")
@require_permission("FINANCEIRO")
def get_inventario(
    data_corte: date | None = Query(default=None, description="AAAA-MM-DD (padrão: hoje)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    corte = data_corte or date.today()
    return calculate_inventory_book(db, data_corte=corte)


@router.get("/inventario/pdf")
@require_permission("FINANCEIRO")
def get_inventario_pdf(
    data_corte: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    corte = data_corte or date.today()
    inv = calculate_inventory_book(db, data_corte=corte)
    pdf_bytes = render_inventory_pdf(inv)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="inventario_{corte.isoformat()}.pdf"'},
    )


@router.get("/inventario/csv")
@require_permission("FINANCEIRO")
def get_inventario_csv(
    data_corte: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    corte = data_corte or date.today()
    inv = calculate_inventory_book(db, data_corte=corte)
    csv_bytes = render_inventory_csv(inv)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="inventario_{corte.isoformat()}.csv"'},
    )


@router.get("/livro-caixa/pdf")
@require_permission("FINANCEIRO")
def get_livro_caixa_pdf(
    data_inicio: date | None = Query(default=None),
    data_fim: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    pdf_bytes = render_livro_caixa_pdf(db, data_inicio=data_inicio, data_fim=data_fim)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="livro_caixa.pdf"'},
    )


@router.get("/livro-caixa/csv")
@require_permission("FINANCEIRO")
def get_livro_caixa_csv(
    data_inicio: date | None = Query(default=None),
    data_fim: date | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    csv_bytes = render_livro_caixa_csv(db, data_inicio=data_inicio, data_fim=data_fim)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="livro_caixa.csv"'},
    )
