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
from app.models.settings import FiscalGroup, HistoricalRevenue, StoreSettings
from app.services.tax_service import TaxCalculator
from app.validators import is_valid_ncm, only_digits

# Prefixos NCM — Cesta Básica com Alíquota Zero PIS/COFINS (Lei 10.925/2004) e IBS/CBS Zero (LC 214/2025)
# Atenção: 19059090 exige Ex 01 (pão comum) — bolos/pão de queijo/salgados na mesma NCM são tributados!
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
    "1902",  # Massas alimentícias
    "2501",  # Sal de cozinha
)

# NCMs EXATOS do Anexo VIII da LC 214/2025 (Higiene e Limpeza com redução de 60% de IBS/CBS)
ANEXO_VIII_HIGIENE_EXACT_NCMS: frozenset[str] = frozenset({
    "34011190",  # Sabonetes
    "33061000",  # Dentifrícios (creme dental)
    "96032100",  # Escovas de dentes
    "48181000",  # Papel higiênico
    "96190000",  # Absorventes e fraldas
    "34025000",  # Sabões / detergentes específicos
    "28289011",  # Água sanitária
})

# Prefixos NCM — PIS/COFINS Monofásico (Lei 13.097/2015 Bebidas Frias + Lei 10.147/2000 Higiene/Farma)
MONOFASICO_BEBIDAS_PREFIXES: tuple[str, ...] = ("2201", "2202", "2203")
MONOFASICO_HIGIENE_PREFIXES: tuple[str, ...] = ("3303", "3304", "3305", "3306", "3307", "3401")
MONOFASICO_FARMA_PREFIXES: tuple[str, ...] = ("3003", "3004")
MONOFASICO_COMBUSTIVEIS_PREFIXES: tuple[str, ...] = ("2710", "2207")
MONOFASICO_AUTOPECAS_PREFIXES: tuple[str, ...] = ("4011", "8708")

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


def get_uf_icms_rate(uf: str | None) -> float:
    """Retorna a alíquota modal interna de ICMS da UF informada (padrão 18%)."""
    return float(UF_ICMS_MODAL.get((uf or "SP").strip().upper(), 18.0))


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
    """Classifica automaticamente um NCM validado para PIS/COFINS, ICMS, ST e Reforma Tributária (IBS/CBS)."""
    raw = (ncm or "").strip()
    normal = is_normal_regime(regime)
    icms_modal = UF_ICMS_MODAL.get((uf or "SP").strip().upper(), 18.0)

    if raw and not is_valid_ncm(raw):
        return {
            "valido": False,
            "erro": f"NCM '{raw}' inválido. Informe exatamente 8 dígitos numéricos de um capítulo NCM válido (01 a 97).",
            "categoria_fiscal": "NCM_INVALIDO",
            "label": "NCM inválido — corrija antes de emitir nota",
            "base_legal": "Tabela TIPI / NCM vigente (8 dígitos obrigatórios)",
            "pis_cofins_cst": "01" if normal else "49",
            "aliquota_zero_pis_cofins": False,
            "monofasico": False,
            "st_recolhida": False,
            "csosn_cst": "00" if normal else "102",
            "cfop_padrao": "5102",
            "aliquota_icms": icms_modal if normal else 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": True,
            "grupo_sugerido_chave": "REVENDA_COMUM",
        }

    clean = only_digits(raw)

    if clean == "19059090":
        return {
            "valido": True,
            "categoria_fiscal": "EX_TARIFARIO_PAO_COMUM",
            "label": "NCM 1905.90.90 — Confirmar Ex tarifário (só Pão Comum Ex 01 tem alíquota zero)",
            "base_legal": "Lei 10.925/2004 (Alíquota zero SOMENTE para Pão Comum Ex 01; pão de queijo, bolos e salgados são tributados).",
            "pis_cofins_cst": "01" if normal else "49",
            "aliquota_zero_pis_cofins": False,
            "monofasico": False,
            "st_recolhida": False,
            "csosn_cst": "00" if normal else "102",
            "cfop_padrao": "5102",
            "aliquota_icms": icms_modal if normal else 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": True,
            "aviso_ex_tarifario": "Confirme se o produto é Pão Comum (Ex 01 -> CST 06). Pão de queijo, bolos e salgados na 1905.90.90 são tributados.",
            "grupo_sugerido_chave": "REVENDA_COMUM",
        }

    if clean and clean.startswith(CESTA_BASICA_NCM_PREFIXES):
        reducao_icms = round(max(0.0, (1.0 - (7.0 / icms_modal)) * 100.0), 2) if icms_modal > 7.0 else 0.0
        return {
            "valido": True,
            "categoria_fiscal": "CESTA_BASICA_ALIQUOTA_ZERO",
            "label": "Cesta Básica / Hortifrúti (Alíquota Zero PIS/COFINS)",
            "base_legal": (
                "Lei 10.925/2004 (PIS/COFINS 0% CST 06) · Redução base ICMS estadual (CST 20) · LC 214/2025 (IBS/CBS 0%)"
                if normal
                else "Lei 10.925/2004 (Alíquota Zero no Regime Normal) · Simples Nacional: CSOSN 102 e PIS/COFINS CST 49 (sem segregação de alíquota zero no DAS — LC 123/2006 e SC COSIT 173/2017)"
            ),
            "pis_cofins_cst": "06" if normal else "49",
            "aliquota_zero_pis_cofins": True,
            "monofasico": False,
            "st_recolhida": False,
            "csosn_cst": "20" if normal else "102",
            "cfop_padrao": "5102",
            "aliquota_icms": icms_modal if normal else 0.0,
            "reducao_base_icms_pct": reducao_icms if normal else 0.0,
            "ibs_cbs_beneficio": "ALIQUOTA_ZERO",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "CESTA_BASICA",
        }

    if clean and clean.startswith(MONOFASICO_BEBIDAS_PREFIXES):
        return {
            "valido": True,
            "categoria_fiscal": "MONOFASICO_BEBIDAS",
            "label": "Bebidas Frias (Monofásico + ICMS-ST)",
            "base_legal": "Lei 13.097/2015 (PIS/COFINS monofásico CST 04) + ICMS-ST (Convênio ICMS 142/2018 — CEST obrigatório)",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "BEBIDAS",
        }

    if clean and clean.startswith(MONOFASICO_HIGIENE_PREFIXES):
        has_anexo_viii = clean in ANEXO_VIII_HIGIENE_EXACT_NCMS
        return {
            "valido": True,
            "categoria_fiscal": "MONOFASICO_HIGIENE",
            "label": (
                "Higiene Essencial (Monofásico + Redução 60% IBS/CBS Anexo VIII)"
                if has_anexo_viii
                else "Higiene e Perfumaria (Monofásico PIS/COFINS · Regra Geral IBS/CBS)"
            ),
            "base_legal": (
                "Lei 10.147/2000 (Monofásico CST 04) · Anexo VIII LC 214/2025 (Redução 60% IBS/CBS)"
                if has_anexo_viii
                else "Lei 10.147/2000 (Monofásico CST 04) · Fora do Anexo VIII LC 214/2025 (IBS/CBS alíquota padrão)"
            ),
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "REDUCAO_60" if has_anexo_viii else "PADRAO",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "HIGIENE_ESSENCIAL" if has_anexo_viii else "HIGIENE",
        }

    if clean and clean in ANEXO_VIII_HIGIENE_EXACT_NCMS:
        return {
            "valido": True,
            "categoria_fiscal": "ANEXO_VIII_HIGIENE_ESSENCIAL",
            "label": "Higiene e Limpeza Essencial (Anexo VIII LC 214/2025 · Redução 60% IBS/CBS)",
            "base_legal": "Anexo VIII LC 214/2025 (Redução 60% IBS/CBS) · Fora da Lei 10.147/2000 (PIS/COFINS tributado normalmente)",
            "pis_cofins_cst": "01" if normal else "49",
            "aliquota_zero_pis_cofins": False,
            "monofasico": False,
            "st_recolhida": False,
            "csosn_cst": "00" if normal else "102",
            "cfop_padrao": "5102",
            "aliquota_icms": icms_modal if normal else 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "REDUCAO_60",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "HIGIENE_ESSENCIAL_TRIBUTADO",
        }

    if clean and clean.startswith(MONOFASICO_FARMA_PREFIXES):
        return {
            "valido": True,
            "categoria_fiscal": "FARMA_CONFERIR_LISTA",
            "label": "Medicamentos — Conferir Lista Positiva/Negativa (CST 04) vs. Lista Neutra (Tributado)",
            "base_legal": "Lei 10.147/2000 (Monofásico somente Listas Positiva e Negativa CMED/ANVISA; Lista Neutra é tributada).",
            "pis_cofins_cst": "01" if normal else "49",
            "aliquota_zero_pis_cofins": False,
            "monofasico": False,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": True,
            "aviso_lista_farma": "Confirme se o medicamento pertence à Lista Positiva/Negativa (monofásico CST 04) ou Lista Neutra (tributado).",
            "grupo_sugerido_chave": "REVENDA_COMUM",
        }

    if clean and clean.startswith(MONOFASICO_COMBUSTIVEIS_PREFIXES):
        return {
            "valido": True,
            "categoria_fiscal": "MONOFASICO_COMBUSTIVEIS",
            "label": "Combustíveis e Derivados (Monofásico)",
            "base_legal": "Lei 11.116/2005 e Lei 9.718/1998 (PIS/COFINS monofásico combustíveis CST 04) + ICMS monofásico/ST",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "BEBIDAS",
        }

    if clean and clean.startswith(MONOFASICO_AUTOPECAS_PREFIXES):
        return {
            "valido": True,
            "categoria_fiscal": "MONOFASICO_AUTOPECAS",
            "label": "Autopeças e Pneus (Monofásico)",
            "base_legal": "Lei 10.485/2002 (PIS/COFINS monofásico autopeças/pneus CST 04)",
            "pis_cofins_cst": "04",
            "aliquota_zero_pis_cofins": False,
            "monofasico": True,
            "st_recolhida": True,
            "csosn_cst": "60" if normal else "500",
            "cfop_padrao": "5405",
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "ibs_cbs_beneficio": "PADRAO",
            "requer_confirmacao_manual": False,
            "grupo_sugerido_chave": "BEBIDAS",
        }

    return {
        "valido": True,
        "categoria_fiscal": "REVENDA_COMUM",
        "label": "Revenda comum tributada",
        "base_legal": (
            "Regime Normal: ICMS CST 00 e PIS/COFINS CST 01 (tributado)"
            if normal
            else "Simples Nacional: CSOSN 102 e PIS/COFINS CST 49 (tributado no DAS)"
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
        "requer_confirmacao_manual": False,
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
    elif profile["aliquota_zero_pis_cofins"] and is_normal_regime(regime) and sup_cst in ("01", "02", "49", ""):
        alertas.append(
            f"Benefício Cesta Básica (NCM {ncm}): fornecedor enviou CST '{sup_cst or 'N/I'}', mas o item tem ALÍQUOTA ZERO "
            f"de PIS/COFINS no Regime Normal (Lei 10.925/2004 → CST 06). Sugerido enquadramento com alíquota zero."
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
                "nome": "Higiene e perfumaria (Monofásico — fora Anexo VIII)",
                "descricao": "PIS/COFINS monofásico CST 04 (Lei 10.147/2000) e ICMS-ST (CST 60): desodorante, shampoo e cosméticos (sem redução 60% IBS/CBS).",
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
                "ibs_cbs_beneficio": "PADRAO",
                "padrao": False,
            },
            {
                "nome": "Higiene essencial (Anexo VIII LC 214 — Monofásico, Redução 60%)",
                "descricao": "Exclusivo para os 2 NCMs monofásicos do Anexo VIII LC 214/2025 (sabonete 3401.11.90 e dentifrício 3306.10.00): PIS/COFINS CST 04 e redução 60% IBS/CBS.",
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
                "nome": "Higiene e limpeza essencial (Anexo VIII LC 214 — Tributado, Redução 60%)",
                "descricao": "Para os 5 NCMs NÃO-monofásicos do Anexo VIII LC 214/2025 (papel higiênico 4818.10.00, escova dental 9603.21.00, absorvente/fralda 9619.00.00, sabão 3402.50.00, água sanitária 2828.90.11): tributado em PIS/COFINS/ICMS + redução 60% IBS/CBS.",
                "ramo": "Higiene",
                "csosn_cst": "00",
                "cfop_padrao": "5102",
                "pis_cofins_cst": "01",
                "st_recolhida": False,
                "monofasico": False,
                "aliquota_zero_pis_cofins": False,
                "aliquota_icms": icms_modal,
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
            "nome": "Higiene e perfumaria (Monofásico — fora Anexo VIII)",
            "descricao": "PIS/COFINS monofásico CST 04 (Lei 10.147/2000) e CSOSN 500: desodorante, shampoo e cosméticos (sem redução 60% IBS/CBS).",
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
            "ibs_cbs_beneficio": "PADRAO",
            "padrao": False,
        },
        {
            "nome": "Higiene essencial (Anexo VIII LC 214 — Monofásico, Redução 60%)",
            "descricao": "Exclusivo para os 2 NCMs monofásicos do Anexo VIII LC 214/2025 (sabonete 3401.11.90 e dentifrício 3306.10.00): CSOSN 500, PIS/COFINS CST 04 e redução 60% IBS/CBS.",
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
            "nome": "Higiene e limpeza essencial (Anexo VIII LC 214 — Tributado, Redução 60%)",
            "descricao": "Para os 5 NCMs NÃO-monofásicos do Anexo VIII LC 214/2025 (papel higiênico 4818.10.00, escova dental 9603.21.00, absorvente/fralda 9619.00.00, sabão 3402.50.00, água sanitária 2828.90.11): CSOSN 102, PIS/COFINS CST 49 no Simples e redução 60% IBS/CBS.",
            "ramo": "Higiene",
            "csosn_cst": "102",
            "cfop_padrao": "5102",
            "pis_cofins_cst": "49",
            "st_recolhida": False,
            "monofasico": False,
            "aliquota_zero_pis_cofins": False,
            "aliquota_icms": 0.0,
            "reducao_base_icms_pct": 0.0,
            "regime_alvo": "SIMPLES",
            "ibs_cbs_beneficio": "REDUCAO_60",
            "padrao": False,
        },
        {
            "nome": "Hortifrúti e cesta básica (Alíquota Zero PIS/COFINS)",
            "descricao": "Produtos in natura e cesta básica: CSOSN 102 e PIS/COFINS CST 49 no Simples (alíquota zero da Lei 10.925/2004 não segrega no PGDAS-D — SC COSIT 173/2017) e IBS/CBS zero.",
            "ramo": "Hortifruti",
            "csosn_cst": "102",
            "cfop_padrao": "5102",
            "pis_cofins_cst": "49",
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
            if "perfumaria" in g.nome.lower() and "anexo viii" not in g.nome.lower() and g.ibs_cbs_beneficio == "REDUCAO_60":
                g.ibs_cbs_beneficio = "PADRAO"
            if "(Simples)" in g.nome:
                g.nome = g.nome.replace("(Simples)", "(Lucro Presumido/Real)")
            updated += 1
        else:
            g.regime_alvo = "SIMPLES"
            if g.st_recolhida:
                g.csosn_cst = "500"
                g.cfop_padrao = "5405"
            elif g.aliquota_zero_pis_cofins or g.pis_cofins_cst == "06" or "cesta" in g.nome.lower() or "hortifr" in g.nome.lower():
                g.csosn_cst = "102"
                g.pis_cofins_cst = "49"
                g.aliquota_zero_pis_cofins = True
                g.ibs_cbs_beneficio = "ALIQUOTA_ZERO"
            else:
                g.csosn_cst = "102"
                if not g.monofasico and not g.aliquota_zero_pis_cofins:
                    g.pis_cofins_cst = "49"
            if g.monofasico:
                g.pis_cofins_cst = "04"
            if "perfumaria" in g.nome.lower() and "anexo viii" not in g.nome.lower() and g.ibs_cbs_beneficio == "REDUCAO_60":
                g.ibs_cbs_beneficio = "PADRAO"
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
    elif key == "HIGIENE_ESSENCIAL_TRIBUTADO":
        # Somente grupos NÃO-monofásicos (nunca atribui CST 04/CSOSN 500 a NCMs fora da Lei 10.147/2000)
        for g in groups:
            if g.ibs_cbs_beneficio == "REDUCAO_60" and not g.monofasico and not g.st_recolhida:
                return g
        for g in groups:
            if g.padrao:
                return g
        return groups[0]
    elif key == "HIGIENE_ESSENCIAL":
        for g in groups:
            if g.ibs_cbs_beneficio == "REDUCAO_60" and g.monofasico and ("essencial" in g.nome.lower() or "anexo viii" in g.nome.lower() or "higiene" in g.nome.lower()):
                return g
        for g in groups:
            if g.ibs_cbs_beneficio == "REDUCAO_60" and g.monofasico:
                return g
    elif key == "HIGIENE":
        for g in groups:
            if g.monofasico and ("perfumaria" in g.nome.lower() or ("higiene" in g.nome.lower() and "essencial" not in g.nome.lower() and "anexo viii" not in g.nome.lower())):
                return g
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
        # Simples Nacional: usa EXATAMENTE a mesma função de RBT12 móvel, alíquota efetiva e repartição por faixa da Apuração Mensal!
        hoje_ref = date.today()
        simples_ctx = get_simples_effective_context(db, st, ano=hoje_ref.year, mes=hoje_ref.month)
        aliq_das = simples_ctx["aliquota_efetiva_decimal"]
        rep = simples_ctx["reparticao"]
        fator_reducao = 1.0
        isencao_icms_sn = bool(getattr(group, "isencao_icms_simples", False)) or (csosn_cst == "400")
        if st_rec or isencao_icms_sn:
            fator_reducao -= rep.get("icms", 0.0)
        # LC 123/2006 + SC COSIT 173/2017: no Simples Nacional, SOMENTE monofásico (CST 04) segrega PIS/COFINS no DAS (alíquota zero Lei 10.925 não segrega)
        if mono:
            fator_reducao -= (rep.get("pis", 0.0) + rep.get("cofins", 0.0))
        das_estimado = round(venda * aliq_das * max(0.0, fator_reducao), 2)

    # Regra exata LC 214/2025: benefício IBS/CBS SEMPRE determinado pelo NCM do produto quando houver NCM cadastrado!
    ibs_cbs_eff = ncm_prof["ibs_cbs_beneficio"] if product.ncm else ibs_cbs_ben
    if normal:
        fator_ibs_cbs = 0.0 if ibs_cbs_eff == "ALIQUOTA_ZERO" else (0.4 if ibs_cbs_eff == "REDUCAO_60" else 1.0)
        base_reforma = round(venda * fator_ibs_cbs, 2)
        cbs_2026 = round(base_reforma * 0.009, 2)
        ibs_2026 = round(base_reforma * 0.001, 2)
    else:
        cbs_2026 = 0.0
        ibs_2026 = 0.0

    total_trib = round(icms_valor + pis_valor + cofins_valor + das_estimado, 2)
    pis_msg = ""
    if normal and (mono or aliq_zero):
        pis_msg = "PIS/COFINS zerado (monofásico ou cesta básica Lei 10.925/2004). "
    elif not normal and mono:
        pis_msg = "PIS/COFINS segregado no DAS (monofásico CST 04). "
    elif not normal and aliq_zero:
        pis_msg = "Cesta básica no Simples: alíquota zero da Lei 10.925 não reduz DAS (SC COSIT 173/2017). "
    explicacao = (
        f"CSOSN/CST {csosn_cst} · CFOP {cfop} · PIS/COFINS CST {pis_cst}. "
        + pis_msg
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
            "ibs_cbs_beneficio": ibs_cbs_eff,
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


def _shift_year_month(ano: int, mes: int, delta_months: int) -> tuple[int, int]:
    total = (ano * 12 + (mes - 1)) + delta_months
    return total // 12, (total % 12) + 1


def get_rbt12_and_regime_alerts(
    db: Session,
    st: StoreSettings,
    referencia: date | None = None,
    *,
    ano: int | None = None,
    mes: int | None = None,
) -> dict[str, Any]:
    """Calcula RBT12 em janela móvel EXATA dos 12 meses ANTERIORES ao mês apurado (LC 123, art. 18, §1º).

    - Nunca inclui o mês corrente nem meses posteriores.
    - Combina vendas do sistema mês a mês com a tabela HistoricalRevenue (sem sobreposição!).
    - Se HistoricalRevenue estiver vazia e faturamento_anterior_12m > 0, distribui proporcionalmente
      APENAS nos meses anteriores à primeira venda registrada no sistema.
    """
    ref_date = referencia or date.today()
    ref_ano = ano or ref_date.year
    ref_mes = mes or ref_date.month

    # 12 meses anteriores à competência (m-12 .. m-1)
    window_months = [_shift_year_month(ref_ano, ref_mes, -i) for i in range(12, 0, -1)]
    first_y, first_m = window_months[0]
    last_y, last_m = window_months[-1]
    dt_win_ini = datetime(first_y, first_m, 1, 0, 0, 0)
    dt_win_fim = datetime(last_y, last_m, calendar.monthrange(last_y, last_m)[1], 23, 59, 59, 999999)

    sales_rows = (
        db.query(Sale.data, Sale.total)
        .filter(Sale.status == SaleStatus.CONCLUIDA.value, Sale.data >= dt_win_ini, Sale.data <= dt_win_fim)
        .all()
    )
    sales_by_ym: dict[tuple[int, int], float] = {}
    for s_dt, s_tot in sales_rows:
        ym = (s_dt.year, s_dt.month)
        sales_by_ym[ym] = round(sales_by_ym.get(ym, 0.0) + float(s_tot or 0.0), 2)

    hist_rows = db.query(HistoricalRevenue).all()
    hist_by_ym: dict[tuple[int, int], float] = {(h.ano, h.mes): round(float(h.valor or 0.0), 2) for h in hist_rows}

    # Primeira venda do sistema (para evitar sobreposição caso use fallback de faturamento_anterior_12m legado)
    first_sale_dt = db.query(func.min(Sale.data)).filter(Sale.status == SaleStatus.CONCLUIDA.value).scalar()
    first_sale_ym = (first_sale_dt.year, first_sale_dt.month) if first_sale_dt else None
    fallback_monthly = round(max(0.0, float(st.faturamento_anterior_12m or 0.0)) / 12.0, 2) if (not hist_by_ym and (st.faturamento_anterior_12m or 0.0) > 0) else 0.0

    vendas_sistema_12m = 0.0
    historico_anterior_12m = 0.0
    detalhamento_12m: list[dict[str, Any]] = []

    for y, m in window_months:
        sys_val = sales_by_ym.get((y, m), 0.0)
        if sys_val > 0:
            origem = "SISTEMA"
            val_mes = sys_val
            vendas_sistema_12m = round(vendas_sistema_12m + val_mes, 2)
        elif (y, m) in hist_by_ym:
            origem = "HISTORICO"
            val_mes = hist_by_ym[(y, m)]
            historico_anterior_12m = round(historico_anterior_12m + val_mes, 2)
        elif fallback_monthly > 0 and (first_sale_ym is None or (y, m) < first_sale_ym):
            origem = "ESTIMADO_LEGADO"
            val_mes = fallback_monthly
            historico_anterior_12m = round(historico_anterior_12m + val_mes, 2)
        else:
            origem = "SEM_MOVIMENTO"
            val_mes = 0.0

        detalhamento_12m.append({
            "competencia": f"{m:02d}/{y}",
            "ano": y,
            "mes": m,
            "valor": val_mes,
            "origem": origem,
        })

    rbt12_total = round(vendas_sistema_12m + historico_anterior_12m, 2)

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
        "competencia_referencia": f"{ref_mes:02d}/{ref_ano}",
        "janela_inicio": f"{first_m:02d}/{first_y}",
        "janela_fim": f"{last_m:02d}/{last_y}",
        "regime": regime,
        "vendas_sistema_12m": round(vendas_sistema_12m, 2),
        "faturamento_anterior_informado": round(historico_anterior_12m, 2),
        "rbt12_total": rbt12_total,
        "rbt12": rbt12_total,
        "detalhamento_12m": detalhamento_12m,
        "teto_regime": teto_regime,
        "mei_limite": MEI_LIMITE_ANUAL,
        "simples_sublimite_icms": SIMPLES_SUBLIMITE_ICMS,
        "simples_teto": SIMPLES_TETO_ANUAL,
        "alertas_limite": alertas,
        "alertas": alertas,
    }


def get_simples_effective_context(db: Session, st: StoreSettings, *, ano: int, mes: int) -> dict[str, Any]:
    """Função ÚNICA de alíquota efetiva e repartição por faixa do Simples (usada por Apuração, Simulador R$ 100 e DRE)."""
    rbt12_info = get_rbt12_and_regime_alerts(db, st, ano=ano, mes=mes)
    rbt12_base = max(1.0, float(rbt12_info["rbt12_total"]))
    calc = TaxCalculator()
    res_s = calc.calcular_simples(faturamento_12m=rbt12_base, anexo=st.anexo_padrao, receita_mes=100.0)
    faixa = int(res_s["detalhamento"]["faixa"])
    reparticao = TaxCalculator.get_simples_reparticao(st.anexo_padrao, faixa)
    return {
        "rbt12_info": rbt12_info,
        "rbt12_base": rbt12_base,
        "faixa": faixa,
        "aliquota_efetiva_pct": res_s["aliquota"],
        "aliquota_efetiva_decimal": res_s["aliquota"] / 100.0,
        "reparticao": reparticao,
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
    icms_sobre_pis_trib_acc = 0.0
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
            fg_id_eff = getattr(item, "fiscal_group_id_avulso", None) or (prod.fiscal_group_id if prod else None)
            ncm_eff = getattr(item, "ncm_avulso", None) or (prod.ncm if prod else None)
            grp = groups_by_id.get(fg_id_eff) if fg_id_eff else None
            ncm_prof = classify_ncm_tax_profile(ncm_eff, regime=regime, uf=st.uf)

            st_rec = grp.st_recolhida if grp else ncm_prof["st_recolhida"]
            csosn_item = grp.csosn_cst if grp else ncm_prof["csosn_cst"]
            isencao_icms_sn = (not normal) and (bool(getattr(grp, "isencao_icms_simples", False)) or csosn_item == "400")
            mono = grp.monofasico if grp else ncm_prof["monofasico"]
            pis_cst = grp.pis_cofins_cst if grp else ncm_prof["pis_cofins_cst"]
            aliq_zero = (grp.aliquota_zero_pis_cofins or pis_cst == "06") if grp else ncm_prof["aliquota_zero_pis_cofins"]
            icms_isento_normal = normal and csosn_item in ("40", "41", "50")
            if normal:
                if icms_isento_normal:
                    aliq_icms = 0.0
                elif grp is not None and grp.aliquota_icms is not None:
                    aliq_icms = float(grp.aliquota_icms)
                else:
                    aliq_icms = icms_modal
            else:
                aliq_icms = 0.0
            red_icms = grp.reducao_base_icms_pct if grp else ncm_prof["reducao_base_icms_pct"]
            ibs_ben = grp.ibs_cbs_beneficio if grp else ncm_prof["ibs_cbs_beneficio"]

            icms_item = 0.0
            if st_rec or isencao_icms_sn:
                vendas_icms_st = round(vendas_icms_st + valor_item, 2)
            elif normal and aliq_icms > 0:
                base_icms_item = valor_item * (1.0 - (red_icms / 100.0))
                icms_item = round(base_icms_item * (aliq_icms / 100.0), 2)
                icms_debito = round(icms_debito + icms_item, 2)

            if mono or pis_cst == "04":
                vendas_monofasicas = round(vendas_monofasicas + valor_item, 2)
            elif aliq_zero or pis_cst == "06":
                vendas_aliquota_zero = round(vendas_aliquota_zero + valor_item, 2)
            else:
                vendas_tributadas_pis = round(vendas_tributadas_pis + valor_item, 2)
                if normal and icms_item > 0:
                    icms_sobre_pis_trib_acc = round(icms_sobre_pis_trib_acc + icms_item, 2)

            # Reforma Tributária 2026 (LC 214/2025): Simples e MEI dispensados das alíquotas teste em 2026;
            # nos regimes normais usa a MESMA base para CBS (0,9%) e IBS (0,1%) e Anexo VIII por NCM exato!
            if normal:
                ibs_eff = ncm_prof["ibs_cbs_beneficio"] if ncm_eff else ibs_ben
                fator_reforma = 0.0 if ibs_eff == "ALIQUOTA_ZERO" else (0.4 if ibs_eff == "REDUCAO_60" else 1.0)
                base_item_ref = round(valor_item * fator_reforma, 2)
                cbs_2026 = round(cbs_2026 + base_item_ref * 0.009, 2)
                ibs_2026 = round(ibs_2026 + base_item_ref * 0.001, 2)

    # Crédito de ICMS real das NF-e de entrada importadas no mês (Erro #8: nunca inventa 12% silencioso)
    nfes_mes = (
        db.query(ImportedNFe)
        .filter(ImportedNFe.data_importacao >= dt_ini, ImportedNFe.data_importacao <= dt_fim)
        .all()
    )
    compras_com_nfe = round(sum(n.valor_total for n in nfes_mes), 2)
    sem_notas_entrada = len(nfes_mes) == 0

    rbt12_info = get_rbt12_and_regime_alerts(db, st, ano=ano, mes=mes)
    rbt12 = float(rbt12_info["rbt12_total"])

    # Próximo mês para vencimento das guias
    next_y = ano + (1 if mes == 12 else 0)
    next_m = 1 if mes == 12 else mes + 1
    guias: list[dict[str, Any]] = []
    trimestre_info: dict[str, Any] | None = None
    das_parcela_irpj = 0.0
    simples_faixa = None
    simples_aliquota_efetiva = None
    simples_reparticao = None

    calc = TaxCalculator()
    tributos_sobre_vendas = 0.0
    irpj_csll_mes = 0.0
    creditos_real_info: dict[str, Any] | None = None
    if regime == "MEI":
        mei_res = calc.calcular_mei(receita_mes=receita_bruta, atividade="COMERCIO", ano=ano)
        total_imposto_mes = mei_res["imposto"]
        guias.append({
            "guia": "DAS-MEI",
            "valor": mei_res["imposto"],
            "vencimento": _adjust_business_day(date(next_y, next_m, 20)).isoformat(),
            "como_calculado": mei_res["memoria"],
        })
    elif regime == "SIMPLES":
        simples_ctx = get_simples_effective_context(db, st, ano=ano, mes=mes)
        simples_faixa = simples_ctx["faixa"]
        simples_aliquota_efetiva = simples_ctx["aliquota_efetiva_pct"]
        simples_reparticao = simples_ctx["reparticao"]
        aliq_ef = simples_ctx["aliquota_efetiva_decimal"]

        das_bruto = round(receita_bruta * aliq_ef, 2)
        pct_icms_faixa = simples_reparticao.get("icms", 0.0)
        pct_pis_cofins_faixa = simples_reparticao.get("pis", 0.0) + simples_reparticao.get("cofins", 0.0)
        reducao_st = round(vendas_icms_st * aliq_ef * pct_icms_faixa, 2)
        # LC 123/2006 (art. 18, §4º-A, I e art. 24) + SC COSIT 173/2017: no Simples Nacional, APENAS monofásico (CST 04) reduz PIS/COFINS no DAS (alíquota zero Lei 10.925 não segrega)
        reducao_mono_zero = round(vendas_monofasicas * aliq_ef * pct_pis_cofins_faixa, 2)
        das_segregado = round(max(0.0, das_bruto - reducao_st - reducao_mono_zero), 2)
        das_parcela_irpj = round(receita_bruta * aliq_ef * simples_reparticao.get("irpj", 0.055), 2)
        total_imposto_mes = das_segregado
        tributos_sobre_vendas = das_segregado
        guias.append({
            "guia": f"DAS Simples Nacional (Anexo {st.anexo_padrao} · Faixa {simples_faixa})",
            "valor": das_segregado,
            "vencimento": _adjust_business_day(date(next_y, next_m, 20)).isoformat(),
            "como_calculado": (
                f"RBT12 móvel R$ {rbt12:,.2f} (Faixa {simples_faixa}, alíq. efetiva {simples_aliquota_efetiva:.2f}%) · "
                f"DAS Bruto R$ {das_bruto:.2f} − ICMS-ST ({pct_icms_faixa*100:.1f}% = R$ {reducao_st:.2f}) "
                f"− Monofásico CST 04 ({pct_pis_cofins_faixa*100:.2f}% = R$ {reducao_mono_zero:.2f}) = R$ {das_segregado:.2f}. "
                f"(Cesta Básica/Alíq. Zero Lei 10.925: R$ {vendas_aliquota_zero:.2f} — sem segregação no DAS pela SC COSIT 173/2017.)"
            ),
        })
    elif regime == "REAL":
        # LUCRO REAL — Não-cumulativo com créditos de NF-e de entrada, Tema 69 STF item a item e IRPJ/CSLL sobre LAIR real (R$ 0 em prejuízo)
        icms_sobre_pis_trib = round(icms_sobre_pis_trib_acc, 2)
        base_pis_cofins = round(max(0.0, vendas_tributadas_pis - icms_sobre_pis_trib), 2)
        pis_bruto = round(base_pis_cofins * 0.0165, 2)
        cofins_bruto = round(base_pis_cofins * 0.076, 2)
        credito_pis = round(min(pis_bruto, compras_com_nfe * 0.0165), 2)
        credito_cofins = round(min(cofins_bruto, compras_com_nfe * 0.076), 2)
        pis = round(max(0.0, pis_bruto - credito_pis), 2)
        cofins = round(max(0.0, cofins_bruto - credito_cofins), 2)

        aliq_icms_est = UF_ICMS_MODAL.get((st.uf or "SP").upper(), 18.0) / 100.0
        credito_icms_est = round(min(icms_debito, compras_com_nfe * aliq_icms_est * 0.65), 2)
        icms_liquido = round(max(0.0, icms_debito - credito_icms_est), 2)
        tributos_sobre_vendas = round(pis + cofins + icms_liquido, 2)

        from app.models.finance import Expense
        from app.models.product import StockMovement, StockMovementType
        from app.services.payroll_service import get_payroll_summary

        cmv_mes = round(
            sum(
                float(it.custo_unitario or 0.0) * float(it.quantidade or 0.0)
                for s in sales
                for it in s.items
                if not it.cancelado
            ),
            2,
        )
        from app.services.finance_service import is_excluded_from_operational_expenses

        exps_mes = (
            db.query(Expense)
            .filter(Expense.data_vencimento >= dt_ini.date(), Expense.data_vencimento <= dt_fim.date())
            .all()
        )
        desp_op_mes = round(
            sum(
                float(e.valor or 0.0)
                for e in exps_mes
                if not is_excluded_from_operational_expenses(e.categoria)
            ),
            2,
        )
        payroll_mes = get_payroll_summary(db, include_inactive=False, competencia_ano=ano, competencia_mes=mes)
        folha_mes = round(float(payroll_mes.get("custo_total_folha") or 0.0), 2)
        perdas_mes = round(
            sum(
                abs(float(m.quantidade or 0.0)) * float(m.custo_unitario or 0.0)
                for m in db.query(StockMovement)
                .filter(
                    StockMovement.tipo == StockMovementType.PERDA.value,
                    StockMovement.data >= dt_ini,
                    StockMovement.data <= dt_fim,
                )
                .all()
            ),
            2,
        )
        lair_mes = round(receita_bruta - tributos_sobre_vendas - cmv_mes - desp_op_mes - folha_mes - perdas_mes, 2)
        lucro_tributavel = max(0.0, lair_mes)
        irpj_normal_m = round(lucro_tributavel * 0.15, 2)
        irpj_adicional_m = round(max(0.0, lucro_tributavel - 20_000.0) * 0.10, 2)
        irpj_mes = round(irpj_normal_m + irpj_adicional_m, 2)
        csll_mes = round(lucro_tributavel * 0.09, 2)
        irpj_csll_mes = round(irpj_mes + csll_mes, 2)
        total_imposto_mes = round(tributos_sobre_vendas + irpj_csll_mes, 2)
        creditos_real_info = {
            "compras_nfe_base": compras_com_nfe,
            "credito_pis": credito_pis,
            "credito_cofins": credito_cofins,
            "credito_icms_estimado": credito_icms_est,
            "lair_mensal": lair_mes,
            "prejuizo_fiscal": lair_mes < 0,
        }

        guias.append({
            "guia": "DARF PIS/COFINS (Lucro Real — Não-Cumulativo)",
            "valor": round(pis + cofins, 2),
            "vencimento": _adjust_business_day(date(next_y, next_m, 25), backward=True).isoformat(),
            "como_calculado": (
                f"Débito PIS/COFINS (CST 01 − ICMS Tema 69) = R$ {pis_bruto + cofins_bruto:.2f} "
                f"− Créditos s/ NF-e de entrada (R$ {compras_com_nfe:.2f} → R$ {credito_pis + credito_cofins:.2f}) "
                f"= R$ {pis + cofins:.2f}."
            ),
        })
        guias.append({
            "guia": f"ICMS Estadual ({st.uf})",
            "valor": icms_liquido,
            "vencimento": _adjust_business_day(date(next_y, next_m, 15)).isoformat(),
            "como_calculado": (
                f"Débito ICMS R$ {icms_debito:.2f} − Crédito est. NF-e entrada R$ {credito_icms_est:.2f} = R$ {icms_liquido:.2f}."
                + (" ATENÇÃO: Sem NF-e de entrada no mês." if sem_notas_entrada else "")
            ),
        })
        guias.append({
            "guia": "DARF IRPJ + CSLL (Lucro Real — sobre LAIR)",
            "valor": irpj_csll_mes,
            "vencimento": _adjust_business_day(date(next_y, next_m, calendar.monthrange(next_y, next_m)[1]), backward=True).isoformat(),
            "como_calculado": (
                f"LAIR do mês = R$ {lair_mes:,.2f}. "
                + (
                    "Prejuízo contábil no período: IRPJ e CSLL = R$ 0,00 (saldo compensável até 30% de lucros futuros)."
                    if lair_mes <= 0
                    else f"IRPJ (15% + adic. 10% > R$ 20k) = R$ {irpj_mes:,.2f} · CSLL (9%) = R$ {csll_mes:,.2f}."
                )
            ),
        })
    else:
        # LUCRO PRESUMIDO — Cumulativo + Tema 69 STF item a item + IRPJ/CSLL Trimestral (com adicional 10% > R$ 20k/mês)
        icms_sobre_pis_trib = round(icms_sobre_pis_trib_acc, 2)
        base_pis_cofins = round(max(0.0, vendas_tributadas_pis - icms_sobre_pis_trib), 2)
        pis = round(base_pis_cofins * 0.0065, 2)
        cofins = round(base_pis_cofins * 0.03, 2)
        aliq_pis_txt = "0,65% / 3,00% (cumulativo)"
        tributos_sobre_vendas = round(pis + cofins + icms_debito, 2)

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

        # Apuração Trimestral de IRPJ e CSLL no Lucro Presumido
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
        # Provisão proporcional de IRPJ/CSLL do mês (incluindo adicional de 10% > R$ 20.000/mês)
        base_irpj_mes = round(receita_bruta * 0.08, 2)
        irpj_mes_prov = round(base_irpj_mes * 0.15 + max(0.0, base_irpj_mes - 20_000.0) * 0.10, 2)
        csll_mes_prov = round((receita_bruta * 0.12) * 0.09, 2)
        irpj_csll_mes = round(irpj_mes_prov + csll_mes_prov, 2)
        total_imposto_mes = round(tributos_sobre_vendas + irpj_csll_mes, 2)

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
        "tributos_sobre_vendas": round(tributos_sobre_vendas if regime != "MEI" else total_imposto_mes, 2),
        "irpj_csll_mes": round(irpj_csll_mes, 2),
        "creditos_lucro_real": creditos_real_info,
        "das_parcela_irpj": das_parcela_irpj,
        "simples_faixa": simples_faixa,
        "simples_aliquota_efetiva_pct": simples_aliquota_efetiva,
        "simples_reparticao": simples_reparticao,
        "reforma_tributaria_2026": {
            "cbs_0_9_pct_informativo": round(cbs_2026, 2),
            "ibs_0_1_pct_informativo": round(ibs_2026, 2),
            "dispensado_simples_mei": not normal,
            "opcao_ibs_cbs_2027": getattr(st, "opcao_ibs_cbs_2027", "NAO_OPTANTE"),
            "observacao": (
                "Optantes do Simples Nacional e MEI estão dispensados das alíquotas teste (0,9% CBS / 0,1% IBS) em 2026. Avalie com seu contador a opção para 2027."
                if not normal
                else "Informativo em 2026 (LC 214/2025): CBS 0,9% e IBS 0,1% sobre a mesma base (alíquota zero para cesta básica e redução 60% somente nos NCMs exatos do Anexo VIII)."
            ),
        },
        "trimestre_irpj_csll": trimestre_info,
        "rbt12": rbt12_info,
        "guias": guias,
        "aviso_contador": TaxCalculator.AVISO_CONTADOR,
    }
