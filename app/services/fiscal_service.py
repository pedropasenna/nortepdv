"""Serviço Fiscal NFC-e / NF-e via Focus NFe com Modo Simulador Local Automático (Seção 8)."""

from __future__ import annotations

import hashlib
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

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


def _generate_access_key(modelo: str, serie: int, numero: int) -> str:
    now = datetime.now()
    seed = f"35{now.strftime('%y%m')}{EMPRESA_CNPJ.zfill(14)}{modelo}{str(serie).zfill(3)}{str(numero).zfill(9)}1"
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
        last = (
            db.query(FiscalDocument)
            .filter(FiscalDocument.modelo == modelo, FiscalDocument.serie == serie)
            .order_by(FiscalDocument.numero.desc())
            .first()
        )
        return (last.numero + 1) if last else 1

    def _build_focus_payload(self, db: Session, sale: Sale, cpf_cnpj: str | None, modelo: str) -> dict[str, Any]:
        itens_payload = []
        active_items = [i for i in sale.items if not i.cancelado]
        for idx, item in enumerate(active_items, start=1):
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            valor_bruto = round(item.preco_unitario * item.quantidade, 2)
            itens_payload.append(
                {
                    "numero_item": idx,
                    "codigo_produto": str(prod.codigo_interno or prod.id if prod else item.produto_id),
                    "descricao": prod.nome if prod else f"Produto #{item.produto_id}",
                    "codigo_ncm": (prod.ncm if prod and prod.ncm else "21069090"),
                    "cfop": "5102",
                    "unidade_comercial": prod.unidade if prod else "UN",
                    "quantidade_comercial": item.quantidade,
                    "valor_unitario_comercial": item.preco_unitario,
                    "valor_bruto": valor_bruto,
                    "valor_desconto": item.desconto_item,
                    "icms_origem": "0",
                    "icms_situacao_tributaria": "102",
                }
            )

        forma_map = {"DINHEIRO": "01", "CREDITO": "03", "DEBITO": "04", "PIX": "17", "VALE": "10"}
        formas_pgto = [
            {
                "forma_pagamento": forma_map.get(p.forma.upper(), "99"),
                "valor_pagamento": p.valor,
            }
            for p in sale.payments
        ]

        payload: dict[str, Any] = {
            "data_emissao": datetime.now().isoformat(),
            "natureza_operacao": "VENDA DE MERCADORIA",
            "tipo_documento": "1",
            "presenca_comprador": "1",
            "modalidade_frete": "9",
            "valor_produtos": sale.subtotal,
            "valor_total": sale.total,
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

        for idx, item in enumerate(active_items, start=1):
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            nome = escape(item.descricao_avulsa or (prod.nome if prod else f"Produto {item.produto_id}"))
            ncm = escape("".join(c for c in (prod.ncm if prod and prod.ncm else "21069090") if c.isdigit()).zfill(8)[:8])
            cest = "".join(c for c in (prod.cest or "") if c.isdigit()) if prod and getattr(prod, "cest", None) else ""
            origem = escape(str(getattr(prod, "origem", "0") or "0")[:1])
            un = escape(prod.unidade if prod else "UN")

            grp = groups_by_id.get(prod.fiscal_group_id) if (prod and prod.fiscal_group_id) else None
            ncm_prof = classify_ncm_tax_profile(ncm, regime=st.regime_tributario, uf=st.uf)
            cfop = escape(grp.cfop_padrao if grp else ncm_prof["cfop_padrao"])
            csosn_cst = escape(grp.csosn_cst if grp else ncm_prof["csosn_cst"])
            pis_cst = escape(grp.pis_cofins_cst if grp else ncm_prof["pis_cofins_cst"])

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
                tag_sn = "ICMSSN500" if csosn_cst == "500" else ("ICMSSN400" if csosn_cst == "400" else "ICMSSN102")
                icms_xml = f"<ICMS><{tag_sn}><orig>{origem}</orig><CSOSN>{csosn_cst}</CSOSN></{tag_sn}></ICMS>"
                pis_xml = f"<PIS><PISOutr><CST>{pis_cst}</CST><vBC>0.00</vBC><pPIS>0.00</pPIS><vPIS>0.00</vPIS></PISOutr></PIS>"
                cof_xml = f"<COFINS><COFINSOutr><CST>{pis_cst}</CST><vBC>0.00</vBC><pCOFINS>0.00</pCOFINS><vCOFINS>0.00</vCOFINS></COFINSOutr></COFINS>"

            det_parts.append(
                f"<det nItem=\"{idx}\"><prod>"
                f"<cProd>{item.produto_id}</cProd><xProd>{nome}</xProd><NCM>{ncm}</NCM>{cest_xml}"
                f"<CFOP>{cfop}</CFOP><uCom>{un}</uCom><qCom>{item.quantidade:.4f}</qCom>"
                f"<vUnCom>{item.preco_unitario:.2f}</vUnCom><vProd>{vprod:.2f}</vProd>{vdesc_xml}"
                f"</prod><imposto>{icms_xml}{pis_xml}{cof_xml}</imposto></det>"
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
        crt = "3" if normal else "1"
        dh_emi = _now_brt_iso()

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">\n'
            f'  <NFe><infNFe Id="NFe{chave}" versao="4.00">\n'
            f"    <ide><mod>{modelo}</mod><serie>{serie}</serie><nNF>{numero}</nNF>"
            f"<dhEmi>{dh_emi}</dhEmi><tpEmis>{tp_emis}</tpEmis><tpAmb>2</tpAmb></ide>\n"
            f"    <emit><CNPJ>{cnpj_emit}</CNPJ><xNome>{nome_emit}</xNome><CRT>{crt}</CRT></emit>\n"
            f"    {dest_xml}\n"
            f"    {''.join(det_parts)}\n"
            f"    <total><ICMSTot><vICMS>{soma_vicms:.2f}</vICMS><vProd>{soma_vprod:.2f}</vProd>"
            f"<vDesc>{soma_vdesc:.2f}</vDesc><vNF>{vnf_calc:.2f}</vNF></ICMSTot></total>\n"
            f"    <pag>{''.join(pag_parts)}{troco_xml}</pag>\n"
            f"  </infNFe></NFe>\n"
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

        titulo = "DANFE NFC-e - Documento Auxiliar da Nota Fiscal de Consumidor" if modelo == "65" else "DANFE NF-e - Documento Auxiliar da Nota Fiscal Eletronica"
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, _pdf_safe(EMPRESA_NOME), new_x="LMARGIN", new_y="NEXT", align="C")
        pdf.set_font("Helvetica", "", 9)
        pdf.cell(0, 5, _pdf_safe(f"CNPJ: {EMPRESA_CNPJ} | {EMPRESA_ENDERECO}"), new_x="LMARGIN", new_y="NEXT", align="C")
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
            nome = _pdf_safe((prod.nome if prod else f"Produto #{item.produto_id}")[:40])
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

        numero = self._next_number(db, modelo_cod, serie=1)
        ref = f"{endpoint_slug}_venda_{sale.id}_{int(datetime.now().timestamp())}"
        tp_emis = "9" if (contingencia_offline and modelo_cod == "65") else "1"
        prazo_cont = (datetime.now() + timedelta(hours=24)) if tp_emis == "9" else None

        if not self.is_simulator:
            # Integração real Focus NFe API v2
            url = f"{self.base_url}/v2/{endpoint_slug}?ref={ref}"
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

            doc = FiscalDocument(
                sale_id=sale.id,
                ref=ref,
                modelo=modelo_cod,
                numero=int(data.get("numero", numero)),
                serie=int(data.get("serie", 1)),
                chave_acesso=data.get("chave_nfe"),
                cpf_cnpj=cpf_cnpj,
                status=FiscalDocStatus.AUTORIZADO.value if data.get("status") == "autorizado" else FiscalDocStatus.ERRO.value,
                modo=FOCUS_NFE_ENV.upper(),
                protocolo=str(data.get("protocolo", "")),
                xml_path=data.get("caminho_xml_nota_fiscal"),
                danfe_path=data.get("caminho_danfe"),
                tp_emis=tp_emis,
                prazo_contingencia=prazo_cont,
            )
        else:
            # Modo simulador local automático (gera XML completo validado e DANFE PDF locais)
            chave = _generate_access_key(modelo_cod, 1, numero)
            protocolo = f"SIM{datetime.now().strftime('%Y%m%d%H%M%S')}{numero:04d}"
            xml_path = self._generate_simulated_xml(
                db=db,
                sale=sale,
                ref=ref,
                modelo=modelo_cod,
                numero=numero,
                serie=1,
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
                serie=1,
                chave=chave,
                protocolo=protocolo,
                cpf_cnpj=cpf_cnpj,
            )
            doc = FiscalDocument(
                sale_id=sale.id,
                ref=ref,
                modelo=modelo_cod,
                numero=numero,
                serie=1,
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
        ensure_directories()
        numero = self._next_number(db, "55", serie=1)
        ref = f"nfe_baixa5927_lote_{batch.id}_{int(datetime.now().timestamp())}"
        chave = _generate_access_key("55", 1, numero)
        protocolo = f"BAIXA{datetime.now().strftime('%Y%m%d%H%M%S')}{numero:04d}"
        valor_total = round(quantidade * custo_unitario, 2)
        ncm = "".join(c for c in (product.ncm or "21069090") if c.isdigit()).zfill(8)[:8]
        dh_emi = _now_brt_iso()

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">\n'
            f'  <NFe><infNFe Id="NFe{chave}" versao="4.00">\n'
            f"    <ide><natOp>BAIXA DE ESTOQUE POR PERDA OU DETERIORACAO</natOp><mod>55</mod><serie>1</serie>"
            f"<nNF>{numero}</nNF><dhEmi>{dh_emi}</dhEmi><tpEmis>1</tpEmis><tpAmb>2</tpAmb></ide>\n"
            f"    <emit><CNPJ>{EMPRESA_CNPJ}</CNPJ><xNome>{escape(EMPRESA_NOME)}</xNome></emit>\n"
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
            serie=1,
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
        cancelar_venda: bool = False,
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
        if doc.status == FiscalDocStatus.CANCELADO.value:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Documento fiscal já está cancelado.")

        _, endpoint_slug = _normalize_model(doc.modelo)
        if not self.is_simulator and doc.modo != "SIMULADOR":
            url = f"{self.base_url}/v2/{endpoint_slug}/{doc.ref}"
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
                f'<procEventoNFe><chNFe>{doc.chave_acesso}</chNFe><tpEvento>110111</tpEvento>'
                f'<xJust>{escape(justificativa.strip())}</xJust><dhEvento>{_now_brt_iso()}</dhEvento></procEventoNFe>\n',
                encoding="utf-8",
            )

        doc.status = FiscalDocStatus.CANCELADO.value
        doc.justificativa_cancelamento = justificativa.strip()

        venda_cancelada = False
        if cancelar_venda and doc.sale_id is not None:
            sale_obj = db.query(Sale).filter(Sale.id == doc.sale_id).first()
            if sale_obj is not None and sale_obj.status != SaleStatus.CANCELADA.value:
                from app.services.cash_service import cancel_sale

                cancel_sale(db, doc.sale_id, motivo=f"Cancelamento fiscal: {justificativa.strip()}", user=user)
                venda_cancelada = True

        log_audit(
            db,
            acao="CANCELAR_DOCUMENTO_FISCAL",
            detalhes={
                "fiscal_id": doc.id,
                "ref": doc.ref,
                "justificativa": justificativa.strip(),
                "venda_cancelada_junto": venda_cancelada,
            },
            user_id=user.id,
            username=user.username,
        )
        db.commit()
        db.refresh(doc)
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

        # BLOQUEIO CRÍTICO SEFAZ: nunca permitir inutilizar número que já possui nota AUTORIZADA, CANCELADA ou já INUTILIZADA!
        conflito = (
            db.query(FiscalDocument)
            .filter(
                FiscalDocument.modelo == modelo_cod,
                FiscalDocument.serie == serie,
                FiscalDocument.numero >= numero_inicial,
                FiscalDocument.numero <= numero_final,
                FiscalDocument.status.in_([
                    FiscalDocStatus.AUTORIZADO.value,
                    FiscalDocStatus.CANCELADO.value,
                    FiscalDocStatus.INUTILIZADO.value,
                ]),
            )
            .first()
        )
        if conflito is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Inutilização bloqueada: o número {conflito.numero} (série {serie}, modelo {modelo_cod}) "
                    f"já possui documento com status '{conflito.status}'. A SEFAZ não permite inutilizar numeração já utilizada."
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
        ref = f"inut_{endpoint_slug}_s{serie}_{numero_inicial}_{numero_final}_{int(datetime.now().timestamp())}"

        if not self.is_simulator:
            url = f"{self.base_url}/v2/{endpoint_slug}/inutilizacao"
            try:
                resp = requests.post(
                    url,
                    json={
                        "cnpj": EMPRESA_CNPJ,
                        "serie": str(serie),
                        "numero_inicial": str(numero_inicial),
                        "numero_final": str(numero_final),
                        "justificativa": justificativa.strip(),
                    },
                    auth=(self.token, ""),
                    timeout=30,
                )
                resp.raise_for_status()
            except requests.RequestException as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Erro Focus NFe: {exc}") from exc
            modo = FOCUS_NFE_ENV.upper()
            xml_path = None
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
