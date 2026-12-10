"""Rotas de Importação de NF-e XML e De/Para (Seção 6)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission
from app.database import get_db
from app.models.nfe import ImportedNFe, ProductSupplierMapping
from app.models.user import User
from app.services.finance_service import normalize_cnpj
from app.services.nfe_service import (
    build_spreadsheet_template_csv,
    import_nfe_xml,
    import_spreadsheet_csv,
    preview_nfe_xml,
)

router = APIRouter(prefix="/nfe", tags=["Importação de NF-e (XML)"])


class NFeConfirmRequest(BaseModel):
    xml_content: str
    overrides: dict[str, dict[str, Any]] = {}


async def _extract_upload_bytes(request: Request) -> bytes:
    content_type = (request.headers.get("content-type") or "").lower()
    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file") or form.get("xml")
        if upload is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Envie o arquivo no campo 'file'.")
        if hasattr(upload, "read"):
            return await upload.read()
        return str(upload).encode("utf-8")
    if "application/json" in content_type:
        body = await request.json()
        raw = body.get("xml_content") or body.get("xml") or body.get("csv_content") or ""
        return raw.encode("utf-8")
    return await request.body()


@router.post("/preview")
@require_permission("IMPORTAR_NFE")
async def post_preview_nfe(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Pré-visualiza a NF-e XML calculando custo real (IPI+frete-desconto), margem e alerta de prejuízo sem gravar."""
    xml_bytes = await _extract_upload_bytes(request)
    if not xml_bytes or not xml_bytes.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conteúdo XML vazio.")
    return preview_nfe_xml(db, xml_bytes)


@router.post("/confirmar", status_code=status.HTTP_201_CREATED)
@require_permission("IMPORTAR_NFE")
def post_confirmar_nfe(
    payload: NFeConfirmRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Confirma a importação da NF-e aplicando os ajustes de preço/nome/tipo feitos na tela de conferência."""
    if not payload.xml_content.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conteúdo XML vazio.")
    return import_nfe_xml(db, payload.xml_content.encode("utf-8"), current_user, overrides=payload.overrides)


@router.get("/modelo-planilha")
def get_modelo_planilha():
    """Baixa modelo CSV pronto para entrada de mercadorias sem NF-e."""
    csv_bytes = build_spreadsheet_template_csv()
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="modelo_entrada_nortepdv.csv"'},
    )


@router.post("/importar-planilha", status_code=status.HTTP_201_CREATED)
@require_permission("IMPORTAR_NFE")
async def post_importar_planilha(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Importa planilha CSV de compra sem nota atualizando estoque e custo médio ponderado."""
    csv_bytes = await _extract_upload_bytes(request)
    if not csv_bytes or not csv_bytes.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Arquivo CSV vazio.")
    return import_spreadsheet_csv(db, csv_bytes, current_user)


class MappingCreate(BaseModel):
    fornecedor_cnpj: str
    codigo_fornecedor: str
    produto_id: int


@router.post("/importar", status_code=status.HTTP_201_CREATED)
@require_permission("IMPORTAR_NFE")
async def post_importar_nfe(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Importa XML da NF-e aceitando multipart/form-data (campo 'file'), JSON {xml_content} ou XML bruto."""
    content_type = (request.headers.get("content-type") or "").lower()
    xml_bytes: bytes = b""

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file") or form.get("xml")
        if upload is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Envie o arquivo XML no campo 'file'.")
        if hasattr(upload, "read"):
            xml_bytes = await upload.read()
        else:
            xml_bytes = str(upload).encode("utf-8")
    elif "application/json" in content_type:
        body = await request.json()
        raw = body.get("xml_content") or body.get("xml") or ""
        xml_bytes = raw.encode("utf-8")
    else:
        xml_bytes = await request.body()

    if not xml_bytes or not xml_bytes.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Conteúdo XML vazio.")

    return import_nfe_xml(db, xml_bytes, current_user)


@router.get("/importadas")
@require_permission("ACESSAR_GESTAO")
def list_imported_nfes(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    nfes = db.query(ImportedNFe).order_by(ImportedNFe.id.desc()).all()
    return [
        {
            "id": n.id,
            "chave_acesso": n.chave_acesso,
            "numero": n.numero,
            "serie": n.serie,
            "fornecedor_id": n.fornecedor_id,
            "cnpj_emitente": n.cnpj_emitente,
            "nome_emitente": n.nome_emitente,
            "valor_total": n.valor_total,
            "data_emissao": n.data_emissao,
            "data_importacao": n.data_importacao.isoformat(),
        }
        for n in nfes
    ]


@router.get("/mapeamentos")
@require_permission("ACESSAR_GESTAO")
def list_mappings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.query(ProductSupplierMapping).order_by(ProductSupplierMapping.id.desc()).all()
    return [
        {
            "id": r.id,
            "fornecedor_cnpj": r.fornecedor_cnpj,
            "codigo_fornecedor": r.codigo_fornecedor,
            "produto_id": r.produto_id,
        }
        for r in rows
    ]


@router.post("/mapeamentos", status_code=status.HTTP_201_CREATED)
@require_permission("IMPORTAR_NFE")
def upsert_mapping(
    payload: MappingCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    cnpj = normalize_cnpj(payload.fornecedor_cnpj)
    existing = (
        db.query(ProductSupplierMapping)
        .filter(
            ProductSupplierMapping.fornecedor_cnpj == cnpj,
            ProductSupplierMapping.codigo_fornecedor == payload.codigo_fornecedor,
        )
        .first()
    )
    if existing is not None:
        existing.produto_id = payload.produto_id
        db.commit()
        db.refresh(existing)
        return {"id": existing.id, "fornecedor_cnpj": cnpj, "codigo_fornecedor": existing.codigo_fornecedor, "produto_id": existing.produto_id}

    mapping = ProductSupplierMapping(
        fornecedor_cnpj=cnpj,
        codigo_fornecedor=payload.codigo_fornecedor,
        produto_id=payload.produto_id,
    )
    db.add(mapping)
    db.commit()
    db.refresh(mapping)
    return {"id": mapping.id, "fornecedor_cnpj": cnpj, "codigo_fornecedor": mapping.codigo_fornecedor, "produto_id": mapping.produto_id}
