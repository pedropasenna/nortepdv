"""Rotas de Configurações da Loja, Empresa/Fiscal e Grupos Fiscais (Tributação)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.config import DATA_DIR, ensure_directories
from app.database import get_db
from app.models.product import Product
from app.models.settings import FiscalGroup, HistoricalRevenue
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.settings_service import (
    get_fiscal_health_checklist,
    get_or_create_store_settings,
    list_fiscal_groups_with_counts,
    load_ramo_presets,
    test_sefaz_connection,
)

router = APIRouter(tags=["Configurações da Loja & Tributação"])


class StoreSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nome_fantasia: str
    razao_social: str
    cnpj: str
    inscricao_estadual: str | None
    endereco: str
    cidade_uf: str
    uf: str
    telefone: str
    regime_tributario: str
    anexo_padrao: str
    focus_ambiente: str
    serie_nfce: int
    serie_nfe: int
    faturamento_anterior_12m: float
    certificado_tipo: str
    certificado_validade: str | None
    certificado_arquivo: str | None = None
    certificado_senha_definida: bool = False
    csc_id: str | None = None
    csc_token: str | None = None
    opcao_ibs_cbs_2027: str = "NAO_OPTANTE"
    margem_padrao_pct: float
    dias_aviso_validade: int
    emitir_nfce_ao_cobrar: bool
    imprimir_automatico: bool


class StorePublicOut(BaseModel):
    nome_fantasia: str
    razao_social: str


class StoreSettingsUpdate(BaseModel):
    nome_fantasia: str | None = Field(default=None, min_length=1, max_length=200)
    razao_social: str | None = Field(default=None, min_length=1, max_length=200)
    cnpj: str | None = Field(default=None, max_length=20)
    inscricao_estadual: str | None = Field(default=None, max_length=30)
    endereco: str | None = Field(default=None, max_length=255)
    cidade_uf: str | None = Field(default=None, max_length=100)
    uf: str | None = Field(default=None, min_length=2, max_length=2)
    telefone: str | None = Field(default=None, max_length=40)
    regime_tributario: Literal["MEI", "SIMPLES", "PRESUMIDO", "REAL"] | None = None
    anexo_padrao: Literal["I", "II", "III", "IV", "V"] | None = None
    focus_ambiente: Literal["homologacao", "producao"] | None = None
    serie_nfce: int | None = Field(default=None, ge=1, le=999)
    serie_nfe: int | None = Field(default=None, ge=1, le=999)
    faturamento_anterior_12m: float | None = Field(default=None, ge=0)
    certificado_tipo: Literal["SIMULADOR", "A1", "A3"] | None = None
    certificado_validade: str | None = Field(default=None, max_length=30)
    csc_id: str | None = Field(default=None, max_length=20)
    csc_token: str | None = Field(default=None, max_length=120)
    opcao_ibs_cbs_2027: Literal["NAO_OPTANTE", "REGIME_REGULAR_2027", "EM_ANALISE"] | None = None
    margem_padrao_pct: float | None = Field(default=None, ge=0, le=500)
    dias_aviso_validade: int | None = Field(default=None, ge=1, le=180)
    emitir_nfce_ao_cobrar: bool | None = None
    imprimir_automatico: bool | None = None


class HistoricalRevenueItemIn(BaseModel):
    ano: int = Field(..., ge=2020, le=2035)
    mes: int = Field(..., ge=1, le=12)
    valor: float = Field(..., ge=0)
    observacao: str | None = Field(default=None, max_length=200)


class HistoricalRevenueBatchRequest(BaseModel):
    meses: list[HistoricalRevenueItemIn] = Field(..., min_length=1, max_length=24)


class FiscalGroupCreate(BaseModel):
    nome: str = Field(..., min_length=2, max_length=160)
    descricao: str | None = Field(default=None, max_length=400)
    ramo: str = Field(default="Geral", max_length=60)
    csosn_cst: str = Field(default="102", max_length=10)
    cfop_padrao: str = Field(default="5102", max_length=10)
    pis_cofins_cst: str = Field(default="49", max_length=10)
    st_recolhida: bool = False
    monofasico: bool = False
    aliquota_zero_pis_cofins: bool = False
    aliquota_icms: float = Field(default=0.0, ge=0, le=35)
    reducao_base_icms_pct: float = Field(default=0.0, ge=0, le=100)
    ibs_cbs_beneficio: Literal["PADRAO", "ALIQUOTA_ZERO", "REDUCAO_60"] = "PADRAO"
    conferido_contador: bool = False
    padrao: bool = False


class FiscalGroupUpdate(BaseModel):
    nome: str | None = Field(default=None, min_length=2, max_length=160)
    descricao: str | None = Field(default=None, max_length=400)
    ramo: str | None = Field(default=None, max_length=60)
    csosn_cst: str | None = Field(default=None, max_length=10)
    cfop_padrao: str | None = Field(default=None, max_length=10)
    pis_cofins_cst: str | None = Field(default=None, max_length=10)
    st_recolhida: bool | None = None
    monofasico: bool | None = None
    aliquota_zero_pis_cofins: bool | None = None
    aliquota_icms: float | None = Field(default=None, ge=0, le=35)
    reducao_base_icms_pct: float | None = Field(default=None, ge=0, le=100)
    ibs_cbs_beneficio: Literal["PADRAO", "ALIQUOTA_ZERO", "REDUCAO_60"] | None = None
    conferido_contador: bool | None = None
    padrao: bool | None = None


class BulkAssignGroupRequest(BaseModel):
    fiscal_group_id: int
    produto_ids: list[int] | None = None
    categoria: str | None = None
    somente_sem_grupo: bool = False


class RamoPresetRequest(BaseModel):
    ramo: Literal["MERCADO", "PADARIA", "CONVENIENCIA", "FARMACIA"] = "MERCADO"


@router.get("/configuracoes/publico", response_model=StorePublicOut)
def get_loja_publico(db: Session = Depends(get_db)):
    """Rota pública mínima (apenas razão social e nome fantasia para tela de login — sem CNPJ ou faturamento)."""
    st = get_or_create_store_settings(db)
    return StorePublicOut(nome_fantasia=st.nome_fantasia, razao_social=st.razao_social)


@router.get("/configuracoes/loja", response_model=StoreSettingsOut)
def get_loja_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retorna configurações da loja (exige autenticação; oculta dados fiscais sensíveis para Operador)."""
    st = get_or_create_store_settings(db)
    out = StoreSettingsOut.model_validate(st)
    if not user_has_permission(current_user, "EMPRESA_FISCAL"):
        out.faturamento_anterior_12m = 0.0
        out.csc_token = None
    elif out.csc_token:
        out.csc_token = f"••••{out.csc_token[-4:]}" if len(out.csc_token) > 4 else "••••"
    return out


_EMPRESA_FISCAL_FIELDS = {
    "nome_fantasia",
    "razao_social",
    "cnpj",
    "inscricao_estadual",
    "endereco",
    "cidade_uf",
    "uf",
    "telefone",
    "regime_tributario",
    "anexo_padrao",
    "focus_ambiente",
    "serie_nfce",
    "serie_nfe",
    "faturamento_anterior_12m",
    "certificado_tipo",
    "certificado_validade",
    "csc_id",
    "csc_token",
    "opcao_ibs_cbs_2027",
}
_CONFIG_LOJA_FIELDS = {
    "margem_padrao_pct",
    "dias_aviso_validade",
    "emitir_nfce_ao_cobrar",
    "imprimir_automatico",
}


@router.post("/configuracoes/certificado")
@require_permission("EMPRESA_FISCAL")
async def upload_certificado_a1(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Recebe arquivo do certificado digital A1 (.pfx/.p12) e senha pela tela, salvando fora do diretório público."""
    ensure_directories()
    cert_dir = DATA_DIR / "certs"
    cert_dir.mkdir(parents=True, exist_ok=True)
    form = await request.form()
    upload = form.get("file")
    senha = str(form.get("senha") or "").strip()
    validade = str(form.get("validade") or "").strip() or None
    if upload is None or not hasattr(upload, "read"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Selecione um arquivo .pfx ou .p12.")
    filename = Path(getattr(upload, "filename", "certificado.pfx") or "certificado.pfx").name
    if not filename.lower().endswith((".pfx", ".p12")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="O certificado A1 deve ser um arquivo .pfx ou .p12.")
    raw = await upload.read()
    if len(raw) < 32:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Arquivo de certificado inválido ou vazio.")
    dest = cert_dir / "certificado_a1.pfx"
    dest.write_bytes(raw)

    st = get_or_create_store_settings(db)
    st.certificado_tipo = "A1"
    st.certificado_arquivo = filename
    st.certificado_senha_definida = bool(senha)
    if validade:
        st.certificado_validade = validade
    log_audit(
        db,
        acao="ATUALIZAR_CONFIG_LOJA",
        detalhes={"certificado_tipo": "A1", "certificado_arquivo": filename, "senha_definida": bool(senha)},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    return {"ok": True, "certificado_arquivo": filename, "certificado_tipo": "A1", "certificado_senha_definida": bool(senha)}


@router.get("/configuracoes/receita-historica")
@require_permission("TRIBUTACAO")
def get_receita_historica(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = (
        db.query(HistoricalRevenue)
        .order_by(HistoricalRevenue.ano.desc(), HistoricalRevenue.mes.desc())
        .all()
    )
    return [
        {
            "id": r.id,
            "ano": r.ano,
            "mes": r.mes,
            "competencia": f"{r.mes:02d}/{r.ano}",
            "valor": r.valor,
            "observacao": r.observacao,
        }
        for r in rows
    ]


@router.put("/configuracoes/receita-historica")
@require_permission("TRIBUTACAO")
def upsert_receita_historica(
    payload: HistoricalRevenueBatchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    saved = 0
    for item in payload.meses:
        existing = (
            db.query(HistoricalRevenue)
            .filter(HistoricalRevenue.ano == item.ano, HistoricalRevenue.mes == item.mes)
            .first()
        )
        if existing is None:
            db.add(HistoricalRevenue(ano=item.ano, mes=item.mes, valor=round(item.valor, 2), observacao=item.observacao))
        else:
            existing.valor = round(item.valor, 2)
            existing.observacao = item.observacao
        saved += 1
    db.commit()
    return {"ok": True, "meses_salvos": saved}


@router.put("/configuracoes/loja", response_model=StoreSettingsOut)
def update_loja_settings(
    payload: StoreSettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    changes = payload.model_dump(exclude_unset=True)
    touched_fiscal = bool(set(changes.keys()) & _EMPRESA_FISCAL_FIELDS)
    touched_loja = bool(set(changes.keys()) & _CONFIG_LOJA_FIELDS)
    if touched_fiscal and not user_has_permission(current_user, "EMPRESA_FISCAL"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acesso negado: perfil '{current_user.role}' não pode alterar dados de Empresa e Fiscal.",
        )
    if touched_loja and not user_has_permission(current_user, "CONFIG_LOJA"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acesso negado: perfil '{current_user.role}' não pode alterar regras operacionais da loja.",
        )
    if not touched_fiscal and not touched_loja:
        if not (user_has_permission(current_user, "EMPRESA_FISCAL") or user_has_permission(current_user, "CONFIG_LOJA")):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Acesso negado para o perfil '{current_user.role}'.",
            )
    st = get_or_create_store_settings(db)
    if "cnpj" in changes and changes["cnpj"] is not None:
        changes["cnpj"] = "".join(c for c in changes["cnpj"] if c.isdigit()) or st.cnpj
    if "uf" in changes and changes["uf"] is not None:
        changes["uf"] = changes["uf"].strip().upper()
    prev_regime = st.regime_tributario
    prev_uf = st.uf
    for field, val in changes.items():
        setattr(st, field, val)
    if st.regime_tributario != prev_regime or st.uf != prev_uf:
        from app.services.tax_intelligence_service import sync_fiscal_groups_to_regime

        sync_fiscal_groups_to_regime(db, st.regime_tributario, st.uf)
    log_audit(
        db,
        acao="ATUALIZAR_CONFIG_LOJA",
        detalhes=changes,
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(st)
    return st


@router.get("/configuracoes/saude-fiscal")
@require_permission("EMPRESA_FISCAL")
def get_saude_fiscal(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_fiscal_health_checklist(db)


@router.post("/configuracoes/testar-sefaz")
@require_permission("EMPRESA_FISCAL")
def post_testar_sefaz(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return test_sefaz_connection(db)


@router.get("/tributacao/grupos")
@require_permission("TRIBUTACAO")
def get_fiscal_groups(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return list_fiscal_groups_with_counts(db)


@router.post("/tributacao/grupos", status_code=status.HTTP_201_CREATED)
@require_permission("TRIBUTACAO")
def create_fiscal_group(
    payload: FiscalGroupCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if db.query(FiscalGroup).filter(FiscalGroup.nome == payload.nome.strip()).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Já existe um grupo fiscal com este nome.")
    if payload.padrao:
        db.query(FiscalGroup).update({FiscalGroup.padrao: False})
    grp = FiscalGroup(**payload.model_dump())
    grp.nome = payload.nome.strip()
    db.add(grp)
    log_audit(
        db,
        acao="CRIAR_GRUPO_FISCAL",
        detalhes={"nome": grp.nome, "csosn_cst": grp.csosn_cst, "monofasico": grp.monofasico},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    db.refresh(grp)
    return {
        "id": grp.id,
        "nome": grp.nome,
        "descricao": grp.descricao,
        "ramo": grp.ramo,
        "csosn_cst": grp.csosn_cst,
        "cfop_padrao": grp.cfop_padrao,
        "pis_cofins_cst": grp.pis_cofins_cst,
        "st_recolhida": grp.st_recolhida,
        "monofasico": grp.monofasico,
        "aliquota_icms": grp.aliquota_icms,
        "conferido_contador": grp.conferido_contador,
        "padrao": grp.padrao,
    }


@router.put("/tributacao/grupos/{group_id}")
@require_permission("TRIBUTACAO")
def update_fiscal_group(
    group_id: int,
    payload: FiscalGroupUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    grp = db.query(FiscalGroup).filter(FiscalGroup.id == group_id).first()
    if grp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupo fiscal não encontrado.")
    data = payload.model_dump(exclude_unset=True)
    if data.get("padrao"):
        db.query(FiscalGroup).filter(FiscalGroup.id != group_id).update({FiscalGroup.padrao: False})
    for field, val in data.items():
        setattr(grp, field, val)
    db.commit()
    db.refresh(grp)
    return {
        "id": grp.id,
        "nome": grp.nome,
        "csosn_cst": grp.csosn_cst,
        "cfop_padrao": grp.cfop_padrao,
        "pis_cofins_cst": grp.pis_cofins_cst,
        "st_recolhida": grp.st_recolhida,
        "monofasico": grp.monofasico,
        "conferido_contador": grp.conferido_contador,
        "padrao": grp.padrao,
    }


@router.post("/tributacao/grupos/aplicar-em-massa")
@require_permission("TRIBUTACAO")
def bulk_assign_fiscal_group(
    payload: BulkAssignGroupRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    grp = db.query(FiscalGroup).filter(FiscalGroup.id == payload.fiscal_group_id).first()
    if grp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grupo fiscal não encontrado.")

    query = db.query(Product).filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
    if payload.produto_ids:
        query = query.filter(Product.id.in_(payload.produto_ids))
    elif payload.categoria:
        query = query.filter(Product.categoria == payload.categoria)
    elif payload.somente_sem_grupo:
        query = query.filter(Product.fiscal_group_id.is_(None))
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Informe produto_ids, categoria ou somente_sem_grupo=true.",
        )

    affected = query.update({Product.fiscal_group_id: grp.id}, synchronize_session=False)
    log_audit(
        db,
        acao="APLICAR_GRUPO_FISCAL_MASSA",
        detalhes={"grupo_id": grp.id, "grupo_nome": grp.nome, "produtos_atualizados": affected},
        user_id=current_user.id,
        username=current_user.username,
    )
    db.commit()
    return {"grupo_id": grp.id, "grupo_nome": grp.nome, "produtos_atualizados": affected}


@router.post("/tributacao/grupos/modelos-ramo")
@require_permission("TRIBUTACAO")
def post_modelos_ramo(
    payload: RamoPresetRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return load_ramo_presets(db, payload.ramo)


@router.post("/tributacao/sincronizar-regime")
@require_permission("TRIBUTACAO")
def post_sincronizar_regime(
    reclassificar_produtos_ncm: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Alinha grupos fiscais ao regime da loja (CSOSN vs CST) e opcionalmente sugere/aplica grupos por NCM."""
    from app.services.tax_intelligence_service import (
        find_matching_fiscal_group_for_ncm,
        sync_fiscal_groups_to_regime,
    )

    st = get_or_create_store_settings(db)
    sync_res = sync_fiscal_groups_to_regime(db, st.regime_tributario, st.uf)
    reclassificados = 0
    if reclassificar_produtos_ncm:
        prods = (
            db.query(Product)
            .filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
            .all()
        )
        for p in prods:
            if p.ncm:
                grp = find_matching_fiscal_group_for_ncm(db, p.ncm, st.regime_tributario, st.uf)
                if grp is not None and p.fiscal_group_id != grp.id:
                    p.fiscal_group_id = grp.id
                    reclassificados += 1
    db.commit()
    return {
        **sync_res,
        "produtos_reclassificados_ncm": reclassificados,
        "grupos": list_fiscal_groups_with_counts(db),
    }


@router.get("/tributacao/classificar-ncm")
@require_permission("TRIBUTACAO")
def get_classificar_ncm(
    ncm: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.tax_intelligence_service import classify_ncm_tax_profile

    st = get_or_create_store_settings(db)
    res = classify_ncm_tax_profile(ncm, regime=st.regime_tributario, uf=st.uf)
    if not res.get("valido", True):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=res.get("erro") or "NCM inválido. Informe exatamente 8 dígitos numéricos válidos.",
        )
    return res


@router.get("/tributacao/simular-produto/{produto_id}")
@require_permission("TRIBUTACAO")
def get_simular_produto_100(
    produto_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.tax_intelligence_service import simulate_product_tax_100

    prod = db.query(Product).filter(Product.id == produto_id).first()
    if prod is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Produto não encontrado.")
    st = get_or_create_store_settings(db)
    return simulate_product_tax_100(db, prod, st)


@router.get("/tributacao/apuracao-mensal")
@require_permission("TRIBUTACAO")
def get_apuracao_mensal(
    ano: int | None = None,
    mes: int | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from datetime import date as _date
    from app.services.tax_intelligence_service import get_monthly_tax_apuration

    hoje = _date.today()
    return get_monthly_tax_apuration(db, ano=ano or hoje.year, mes=mes or hoje.month)
