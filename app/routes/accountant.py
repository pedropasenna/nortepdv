"""Rotas da Área do Contador: Pacote Mensal ZIP, Livro de Inventário e Livro Caixa PDF/CSV."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.payroll import AccountingPeriodClose
from app.models.user import User
from app.services.accountant_service import (
    build_monthly_accountant_zip,
    calculate_inventory_book,
    render_inventory_csv,
    render_inventory_pdf,
    render_livro_caixa_csv,
    render_livro_caixa_pdf,
)
from app.services.payroll_service import close_or_update_accounting_period, serialize_period_close
from app.services.tax_intelligence_service import get_card_pix_fiscal_reconciliation

router = APIRouter(prefix="/contador", tags=["Área do Contador"])


@router.get("/pacote-zip")
@require_permission("CONTADOR")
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
@require_permission("CONTADOR")
def get_inventario(
    data_corte: date | None = Query(default=None, description="AAAA-MM-DD (padrão: hoje)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    corte = data_corte or date.today()
    return calculate_inventory_book(db, data_corte=corte)


@router.get("/inventario/pdf")
@require_permission("CONTADOR")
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
@require_permission("CONTADOR")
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
@require_permission("CONTADOR")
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
@require_permission("CONTADOR")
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


@router.get("/cruzamento-fiscal")
@require_permission("CONTADOR")
def get_cruzamento_cartao_pix_notas(
    ano: int = Query(default_factory=lambda: date.today().year, ge=2000, le=2100),
    mes: int = Query(default_factory=lambda: date.today().month, ge=1, le=12),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_card_pix_fiscal_reconciliation(db, ano=ano, mes=mes)


class AccountingCloseRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    ano: int = Field(..., ge=2000, le=2100)
    mes: int = Field(..., ge=1, le=12)
    fechado: bool = True
    comentario_contador: str | None = Field(default=None, max_length=1000)
    ajuste_dre_valor: float | None = Field(default=None, ge=-1e12, le=1e12)
    ajuste_dre_descricao: str | None = Field(default=None, max_length=300)


@router.get("/fechamentos")
@require_permission("CONTADOR")
def list_fechamentos(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        db.query(AccountingPeriodClose)
        .order_by(AccountingPeriodClose.ano.desc(), AccountingPeriodClose.mes.desc())
        .limit(24)
        .all()
    )
    return [serialize_period_close(r) for r in rows]


@router.post("/fechamento-mes")
@require_permission("CONTADOR")
def post_fechamento_mes(
    payload: AccountingCloseRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return close_or_update_accounting_period(
        db,
        ano=payload.ano,
        mes=payload.mes,
        fechado=payload.fechado,
        comentario_contador=payload.comentario_contador,
        ajuste_dre_valor=payload.ajuste_dre_valor,
        ajuste_dre_descricao=payload.ajuste_dre_descricao,
        user=current_user,
    )
