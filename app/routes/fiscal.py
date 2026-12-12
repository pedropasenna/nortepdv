"""Rotas Fiscais NFC-e / NF-e e Download de XML/DANFE (Seção 8)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_any_permission, require_permission
from app.database import get_db
from app.models.fiscal import FiscalDocument
from app.models.user import User
from app.schemas.fiscal import (
    FiscalCancelRequest,
    FiscalDocumentOut,
    FiscalEmitRequest,
    FiscalInutilizarRequest,
)
from app.services.fiscal_service import FiscalService
from app.services.settings_service import detect_pending_inutilizacao

router = APIRouter(prefix="/fiscal", tags=["Fiscal (NFC-e / NF-e)"])


@router.get("/documentos", response_model=list[FiscalDocumentOut])
@require_permission("NOTAS_FISCAIS")
def list_fiscal_docs(
    status_filtro: str | None = Query(default=None, alias="status"),
    modelo: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(FiscalDocument)
    if status_filtro:
        query = query.filter(FiscalDocument.status == status_filtro.upper())
    if modelo:
        query = query.filter(FiscalDocument.modelo == modelo)
    return query.order_by(FiscalDocument.id.desc()).all()


@router.get("/pendentes-inutilizacao")
@require_permission("NOTAS_FISCAIS")
def get_pendentes_inutilizacao(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return detect_pending_inutilizacao(db)


@router.post("/emitir", response_model=FiscalDocumentOut, status_code=status.HTTP_201_CREATED)
@require_any_permission("OPERAR_CAIXA", "NOTAS_FISCAIS")
def post_fiscal_emitir(
    payload: FiscalEmitRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = FiscalService()
    return service.emitir(
        db,
        sale_id=payload.sale_id,
        cpf_cnpj=payload.cpf_cnpj,
        modelo=payload.modelo,
        contingencia_offline=payload.contingencia_offline,
        user=current_user,
    )


@router.post("/cancelar", response_model=FiscalDocumentOut)
@require_permission("NOTAS_FISCAIS")
def post_fiscal_cancelar(
    payload: FiscalCancelRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if payload.fiscal_id is None and not payload.ref:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Informe fiscal_id ou ref.")
    service = FiscalService()
    return service.cancelar(
        db,
        fiscal_id=payload.fiscal_id,
        ref=payload.ref,
        justificativa=payload.justificativa,
        cancelar_venda=payload.cancelar_venda,
        user=current_user,
    )


@router.post("/documentos/{doc_id}/consultar-sefaz")
@require_permission("NOTAS_FISCAIS")
def post_consultar_sefaz(
    doc_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return FiscalService().consultar_situacao_sefaz(db, doc_id, current_user)


@router.post("/inutilizar", status_code=status.HTTP_201_CREATED)
@require_permission("NOTAS_FISCAIS")
def post_fiscal_inutilizar(
    payload: FiscalInutilizarRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = FiscalService()
    return service.inutilizar(
        db,
        modelo=payload.modelo,
        serie=payload.serie,
        numero_inicial=payload.numero_inicial,
        numero_final=payload.numero_final,
        justificativa=payload.justificativa,
        user=current_user,
    )


@router.get("/documentos/{doc_id}/xml")
@require_permission("NOTAS_FISCAIS")
def download_xml(
    doc_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = db.query(FiscalDocument).filter(FiscalDocument.id == doc_id).first()
    if doc is None or not doc.xml_path or not Path(doc.xml_path).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo XML não encontrado localmente.")
    return FileResponse(path=doc.xml_path, media_type="application/xml", filename=Path(doc.xml_path).name)


@router.get("/documentos/{doc_id}/danfe")
@require_any_permission("OPERAR_CAIXA", "NOTAS_FISCAIS")
def download_danfe(
    doc_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    doc = db.query(FiscalDocument).filter(FiscalDocument.id == doc_id).first()
    if doc is None or not doc.danfe_path or not Path(doc.danfe_path).exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arquivo DANFE PDF não encontrado localmente.")
    return FileResponse(path=doc.danfe_path, media_type="application/pdf", filename=Path(doc.danfe_path).name)
