"""Serviço Fiscal NFC-e / NF-e via Focus NFe com Modo Simulador Local Automático (Seção 8)."""

from __future__ import annotations

import hashlib
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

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
    ) -> Path:
        ensure_directories()
        dest_xml = ""
        if cpf_cnpj:
            digits = "".join(c for c in cpf_cnpj if c.isdigit())
            tag = "CPF" if len(digits) <= 11 else "CNPJ"
            dest_xml = f"<dest><{tag}>{escape(digits)}</{tag}></dest>"

        det_parts = []
        for idx, item in enumerate([i for i in sale.items if not i.cancelado], start=1):
            prod = db.query(Product).filter(Product.id == item.produto_id).first()
            nome = escape(prod.nome if prod else f"Produto {item.produto_id}")
            ncm = escape(prod.ncm if prod and prod.ncm else "21069090")
            un = escape(prod.unidade if prod else "UN")
            vprod = round(item.preco_unitario * item.quantidade, 2)
            det_parts.append(
                f"<det nItem=\"{idx}\"><prod>"
                f"<cProd>{item.produto_id}</cProd><xProd>{nome}</xProd><NCM>{ncm}</NCM>"
                f"<CFOP>5102</CFOP><uCom>{un}</uCom><qCom>{item.quantidade:.4f}</qCom>"
                f"<vUnCom>{item.preco_unitario:.2f}</vUnCom><vProd>{vprod:.2f}</vProd>"
                f"</prod></det>"
            )

        xml_str = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">\n'
            f'  <NFe><infNFe Id="NFe{chave}" versao="4.00">\n'
            f"    <ide><mod>{modelo}</mod><serie>{serie}</serie><nNF>{numero}</nNF>"
            f"<dhEmi>{datetime.now().isoformat()}</dhEmi><tpAmb>2</tpAmb></ide>\n"
            f"    <emit><CNPJ>{EMPRESA_CNPJ}</CNPJ><xNome>{escape(EMPRESA_NOME)}</xNome></emit>\n"
            f"    {dest_xml}\n"
            f"    {''.join(det_parts)}\n"
            f"    <total><ICMSTot><vProd>{sale.subtotal:.2f}</vProd><vNF>{sale.total:.2f}</vNF></ICMSTot></total>\n"
            f"  </infNFe></NFe>\n"
            f"  <protNFe versao=\"4.00\"><infProt><chNFe>{chave}</chNFe><nProt>{protocolo}</nProt>"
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
            )
        else:
            # Modo simulador local automático (gera XML e DANFE PDF locais)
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
                modo="SIMULADOR",
                protocolo=protocolo,
                xml_path=str(xml_path),
                danfe_path=str(danfe_path),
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

    def cancelar(
        self,
        db: Session,
        *,
        fiscal_id: int | None = None,
        ref: str | None = None,
        justificativa: str,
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
                f'<xJust>{escape(justificativa.strip())}</xJust><dhEvento>{datetime.now().isoformat()}</dhEvento></procEventoNFe>\n',
                encoding="utf-8",
            )

        doc.status = FiscalDocStatus.CANCELADO.value
        doc.justificativa_cancelamento = justificativa.strip()
        log_audit(
            db,
            acao="CANCELAR_DOCUMENTO_FISCAL",
            detalhes={"fiscal_id": doc.id, "ref": doc.ref, "justificativa": justificativa.strip()},
            user_id=user.id,
            username=user.username,
        )
        db.commit()
        db.refresh(doc)
        return doc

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
