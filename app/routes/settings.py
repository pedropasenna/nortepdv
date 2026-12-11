"""Rotas de Configurações da Loja, Empresa/Fiscal e Grupos Fiscais (Tributação)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_permission, user_has_permission
from app.database import get_db
from app.models.product import Product
from app.models.settings import FiscalGroup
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
    margem_padrao_pct: float
    dias_aviso_validade: int
    juros_fiado_mensal_pct: float
    prazo_fiado_padrao_dias: int
    emitir_nfce_ao_cobrar: bool
    imprimir_automatico: bool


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
    margem_padrao_pct: float | None = Field(default=None, ge=0, le=500)
    dias_aviso_validade: int | None = Field(default=None, ge=1, le=180)
    juros_fiado_mensal_pct: float | None = Field(default=None, ge=0, le=50)
    prazo_fiado_padrao_dias: int | None = Field(default=None, ge=1, le=365)
    emitir_nfce_ao_cobrar: bool | None = None
    imprimir_automatico: bool | None = None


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


@router.get("/configuracoes/loja", response_model=StoreSettingsOut)
def get_loja_settings(
    db: Session = Depends(get_db),
):
    """Público para leitura básica (nome/CNPJ na tela de login e regras no balcão)."""
    return get_or_create_store_settings(db)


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
}
_CONFIG_LOJA_FIELDS = {
    "margem_padrao_pct",
    "dias_aviso_validade",
    "juros_fiado_mensal_pct",
    "prazo_fiado_padrao_dias",
    "emitir_nfce_ao_cobrar",
    "imprimir_automatico",
}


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
    return classify_ncm_tax_profile(ncm, regime=st.regime_tributario, uf=st.uf)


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
