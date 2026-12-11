"""Inteligência Tributária e Contábil (Relatório 1):
- Classificação automática por NCM (Cesta Básica Lei 10.925/2004, Monofásico Leis 10.147/2000 e 13.097/2015, IBS/CBS LC 214/2025)
- Grupos fiscais alinhados ao regime tributário (CSOSN no Simples/MEI vs CST 00/20/60 + PIS/COFINS 01/04/06 no Presumido/Real)
- Apuração mensal/trimestral com segregação por CST, Tema 69 STF, IRPJ/CSLL trimestral, RBT12 + limites MEI/Simples e guias com vencimento
- Cruzamento Cartão/PIX x Notas Fiscais autorizadas (antecipação de malha SEFAZ)
- Simulação de perfil fiscal por produto (venda de R$ 100)
"""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.cash import Sale, SaleItem, SalePayment, SaleStatus
from app.models.fiscal import FiscalDocStatus, FiscalDocument
from app.models.nfe import ImportedNFe
from app.models.product import Product
from app.models.settings import FiscalGroup, StoreSettings
from app.services.tax_service import TaxCalculator

# Prefixos NCM — Cesta Básica com Alíquota Zero PIS/COFINS (Lei 10.925/2004) e IBS/CBS Zero (LC 214/2025)
CESTA_BASICA_NCM_PREFIXES: tuple[str, ...] = (
    "1006",  # Arroz
    "0713",  # Feijão e leguminosas secas
    "0201", "0202", "0203", "0204", "0207",  # Carnes bovina, suína, ovina, aves
    "0401", "0402", "0405", "0406", "0407",  # Leite, manteiga, queijos, ovos
    "0701", "0702", "0703", "0704", "0705", "0706", "0707", "0708", "0709", "0714",  # Hortaliças e raízes
    "0801", "0802", "0803", "0804", "0805", "0806", "0807", "0808", "0809", "0810",  # Frutas in natura
    "0901",  # Café
    "1101", "1102", "1106",  # Farinhas de trigo, milho, mandioca
    "1507",  # Óleo de soja
    "1701",  # Açúcar
    "1902", "19059090",  # Massas alimentícias e pão comum (biscoitos 19053100 são tributados)
    "2501",  # Sal de cozinha
)

# Prefixos NCM — PIS/COFINS Monofásico (Lei 13.097/2015 Bebidas Frias + Lei 10.147/2000 Higiene/Farma)
MONOFASICO_BEBIDAS_PREFIXES: tuple[str, ...] = ("2201", "2202", "2203")
MONOFASICO_HIGIENE_PREFIXES: tuple[str, ...] = ("3303", "3304", "3305", "3306", "3307", "3401")
MONOFASICO_FARMA_PREFIXES: tuple[str, ...] = ("3003", "3004")
MONOFASICO_AUTO_COMB_PREFIXES: tuple[str, ...] = ("2710", "4011", "8708")

# Alíquota modal interna de ICMS por UF (referência 2025/2026)
UF_ICMS_MODAL: dict[str, float] = {
    "SP": 18.0, "MG": 18.0, "RS": 17.0, "SC": 17.0, "PR": 19.5,
    "RJ": 20.0, "BA": 20.5, "PA": 19.0, "CE": 20.0, "PE": 20.5,
    "GO": 19.0, "DF": 20.0, "ES": 17.0, "MT": 17.0, "MS": 17.0,
}

SIMPLES_SUBLIMITE_ICMS: float = 3_600_000.00
SIMPLES_TETO_ANUAL: float = 4_800_000.00
MEI_LIMITE_ANUAL: float = 81_000.00


def is_normal_regime(regime: str | None) -> bool:
    return (regime or "SIMPLES").strip().upper() in ("PRESUMIDO", "LUCRO_PRESUMIDO", "REAL", "LUCRO_REAL")


def _digits(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _adjust_business_day(d: date, backward: bool = False) -> date:
    """Ajusta vencimento para dia útil (seg-sex)."""
    step = -1 if backward else 1
    while d.weekday() >= 5:
        d = d + timedelta(days=step)
    return d


def classify_ncm_tax_profile(
    ncm: str | None,
    *,
    regime: str = "SIMPLES",
    uf: str = "SP",
) -> dict[str, Any]:
    """Classifica automaticamente um NCM para PIS/COFINS, ICMS, ST e Reforma Tributária (IBS/CBS)."""
    clean = _digits(ncm)
    normal = is_normal_regime(regime)
    icms_modal = UF_ICMS_MODAL.get((uf or "SP").strip().upper(), 18.0)

    # 1. Cesta Básica / Hortifrúti (Lei 10.925/2004 + LC 214/2025)
    if clean and clean.startswith(CESTA_BASICA_NCM_PREFIXES):
        # Redução de base estadual típica para atingir carga efetiva de ~7% na cesta básica
        reducao_icms = round(max(0.0, (1.0 - (7.0 / icms_modal)) * 100.0), 2) if icms_modal > 7.0 else 0.0
        return {
            "categoria_fiscal": "CESTA_BASICA_ALIQUOTA_ZERO",
            "label": "Cesta Básica / Hortifrúti (Alíquota Zero PIS/COFINS)",
            "base_legal": "Lei 10.925/2004 (PIS/COFINS 0%) · LC 214/2025 (IBS/CBS 0%)",
            "pis_cofins_cst": "06",
            "aliquota_zero_pis_cofins": True,
            "monofasico": False,
            "st_recolhida": False,
            "csosn_cst": "20" if normal else "400",
            "cfop_padrao": "5102",
            "aliquota_icms": icms_modal if normal else 0.0,
            "reducao_base_icms_pct": reducao_icms if normal else 0.0,
            "ibs_cbs_beneficio": "ALIQUOTA_ZERO",
            "grupo_sugerido_chave": "CESTA_BASICA",
        }

    # 2. Bebidas Frias Monofásico + ST (Lei 13.097/2015)
    if clean and clean.startswith(MONOFASICO_BEBIDAS_PREFIXES):
        return {
            "categoria_fiscal": "MONOFASICO_BEBIDAS",
            "label": "Bebidas Frias (Monofásico + ICMS-ST)",
            "base_legal": "Lei 13.097/2015 (PIS/COFINS monofásico CST 04) + ICMS-ST",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "grupo_sugerido_chave": "BEBIDAS",
        }

    # 3. Higiene e Perfumaria Monofásico (Lei 10.147/2000 + Redução 60% LC 214/2025)
    if clean and clean.startswith(MONOFASICO_HIGIENE_PREFIXES):
        return {
            "categoria_fiscal": "MONOFASICO_HIGIENE",
            "label": "Higiene e Perfumaria (Monofásico PIS/COFINS)",
            "base_legal": "Lei 10.147/2000 (Monofásico CST 04) · LC 214/2025 (Redução 60% higiene)",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "REDUCAO_60",
            "grupo_sugerido_chave": "HIGIENE",
        }

    # 4. Medicamentos Monofásico (Lei 10.147/2000 + Redução 60% LC 214/2025)
    if clean and clean.startswith(MONOFASICO_FARMA_PREFIXES):
        return {
            "categoria_fiscal": "MONOFASICO_FARMA",
            "label": "Medicamentos (Monofásico + ST)",
            "base_legal": "Lei 10.147/2000 (Monofásico CST 04) · LC 214/2025 (Redução 60%)",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "REDUCAO_60",
            "grupo_sugerido_chave": "HIGIENE",
        }

    # 5. Combustíveis / Autopeças Monofásico
    if clean and clean.startswith(MONOFASICO_AUTO_COMB_PREFIXES):
        return {
            "categoria_fiscal": "MONOFASICO_AUTO_COMB",
            "label": "Autopeças / Combustíveis (Monofásico)",
            "base_legal": "Lei 10.485/2002 (PIS/COFINS monofásico CST 04)",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "grupo_sugerido_chave": "BEBIDAS",
        }

    # 6. Revenda comum tributada
    return {
        "categoria_fiscal": "REVENDA_COMUM",
        "label": "Revenda comum tributada",
        "base_legal": (
            "Regime Normal: ICMS CST 00 e PIS/COFINS CST 01 (tributado)"
            if normal
            else "Simples Nacional: CSOSN 102 (tributado no DAS)"
        ),
        "pis_cofins_cst": "01" if normal else "49",
        "aliquota_zero_pis_cofins": False,
        "monofasico": False,
        "st_recolhida": False,
        "csosn_cst": "00" if normal else "102",
        "cfop_padrao": "5102",
        "aliquota_icms": icms_modal if normal else 0.0,
        "reducao_base_icms_pct": 0.0,
        "ibs_cbs_beneficio": "PADRAO",
        "grupo_sugerido_chave": "REVENDA_COMUM",
    }


def check_supplier_cst_divergence(
    ncm: str | None,
    supplier_pis_cst: str | None,
    *,
    regime: str = "SIMPLES",
    uf: str = "SP",
) -> dict[str, Any]:
    """Detecta divergência entre o CST informado no XML do fornecedor e a regra legal do NCM (Erros #3 e #4)."""
    profile = classify_ncm_tax_profile(ncm, regime=regime, uf=uf)
    sup_cst = (supplier_pis_cst or "").strip().zfill(2) if supplier_pis_cst else ""
    alertas: list[str] = []

    if profile["monofasico"] and sup_cst in ("01", "02", "49", ""):
        alertas.append(
            f"Divergência NCM {ncm}: fornecedor enviou PIS/COFINS CST '{sup_cst or 'N/I'}', mas o NCM é MONOFÁSICO "
            f"({profile['base_legal']}). Classificado como CST 04 para evitar pagar PIS/COFINS em duplicidade."
        )
    elif profile["aliquota_zero_pis_cofins"] and sup_cst in ("01", "02", "49", ""):
        alertas.append(
            f"Benefício Cesta Básica (NCM {ncm}): fornecedor enviou CST '{sup_cst or 'N/I'}', mas o item tem ALÍQUOTA ZERO "
            f"de PIS/COFINS (Lei 10.925/2004 → CST 06). Sugerido enquadramento com alíquota zero."
        )

    return {
        "ncm_classificacao": profile,
        "cst_pis_fornecedor": sup_cst or None,
        "divergencia_detectada": len(alertas) > 0,
        "alertas_fiscais": alertas,
    }


def build_regime_fiscal_groups_templates(regime: str, uf: str = "SP") -> list[dict[str, Any]]:
    """Retorna os 4 grupos fiscais padrão coerentes com o regime da loja (CSOSN no Simples/MEI; CST no Presumido/Real)."""
    normal = is_normal_regime(regime)
    icms_modal = UF_ICMS_MODAL.get((uf or "SP").strip().upper(), 18.0)
    reducao_cesta = round(max(0.0, (1.0 - (7.0 / icms_modal)) * 100.0), 2) if icms_modal > 7.0 else 0.0

    if normal:
        reg_label = "Lucro Presumido/Real"
        return [
            {
                "nome": f"Revenda comum ({reg_label})",
                "descricao": f"Mercadoria tributada normalmente no {reg_label}: ICMS CST 00 ({icms_modal:.1f}%) e PIS/COFINS CST 01 (tributado).",
                "ramo": "Mercado",
                "csosn_cst": "00",
                "cfop_padrao": "5102",
                "pis_cofins_cst": "01",
                "st_recolhida": False,
                "monofasico": False,
                "aliquota_zero_pis_cofins": False,
                "aliquota_icms": icms_modal,
                "reducao_base_icms_pct": 0.0,
                "regime_alvo": "NORMAL",
                "ibs_cbs_beneficio": "PADRAO",
                "padrao": True,
            },
            {
                "nome": "Bebida fria: refrigerante, cerveja, água (ST + Monofásico)",
                "descricao": "ICMS-ST já recolhido (CST 60 / CFOP 5405) e PIS/COFINS monofásico CST 04 (Lei 13.097/2015).",
                "ramo": "Bebidas",
                "csosn_cst": "60",
                "cfop_padrao": "5405",
                "pis_cofins_cst": "04",
                "st_recolhida": True,
                "monofasico": True,
                "aliquota_zero_pis_cofins": False,
                "aliquota_icms": 0.0,
                "reducao_base_icms_pct": 0.0,
                "regime_alvo": "NORMAL",
                "ibs_cbs_beneficio": "PADRAO",
                "padrao": False,
            },
            {
                "nome": "Higiene e perfumaria (Monofásico)",
                "descricao": "PIS/COFINS monofásico CST 04 (Lei 10.147/2000), ICMS-ST (CST 60) e redução 60% IBS/CBS (LC 214/2025).",
                "ramo": "Higiene",
                "csosn_cst": "60",
                "cfop_padrao": "5405",
                "pis_cofins_cst": "04",
                "st_recolhida": True,
                "monofasico": True,
                "aliquota_zero_pis_cofins": False,
                "aliquota_icms": 0.0,
                "reducao_base_icms_pct": 0.0,
                "regime_alvo": "NORMAL",
                "ibs_cbs_beneficio": "REDUCAO_60",
                "padrao": False,
            },
            {
                "nome": "Hortifrúti e cesta básica (Alíquota Zero PIS/COFINS)",
                "descricao": f"PIS/COFINS alíquota zero CST 06 (Lei 10.925/2004), redução de base ICMS ({reducao_cesta:.1f}% → carga ~7%) e IBS/CBS zero (LC 214/2025).",
                "ramo": "Hortifruti",
                "csosn_cst": "20",
                "cfop_padrao": "5102",
                "pis_cofins_cst": "06",
                "st_recolhida": False,
                "monofasico": False,
                "aliquota_zero_pis_cofins": True,
                "aliquota_icms": icms_modal,
                "reducao_base_icms_pct": reducao_cesta,
                "regime_alvo": "NORMAL",
                "ibs_cbs_beneficio": "ALIQUOTA_ZERO",
                "padrao": False,
            },
        ]

    # Simples Nacional / MEI
    return [
        {
            "nome": "Revenda comum (Simples)",
            "descricao": "Mercadoria comprada para revender no Simples/MEI: CSOSN 102, CFOP 5102, sem ST e sem monofásico.",
            "ramo": "Mercado",
            "csosn_cst": "102",
            "cfop_padrao": "5102",
            "pis_cofins_cst": "49",
            "st_recolhida": False,
            "monofasico": False,
            "aliquota_zero_pis_cofins": False,
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "regime_alvo": "SIMPLES",
            "ibs_cbs_beneficio": "PADRAO",
            "padrao": True,
        },
        {
            "nome": "Bebida fria: refrigerante, cerveja, água (ST + Monofásico)",
            "descricao": "ICMS-ST já recolhido (CSOSN 500) e PIS/COFINS monofásico CST 04 (Lei 13.097/2015). Evita pagar duplicado no DAS.",
            "ramo": "Bebidas",
            "csosn_cst": "500",
            "cfop_padrao": "5405",
            "pis_cofins_cst": "04",
            "st_recolhida": True,
            "monofasico": True,
            "aliquota_zero_pis_cofins": False,
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "regime_alvo": "SIMPLES",
            "ibs_cbs_beneficio": "PADRAO",
            "padrao": False,
        },
        {
            "nome": "Higiene e perfumaria (Monofásico)",
            "descricao": "PIS/COFINS monofásico CST 04 (Lei 10.147/2000), CSOSN 500 e redução 60% IBS/CBS (LC 214/2025).",
            "ramo": "Higiene",
            "csosn_cst": "500",
            "cfop_padrao": "5405",
            "pis_cofins_cst": "04",
            "st_recolhida": True,
            "monofasico": True,
            "aliquota_zero_pis_cofins": False,
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "regime_alvo": "SIMPLES",
            "ibs_cbs_beneficio": "REDUCAO_60",
            "padrao": False,
        },
        {
            "nome": "Hortifrúti e cesta básica (Alíquota Zero PIS/COFINS)",
            "descricao": "Produtos in natura e cesta básica: CSOSN 400, PIS/COFINS alíquota zero CST 06 (Lei 10.925/2004) e IBS/CBS zero.",
            "ramo": "Hortifruti",
            "csosn_cst": "400",
            "cfop_padrao": "5102",
            "pis_cofins_cst": "06",
            "st_recolhida": False,
            "monofasico": False,
            "aliquota_zero_pis_cofins": True,
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "regime_alvo": "SIMPLES",
            "ibs_cbs_beneficio": "ALIQUOTA_ZERO",
            "padrao": False,
        },
    ]


def sync_fiscal_groups_to_regime(db: Session, regime: str, uf: str = "SP") -> dict[str, Any]:
    """Alinha os grupos fiscais existentes ao regime escolhido (Erro #2: CST no Presumido/Real, CSOSN no Simples/MEI)."""
    normal = is_normal_regime(regime)
    icms_modal = UF_ICMS_MODAL.get((uf or "SP").strip().upper(), 18.0)
    reducao_cesta = round(max(0.0, (1.0 - (7.0 / icms_modal)) * 100.0), 2) if icms_modal > 7.0 else 0.0
    groups = db.query(FiscalGroup).all()
    updated = 0

    for g in groups:
        if normal:
            g.regime_alvo = "NORMAL"
            if g.st_recolhida:
                g.csosn_cst = "60"
                g.cfop_padrao = "5405"
                g.aliquota_icms = 0.0
            elif g.aliquota_zero_pis_cofins or g.pis_cofins_cst == "06" or "cesta" in g.nome.lower() or "hortifr" in g.nome.lower():
                g.csosn_cst = "20"
                g.pis_cofins_cst = "06"
                g.aliquota_zero_pis_cofins = True
                g.aliquota_icms = icms_modal
                g.reducao_base_icms_pct = reducao_cesta
                g.ibs_cbs_beneficio = "ALIQUOTA_ZERO"
            else:
                g.csosn_cst = "00"
                g.aliquota_icms = icms_modal
                if not g.monofasico and not g.aliquota_zero_pis_cofins:
                    # Corrige Erro #1: no Regime Normal revenda tributada usa CST 01 (nunca 49)
                    g.pis_cofins_cst = "01"
            if g.monofasico:
                g.pis_cofins_cst = "04"
            if "(Simples)" in g.nome:
                g.nome = g.nome.replace("(Simples)", "(Lucro Presumido/Real)")
            updated += 1
        else:
            g.regime_alvo = "SIMPLES"
            if g.st_recolhida:
                g.csosn_cst = "500"
                g.cfop_padrao = "5405"
            elif g.aliquota_zero_pis_cofins or g.pis_cofins_cst == "06" or "cesta" in g.nome.lower() or "hortifr" in g.nome.lower():
                g.csosn_cst = "400"
                g.pis_cofins_cst = "06"
                g.aliquota_zero_pis_cofins = True
                g.ibs_cbs_beneficio = "ALIQUOTA_ZERO"
            else:
                g.csosn_cst = "102"
                if not g.monofasico and not g.aliquota_zero_pis_cofins:
                    g.pis_cofins_cst = "49"
            if g.monofasico:
                g.pis_cofins_cst = "04"
            g.aliquota_icms = 0.0
            g.reducao_base_icms_pct = 0.0
            if "(Lucro Presumido/Real)" in g.nome:
                g.nome = g.nome.replace("(Lucro Presumido/Real)", "(Simples)")
            updated += 1

    if updated:
        db.flush()
    return {"regime": regime, "regime_alvo": "NORMAL" if normal else "SIMPLES", "grupos_atualizados": updated}


def find_matching_fiscal_group_for_ncm(db: Session, ncm: str | None, regime: str, uf: str = "SP") -> FiscalGroup | None:
    """Encontra o grupo fiscal existente mais adequado para um NCM."""
    profile = classify_ncm_tax_profile(ncm, regime=regime, uf=uf)
    groups = db.query(FiscalGroup).all()
    if not groups:
        return None

    key = profile["grupo_sugerido_chave"]
    if key == "CESTA_BASICA":
        for g in groups:
            if g.aliquota_zero_pis_cofins or g.pis_cofins_cst == "06" or "cesta" in g.nome.lower():
                return g
    elif key == "HIGIENE":
        for g in groups:
            if g.monofasico and ("higiene" in g.nome.lower() or "farma" in g.nome.lower()):
                return g
        for g in groups:
            if g.monofasico:
                return g
    elif key == "BEBIDAS":
        for g in groups:
            if g.monofasico and ("bebida" in g.nome.lower()):
                return g
        for g in groups:
            if g.monofasico:
                return g

    for g in groups:
        if g.padrao:
            return g
    return groups[0]


def simulate_product_tax_100(db: Session, product: Product, st: StoreSettings) -> dict[str, Any]:
    """Simula uma venda de R$ 100,00 para um produto mostrando origem de cada campo fiscal e tributos + IBS/CBS 2026."""
    normal = is_normal_regime(st.regime_tributario)
    group = db.query(FiscalGroup).filter(FiscalGroup.id == product.fiscal_group_id).first() if product.fiscal_group_id else None
    ncm_prof = classify_ncm_tax_profile(product.ncm, regime=st.regime_tributario, uf=st.uf)

    origem_grupo = group.nome if group else "Regra automática por NCM (sem grupo vinculado)"
    csosn_cst = group.csosn_cst if group else ncm_prof["csosn_cst"]
    cfop = group.cfop_padrao if group else ncm_prof["cfop_padrao"]
    pis_cst = group.pis_cofins_cst if group else ncm_prof["pis_cofins_cst"]
    st_rec = group.st_recolhida if group else ncm_prof["st_recolhida"]
    mono = group.monofasico if group else ncm_prof["monofasico"]
    aliq_zero = (group.aliquota_zero_pis_cofins or pis_cst == "06") if group else ncm_prof["aliquota_zero_pis_cofins"]
    icms_aliq = group.aliquota_icms if group else ncm_prof["aliquota_icms"]
    red_icms = group.reducao_base_icms_pct if group else ncm_prof["reducao_base_icms_pct"]
    ibs_cbs_ben = group.ibs_cbs_beneficio if group else ncm_prof["ibs_cbs_beneficio"]

    venda = 100.0
    icms_valor = 0.0
    pis_valor = 0.0
    cofins_valor = 0.0
    das_estimado = 0.0

    if normal:
        if not st_rec and icms_aliq > 0:
            base_icms = round(venda * (1.0 - (red_icms / 100.0)), 2)
            icms_valor = round(base_icms * (icms_aliq / 100.0), 2)
        # Tema 69 STF: exclui ICMS destacado da base de PIS/COFINS
        base_pis_cofins = round(max(0.0, venda - icms_valor), 2)
        if pis_cst == "01" and not mono and not aliq_zero:
            if st.regime_tributario.upper() == "REAL":
                pis_valor = round(base_pis_cofins * 0.0165, 2)
                cofins_valor = round(base_pis_cofins * 0.076, 2)
            else:
                pis_valor = round(base_pis_cofins * 0.0065, 2)
                cofins_valor = round(base_pis_cofins * 0.03, 2)
    else:
        # Simples Nacional: segrega ICMS-ST e Monofásico
        calc = TaxCalculator()
        rbt12 = max(180_000.0, float(st.faturamento_anterior_12m or 0.0))
        res_s = calc.calcular_simples(rbt12, st.anexo_padrao, venda)
        aliq_das = res_s["aliquota"] / 100.0
        fator_reducao = 1.0
        if st_rec:
            fator_reducao -= 0.34  # Parcela aproximada ICMS no Anexo I
        if mono or aliq_zero:
            fator_reducao -= 0.155  # Parcela aproximada PIS+COFINS no Anexo I
        das_estimado = round(venda * aliq_das * max(0.35, fator_reducao), 2)

    # Reforma Tributária 2026 (LC 214/2025 — informativo: CBS 0,9% e IBS 0,1%)
    fator_ibs_cbs = 0.0 if ibs_cbs_ben == "ALIQUOTA_ZERO" else (0.4 if ibs_cbs_ben == "REDUCAO_60" else 1.0)
    cbs_2026 = round(venda * 0.009 * fator_ibs_cbs, 2)
    ibs_2026 = round(venda * 0.001 * fator_ibs_cbs, 2)

    total_trib = round(icms_valor + pis_valor + cofins_valor + das_estimado, 2)
    explicacao = (
        f"CSOSN/CST {csosn_cst} · CFOP {cfop} · PIS/COFINS CST {pis_cst}. "
        + ("PIS/COFINS zerado (monofásico ou cesta básica Lei 10.925). " if (mono or aliq_zero) else "")
        + ("ICMS-ST já recolhido anteriormente. " if st_rec else "")
    )
    return {
        "produto_id": product.id,
        "produto_nome": product.nome,
        "ncm": product.ncm or "SEM NCM",
        "regime": st.regime_tributario,
        "grupo_fiscal": origem_grupo,
        "valor_simulado": venda,
        "origem_regra": origem_grupo,
        "conferido_contador": bool(group.conferido_contador) if group else False,
        "total_imposto_em_100": total_trib,
        "carga_efetiva_pct": round(total_trib, 2),
        "explicacao": explicacao.strip(),
        "campos": {
            "csosn_cst": csosn_cst,
            "cfop": cfop,
            "pis_cofins_cst": pis_cst,
            "st_recolhida": st_rec,
            "monofasico": mono,
            "aliquota_zero_pis_cofins": aliq_zero,
            "aliquota_icms": icms_aliq,
            "reducao_base_icms_pct": red_icms,
            "ibs_cbs_beneficio": ibs_cbs_ben,
        },
        "tributos_venda_100": {
            "icms": icms_valor,
            "pis": pis_valor,
            "cofins": cofins_valor,
            "das_estimado": das_estimado,
            "total_tributos": total_trib,
            "cbs_2026_informativo": cbs_2026,
            "ibs_2026_informativo": ibs_2026,
        },
        "detalhamento": {
            "icms": icms_valor,
            "pis": pis_valor,
            "cofins": cofins_valor,
            "das_ou_irpj_csll": das_estimado,
            "cbs_2026_info": cbs_2026,
            "ibs_2026_info": ibs_2026,
        },
        "sugestao_ncm": ncm_prof,
    }


def get_rbt12_and_regime_alerts(db: Session, st: StoreSettings, referencia: date | None = None) -> dict[str, Any]:
    """Calcula Receita Bruta dos últimos 12 meses (vendas no sistema + histórico anterior informado) e alertas MEI/Simples."""
    hoje = referencia or date.today()
    ini_12m = datetime.combine(hoje - timedelta(days=364), datetime.min.time())
    vendas_12m = float(
        db.query(func.coalesce(func.sum(Sale.total), 0.0))
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= ini_12m)
        .scalar()
        or 0.0
    )
    historico_ant = max(0.0, float(st.faturamento_anterior_12m or 0.0))
    rbt12_total = round(vendas_12m + historico_ant, 2)

    regime = (st.regime_tributario or "SIMPLES").strip().upper()
    alertas: list[dict[str, Any]] = []

    if regime == "MEI":
        pct_mei = round((rbt12_total / MEI_LIMITE_ANUAL) * 100.0, 1)
        if rbt12_total > MEI_LIMITE_ANUAL:
            alertas.append({
                "nivel": "CRITICO",
                "titulo": "Teto anual do MEI ultrapassado",
                "mensagem": f"RBT12 de R$ {rbt12_total:,.2f} excedeu o limite do MEI (R$ {MEI_LIMITE_ANUAL:,.2f}). Alinhe o desenquadramento para Simples com seu contador.",
            })
        elif pct_mei >= 80.0:
            alertas.append({
                "nivel": "ATENCAO",
                "titulo": f"MEI em {pct_mei:.1f}% do limite anual",
                "mensagem": f"RBT12 de R$ {rbt12_total:,.2f} de R$ {MEI_LIMITE_ANUAL:,.2f}. Faltam R$ {max(0.0, MEI_LIMITE_ANUAL - rbt12_total):,.2f}.",
            })
    elif regime == "SIMPLES":
        if rbt12_total > SIMPLES_TETO_ANUAL:
            alertas.append({
                "nivel": "CRITICO",
                "titulo": "Teto do Simples Nacional (R$ 4,8 mi) ultrapassado",
                "mensagem": f"RBT12 de R$ {rbt12_total:,.2f} excedeu o teto federal do Simples.",
            })
        elif rbt12_total > SIMPLES_SUBLIMITE_ICMS:
            alertas.append({
                "nivel": "ATENCAO",
                "titulo": "Sublimite estadual ICMS do Simples (R$ 3,6 mi) ultrapassado",
                "mensagem": f"RBT12 de R$ {rbt12_total:,.2f}: o ICMS passa a ser apurado fora do DAS no próximo exercício.",
            })
        elif rbt12_total >= SIMPLES_SUBLIMITE_ICMS * 0.85:
            alertas.append({
                "nivel": "ATENCAO",
                "titulo": "Próximo ao sublimite estadual do Simples (R$ 3,6 mi)",
                "mensagem": f"RBT12 em R$ {rbt12_total:,.2f} ({(rbt12_total / SIMPLES_SUBLIMITE_ICMS) * 100:.1f}% do sublimite).",
            })

    teto_regime = MEI_LIMITE_ANUAL if regime == "MEI" else (SIMPLES_TETO_ANUAL if regime == "SIMPLES" else 0.0)
    return {
        "regime": regime,
        "vendas_sistema_12m": round(vendas_12m, 2),
        "faturamento_anterior_informado": round(historico_ant, 2),
        "rbt12_total": rbt12_total,
        "rbt12": rbt12_total,
        "teto_regime": teto_regime,
        "mei_limite": MEI_LIMITE_ANUAL,
        "simples_sublimite_icms": SIMPLES_SUBLIMITE_ICMS,
        "simples_teto": SIMPLES_TETO_ANUAL,
        "alertas_limite": alertas,
        "alertas": alertas,
    }


def get_card_pix_fiscal_reconciliation(db: Session, *, ano: int, mes: int) -> dict[str, Any]:
    """Cruzamento Cartão (Débito/Crédito) + PIX vs Notas Fiscais autorizadas no mês (antecipação SEFAZ)."""
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    dt_ini = datetime(ano, mes, 1, 0, 0, 0)
    dt_fim = datetime(ano, mes, ultimo_dia, 23, 59, 59, 999999)

    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .order_by(Sale.data.desc())
        .all()
    )
    authorized_docs = (
        db.query(FiscalDocument)
        .filter(
            FiscalDocument.status == FiscalDocStatus.AUTORIZADO.value,
            FiscalDocument.sale_id.is_not(None),
        )
        .all()
    )
    sale_ids_com_nota = {d.sale_id for d in authorized_docs}

    total_eletronico = 0.0
    total_pix = 0.0
    total_debito = 0.0
    total_credito = 0.0
    eletronico_com_nota = 0.0
    eletronico_sem_nota = 0.0
    vendas_sem_nota: list[dict[str, Any]] = []

    for s in sales:
        v_pix = sum(p.valor for p in s.payments if p.forma.upper() == "PIX")
        v_deb = sum(p.valor for p in s.payments if p.forma.upper() == "DEBITO")
        v_cred = sum(p.valor for p in s.payments if p.forma.upper() == "CREDITO")
        v_elet = round(v_pix + v_deb + v_cred, 2)
        if v_elet <= 0:
            continue
        total_pix = round(total_pix + v_pix, 2)
        total_debito = round(total_debito + v_deb, 2)
        total_credito = round(total_credito + v_cred, 2)
        total_eletronico = round(total_eletronico + v_elet, 2)

        if s.id in sale_ids_com_nota:
            eletronico_com_nota = round(eletronico_com_nota + v_elet, 2)
        else:
            eletronico_sem_nota = round(eletronico_sem_nota + v_elet, 2)
            vendas_sem_nota.append({
                "sale_id": s.id,
                "data": s.data.isoformat(),
                "total_venda": round(s.total, 2),
                "valor_eletronico": v_elet,
                "formas": ", ".join(sorted({p.forma for p in s.payments if p.forma.upper() in ("PIX", "DEBITO", "CREDITO")})),
            })

    cobertura_pct = round((eletronico_com_nota / total_eletronico) * 100.0, 1) if total_eletronico > 0 else 100.0
    status_cruz = "OK" if eletronico_sem_nota <= 0.01 else ("CRITICO" if cobertura_pct < 80 else "ATENCAO")

    return {
        "ano": ano,
        "mes": mes,
        "status": status_cruz,
        "total_pix": total_pix,
        "total_debito": total_debito,
        "total_credito": total_credito,
        "total_eletronico": total_eletronico,
        "eletronico_com_nota": eletronico_com_nota,
        "eletronico_sem_nota": eletronico_sem_nota,
        "cobertura_pct": cobertura_pct,
        "qtd_vendas_sem_nota": len(vendas_sem_nota),
        "vendas_sem_nota": vendas_sem_nota[:30],
        "explicacao": (
            "A SEFAZ cruza os recebimentos de maquininhas (DIMP) e PIX com as NFC-e/NF-e autorizadas. "
            "Toda venda paga por Cartão ou PIX deve ter documento fiscal emitido."
        ),
    }


def get_monthly_tax_apuration(db: Session, *, ano: int, mes: int) -> dict[str, Any]:
    """Apuração mensal/trimestral baseada no CST real de cada item vendido (Corrige Erros #1, #3, #7, #8)."""
    from app.services.settings_service import get_or_create_store_settings

    st = get_or_create_store_settings(db)
    regime = (st.regime_tributario or "SIMPLES").strip().upper()
    normal = is_normal_regime(regime)
    icms_modal = UF_ICMS_MODAL.get((st.uf or "SP").strip().upper(), 18.0)

    ultimo_dia = calendar.monthrange(ano, mes)[1]
    dt_ini = datetime(ano, mes, 1, 0, 0, 0)
    dt_fim = datetime(ano, mes, ultimo_dia, 23, 59, 59, 999999)

    sales = (
        db.query(Sale)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini, Sale.data <= dt_fim)
        .all()
    )

    groups_by_id = {g.id: g for g in db.query(FiscalGroup).all()}
    products_by_id = {p.id: p for p in db.query(Product).all()}

    receita_bruta = 0.0
    vendas_tributadas_pis = 0.0
    vendas_monofasicas = 0.0
    vendas_aliquota_zero = 0.0
    vendas_icms_st = 0.0
    icms_debito = 0.0
    cbs_2026 = 0.0
    ibs_2026 = 0.0

    for sale in sales:
        # Rateia desconto geral proporcionalmente nos itens não cancelados
        fator_desc = max(0.0, 1.0 - (sale.desconto_geral_pct / 100.0))
        for item in sale.items:
            if item.cancelado:
                continue
            liquido_item = max(0.0, (item.quantidade * item.preco_unitario) - (item.desconto_item or 0.0))
            valor_item = round(liquido_item * fator_desc, 2)
            receita_bruta = round(receita_bruta + valor_item, 2)
            prod = products_by_id.get(item.produto_id)
            grp = groups_by_id.get(prod.fiscal_group_id) if (prod and prod.fiscal_group_id) else None
            ncm_prof = classify_ncm_tax_profile(prod.ncm if prod else None, regime=regime, uf=st.uf)

            st_rec = grp.st_recolhida if grp else ncm_prof["st_recolhida"]
            mono = grp.monofasico if grp else ncm_prof["monofasico"]
            pis_cst = grp.pis_cofins_cst if grp else ncm_prof["pis_cofins_cst"]
            aliq_zero = (grp.aliquota_zero_pis_cofins or pis_cst == "06") if grp else ncm_prof["aliquota_zero_pis_cofins"]
            aliq_icms = (grp.aliquota_icms if grp and grp.aliquota_icms > 0 else icms_modal) if normal else 0.0
            red_icms = grp.reducao_base_icms_pct if grp else ncm_prof["reducao_base_icms_pct"]
            ibs_ben = grp.ibs_cbs_beneficio if grp else ncm_prof["ibs_cbs_beneficio"]

            if st_rec:
                vendas_icms_st = round(vendas_icms_st + valor_item, 2)
            elif normal:
                base_icms_item = valor_item * (1.0 - (red_icms / 100.0))
                icms_debito = round(icms_debito + (base_icms_item * (aliq_icms / 100.0)), 2)

            if mono or pis_cst == "04":
                vendas_monofasicas = round(vendas_monofasicas + valor_item, 2)
            elif aliq_zero or pis_cst == "06":
                vendas_aliquota_zero = round(vendas_aliquota_zero + valor_item, 2)
            else:
                vendas_tributadas_pis = round(vendas_tributadas_pis + valor_item, 2)

            fator_reforma = 0.0 if ibs_ben == "ALIQUOTA_ZERO" else (0.4 if ibs_ben == "REDUCAO_60" else 1.0)
            cbs_2026 = round(cbs_2026 + valor_item * 0.009 * fator_reforma, 2)
            ibs_2026 = round(ibs_2026 + valor_item * 0.001 * fator_reforma, 2)

    # Crédito de ICMS real das NF-e de entrada importadas no mês (Erro #8: nunca inventa 12% silencioso)
    nfes_mes = (
        db.query(ImportedNFe)
        .filter(ImportedNFe.data_importacao >= dt_ini, ImportedNFe.data_importacao <= dt_fim)
        .all()
    )
    compras_com_nfe = round(sum(n.valor_total for n in nfes_mes), 2)
    sem_notas_entrada = len(nfes_mes) == 0

    rbt12_info = get_rbt12_and_regime_alerts(db, st, referencia=date(ano, mes, ultimo_dia))
    rbt12 = max(rbt12_info["rbt12_total"], receita_bruta)

    # Próximo mês para vencimento das guias
    next_y = ano + (1 if mes == 12 else 0)
    next_m = 1 if mes == 12 else mes + 1
    guias: list[dict[str, Any]] = []
    trimestre_info: dict[str, Any] | None = None

    calc = TaxCalculator()
    if regime == "MEI":
        mei_res = calc.calcular_mei(receita_mes=receita_bruta, atividade="COMERCIO")
        total_imposto_mes = mei_res["imposto"]
        guias.append({
            "guia": "DAS-MEI",
            "valor": mei_res["imposto"],
            "vencimento": _adjust_business_day(date(next_y, next_m, 20)).isoformat(),
            "como_calculado": mei_res["memoria"],
        })
    elif regime == "SIMPLES":
        res_s = calc.calcular_simples(faturamento_12m=max(rbt12, 1.0), anexo=st.anexo_padrao, receita_mes=receita_bruta)
        # Segrega parcela de ICMS-ST e PIS/COFINS Monofásico/Alíquota Zero sobre a alíquota efetiva do Anexo I
        aliq_ef = res_s["aliquota"] / 100.0
        reducao_st = round(vendas_icms_st * aliq_ef * 0.34, 2)
        reducao_mono_zero = round((vendas_monofasicas + vendas_aliquota_zero) * aliq_ef * 0.155, 2)
        das_segregado = round(max(0.0, res_s["imposto"] - reducao_st - reducao_mono_zero), 2)
        total_imposto_mes = das_segregado
        guias.append({
            "guia": f"DAS Simples Nacional (Anexo {st.anexo_padrao})",
            "valor": das_segregado,
            "vencimento": _adjust_business_day(date(next_y, next_m, 20)).isoformat(),
            "como_calculado": (
                f"Bruto R$ {res_s['imposto']:.2f} ({res_s['aliquota']:.2f}%) − segregação ICMS-ST (R$ {reducao_st:.2f}) "
                f"− segregação Monofásico/Zero (R$ {reducao_mono_zero:.2f}) = R$ {das_segregado:.2f}."
            ),
        })
    else:
        # LUCRO PRESUMIDO ou LUCRO REAL — Tema 69 STF (exclui ICMS da base de PIS/COFINS)
        icms_sobre_pis_trib = (
            round(icms_debito * (vendas_tributadas_pis / max(receita_bruta - vendas_icms_st, 1.0)), 2)
            if (receita_bruta - vendas_icms_st) > 0
            else 0.0
        )
        base_pis_cofins = round(max(0.0, vendas_tributadas_pis - icms_sobre_pis_trib), 2)
        if regime == "REAL":
            pis = round(base_pis_cofins * 0.0165, 2)
            cofins = round(base_pis_cofins * 0.076, 2)
            aliq_pis_txt = "1,65% / 7,60% (não cumulativo)"
        else:
            pis = round(base_pis_cofins * 0.0065, 2)
            cofins = round(base_pis_cofins * 0.03, 2)
            aliq_pis_txt = "0,65% / 3,00% (cumulativo)"

        guias.append({
            "guia": "DARF PIS/COFINS",
            "valor": round(pis + cofins, 2),
            "vencimento": _adjust_business_day(date(next_y, next_m, 25), backward=True).isoformat(),
            "como_calculado": (
                f"Base (CST 01 R$ {vendas_tributadas_pis:.2f} − ICMS Tema 69 R$ {icms_sobre_pis_trib:.2f}) = R$ {base_pis_cofins:.2f} "
                f"→ PIS R$ {pis:.2f} + COFINS R$ {cofins:.2f} ({aliq_pis_txt}). "
                f"Excluídos: Monofásico R$ {vendas_monofasicas:.2f} (CST 04) e Alíquota Zero R$ {vendas_aliquota_zero:.2f} (CST 06)."
            ),
        })
        guias.append({
            "guia": f"ICMS Estadual ({st.uf})",
            "valor": round(icms_debito, 2),
            "vencimento": _adjust_business_day(date(next_y, next_m, 15)).isoformat(),
            "como_calculado": (
                f"Débito ICMS R$ {icms_debito:.2f} sobre vendas sem ST. "
                + (
                    "ATENÇÃO: Nenhuma NF-e de entrada importada no mês — créditos de ICMS não deduzidos automaticamente (apuração provisória)."
                    if sem_notas_entrada
                    else f"Compras com NF-e importadas no mês: R$ {compras_com_nfe:.2f} (validar crédito efetivo com contador)."
                )
            ),
        })

        # Apuração Trimestral de IRPJ e CSLL no Lucro Presumido (Erro #7)
        trimestre = ((mes - 1) // 3) + 1
        mes_ini_t = (trimestre - 1) * 3 + 1
        mes_fim_t = mes_ini_t + 2
        ultimo_dia_t = calendar.monthrange(ano, mes_fim_t)[1]
        dt_ini_t = datetime(ano, mes_ini_t, 1, 0, 0, 0)
        dt_fim_t = datetime(ano, mes_fim_t, ultimo_dia_t, 23, 59, 59, 999999)
        receita_trimestre = round(
            float(
                db.query(func.coalesce(func.sum(Sale.total), 0.0))
                .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_ini_t, Sale.data <= dt_fim_t)
                .scalar()
                or 0.0
            ),
            2,
        )
        base_irpj_t = round(receita_trimestre * 0.08, 2)
        base_csll_t = round(receita_trimestre * 0.12, 2)
        irpj_normal_t = round(base_irpj_t * 0.15, 2)
        excedente_60k = max(0.0, round(base_irpj_t - 60_000.0, 2))
        irpj_adicional_t = round(excedente_60k * 0.10, 2)
        irpj_trimestre = round(irpj_normal_t + irpj_adicional_t, 2)
        csll_trimestre = round(base_csll_t * 0.09, 2)

        venc_m_t = 1 if mes_fim_t == 12 else mes_fim_t + 1
        venc_y_t = ano + (1 if mes_fim_t == 12 else 0)
        venc_irpj = _adjust_business_day(date(venc_y_t, venc_m_t, calendar.monthrange(venc_y_t, venc_m_t)[1]), backward=True)
        pode_parcelar_3x = (irpj_trimestre >= 2000.0) or (csll_trimestre >= 2000.0)

        trimestre_info = {
            "trimestre": f"{trimestre}T/{ano}",
            "meses": f"{mes_ini_t:02d} a {mes_fim_t:02d}/{ano}",
            "receita_acumulada_trimestre": receita_trimestre,
            "base_irpj_8pct": base_irpj_t,
            "irpj_normal_15pct": irpj_normal_t,
            "excedente_60k_trimestre": excedente_60k,
            "irpj_adicional_10pct": irpj_adicional_t,
            "irpj_trimestre": irpj_trimestre,
            "base_csll_12pct": base_csll_t,
            "csll_trimestre": csll_trimestre,
            "vencimento_trimestral": venc_irpj.isoformat(),
            "permite_quotas_3x": pode_parcelar_3x,
        }
        guias.append({
            "guia": f"DARF IRPJ + CSLL ({trimestre}T/{ano} — Trimestral)",
            "valor": round(irpj_trimestre + csll_trimestre, 2),
            "vencimento": venc_irpj.isoformat(),
            "como_calculado": (
                f"Acumulado {trimestre}T/{ano} = R$ {receita_trimestre:,.2f} · "
                f"IRPJ (8%×15% + 10% acima de R$ 60k) = R$ {irpj_trimestre:,.2f} · "
                f"CSLL (12%×9%) = R$ {csll_trimestre:,.2f}"
                + (" · Pode dividir em até 3 quotas." if pode_parcelar_3x else " · Quota única.")
            ),
        })
        # Provisão proporcional de IRPJ/CSLL do mês para o total mensal gerencial
        irpj_mes_prov = round((receita_bruta * 0.08) * 0.15, 2)
        csll_mes_prov = round((receita_bruta * 0.12) * 0.09, 2)
        total_imposto_mes = round(pis + cofins + icms_debito + irpj_mes_prov + csll_mes_prov, 2)

    return {
        "ano": ano,
        "mes": mes,
        "regime": regime,
        "anexo": st.anexo_padrao,
        "uf": st.uf,
        "receita_bruta": receita_bruta,
        "segregacao_cst": {
            "vendas_tributadas_cst01": vendas_tributadas_pis,
            "vendas_monofasicas_cst04": vendas_monofasicas,
            "vendas_aliquota_zero_cst06": vendas_aliquota_zero,
            "vendas_icms_st": vendas_icms_st,
        },
        "icms_debito_mensal": round(icms_debito, 2),
        "compras_nfe_mes": compras_com_nfe,
        "sem_notas_entrada": sem_notas_entrada,
        "total_imposto_mes_estimado": round(total_imposto_mes, 2),
        "reforma_tributaria_2026": {
            "cbs_0_9_pct_informativo": cbs_2026,
            "ibs_0_1_pct_informativo": ibs_2026,
            "observacao": "Informativo em 2026 conforme LC 214/2025 (alíquota zero para cesta básica e redução 60% para higiene/saúde).",
        },
        "trimestre_irpj_csll": trimestre_info,
        "rbt12": rbt12_info,
        "guias": guias,
        "aviso_contador": TaxCalculator.AVISO_CONTADOR,
    }
