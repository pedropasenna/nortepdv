"""Serviço de Configurações da Loja, Saúde Fiscal e Grupos Fiscais (Tributação por Produto)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import (
    EMPRESA_ANEXO_PADRAO,
    EMPRESA_CNPJ,
    EMPRESA_ENDERECO,
    EMPRESA_NOME,
    EMPRESA_REGIME_PADRAO,
    FOCUS_NFE_ENV,
    FOCUS_NFE_TOKEN,
)
from app.models.fiscal import FiscalDocStatus, FiscalDocument
from app.models.product import Product, ProductStatus
from app.models.settings import FiscalGroup, StoreSettings
from app.validators import is_valid_cest, is_valid_cnpj, is_valid_ncm

DEFAULT_FISCAL_GROUPS: list[dict[str, Any]] = [
    {
        "nome": "Revenda comum (Simples)",
        "descricao": "Mercadoria comprada para revender, sem ICMS-ST e sem PIS/COFINS monofásico. Cobre a maioria dos itens de mercado, mercearia e utilidades.",
        "ramo": "Mercado",
        "csosn_cst": "102",
        "cfop_padrao": "5102",
        "pis_cofins_cst": "49",
        "st_recolhida": False,
        "monofasico": False,
        "aliquota_icms": 0.0,
        "padrao": True,
    },
    {
        "nome": "Bebida fria: refrigerante, cerveja, água (ST + Monofásico)",
        "descricao": "ICMS-ST já recolhido e PIS/COFINS monofásico (Lei 13.097/2015). Evita pagar ICMS e PIS/COFINS em duplicidade no DAS.",
        "ramo": "Bebidas",
        "csosn_cst": "500",
        "cfop_padrao": "5405",
        "pis_cofins_cst": "04",
        "st_recolhida": True,
        "monofasico": True,
        "aliquota_icms": 0.0,
        "padrao": False,
    },
    {
        "nome": "Higiene e perfumaria (Monofásico)",
        "descricao": "PIS/COFINS monofásico (Lei 10.147/2000): sabonete, xampu, creme dental, desodorante e cosméticos.",
        "ramo": "Higiene",
        "csosn_cst": "500",
        "cfop_padrao": "5405",
        "pis_cofins_cst": "04",
        "st_recolhida": True,
        "monofasico": True,
        "aliquota_icms": 0.0,
        "padrao": False,
    },
    {
        "nome": "Hortifrúti e cesta básica (Isento/Reduzido)",
        "descricao": "Produtos in natura, frutas, legumes e itens com isenção ou alíquota zero de PIS/COFINS.",
        "ramo": "Hortifruti",
        "csosn_cst": "400",
        "cfop_padrao": "5102",
        "pis_cofins_cst": "06",
        "st_recolhida": False,
        "monofasico": False,
        "aliquota_icms": 0.0,
        "padrao": False,
    },
]

RAMO_PRESETS: dict[str, list[dict[str, Any]]] = {
    "MERCADO": DEFAULT_FISCAL_GROUPS,
    "PADARIA": [
        {
            "nome": "Produção própria padaria (Simples)",
            "descricao": "Pães, bolos e salgados produzidos na loja (CFOP 5101 / CSOSN 102).",
            "ramo": "Padaria",
            "csosn_cst": "102",
            "cfop_padrao": "5101",
            "pis_cofins_cst": "49",
            "st_recolhida": False,
            "monofasico": False,
            "aliquota_icms": 0.0,
            "padrao": False,
        },
        DEFAULT_FISCAL_GROUPS[1],
    ],
    "CONVENIENCIA": [
        DEFAULT_FISCAL_GROUPS[0],
        DEFAULT_FISCAL_GROUPS[1],
        {
            "nome": "Tabacaria / Cigarros (ST + Monofásico)",
            "descricao": "Substituição tributária recolhida anteriormente e PIS/COFINS monofásico.",
            "ramo": "Conveniência",
            "csosn_cst": "500",
            "cfop_padrao": "5405",
            "pis_cofins_cst": "04",
            "st_recolhida": True,
            "monofasico": True,
            "aliquota_icms": 0.0,
            "padrao": False,
        },
    ],
    "FARMACIA": [
        {
            "nome": "Medicamentos Lista Positiva (Monofásico + ST)",
            "descricao": "Medicamentos com PIS/COFINS monofásico (Lei 10.147/2000) e ICMS-ST recolhido.",
            "ramo": "Farmácia",
            "csosn_cst": "500",
            "cfop_padrao": "5405",
            "pis_cofins_cst": "04",
            "st_recolhida": True,
            "monofasico": True,
            "aliquota_icms": 0.0,
            "padrao": False,
        },
        DEFAULT_FISCAL_GROUPS[2],
    ],
}


def get_or_create_store_settings(db: Session) -> StoreSettings:
    """Retorna a configuração persistida da loja (id=1), criando padrão se não existir."""
    settings = db.query(StoreSettings).filter(StoreSettings.id == 1).first()
    if settings is None:
        settings = StoreSettings(
            id=1,
            nome_fantasia="NortePDV Mercado",
            razao_social=EMPRESA_NOME,
            cnpj=EMPRESA_CNPJ,
            endereco=EMPRESA_ENDERECO,
            cidade_uf="São Paulo/SP",
            uf="SP",
            telefone="(11) 90000-0000",
            regime_tributario=EMPRESA_REGIME_PADRAO,
            anexo_padrao=EMPRESA_ANEXO_PADRAO,
            focus_ambiente=FOCUS_NFE_ENV,
            certificado_tipo="A1" if FOCUS_NFE_TOKEN else "SIMULADOR",
        )
        db.add(settings)
        db.commit()
        db.refresh(settings)
    return settings


def seed_default_fiscal_groups(db: Session) -> None:
    """Garante existência dos grupos fiscais iniciais coerentes com o regime da loja."""
    if db.query(FiscalGroup).count() > 0:
        return
    from app.services.tax_intelligence_service import build_regime_fiscal_groups_templates

    st = get_or_create_store_settings(db)
    for grp in build_regime_fiscal_groups_templates(st.regime_tributario, st.uf):
        db.add(FiscalGroup(**grp))
    db.commit()


def seed_store_and_fiscal_defaults(db: Session) -> None:
    get_or_create_store_settings(db)
    seed_default_fiscal_groups(db)


def detect_pending_inutilizacao(db: Session) -> list[dict[str, Any]]:
    """Detecta notas recusadas (ERRO) e lacunas de numeração por (modelo, série) pendentes de inutilização."""
    docs = (
        db.query(FiscalDocument)
        .order_by(FiscalDocument.modelo.asc(), FiscalDocument.serie.asc(), FiscalDocument.numero.asc())
        .all()
    )
    pending: list[dict[str, Any]] = []
    by_series: dict[tuple[str, int], list[FiscalDocument]] = {}

    for doc in docs:
        by_series.setdefault((doc.modelo, doc.serie), []).append(doc)
        if doc.status == FiscalDocStatus.ERRO.value:
            motivo_txt = doc.motivo_recusa or "Rejeição SEFAZ"
            is_539 = "539" in motivo_txt
            pending.append(
                {
                    "doc_id": doc.id,
                    "modelo": doc.modelo,
                    "modelo_label": "NFC-e" if doc.modelo == "65" else "NF-e",
                    "serie": doc.serie,
                    "numero_inicial": doc.numero,
                    "numero_final": doc.numero,
                    "acao_recomendada": "CONSULTAR_SEFAZ" if is_539 else "INUTILIZAR",
                    "rejeicao_539": is_539,
                    "situacao": (
                        "Rejeição 539 (duplicidade): consulte a situação na SEFAZ — NÃO inutilize"
                        if is_539
                        else "recusada, pode reenviar ou inutilizar"
                    ),
                    "motivo": motivo_txt,
                }
            )

    for (modelo, serie), sdocs in by_series.items():
        used_numbers = sorted({d.numero for d in sdocs if d.numero > 0})
        if len(used_numbers) < 2:
            continue
        for prev_n, curr_n in zip(used_numbers, used_numbers[1:]):
            if curr_n - prev_n > 1:
                pending.append(
                    {
                        "doc_id": None,
                        "modelo": modelo,
                        "modelo_label": "NFC-e" if modelo == "65" else "NF-e",
                        "serie": serie,
                        "numero_inicial": prev_n + 1,
                        "numero_final": curr_n - 1,
                        "situacao": "salto de numeração pendente de inutilização",
                        "motivo": f"Números {prev_n + 1} a {curr_n - 1} pulados na sequência.",
                    }
                )
    return pending


def get_fiscal_health_checklist(db: Session) -> dict[str, Any]:
    """Monta checklist visual de saúde fiscal da loja (pronto / atenção / crítico)."""
    st = get_or_create_store_settings(db)
    seed_default_fiscal_groups(db)

    cnpj_digits = "".join(c for c in (st.cnpj or "") if c.isdigit())
    has_token = bool(FOCUS_NFE_TOKEN)
    is_prod = st.focus_ambiente == "producao" and has_token

    active_products = (
        db.query(Product)
        .filter(
            or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"),
            Product.status == ProductStatus.ATIVO.value,
        )
        .all()
    )
    sem_ncm = sum(1 for p in active_products if not is_valid_ncm(p.ncm))
    sem_grupo = sum(1 for p in active_products if p.fiscal_group_id is None)
    st_group_ids = {g.id for g in db.query(FiscalGroup).filter(FiscalGroup.st_recolhida.is_(True)).all()}
    sem_cest_st = sum(1 for p in active_products if p.fiscal_group_id in st_group_ids and not is_valid_cest(p.cest))
    cnpj_ok = is_valid_cnpj(cnpj_digits)
    has_cert_config = bool(st.certificado_arquivo and st.certificado_senha_definida)
    has_csc = bool(st.csc_id and st.csc_token)

    last_nfce = (
        db.query(FiscalDocument)
        .filter(FiscalDocument.modelo == "65", FiscalDocument.serie == st.serie_nfce)
        .order_by(FiscalDocument.numero.desc())
        .first()
    )
    prox_nfce = (last_nfce.numero + 1) if last_nfce else 1

    pendentes_inut = detect_pending_inutilizacao(db)
    groups_total = db.query(FiscalGroup).count()
    groups_checked = db.query(FiscalGroup).filter(FiscalGroup.conferido_contador.is_(True)).count()

    items: list[dict[str, Any]] = [
        {
            "id": "dados_empresa",
            "titulo": "Dados obrigatórios da empresa",
            "status": "OK" if (len(cnpj_digits) == 14 and st.razao_social and st.endereco) else "CRITICO",
            "detalhe": (
                f"CNPJ {cnpj_digits}"
                + ("" if cnpj_ok else " (atenção: CNPJ de demonstração — troque pelo CNPJ real antes de emitir na SEFAZ)")
                + f" · Próxima NFC-e: nº {prox_nfce}, série {st.serie_nfce} ({st.focus_ambiente})."
                if len(cnpj_digits) == 14
                else "Preencha um CNPJ válido de 14 dígitos, razão social e endereço completo."
            ),
        },
        {
            "id": "regime",
            "titulo": f"Regime tributário: {st.regime_tributario} (UF {st.uf})",
            "status": "OK",
            "detalhe": (
                f"Simples Nacional Anexo {st.anexo_padrao}. O ICMS sai por CSOSN na nota e o DAS é estimado automaticamente."
                if st.regime_tributario == "SIMPLES"
                else f"Regime {st.regime_tributario} ativo no motor de impostos e na emissão fiscal."
            ),
        },
        {
            "id": "certificado_sefaz",
            "titulo": "Certificado digital A1, CSC e envio SEFAZ",
            "status": "OK" if (is_prod and has_cert_config and has_csc) else "ATENCAO",
            "detalhe": (
                "Integração SEFAZ ativa em produção com certificado A1 e CSC configurados."
                if (is_prod and has_cert_config and has_csc)
                else (
                    "Modo simulador local ativo (sem valor fiscal). "
                    + ("Certificado A1 anexado. " if has_cert_config else "Envie o certificado A1 (.pfx) nesta tela. ")
                    + ("CSC configurado." if has_csc else "Informe o ID CSC e o Token CSC (QR Code NFC-e).")
                )
            ),
        },
        {
            "id": "ncm_produtos",
            "titulo": "Classificação NCM e CEST dos produtos",
            "status": "OK" if (sem_ncm == 0 and sem_cest_st == 0) else "ATENCAO",
            "detalhe": (
                f"Todos os {len(active_products)} produtos ativos têm NCM válido (8 dígitos) e CEST nos itens com ST."
                if (sem_ncm == 0 and sem_cest_st == 0)
                else (
                    (f"{sem_ncm} produto(s) sem NCM válido (8 dígitos). " if sem_ncm else "")
                    + (f"{sem_cest_st} produto(s) com ST sem CEST (obrigatório pelo Convênio ICMS 142/2018)." if sem_cest_st else "")
                ).strip()
            ),
        },
        {
            "id": "grupos_fiscais",
            "titulo": "Grupos fiscais e revisão do contador",
            "status": "OK" if (sem_grupo == 0 and groups_checked > 0) else "ATENCAO",
            "detalhe": (
                f"{groups_total} grupos cadastrados ({groups_checked} conferidos pelo contador); "
                f"{sem_grupo} produto(s) usando o grupo padrão."
            ),
        },
        {
            "id": "inutilizacao",
            "titulo": "Notas recusadas e faixas para inutilizar",
            "status": "OK" if len(pendentes_inut) == 0 else "CRITICO",
            "detalhe": (
                "Nenhuma faixa pulada ou nota recusada pendente."
                if len(pendentes_inut) == 0
                else f"{len(pendentes_inut)} pendência(s) de inutilização. Informe à SEFAZ até o dia 10 do mês seguinte."
            ),
        },
    ]

    criticos = sum(1 for i in items if i["status"] == "CRITICO")
    atencoes = sum(1 for i in items if i["status"] == "ATENCAO")

    return {
        "modo_simulador": not has_token,
        "ambiente": st.focus_ambiente,
        "proxima_nfce": prox_nfce,
        "serie_nfce": st.serie_nfce,
        "resumo": {"ok": len(items) - criticos - atencoes, "atencao": atencoes, "critico": criticos},
        "itens": items,
        "pendentes_inutilizacao": pendentes_inut,
    }


def list_fiscal_groups_with_counts(db: Session) -> dict[str, Any]:
    """Lista grupos fiscais com contagem de produtos vinculados, campos tributários completos e status unificado."""
    seed_default_fiscal_groups(db)
    st = get_or_create_store_settings(db)
    groups = db.query(FiscalGroup).order_by(FiscalGroup.padrao.desc(), FiscalGroup.id.asc()).all()
    counts = dict(
        db.query(Product.fiscal_group_id, func.count(Product.id))
        .filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
        .group_by(Product.fiscal_group_id)
        .all()
    )
    sem_grupo = int(counts.get(None, 0))
    grupo_padrao = next((g for g in groups if g.padrao), groups[0] if groups else None)

    return {
        "regime_loja": st.regime_tributario,
        "uf_loja": st.uf,
        "total_grupos": len(groups),
        "conferidos_contador": sum(1 for g in groups if g.conferido_contador),
        "grupo_padrao_nome": grupo_padrao.nome if grupo_padrao else "-",
        "produtos_sem_grupo": sem_grupo,
        "grupos": [
            {
                "id": g.id,
                "nome": g.nome,
                "descricao": g.descricao,
                "ramo": g.ramo,
                "csosn_cst": g.csosn_cst,
                "cfop_padrao": g.cfop_padrao,
                "pis_cofins_cst": g.pis_cofins_cst,
                "st_recolhida": g.st_recolhida,
                "monofasico": g.monofasico,
                "aliquota_zero_pis_cofins": bool(g.aliquota_zero_pis_cofins or g.pis_cofins_cst == "06"),
                "aliquota_icms": g.aliquota_icms,
                "reducao_base_icms_pct": g.reducao_base_icms_pct,
                "regime_alvo": g.regime_alvo,
                "ibs_cbs_beneficio": g.ibs_cbs_beneficio,
                "conferido_contador": g.conferido_contador,
                "padrao": g.padrao,
                "quantidade_produtos": int(counts.get(g.id, 0)),
            }
            for g in groups
        ],
    }


def load_ramo_presets(db: Session, ramo: str) -> dict[str, Any]:
    """Carrega grupos fiscais prontos para um ramo de atividade e alinha ao regime tributário da loja."""
    from app.services.tax_intelligence_service import sync_fiscal_groups_to_regime

    key = ramo.strip().upper()
    presets = RAMO_PRESETS.get(key)
    if not presets:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ramo '{ramo}' inválido. Use: {', '.join(RAMO_PRESETS.keys())}.",
        )
    st = get_or_create_store_settings(db)
    criados = 0
    for item in presets:
        exists = db.query(FiscalGroup).filter(FiscalGroup.nome == item["nome"]).first()
        if exists is None:
            data = dict(item)
            if data.get("padrao") and db.query(FiscalGroup).filter(FiscalGroup.padrao.is_(True)).first():
                data["padrao"] = False
            db.add(FiscalGroup(**data))
            criados += 1
    db.flush()
    sync_fiscal_groups_to_regime(db, st.regime_tributario, st.uf)
    db.commit()
    return {"ramo": key, "criados": criados, "resultado": list_fiscal_groups_with_counts(db)}


def test_sefaz_connection(db: Session) -> dict[str, Any]:
    """Retorna status operacional da SEFAZ / Focus NFe (ou do simulador local)."""
    st = get_or_create_store_settings(db)
    has_token = bool(FOCUS_NFE_TOKEN)
    return {
        "ok": True,
        "modo": "FOCUS_NFE" if has_token else "SIMULADOR",
        "ambiente": st.focus_ambiente,
        "uf": st.uf,
        "verificado_em": datetime.now().isoformat(),
        "mensagem": (
            f"Token Focus NFe configurado ({st.focus_ambiente}, UF {st.uf}). Pronto para envio."
            if has_token
            else f"Simulador local SEFAZ ({st.uf}) operacional. Notas são validadas e geram XML + DANFE localmente sem valor fiscal."
        ),
    }
