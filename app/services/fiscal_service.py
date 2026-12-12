"""Serviço Fiscal NFC-e / NF-e via Focus NFe com Modo Simulador Local Automático (Seção 8)."""

from __future__ import annotations

import hashlib
import logging
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
from xml.sax.saxutils import escape

logger = logging.getLogger(__name__)

BRT_TZ = timezone(timedelta(hours=-3))


def _now_brt_iso() -> str:
    return datetime.now(BRT_TZ).replace(microsecond=0).isoformat()

import requests
from fastapi import HTTPException, status
from fpdf import FPDF
from sqlalchemy.orm import Session

from app.config import (
    DANFE_DIR,
    EMPRESA_CNPJ,
    EMPRESA_ENDERECO,
    EMPRESA_NOME,
    FOCUS_NFE_BASE_URL,
    FOCUS_NFE_ENV,
    FOCUS_NFE_TOKEN,
    XML_DIR,
    ensure_directories,
)
from app.models.cash import Sale, SaleStatus
from app.models.fiscal import FiscalDocStatus, FiscalDocument
from app.models.product import Product
from app.models.user import User
from app.services.audit_service import log_audit


def _pdf_safe(text: str) -> str:
    """Normaliza texto para ASCII/Latin-1 seguro em fontes nativas do fpdf2."""
    normalized = unicodedata.normalize("NFKD", str(text))
    return normalized.encode("latin-1", "ignore").decode("latin-1")


def _normalize_model(modelo: str) -> tuple[str, str]:
    m = modelo.strip().lower()
    if m in ("65", "nfce", "nfc-e"):
        return "65", "nfce"
    if m in ("55", "nfe", "nf-e"):
        return "55", "nfe"
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Modelo fiscal inválido. Use '65' (NFC-e) ou '55' (NF-e).",
    )


_UF_TO_CUF: dict[str, str] = {
    "RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17",
    "MA": "21", "PI": "22", "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27",
    "SE": "28", "BA": "29", "MG": "31", "ES": "32", "RJ": "33", "SP": "35", "PR": "41",
    "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53",
}


def _generate_access_key(
    modelo: str,
    serie: int,
    numero: int,
    *,
    uf: str = "SP",
    cnpj: str | None = None,
    tp_emis: str = "1",
) -> str:
    now = datetime.now()
    c_uf = _UF_TO_CUF.get((uf or "SP").strip().upper(), "35")
    cnpj_digits = "".join(ch for ch in (cnpj or EMPRESA_CNPJ) if ch.isdigit()).zfill(14)[:14]
    tp_emis_dig = (str(tp_emis or "1").strip()[:1]) if str(tp_emis or "1").strip()[:1].isdigit() else "1"
    seed = f"{c_uf}{now.strftime('%y%m')}{cnpj_digits}{modelo}{str(serie).zfill(3)}{str(numero).zfill(9)}{tp_emis_dig}"
    digest_num = str(int(hashlib.sha256(f"{seed}{now.timestamp()}".encode()).hexdigest()[:12], 16))
    raw_43 = (seed + digest_num)[:43]
    # Dígito verificador módulo 11 simplificado
    weights = [2, 3, 4, 5, 6, 7, 8, 9]
    total = sum(int(d) * weights[i % len(weights)] for i, d in enumerate(reversed(raw_43)))
    dv = 11 - (total % 11)
    dv = 0 if dv >= 10 else dv
    return f"{raw_43}{dv}"


class FiscalService:
    """Integra com Focus NFe (v2/nfce e v2/nfe) ou opera em modo simulador local automático."""

    def __init__(self, token: str | None = None, base_url: str | None = None) -> None:
        self.token = (token if token is not None else FOCUS_NFE_TOKEN).strip()
        self.base_url = (base_url or FOCUS_NFE_BASE_URL).rstrip("/")

    @property
    def is_simulator(self) -> bool:
        return not bool(self.token)

    def _next_number(self, db: Session, modelo: str, serie: int = 1) -> int:
        """Retorna o próximo número sequencial de emissão sem saltar para inutilizações futuras isoladas,
        respeitando intervalos completos [numero_inicial, numero] já inutilizados."""
        last_issued = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.modelo == modelo,
                FiscalDocument.serie == serie,
                FiscalDocument.status != FiscalDocStatus.INUTILIZADO.value,
            )
            .order_by(FiscalDocument.numero.desc())
            .first()
        )
        candidate = (last_issued.numero + 1) if last_issued else 1
        inut_ranges = (
            db.query(FiscalDocument.numero_inicial, FiscalDocument.numero)
            .filter(
                FiscalDocument.modelo == modelo,
                FiscalDocument.serie == serie,
                FiscalDocument.status == FiscalDocStatus.INUTILIZADO.value,
                FiscalDocument.numero >= candidate,
            )
            .all()
        )
        ranges = [(int(ini if ini is not None else fim), int(fim)) for ini, fim in inut_ranges]
        changed = True
        while changed:
            changed = False
            for ini, fim in ranges:
                if ini <= candidate <= fim:
                    candidate = fim + 1
                    changed = True
        return candidate

    def _resolve_base_url(self, db: Session) -> str:
        from app.services.settings_service import get_or_create_store_settings

        if self.base_url and self.base_url != FOCUS_NFE_BASE_URL.rstrip("/"):
            return self.base_url
        st = get_or_create_store_settings(db)
        amb = (st.focus_ambiente or FOCUS_NFE_ENV or "homologacao").strip().lower()
        return "https://api.focusnfe.com.br" if amb == "producao" else "https://homologacao.focusnfe.com.br"

    def _download_focus_artifact(self, remote_path: str | None, base_url: str, target_path: Path) -> str | None:
        """Baixa XML ou DANFE remoto retornado pela Focus NFe para o disco local, sem vazar credenciais a terceiros."""
        if not remote_path:
            return None
        ensure_directories()
        base_parsed = urlparse(base_url)
        url = remote_path if remote_path.startswith(("http://", "https://")) else urljoin(base_url.rstrip("/") + "/", remote_path.lstrip("/"))
        url_parsed = urlparse(url)
        if url_parsed.scheme not in ("https", "http"):
            logger.warning("URL inválida para artefato Focus NFe rejeitada: %s", remote_path)
            return None
        if url_parsed.scheme == "http" and url_parsed.netloc != base_parsed.netloc:
            logger.warning("Download inseguro HTTP externo bloqueado para artefato Focus NFe: %s", url)
            return None
        # Envia credencial Basic Auth SOMENTE para o mesmo host da API Focus NFe (nunca para S3/CDN externa)
        req_auth = (self.token, "") if (url_parsed.netloc and url_parsed.netloc == base_parsed.netloc) else None
        try:
            resp = requests.get(url, auth=req_auth, timeout=30)
            resp.raise_for_status()
            target_path.write_bytes(resp.content)
            return str(target_path)
        except Exception as exc:
            logger.warning("Falha ao baixar artefato Focus NFe (%s): %s", url, exc)
            return None

    def _build_focus_payload(self, db: Session, sale: Sale, cpf_cnpj: str | None, modelo: str) -> dict[str, Any]:
        from app.models.settings import FiscalGroup
        from app.services.settings_service import get_or_create_store_settings
        from app.services.tax_intelligence_service import classify_ncm_tax_profile, get_uf_icms_rate

        st = get_or_create_store_settings(db)
        regime_normal = (st.regime_tributario or "SIMPLES").upper() in ("PRESUMIDO", "REAL")
        fg_map = {g.id: g for g in db.query(FiscalGroup).all()}
        icms_uf_aliq = get_uf_icms_rate(st.uf)
        cnpj_emit = "".join(c for c in (st.cnpj or EMPRESA_CNPJ) if c.isdigit()).zfill(14)[:14]

        itens_payload = []
        active_items = [i for i in sale.items if not i.cancelado]
        bruto_sum = round(sum(round(i.preco_unitario * i.quantidade, 2) for i in active_items), 2)
        desconto_geral_total = round(max(0.0, float(sale.subtotal or 0.0) - float(sale.total or 0.0)), 2)
        desconto_geral_restante = desconto_geral_total
        subtotal_active = sum(max(0.0, round(i.preco_unitario * i.quantidade - i.desconto_item, 2)) for i in active_items) or 1.0

        for idx, item in enumerate(active_items, start=1):
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            fg_id_eff = getattr(item, "fiscal_group_id_avulso", None) or (prod.fiscal_group_id if prod else None)
            fg = fg_map.get(fg_id_eff) if fg_id_eff else None
            ncm_raw = getattr(item, "ncm_avulso", None) or (prod.ncm if prod and prod.ncm else "21069090")
            ncm_val = "".join(c for c in str(ncm_raw) if c.isdigit()).zfill(8)[:8]
            ncm_prof = classify_ncm_tax_profile(ncm_val, regime=st.regime_tributario, uf=st.uf)
            cfop_val = (fg.cfop_padrao if fg and fg.cfop_padrao else ncm_prof.get("cfop_padrao") or "5102")
            icms_sit = (
                fg.csosn_cst
                if fg and fg.csosn_cst
                else (ncm_prof.get("csosn_cst") or ("00" if regime_normal else "102"))
            )
            pis_cst = (
                fg.pis_cofins_cst
                if fg and fg.pis_cofins_cst
                else (ncm_prof.get("pis_cofins_cst") or ("01" if regime_normal else "49"))
            )
            if not regime_normal and pis_cst == "06" and not (fg.monofasico if fg else ncm_prof.get("monofasico")):
                pis_cst = "49"
            origem_val = str(getattr(prod, "origem", None) or "0") if prod else "0"
            valor_bruto = round(item.preco_unitario * item.quantidade, 2)
            liq_item = max(0.0, round(valor_bruto - float(item.desconto_item or 0.0), 2))
            if desconto_geral_total > 0:
                if idx == len(active_items):
                    rateio = round(desconto_geral_restante, 2)
                else:
                    rateio = round(desconto_geral_total * (liq_item / subtotal_active), 2)
                    desconto_geral_restante = round(max(0.0, desconto_geral_restante - rateio), 2)
            else:
                rateio = 0.0
            valor_desc_total = round(float(item.desconto_item or 0.0) + rateio, 2)
            base_liq = max(0.0, round(valor_bruto - valor_desc_total, 2))

            item_dict: dict[str, Any] = {
                "numero_item": idx,
                "codigo_produto": str(prod.codigo_interno or prod.id if prod else item.produto_id),
                "descricao": item.descricao_avulsa or (prod.nome if prod else f"Produto #{item.produto_id}"),
                "codigo_ncm": ncm_val,
                "cfop": cfop_val,
                "unidade_comercial": prod.unidade if prod else "UN",
                "quantidade_comercial": item.quantidade,
                "valor_unitario_comercial": item.preco_unitario,
                "valor_bruto": valor_bruto,
                "valor_desconto": valor_desc_total,
                "icms_origem": origem_val,
                "icms_situacao_tributaria": icms_sit,
                "pis_situacao_tributaria": pis_cst,
                "cofins_situacao_tributaria": pis_cst,
            }
            if regime_normal:
                aliq_icms = float((fg.aliquota_icms if fg and fg.aliquota_icms is not None else icms_uf_aliq) or 0.0)
                red_bc = float(
                    (fg.reducao_base_icms_pct if fg and fg.reducao_base_icms_pct else ncm_prof.get("reducao_base_icms_pct") or 0.0)
                    or 0.0
                )
                if icms_sit == "00":
                    v_icms = round(base_liq * (aliq_icms / 100.0), 2)
                    item_dict.update(
                        {
                            "icms_modalidade_base_calculo": 3,
                            "icms_base_calculo": base_liq,
                            "icms_aliquota": round(aliq_icms, 2),
                            "icms_valor": v_icms,
                        }
                    )
                elif icms_sit == "20":
                    bc_red = round(base_liq * max(0.0, 1.0 - red_bc / 100.0), 2)
                    v_icms = round(bc_red * (aliq_icms / 100.0), 2)
                    item_dict.update(
                        {
                            "icms_modalidade_base_calculo": 3,
                            "icms_reducao_base_calculo": round(red_bc, 2),
                            "icms_base_calculo": bc_red,
                            "icms_aliquota": round(aliq_icms, 2),
                            "icms_valor": v_icms,
                        }
                    )
                else:
                    v_icms = 0.0
                if pis_cst == "01":
                    p_pis, p_cof = (1.65, 7.60) if (st.regime_tributario or "").upper() == "REAL" else (0.65, 3.00)
                    bc_pis = max(0.0, round(base_liq - v_icms, 2))
                    item_dict.update(
                        {
                            "pis_base_calculo": bc_pis,
                            "pis_aliquota_porcentual": p_pis,
                            "pis_valor": round(bc_pis * (p_pis / 100.0), 2),
                            "cofins_base_calculo": bc_pis,
                            "cofins_aliquota_porcentual": p_cof,
                            "cofins_valor": round(bc_pis * (p_cof / 100.0), 2),
                        }
                    )
            if prod and getattr(prod, "cest", None):
                item_dict["cest"] = prod.cest
            itens_payload.append(item_dict)

        forma_map = {"DINHEIRO": "01", "CREDITO": "03", "DEBITO": "04", "PIX": "17", "VALE": "10"}
        total_pago = round(sum(float(p.valor or 0.0) for p in sale.payments), 2)
        troco_val = max(0.0, round(total_pago - float(sale.total or 0.0), 2))
        formas_pgto = [
            {
                "forma_pagamento": forma_map.get(p.forma.upper(), "99"),
                "valor_pagamento": p.valor,
            }
            for p in sale.payments
        ]

        payload: dict[str, Any] = {
            "cnpj_emitente": cnpj_emit,
            "data_emissao": _now_brt_iso(),
            "natureza_operacao": "VENDA DE MERCADORIA",
            "tipo_documento": "1",
            "finalidade_emissao": "1",
            "local_destino": "1",
            "consumidor_final": "1",
            "presenca_comprador": "1",
            "modalidade_frete": "9",
            "valor_produtos": bruto_sum,
            "valor_desconto": round(max(0.0, bruto_sum - float(sale.total or 0.0)), 2),
            "valor_total": sale.total,
            "valor_troco": troco_val,
            "items": itens_payload,
            "formas_pagamento": formas_pgto,
        }
        if cpf_cnpj:
            digits = "".join(c for c in cpf_cnpj if c.isdigit())
            if len(digits) == 11:
                payload["cpf_destinatario"] = digits
            elif len(digits) == 14:
                payload["cnpj_destinatario"] = digits
        return payload

    def _generate_simulated_xml(
        self,
        *,
        db: Session,
        sale: Sale,
        ref: str,
        modelo: str,
        numero: int,
        serie: int,
        chave: str,
        protocolo: str,
        cpf_cnpj: str | None,
        tp_emis: str = "1",
    ) -> Path:
        from app.models.settings import FiscalGroup
        from app.services.settings_service import get_or_create_store_settings
        from app.services.tax_intelligence_service import classify_ncm_tax_profile, is_normal_regime

        ensure_directories()
        st = get_or_create_store_settings(db)
        normal = is_normal_regime(st.regime_tributario)
        groups_by_id = {g.id: g for g in db.query(FiscalGroup).all()}

        dest_xml = ""
        if cpf_cnpj:
            digits = "".join(c for c in cpf_cnpj if c.isdigit())
            if digits:
                tag = "CPF" if len(digits) <= 11 else "CNPJ"
                dest_xml = f"<dest><{tag}>{escape(digits)}</{tag}></dest>"

        active_items = [i for i in sale.items if not i.cancelado]
        if not active_items:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Venda sem itens ativos para emitir nota.")
        if not sale.payments:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Venda sem pagamentos registrados (obrigatório na NFC-e).")

        # Rateio proporcional do desconto geral para que sum(vProd - vDesc) == vNF (validação SEFAZ!)
        total_liquido_itens = round(sum(max(0.0, round(i.preco_unitario * i.quantidade, 2) - round(i.desconto_item or 0.0, 2)) for i in active_items), 2)
        desconto_geral_total = round(max(0.0, total_liquido_itens - float(sale.total)), 2)
        desc_geral_restante = desconto_geral_total

        det_parts: list[str] = []
        soma_vprod = 0.0
        soma_vdesc = 0.0
        soma_vicms = 0.0
        soma_vtottrib = 0.0

        for idx, item in enumerate(active_items, start=1):
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            nome = escape(item.descricao_avulsa or (prod.nome if prod else f"Produto {item.produto_id}"))
            ncm_raw = getattr(item, "ncm_avulso", None) or (prod.ncm if prod and prod.ncm else "21069090")
            ncm = escape("".join(c for c in str(ncm_raw) if c.isdigit()).zfill(8)[:8])
            cest = "".join(c for c in (prod.cest or "") if c.isdigit()) if prod and getattr(prod, "cest", None) else ""
            origem = escape(str(getattr(prod, "origem", "0") or "0")[:1])
            un = escape(prod.unidade if prod else "UN")

            fg_id_eff = getattr(item, "fiscal_group_id_avulso", None) or (prod.fiscal_group_id if prod else None)
            grp = groups_by_id.get(fg_id_eff) if fg_id_eff else None
            ncm_prof = classify_ncm_tax_profile(ncm, regime=st.regime_tributario, uf=st.uf)
            cfop = escape(grp.cfop_padrao if grp else ncm_prof["cfop_padrao"])
            csosn_cst = escape(grp.csosn_cst if grp else ncm_prof["csosn_cst"])
            pis_cst_raw = grp.pis_cofins_cst if grp else ncm_prof["pis_cofins_cst"]
            if not normal and pis_cst_raw == "06" and not (grp.monofasico if grp else ncm_prof["monofasico"]):
                pis_cst_raw = "49"
            pis_cst = escape(pis_cst_raw)

            vprod = round(item.preco_unitario * item.quantidade, 2)
            liq_item = round(max(0.0, vprod - float(item.desconto_item or 0.0)), 2)
            if idx == len(active_items):
                desc_geral_item = desc_geral_restante
            elif total_liquido_itens > 0:
                desc_geral_item = min(desc_geral_restante, round(desconto_geral_total * (liq_item / total_liquido_itens), 2))
            else:
                desc_geral_item = 0.0
            desc_geral_restante = round(desc_geral_restante - desc_geral_item, 2)
            vdesc = round(float(item.desconto_item or 0.0) + desc_geral_item, 2)
            vnet = round(max(0.0, vprod - vdesc), 2)

            soma_vprod = round(soma_vprod + vprod, 2)
            soma_vdesc = round(soma_vdesc + vdesc, 2)

            cest_xml = f"<CEST>{escape(cest)}</CEST>" if cest else ""
            vdesc_xml = f"<vDesc>{vdesc:.2f}</vDesc>" if vdesc > 0 else ""

            # Estimativa aproximada de tributos (Lei 12.741/2012 - IBPT referência média varejo)
            ibpt_pct = 0.095 if (ncm_prof.get("aliquota_zero_pis_cofins") or pis_cst == "06") else (0.315 if (grp and grp.monofasico) else 0.1845)
            v_tot_trib_item = round(vnet * ibpt_pct, 2)
            soma_vtottrib = round(soma_vtottrib + v_tot_trib_item, 2)

            if normal:
                aliq_icms = float(grp.aliquota_icms if grp else ncm_prof["aliquota_icms"])
                red_bc = float(grp.reducao_base_icms_pct if grp else ncm_prof["reducao_base_icms_pct"])
                if csosn_cst == "60" or (grp and grp.st_recolhida):
                    icms_xml = f"<ICMS><ICMS60><orig>{origem}</orig><CST>60</CST></ICMS60></ICMS>"
                    v_icms = 0.0
                elif csosn_cst == "20" or red_bc > 0:
                    vbc = round(vnet * (1.0 - red_bc / 100.0), 2)
                    v_icms = round(vbc * (aliq_icms / 100.0), 2)
                    icms_xml = (
                        f"<ICMS><ICMS20><orig>{origem}</orig><CST>20</CST><modBC>3</modBC>"
                        f"<pRedBC>{red_bc:.2f}</pRedBC><vBC>{vbc:.2f}</vBC><pICMS>{aliq_icms:.2f}</pICMS><vICMS>{v_icms:.2f}</vICMS></ICMS20></ICMS>"
                    )
                else:
                    v_icms = round(vnet * (aliq_icms / 100.0), 2)
                    icms_xml = (
                        f"<ICMS><ICMS00><orig>{origem}</orig><CST>00</CST><modBC>3</modBC>"
                        f"<vBC>{vnet:.2f}</vBC><pICMS>{aliq_icms:.2f}</pICMS><vICMS>{v_icms:.2f}</vICMS></ICMS00></ICMS>"
                    )
                soma_vicms = round(soma_vicms + v_icms, 2)
                base_pc = round(max(0.0, vnet - v_icms), 2)
                if pis_cst == "01":
                    p_pis, p_cof = (1.65, 7.60) if st.regime_tributario.upper() == "REAL" else (0.65, 3.00)
                    v_pis = round(base_pc * (p_pis / 100.0), 2)
                    v_cof = round(base_pc * (p_cof / 100.0), 2)
                    pis_xml = f"<PIS><PISAliq><CST>01</CST><vBC>{base_pc:.2f}</vBC><pPIS>{p_pis:.2f}</pPIS><vPIS>{v_pis:.2f}</vPIS></PISAliq></PIS>"
                    cof_xml = f"<COFINS><COFINSAliq><CST>01</CST><vBC>{base_pc:.2f}</vBC><pCOFINS>{p_cof:.2f}</pCOFINS><vCOFINS>{v_cof:.2f}</vCOFINS></COFINSAliq></COFINS>"
                else:
                    pis_xml = f"<PIS><PISNT><CST>{pis_cst}</CST></PISNT></PIS>"
                    cof_xml = f"<COFINS><COFINSNT><CST>{pis_cst}</CST></COFINSNT></COFINS>"
            else:
                # XSD NF-e 4.00: CSOSN 102/103/300/400 utilizam a tag <ICMSSN102> (não existe <ICMSSN400>)
                tag_sn = "ICMSSN500" if csosn_cst == "500" else "ICMSSN102"
                icms_xml = f"<ICMS><{tag_sn}><orig>{origem}</orig><CSOSN>{csosn_cst}</CSOSN></{tag_sn}></ICMS>"
                pis_xml = f"<PIS><PISOutr><CST>{pis_cst}</CST><vBC>0.00</vBC><pPIS>0.00</pPIS><vPIS>0.00</vPIS></PISOutr></PIS>"
                cof_xml = f"<COFINS><COFINSOutr><CST>{pis_cst}</CST><vBC>0.00</vBC><pCOFINS>0.00</pCOFINS><vCOFINS>0.00</vCOFINS></COFINSOutr></COFINS>"

            det_parts.append(
                f"<det nItem=\"{idx}\"><prod>"
                f"<cProd>{item.produto_id}</cProd><cEAN>SEM GTIN</cEAN><xProd>{nome}</xProd><NCM>{ncm}</NCM>{cest_xml}"
                f"<CFOP>{cfop}</CFOP><uCom>{un}</uCom><qCom>{item.quantidade:.4f}</qCom>"
                f"<vUnCom>{item.preco_unitario:.2f}</vUnCom><vProd>{vprod:.2f}</vProd>"
                f"<cEANTrib>SEM GTIN</cEANTrib><uTrib>{un}</uTrib><qTrib>{item.quantidade:.4f}</qTrib>"
                f"<vUnTrib>{item.preco_unitario:.2f}</vUnTrib>{vdesc_xml}<indTot>1</indTot>"
                f"</prod><imposto><vTotTrib>{v_tot_trib_item:.2f}</vTotTrib>{icms_xml}{pis_xml}{cof_xml}</imposto></det>"
            )

        vnf_calc = round(soma_vprod - soma_vdesc, 2)
        if abs(vnf_calc - float(sale.total)) > 0.05:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Rejeição simulador leiaute SEFAZ: total dos itens ({vnf_calc:.2f}) diverge do vNF ({sale.total:.2f}).",
            )

        forma_map = {"DINHEIRO": "01", "CREDITO": "03", "DEBITO": "04", "VALE": "10", "PIX": "17"}
        pag_parts = []
        total_pago = 0.0
        for p in sale.payments:
            tpag = forma_map.get(p.forma.upper(), "99")
            total_pago = round(total_pago + float(p.valor), 2)
            pag_parts.append(f"<detPag><tPag>{tpag}</tPag><vPag>{p.valor:.2f}</vPag></detPag>")
        vtroco = round(max(0.0, total_pago - vnf_calc), 2)
        troco_xml = f"<vTroco>{vtroco:.2f}</vTroco>" if vtroco > 0 else ""

        cnpj_emit = "".join(c for c in (st.cnpj or EMPRESA_CNPJ) if c.isdigit()).zfill(14)
        nome_emit = escape(st.razao_social or EMPRESA_NOME)
        fant_emit = escape(st.nome_fantasia or st.razao_social or EMPRESA_NOME)
        ie_digits = "".join(c for c in (st.inscricao_estadual or "") if c.isdigit()) or "000000000000"
        uf_emit = escape((st.uf or "SP").strip().upper()[:2])
        cidade_raw = (st.cidade_uf or "Sao Paulo/SP").split("/")[0].strip() or "Sao Paulo"
        end_raw = (st.endereco or EMPRESA_ENDERECO).strip()
        end_parts = [p.strip() for p in end_raw.split(",") if p.strip()]
        xlgr = escape((end_parts[0] if end_parts else end_raw)[:60])
        nro_part = end_parts[1].split("-")[0].strip() if len(end_parts) > 1 else "S/N"
        nro = escape((nro_part or "S/N")[:10])
        xbairro = escape((end_parts[1].split("-")[1].strip() if (len(end_parts) > 1 and "-" in end_parts[1]) else "Centro")[:40])
        cmun_map = {"SP": "3550308", "RJ": "3304557", "MG": "3106200", "RS": "4314902", "PR": "4106902", "SC": "4205407", "BA": "2927408", "DF": "5300108"}
        cmun = cmun_map.get(uf_emit, "3550308")
        ender_emit_xml = (
            f"<enderEmit><xLgr>{xlgr}</xLgr><nro>{nro}</nro><xBairro>{xbairro}</xBairro>"
            f"<cMun>{cmun}</cMun><xMun>{escape(cidade_raw[:60])}</xMun><UF>{uf_emit}</UF><CEP>01001000</CEP></enderEmit>"
        )
        crt = "3" if normal else "1"
        dh_emi = _now_brt_iso()

        inf_supl_xml = ""
        if modelo == "65":
            csc_id_num = str(int("".join(c for c in (st.csc_id or "1") if c.isdigit()) or "1"))
            csc_tok = (st.csc_token or "SIMULADORCSC").strip()
            tp_amb_val = "1" if (st.focus_ambiente or "").strip().lower() == "producao" and not self.is_simulator else "2"
            if str(tp_emis) == "9":
                dia_emi = dh_emi[8:10]
                dig_val_hex = hashlib.sha1(f"{chave}{vnf_calc:.2f}".encode("utf-8")).hexdigest().upper()
                qr_params = f"{chave}|2|{tp_amb_val}|{dia_emi}|{vnf_calc:.2f}|{dig_val_hex}|{csc_id_num}"
            else:
                qr_params = f"{chave}|2|{tp_amb_val}|{csc_id_num}"
            qr_hash = hashlib.sha1(f"{qr_params}{csc_tok}".encode("utf-8")).hexdigest().upper()
            qr_url = f"https://www.homologacao.nfce.fazenda.sp.gov.br/NFCeConsultaPublica/Paginas/ConsultaQRCode.aspx?p={qr_params}|{qr_hash}"
            url_chave = "https://www.homologacao.nfce.fazenda.sp.gov.br/NFCeConsultaPublica"
            inf_supl_xml = (
                f"\n  <infNFeSupl><qrCode><![CDATA[{qr_url}]]></qrCode>"
                f"<urlChave>{url_chave}</urlChave></infNFeSupl>"
            )

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">\n'
            f'  <NFe><infNFe Id="NFe{chave}" versao="4.00">\n'
            f"    <ide><mod>{modelo}</mod><serie>{serie}</serie><nNF>{numero}</nNF>"
            f"<dhEmi>{dh_emi}</dhEmi><tpEmis>{tp_emis}</tpEmis><tpAmb>2</tpAmb></ide>\n"
            f"    <emit><CNPJ>{cnpj_emit}</CNPJ><xNome>{nome_emit}</xNome><xFant>{fant_emit}</xFant>"
            f"{ender_emit_xml}<IE>{escape(ie_digits)}</IE><CRT>{crt}</CRT></emit>\n"
            f"    {dest_xml}\n"
            f"    {''.join(det_parts)}\n"
            f"    <total><ICMSTot><vICMS>{soma_vicms:.2f}</vICMS><vProd>{soma_vprod:.2f}</vProd>"
            f"<vDesc>{soma_vdesc:.2f}</vDesc><vNF>{vnf_calc:.2f}</vNF><vTotTrib>{soma_vtottrib:.2f}</vTotTrib></ICMSTot></total>\n"
            f"    <transp><modFrete>9</modFrete></transp>\n"
            f"    <pag>{''.join(pag_parts)}{troco_xml}</pag>\n"
            f"    <infAdic><infCpl>Valor aproximado dos tributos (Lei 12.741/2012): R$ {soma_vtottrib:.2f}</infCpl></infAdic>\n"
            f"  </infNFe>{inf_supl_xml}</NFe>\n"
            f'  <protNFe versao="4.00"><infProt><chNFe>{chave}</chNFe><nProt>{protocolo}</nProt>'
            f"<cStat>100</cStat><xMotivo>Autorizado o uso (SIMULADOR LOCAL)</xMotivo></infProt></protNFe>\n"
            "</nfeProc>\n"
        )
        xml_path = XML_DIR / f"{ref}.xml"
        xml_path.write_text(xml_str, encoding="utf-8")
        return xml_path

    def _generate_simulated_danfe_pdf(
        self,
        *,
        db: Session,
        sale: Sale,
        ref: str,
        modelo: str,
        numero: int,
        serie: int,
        chave: str,
        protocolo: str,
        cpf_cnpj: str | None,
    ) -> Path:
        ensure_directories()
        pdf = FPDF(orientation="P", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        from app.services.settings_service import get_or_create_store_settings

        st = get_or_create_store_settings(db)
        empresa_nome = st.nome_fantasia or st.razao_social or EMPRESA_NOME
        empresa_cnpj = st.cnpj or EMPRESA_CNPJ
        empresa_end = st.endereco or EMPRESA_ENDERECO

        titulo = "DANFE NFC-e - Documento Auxiliar da Nota Fiscal de Consumidor" if modelo == "65" else "DANFE NF-e - Documento Auxiliar da Nota Fiscal Eletronica"
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, _pdf_safe(empresa_nome), new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 5, _pdf_safe(f"CNPJ: {empresa_cnpj} | {empresa_end}"), new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, _pdf_safe(titulo), new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.set_font("Helvetica", "I", 9)
        pdf.cell(0, 5, "EMITIDO EM MODO SIMULADOR LOCAL (SEM VALOR FISCAL)", new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.ln(4)

        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 5, _pdf_safe(f"Modelo: {modelo} | Serie: {serie} | Numero: {numero} | Venda #{sale.id}"), new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 5, _pdf_safe(f"Chave de Acesso: {chave}"), new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 5, _pdf_safe(f"Protocolo: {protocolo} | Data: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"), new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 5, _pdf_safe(f"Consumidor CPF/CNPJ: {cpf_cnpj or 'Nao identificado'}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

        # Tabela de itens
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(85, 7, "Produto", border=1)
        pdf.cell(20, 7, "Qtd", border=1, align="R")
        pdf.cell(28, 7, "V. Unit", border=1, align="R")
        pdf.cell(25, 7, "Desc", border=1, align="R")
        pdf.cell(32, 7, "Subtotal", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

        pdf.set_font("Helvetica", "", 9)
        for item in [i for i in sale.items if not i.cancelado]:
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            raw_nome = (item.descricao_avulsa or (prod.nome if prod else f"Produto #{item.produto_id}"))
            nome = _pdf_safe(raw_nome[:40])
            sub = round(item.preco_unitario * item.quantidade - item.desconto_item, 2)
            pdf.cell(85, 6, nome, border=1)
            pdf.cell(20, 6, f"{item.quantidade:.2f}", border=1, align="R")
            pdf.cell(28, 6, f"R$ {item.preco_unitario:.2f}", border=1, align="R")
            pdf.cell(25, 6, f"R$ {item.desconto_item:.2f}", border=1, align="R")
            pdf.cell(32, 6, f"R$ {sub:.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, f"Subtotal: R$ {sale.subtotal:.2f} | Desconto Geral: {sale.desconto_geral_pct:.1f}% | TOTAL: R$ {sale.total:.2f}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        pdf.set_font("Helvetica", "", 9)
        pgtos = ", ".join(f"{p.forma}: R$ {p.valor:.2f} ({p.parcelas}x)" for p in sale.payments)
        pdf.cell(0, 5, _pdf_safe(f"Pagamentos: {pgtos}"), new_x="LMARGIN", new_y="NEXT")

        danfe_path = DANFE_DIR / f"{ref}.pdf"
        pdf.output(str(danfe_path))
        return danfe_path

    def emitir(
        self,
        db: Session,
        *,
        sale_id: int,
        cpf_cnpj: str | None = None,
        modelo: str = "65",
        contingencia_offline: bool = False,
        user: User,
    ) -> FiscalDocument:
        modelo_cod, endpoint_slug = _normalize_model(modelo)
        sale = db.query(Sale).filter(Sale.id == sale_id).first()
        if sale is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Venda não encontrada.")
        if sale.status == SaleStatus.CANCELADA.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Não é possível emitir documento fiscal para venda cancelada.")

        from app.services.payroll_service import assert_period_open
        from app.services.settings_service import get_or_create_store_settings

        assert_period_open(db, (sale.data or datetime.now()).date(), "emissão de documento fiscal")

        # Bloqueia emissão duplicada (bitributação) se já existir nota AUTORIZADA para esta venda
        existing_auth = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.sale_id == sale.id,
                FiscalDocument.status == FiscalDocStatus.AUTORIZADO.value,
            )
            .first()
        )
        if existing_auth is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"A venda #{sale.id} já possui documento fiscal autorizado "
                    f"(Modelo {existing_auth.modelo}, Nº {existing_auth.numero}/{existing_auth.serie})."
                ),
            )

        st = get_or_create_store_settings(db)
        serie_cfg = int((st.serie_nfce if modelo_cod == "65" else st.serie_nfe) or 1)
        numero = self._next_number(db, modelo_cod, serie=serie_cfg)
        ref = f"{endpoint_slug}_venda_{sale.id}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:8]}"
        tp_emis = "9" if (contingencia_offline and modelo_cod == "65") else "1"
        prazo_cont = (datetime.now() + timedelta(hours=24)) if tp_emis == "9" else None

        if not self.is_simulator:
            # Integração real Focus NFe API v2
            base_url = self._resolve_base_url(db)
            url = f"{base_url}/v2/{endpoint_slug}?ref={ref}"
            payload = self._build_focus_payload(db, sale, cpf_cnpj, modelo_cod)
            try:
                resp = requests.post(url, json=payload, auth=(self.token, ""), timeout=30)
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail=f"Falha na comunicação com Focus NFe: {exc}",
                ) from exc

            xml_local = self._download_focus_artifact(data.get("caminho_xml_nota_fiscal"), base_url, XML_DIR / f"{ref}.xml")
            danfe_local = self._download_focus_artifact(data.get("caminho_danfe"), base_url, DANFE_DIR / f"{ref}.pdf")
            modo_str = (st.focus_ambiente or FOCUS_NFE_ENV or "HOMOLOGACAO").strip().upper()

            doc = FiscalDocument(
                sale_id=sale.id,
                ref=ref,
                modelo=modelo_cod,
                numero=int(data.get("numero") or numero),
                serie=int(data.get("serie") or serie_cfg),
                chave_acesso=data.get("chave_nfe"),
                cpf_cnpj=cpf_cnpj,
                status=FiscalDocStatus.AUTORIZADO.value if data.get("status") == "autorizado" else FiscalDocStatus.ERRO.value,
                modo=modo_str,
                protocolo=str(data.get("protocolo") or ""),
                motivo_recusa=None if data.get("status") == "autorizado" else str(data.get("mensagem_sefaz") or data.get("mensagem") or "")[:400] or None,
                xml_path=xml_local,
                danfe_path=danfe_local,
                tp_emis=tp_emis,
                prazo_contingencia=prazo_cont,
            )
        else:
            # Modo simulador local automático (gera XML completo validado e DANFE PDF locais)
            chave = _generate_access_key(modelo_cod, serie_cfg, numero, uf=st.uf, cnpj=st.cnpj, tp_emis=tp_emis)
            protocolo = f"SIM{datetime.now().strftime('%Y%m%d%H%M%S')}{numero:04d}"
            xml_path = self._generate_simulated_xml(
                db=db,
                sale=sale,
                ref=ref,
                modelo=modelo_cod,
                numero=numero,
                serie=serie_cfg,
                chave=chave,
                protocolo=protocolo,
                cpf_cnpj=cpf_cnpj,
                tp_emis=tp_emis,
            )
            danfe_path = self._generate_simulated_danfe_pdf(
                db=db,
                sale=sale,
                ref=ref,
                modelo=modelo_cod,
                numero=numero,
                serie=serie_cfg,
                chave=chave,
                protocolo=protocolo,
                cpf_cnpj=cpf_cnpj,
            )
            doc = FiscalDocument(
                sale_id=sale.id,
                ref=ref,
                modelo=modelo_cod,
                numero=numero,
                serie=serie_cfg,
                chave_acesso=chave,
                cpf_cnpj=cpf_cnpj,
                status=FiscalDocStatus.AUTORIZADO.value,
                modo="CONTINGENCIA_OFFLINE" if tp_emis == "9" else "SIMULADOR",
                protocolo=protocolo,
                xml_path=str(xml_path),
                danfe_path=str(danfe_path),
                tp_emis=tp_emis,
                prazo_contingencia=prazo_cont,
            )

        db.add(doc)
        db.flush()
        log_audit(
            db,
            acao="EMITIR_DOCUMENTO_FISCAL",
            detalhes={
                "fiscal_id": doc.id,
                "sale_id": sale.id,
                "modelo": doc.modelo,
                "numero": doc.numero,
                "modo": doc.modo,
                "chave_acesso": doc.chave_acesso,
            },
            user_id=user.id,
            username=user.username,
        )
        db.commit()
        db.refresh(doc)
        return doc

    def emitir_baixa_perda(
        self,
        db: Session,
        *,
        product: Product,
        batch: Any,
        quantidade: float,
        custo_unitario: float,
        motivo: str,
        username: str = "sistema",
    ) -> FiscalDocument:
        """Gera nota fiscal de baixa de estoque por perda/deterioração (CFOP 5927) no simulador local."""
        from datetime import date as _date
        from app.services.payroll_service import assert_period_open
        from app.services.settings_service import get_or_create_store_settings

        assert_period_open(db, _date.today(), "emissão de nota fiscal de baixa (CFOP 5927)")
        ensure_directories()
        st = get_or_create_store_settings(db)
        serie_nfe = int(st.serie_nfe or 1)
        cnpj_emit = "".join(c for c in (st.cnpj or EMPRESA_CNPJ) if c.isdigit()).zfill(14)[:14]
        nome_emit = st.razao_social or st.nome_fantasia or EMPRESA_NOME
        numero = self._next_number(db, "55", serie=serie_nfe)
        ref = f"nfe_baixa5927_lote_{batch.id}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:8]}"
        chave = _generate_access_key("55", serie_nfe, numero, uf=st.uf, cnpj=cnpj_emit)
        protocolo = f"BAIXA{datetime.now().strftime('%Y%m%d%H%M%S')}{numero:04d}"
        valor_total = round(quantidade * custo_unitario, 2)
        ncm = "".join(c for c in (product.ncm or "21069090") if c.isdigit()).zfill(8)[:8]
        dh_emi = _now_brt_iso()

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">\n'
            f'  <NFe><infNFe Id="NFe{chave}" versao="4.00">\n'
            f"    <ide><natOp>BAIXA DE ESTOQUE POR PERDA OU DETERIORACAO</natOp><mod>55</mod><serie>{serie_nfe}</serie>"
            f"<nNF>{numero}</nNF><dhEmi>{dh_emi}</dhEmi><tpEmis>1</tpEmis><tpAmb>2</tpAmb></ide>\n"
            f"    <emit><CNPJ>{cnpj_emit}</CNPJ><xNome>{escape(nome_emit)}</xNome></emit>\n"
            f'    <det nItem="1"><prod><cProd>{product.id}</cProd><xProd>{escape(product.nome)}</xProd>'
            f"<NCM>{ncm}</NCM><CFOP>5927</CFOP><uCom>{escape(product.unidade)}</uCom>"
            f"<qCom>{quantidade:.4f}</qCom><vUnCom>{custo_unitario:.2f}</vUnCom><vProd>{valor_total:.2f}</vProd></prod></det>\n"
            f"    <total><ICMSTot><vProd>{valor_total:.2f}</vProd><vNF>{valor_total:.2f}</vNF></ICMSTot></total>\n"
            f"    <infAdic><infCpl>{escape(motivo)}</infCpl></infAdic>\n"
            f"  </infNFe></NFe>\n"
            f'  <protNFe versao="4.00"><infProt><chNFe>{chave}</chNFe><nProt>{protocolo}</nProt>'
            f"<cStat>100</cStat><xMotivo>Baixa de estoque CFOP 5927 registrada (SIMULADOR)</xMotivo></infProt></protNFe>\n"
            "</nfeProc>\n"
        )
        xml_path = XML_DIR / f"{ref}.xml"
        xml_path.write_text(xml_str, encoding="utf-8")

        doc = FiscalDocument(
            sale_id=None,
            ref=ref,
            modelo="55",
            numero=numero,
            serie=serie_nfe,
            chave_acesso=chave,
            status=FiscalDocStatus.AUTORIZADO.value,
            modo="SIMULADOR",
            protocolo=protocolo,
            xml_path=str(xml_path),
            tp_emis="1",
            cfop_operacao="5927",
        )
        db.add(doc)
        db.flush()
        return doc

    def cancelar(
        self,
        db: Session,
        *,
        fiscal_id: int | None = None,
        ref: str | None = None,
        justificativa: str,
        cancelar_venda: bool = True,
        user: User,
    ) -> FiscalDocument:
        if len(justificativa.strip()) < 15:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Justificativa de cancelamento fiscal deve ter ao menos 15 caracteres (regra SEFAZ).",
            )
        query = db.query(FiscalDocument)
        doc = query.filter(FiscalDocument.id == fiscal_id).first() if fiscal_id else query.filter(FiscalDocument.ref == ref).first()
        if doc is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento fiscal não encontrado.")
        if doc.status != FiscalDocStatus.AUTORIZADO.value:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Somente documentos com status AUTORIZADO podem ser cancelados (status atual: {doc.status}).",
            )

        from app.services.payroll_service import assert_period_open

        assert_period_open(db, (doc.criado_em or datetime.now()).date(), "cancelamento de documento fiscal")

        # Verifica se existe outro documento AUTORIZADO vinculado à mesma venda antes de cancelar a venda
        outro_autorizado = None
        if cancelar_venda and doc.sale_id is not None:
            outro_autorizado = (
                db.query(FiscalDocument)
                .filter(
                    FiscalDocument.sale_id == doc.sale_id,
                    FiscalDocument.id != doc.id,
                    FiscalDocument.status == FiscalDocStatus.AUTORIZADO.value,
                )
                .first()
            )
            if outro_autorizado is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"A venda #{doc.sale_id} possui outra nota fiscal AUTORIZADA (#{outro_autorizado.numero}). "
                        "Cancele todas as notas autorizadas antes de cancelar a venda."
                    ),
                )

        # Pré-valida o cancelamento da venda (trava mensal da venda + permissão) ANTES de cancelar na SEFAZ/Focus NFe
        sale_to_cancel = None
        if cancelar_venda and doc.sale_id is not None:
            sale_to_cancel = db.query(Sale).filter(Sale.id == doc.sale_id).first()
            if sale_to_cancel is not None and sale_to_cancel.status != SaleStatus.CANCELADA.value:
                from app.services.cash_service import _assert_can_cancel_sale

                _assert_can_cancel_sale(db, sale_to_cancel, user, allow_fiscal_role=True)

        _, endpoint_slug = _normalize_model(doc.modelo)
        is_sim_doc = doc.modo in ("SIMULADOR", "CONTINGENCIA_OFFLINE") or (doc.protocolo or "").startswith("SIM")
        if not self.is_simulator and not is_sim_doc:
            base_url = self._resolve_base_url(db)
            url = f"{base_url}/v2/{endpoint_slug}/{doc.ref}"
            try:
                resp = requests.delete(url, json={"justificativa": justificativa.strip()}, auth=(self.token, ""), timeout=30)
                resp.raise_for_status()
            except requests.RequestException as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Erro Focus NFe: {exc}") from exc
        else:
            ensure_directories()
            cancel_xml = XML_DIR / f"{doc.ref}_cancelamento.xml"
            cancel_xml.write_text(
                f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<procEventoNFe><chNFe>{escape(doc.chave_acesso or "")}</chNFe><tpEvento>110111</tpEvento>'
                f'<xJust>{escape(justificativa.strip())}</xJust><dhEvento>{_now_brt_iso()}</dhEvento></procEventoNFe>\n',
                encoding="utf-8",
            )

        # Commita imediatamente o status CANCELADO efetivado na SEFAZ para nunca dessincronizar se o estorno posterior falhar
        doc.status = FiscalDocStatus.CANCELADO.value
        doc.justificativa_cancelamento = justificativa.strip()
        db.commit()

        venda_cancelada = False
        erro_cancel_venda: str | None = None
        if cancelar_venda and doc.sale_id is not None:
            sale_obj = db.query(Sale).filter(Sale.id == doc.sale_id).first()
            if sale_obj is not None and sale_obj.status != SaleStatus.CANCELADA.value:
                from app.services.cash_service import cancel_sale

                try:
                    cancel_sale(
                        db,
                        doc.sale_id,
                        motivo=f"Cancelamento fiscal: {justificativa.strip()}",
                        user=user,
                        skip_fiscal_check=True,
                    )
                    venda_cancelada = True
                except Exception as exc:
                    db.rollback()
                    erro_cancel_venda = str(exc)
                    logger.error("NFC-e #%s cancelada na SEFAZ mas falha ao cancelar venda #%s: %s", doc.id, doc.sale_id, exc)

        log_audit(
            db,
            acao="CANCELAR_DOCUMENTO_FISCAL",
            detalhes={
                "fiscal_id": doc.id,
                "ref": doc.ref,
                "justificativa": justificativa.strip(),
                "venda_cancelada_junto": venda_cancelada,
                "erro_cancelamento_venda": erro_cancel_venda,
            },
            user_id=user.id,
            username=user.username,
        )
        db.commit()
        db.refresh(doc)
        doc.venda_cancelada_junto = venda_cancelada
        doc.erro_cancelamento_venda = erro_cancel_venda
        return doc

    def consultar_situacao_sefaz(self, db: Session, doc_id: int, user: User) -> dict[str, Any]:
        """Consulta situação de nota (especialmente Rejeição 539 - duplicidade com chave diferente) sem inutilizar."""
        doc = db.query(FiscalDocument).filter(FiscalDocument.id == doc_id).first()
        if doc is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Documento fiscal não encontrado.")
        is_539 = "539" in (doc.motivo_recusa or "")
        return {
            "doc_id": doc.id,
            "modelo": doc.modelo,
            "serie": doc.serie,
            "numero": doc.numero,
            "status_atual": doc.status,
            "chave_acesso": doc.chave_acesso,
            "rejeicao_539": is_539,
            "orientacao": (
                "Rejeição 539 (Duplicidade com diferença na chave): esta numeração JÁ EXISTE na SEFAZ. "
                "NÃO inutilize este número. Consulte o protocolo/XML original pela chave na SEFAZ ou emita nova nota com o próximo número."
                if is_539
                else f"Situação local ({doc.modo}): {doc.status}. Protocolo: {doc.protocolo or 'N/A'}."
            ),
        }

    def inutilizar(
        self,
        db: Session,
        *,
        modelo: str,
        serie: int,
        numero_inicial: int,
        numero_final: int,
        justificativa: str,
        confirmar_salto: bool = False,
        user: User,
    ) -> dict[str, Any]:
        if numero_final < numero_inicial:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Número final deve ser >= número inicial.")
        if len(justificativa.strip()) < 15:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Justificativa de inutilização deve ter ao menos 15 caracteres.",
            )
        modelo_cod, endpoint_slug = _normalize_model(modelo)
        # Alerta / trava de salto não contíguo: evita inutilizar nº 5000 por engano quando última nota é 76
        last_issued = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.modelo == modelo_cod,
                FiscalDocument.serie == serie,
                FiscalDocument.status != FiscalDocStatus.INUTILIZADO.value,
            )
            .order_by(FiscalDocument.numero.desc())
            .first()
        )
        ultimo_num = last_issued.numero if last_issued else 0
        if numero_inicial > ultimo_num + 1 and not confirmar_salto:
            lacuna = numero_inicial - (ultimo_num + 1)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Faixa fora da sequência: a última nota emitida na série {serie} é #{ultimo_num} "
                    f"(próxima #{ultimo_num + 1}), e você solicitou inutilizar a partir de #{numero_inicial} "
                    f"(deixando {lacuna} número(s) antes da faixa). Confirme explicitamente o salto se realmente deseja prosseguir."
                ),
            )
        from datetime import date as _date
        from app.services.payroll_service import assert_period_open

        assert_period_open(db, _date.today(), "inutilização de numeração fiscal")

        # BLOQUEIO CRÍTICO SEFAZ: nunca permitir inutilizar número que já possui nota AUTORIZADA, CANCELADA ou já INUTILIZADA (incluindo faixas [numero_inicial, numero])!
        existing_docs = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.modelo == modelo_cod,
                FiscalDocument.serie == serie,
                FiscalDocument.status.in_([
                    FiscalDocStatus.AUTORIZADO.value,
                    FiscalDocStatus.CANCELADO.value,
                    FiscalDocStatus.INUTILIZADO.value,
                ]),
            )
            .all()
        )
        for ex in existing_docs:
            ex_ini = int(ex.numero_inicial if ex.numero_inicial is not None else ex.numero)
            ex_fim = int(ex.numero)
            if not (numero_final < ex_ini or numero_inicial > ex_fim):
                overlap_num = max(numero_inicial, ex_ini)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Inutilização bloqueada: o número {overlap_num} (série {serie}, modelo {modelo_cod}) "
                        f"já possui documento com status '{ex.status}'. A SEFAZ não permite inutilizar numeração já utilizada."
                    ),
                )
        # Também alerta se for rejeição 539 (duplicidade já existente na SEFAZ)
        erro_539 = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.modelo == modelo_cod,
                FiscalDocument.serie == serie,
                FiscalDocument.numero >= numero_inicial,
                FiscalDocument.numero <= numero_final,
                FiscalDocument.status == FiscalDocStatus.ERRO.value,
                FiscalDocument.motivo_recusa.ilike("%539%"),
            )
            .first()
        )
        if erro_539 is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Número {erro_539.numero} tem Rejeição 539 (duplicidade com diferença na chave): "
                    "a nota já existe na SEFAZ. Use 'Consultar na SEFAZ' em vez de inutilizar."
                ),
            )
        ref = f"inut_{endpoint_slug}_s{serie}_{numero_inicial}_{numero_final}_{int(datetime.now().timestamp())}_{uuid.uuid4().hex[:8]}"

        if not self.is_simulator:
            from app.services.settings_service import get_or_create_store_settings

            st = get_or_create_store_settings(db)
            cnpj_emit = "".join(c for c in (st.cnpj or EMPRESA_CNPJ) if c.isdigit()).zfill(14)[:14]
            base_url = self._resolve_base_url(db)
            url = f"{base_url}/v2/{endpoint_slug}/inutilizacao"
            try:
                resp = requests.post(
                    url,
                    json={
                        "cnpj": cnpj_emit,
                        "serie": str(serie),
                        "numero_inicial": str(numero_inicial),
                        "numero_final": str(numero_final),
                        "justificativa": justificativa.strip(),
                    },
                    auth=(self.token, ""),
                    timeout=30,
                )
                resp.raise_for_status()
                data_inut = resp.json() if resp.content else {}
            except requests.RequestException as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Erro Focus NFe: {exc}") from exc
            modo = (st.focus_ambiente or FOCUS_NFE_ENV or "HOMOLOGACAO").strip().upper()
            xml_path = self._download_focus_artifact(data_inut.get("caminho_xml"), base_url, XML_DIR / f"{ref}.xml")
        else:
            ensure_directories()
            xml_file = XML_DIR / f"{ref}.xml"
            xml_file.write_text(
                f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<ProcInutNFe><mod>{modelo_cod}</mod><serie>{serie}</serie>'
                f'<nNFIni>{numero_inicial}</nNFIni><nNFFin>{numero_final}</nNFFin>'
                f'<xJust>{escape(justificativa.strip())}</xJust></ProcInutNFe>\n',
                encoding="utf-8",
            )
            modo = "SIMULADOR"
            xml_path = str(xml_file)

        doc = FiscalDocument(
            sale_id=None,
            ref=ref,
            modelo=modelo_cod,
            numero_inicial=numero_inicial,
            numero=numero_final,
            serie=serie,
            status=FiscalDocStatus.INUTILIZADO.value,
            modo=modo,
            protocolo=f"INUT{datetime.now().strftime('%Y%m%d%H%M%S')}",
            xml_path=xml_path,
            justificativa_cancelamento=justificativa.strip(),
        )
        db.add(doc)
        db.flush()
        log_audit(
            db,
            acao="INUTILIZAR_NUMERACAO_FISCAL",
            detalhes={
                "modelo": modelo_cod,
                "serie": serie,
                "numero_inicial": numero_inicial,
                "numero_final": numero_final,
                "justificativa": justificativa.strip(),
            },
            user_id=user.id,
            username=user.username,
        )
        db.commit()
        db.refresh(doc)
        return {
            "id": doc.id,
            "ref": doc.ref,
            "modelo": doc.modelo,
            "serie": serie,
            "numero_inicial": numero_inicial,
            "numero_final": numero_final,
            "status": doc.status,
            "modo": doc.modo,
            "protocolo": doc.protocolo,
            "xml_path": doc.xml_path,
        }
