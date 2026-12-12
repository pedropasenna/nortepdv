"""Serviço da Área do Contador: Pacote Mensal (ZIP), Livro Registro de Inventário e Exportações PDF/CSV."""

from __future__ import annotations

import calendar
import csv
import io
import unicodedata
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from fpdf import FPDF
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.models.cash import Sale, SaleStatus
from app.models.fiscal import FiscalDocument
from app.models.product import Batch, BatchStatus, Product, StockMovement, StockMovementType
from app.services.finance_service import get_livro_caixa
from app.services.settings_service import get_or_create_store_settings


def _pdf_safe(text: str) -> str:
    norm = unicodedata.normalize("NFKD", str(text))
    return norm.encode("latin-1", "ignore").decode("latin-1")


def build_monthly_accountant_zip(db: Session, *, ano: int, mes: int) -> tuple[bytes, str, dict[str, Any]]:
    """Empacota todos os XMLs fiscais do mês + planilhas CSV de resumo de notas e vendas em um ZIP."""
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    dt_ini = datetime(ano, mes, 1, 0, 0, 0)
    dt_fim = datetime(ano, mes, ultimo_dia, 23, 59, 59, 999999)

    docs = (
        db.query(FiscalDocument)
        .filter(FiscalDocument.criado_em >= dt_ini, FiscalDocument.criado_em <= dt_fim)
        .order_by(FiscalDocument.modelo.asc(), FiscalDocument.serie.asc(), FiscalDocument.numero.asc())
        .all()
    )
    sales = (
        db.query(Sale)
        .filter(Sale.data >= dt_ini, Sale.data <= dt_fim)
        .order_by(Sale.data.asc(), Sale.id.asc())
        .all()
    )

    buf = io.BytesIO()
    xml_count = 0
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. XMLs organizados por status
        for doc in docs:
            if doc.xml_path and Path(doc.xml_path).exists():
                folder = doc.status.lower()
                arcname = f"xml/{folder}/{Path(doc.xml_path).name}"
                zf.write(doc.xml_path, arcname=arcname)
                xml_count += 1

        # 2. Planilha CSV de Notas Fiscais
        notes_csv = io.StringIO()
        writer = csv.writer(notes_csv, delimiter=";")
        writer.writerow(["ID", "Modelo", "Serie", "Numero", "Status", "Modo", "Chave_Acesso", "Protocolo", "CPF_CNPJ", "Venda_ID", "Data"])
        for d in docs:
            writer.writerow([
                d.id, d.modelo, d.serie, d.numero, d.status, d.modo,
                d.chave_acesso or "", d.protocolo or "", d.cpf_cnpj or "",
                d.sale_id or "", d.criado_em.strftime("%Y-%m-%d %H:%M:%S"),
            ])
        zf.writestr(f"resumo_notas_{ano}_{mes:02d}.csv", notes_csv.getvalue().encode("utf-8-sig"))

        # 3. Planilha CSV de Vendas
        sales_csv = io.StringIO()
        sw = csv.writer(sales_csv, delimiter=";")
        sw.writerow(["Venda_ID", "Data", "Status", "Subtotal", "Desconto_Pct", "Total", "Formas_Pagamento"])
        for s in sales:
            formas = ", ".join(f"{p.forma}:R${p.valor:.2f}" for p in s.payments)
            sw.writerow([
                s.id, s.data.strftime("%Y-%m-%d %H:%M:%S"), s.status,
                f"{s.subtotal:.2f}", f"{s.desconto_geral_pct:.2f}", f"{s.total:.2f}", formas,
            ])
        zf.writestr(f"resumo_vendas_{ano}_{mes:02d}.csv", sales_csv.getvalue().encode("utf-8-sig"))

        # 3b. Cruzamento Cartão/PIX x Notas + Lançamentos Contábeis (compatível Domínio/Questor/Alterdata)
        from app.services.finance_service import get_dre
        from app.services.tax_intelligence_service import get_card_pix_fiscal_reconciliation

        cruz = get_card_pix_fiscal_reconciliation(db, ano=ano, mes=mes)
        cruz_csv = io.StringIO()
        cw = csv.writer(cruz_csv, delimiter=";")
        cw.writerow(["Competencia", "Total_PIX", "Total_Debito", "Total_Credito", "Total_Eletronico", "Com_Nota", "Sem_Nota", "Cobertura_Pct"])
        cw.writerow([
            f"{mes:02d}/{ano}",
            f"{cruz['total_pix']:.2f}", f"{cruz['total_debito']:.2f}", f"{cruz['total_credito']:.2f}",
            f"{cruz['total_eletronico']:.2f}", f"{cruz['eletronico_com_nota']:.2f}",
            f"{cruz['eletronico_sem_nota']:.2f}", f"{cruz['cobertura_pct']:.1f}",
        ])
        zf.writestr(f"cruzamento_cartao_pix_notas_{ano}_{mes:02d}.csv", cruz_csv.getvalue().encode("utf-8-sig"))

        dre = get_dre(db, ano=ano, mes=mes)
        contab_csv = io.StringIO()
        kw = csv.writer(contab_csv, delimiter=";")
        kw.writerow(["Data", "Conta_Debito", "Conta_Credito", "Historico", "Valor", "Documento"])
        ref_dt = f"{ano}-{mes:02d}-{ultimo_dia:02d}"
        if dre["receita_total"] > 0:
            kw.writerow([ref_dt, "1.1.01 Caixa/Bancos", "3.1.01 Receita Bruta Vendas", f"Vendas {mes:02d}/{ano}", f"{dre['receita_total']:.2f}", f"VND-{ano}{mes:02d}"])
        if dre["cmv"] > 0:
            kw.writerow([ref_dt, "4.1.01 CMV", "1.1.04 Estoque Mercadorias", f"CMV {mes:02d}/{ano}", f"{dre['cmv']:.2f}", f"CMV-{ano}{mes:02d}"])
        if dre["perdas_validade"] > 0:
            kw.writerow([ref_dt, "4.2.09 Perdas Estoque Validade", "1.1.04 Estoque Mercadorias", f"Perdas descarte validade {mes:02d}/{ano}", f"{dre['perdas_validade']:.2f}", f"PRD-{ano}{mes:02d}"])
        if dre["custo_folha_total"] > 0:
            kw.writerow([ref_dt, "4.2.01 Folha Encargos Provisoes", "2.1.02 Obrigacoes Trabalhistas", f"Folha + encargos + provisoes {mes:02d}/{ano}", f"{dre['custo_folha_total']:.2f}", f"FLH-{ano}{mes:02d}"])
        if dre["impostos"] > 0:
            kw.writerow([ref_dt, "3.2.01 Impostos sobre Vendas", "2.1.03 Impostos a Recolher", f"Apuracao {dre['regime']} {mes:02d}/{ano}", f"{dre['impostos']:.2f}", f"IMP-{ano}{mes:02d}"])
        zf.writestr(f"exportacao_contabil_padrao_{ano}_{mes:02d}.csv", contab_csv.getvalue().encode("utf-8-sig"))

        # 4. README explicativo para o escritório contábil
        st = get_or_create_store_settings(db)
        readme = (
            f"PACOTE CONTABIL MENSAL - {st.razao_social}\n"
            f"CNPJ: {st.cnpj} | Competencia: {mes:02d}/{ano}\n"
            f"Regime: {st.regime_tributario} (Anexo {st.anexo_padrao})\n"
            f"Documentos fiscais no periodo: {len(docs)} (XMLs anexos: {xml_count})\n"
            f"Vendas registradas no periodo: {len(sales)}\n"
            f"Gerado pelo NortePDV em {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}\n"
        )
        zf.writestr("LEIA-ME.txt", readme.encode("utf-8"))

    filename = f"pacote_contador_{ano}_{mes:02d}.zip"
    return buf.getvalue(), filename, {
        "ano": ano,
        "mes": mes,
        "documentos": len(docs),
        "xmls_incluidos": xml_count,
        "vendas": len(sales),
    }


def calculate_inventory_book(db: Session, data_corte: date) -> dict[str, Any]:
    """Calcula o Livro Registro de Inventário retroativo na data de corte usando CUSTO MÉDIO HISTÓRICO e separando lotes vencidos."""
    dt_corte_fim = datetime.combine(data_corte, time.max)

    products = (
        db.query(Product)
        .filter(or_(Product.codigo_interno.is_(None), Product.codigo_interno != "__DIVERSO__"))
        .order_by(Product.nome.asc())
        .all()
    )
    all_movs = db.query(StockMovement).order_by(StockMovement.data.asc(), StockMovement.id.asc()).all()

    delta_after: dict[int, float] = {}
    batch_delta_after: dict[int, float] = {}
    # Custo médio ponderado móvel cronológico até data_corte: produto_id -> (saldo_corrente, custo_medio_corrente)
    moving_avg: dict[int, tuple[float, float]] = {}
    for m in all_movs:
        if m.tipo in (StockMovementType.ENTRADA.value, StockMovementType.DEVOLUCAO.value):
            d = abs(m.quantidade)
        elif m.tipo in (StockMovementType.SAIDA_VENDA.value, StockMovementType.PERDA.value):
            d = -abs(m.quantidade)
        else:
            d = m.quantidade

        if m.data > dt_corte_fim:
            delta_after[m.produto_id] = round(delta_after.get(m.produto_id, 0.0) + d, 4)
            if m.batch_id is not None:
                batch_delta_after[m.batch_id] = round(batch_delta_after.get(m.batch_id, 0.0) + d, 4)
        else:
            cur_qty, cur_cost = moving_avg.get(m.produto_id, (0.0, 0.0))
            mov_cost = float(m.custo_unitario or 0.0)
            if d > 0:
                if mov_cost > 0:
                    base_qty = max(0.0, cur_qty)
                    new_cost = ((base_qty * cur_cost) + (d * mov_cost)) / (base_qty + d) if (base_qty + d) > 0 else mov_cost
                    cur_cost = round(new_cost, 4)
                cur_qty = round(cur_qty + d, 4)
            else:
                cur_qty = round(max(0.0, cur_qty + d), 4)
            moving_avg[m.produto_id] = (cur_qty, cur_cost)

    # Lotes vencidos NA DATA DE CORTE reconstruídos historicamente (sem usar saldo atual de hoje)
    all_batches = db.query(Batch).all()
    vencido_by_prod: dict[int, float] = {}
    for b in all_batches:
        qtd_lote_na_data = round(max(0.0, float(b.quantidade or 0.0) - batch_delta_after.get(b.id, 0.0)), 4)
        if qtd_lote_na_data <= 0:
            continue
        if b.data_validade < data_corte or (data_corte >= date.today() and b.status == BatchStatus.DESCARTAR.value):
            vencido_by_prod[b.produto_id] = round(vencido_by_prod.get(b.produto_id, 0.0) + qtd_lote_na_data, 4)

    itens: list[dict[str, Any]] = []
    itens_vencidos: list[dict[str, Any]] = []
    valor_total_inventario = 0.0
    valor_total_vencidos = 0.0

    for p in products:
        qtd_na_data = round(max(0.0, p.estoque_atual - delta_after.get(p.id, 0.0)), 4)
        if qtd_na_data <= 0:
            continue
        # Custo médio ponderado móvel histórico até a data de corte (fallback: custo_atual)
        if p.id in moving_avg and moving_avg[p.id][1] > 0:
            custo_unit = round(moving_avg[p.id][1], 4)
            custo_origem = "HISTORICO"
        else:
            custo_unit = round(p.custo_atual, 4)
            custo_origem = "ATUAL"

        qtd_venc = min(qtd_na_data, vencido_by_prod.get(p.id, 0.0))
        qtd_regular = round(max(0.0, qtd_na_data - qtd_venc), 4)

        if qtd_regular > 0:
            valor_item = round(qtd_regular * custo_unit, 2)
            valor_total_inventario = round(valor_total_inventario + valor_item, 2)
            itens.append(
                {
                    "produto_id": p.id,
                    "codigo": p.codigo_interno or p.ean or str(p.id),
                    "nome": p.nome,
                    "ncm": p.ncm or "SEM NCM",
                    "unidade": p.unidade,
                    "quantidade": qtd_regular,
                    "custo_unitario": custo_unit,
                    "custo_origem": custo_origem,
                    "valor_total": valor_item,
                }
            )
        if qtd_venc > 0:
            valor_v = round(qtd_venc * custo_unit, 2)
            valor_total_vencidos = round(valor_total_vencidos + valor_v, 2)
            itens_vencidos.append(
                {
                    "produto_id": p.id,
                    "codigo": p.codigo_interno or p.ean or str(p.id),
                    "nome": p.nome,
                    "ncm": p.ncm or "SEM NCM",
                    "unidade": p.unidade,
                    "quantidade": qtd_venc,
                    "custo_unitario": custo_unit,
                    "valor_total": valor_v,
                }
            )

    st = get_or_create_store_settings(db)
    return {
        "data_corte": data_corte.isoformat(),
        "empresa": st.razao_social,
        "cnpj": st.cnpj,
        "inscricao_estadual": st.inscricao_estadual or "ISENTO/N/I",
        "endereco": st.endereco,
        "produtos_com_estoque": len(itens),
        "valor_total_inventario": valor_total_inventario,
        "produtos_vencidos_separados": len(itens_vencidos),
        "valor_total_vencidos": valor_total_vencidos,
        "itens": itens,
        "itens_vencidos": itens_vencidos,
    }


def render_inventory_csv(inv: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Codigo", "Produto", "NCM", "Unidade", "Quantidade", "Custo_Unitario", "Valor_Total"])
    for it in inv["itens"]:
        writer.writerow([
            it["codigo"], it["nome"], it["ncm"], it["unidade"],
            f"{it['quantidade']:.3f}", f"{it['custo_unitario']:.2f}", f"{it['valor_total']:.2f}",
        ])
    writer.writerow(["", "TOTAL DO INVENTARIO", "", "", "", "", f"{inv['valor_total_inventario']:.2f}"])
    return buf.getvalue().encode("utf-8-sig")


def render_inventory_pdf(inv: dict[str, Any]) -> bytes:
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 7, _pdf_safe("LIVRO REGISTRO DE INVENTARIO — MODELO P7 (NortePDV)"), new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 5, _pdf_safe(f"Empresa: {inv['empresa']} | CNPJ: {inv['cnpj']} | IE: {inv.get('inscricao_estadual', '-')}"), new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.cell(
        0,
        5,
        _pdf_safe(f"Data de corte: {inv['data_corte']} | Avaliacao: Custo Medio Historico | Itens regulares: {inv['produtos_com_estoque']} | Total: R$ {inv['valor_total_inventario']:,.2f}"),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )
    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(0, 5, _pdf_safe("TERMO DE ABERTURA"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    pdf.multi_cell(
        0,
        4.5,
        _pdf_safe(
            f"Este Livro Registro de Inventario destina-se ao arrolamento das mercadorias existentes em estoque da empresa "
            f"{inv['empresa']}, CNPJ {inv['cnpj']}, na data-base de {inv['data_corte']}, avaliadas ao custo medio historico de aquisicao."
        ),
    )
    pdf.ln(3)

    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(24, 6, "Codigo", border=1)
    pdf.cell(68, 6, "Produto", border=1)
    pdf.cell(22, 6, "NCM", border=1)
    pdf.cell(14, 6, "Un", border=1, align="C")
    pdf.cell(18, 6, "Qtd", border=1, align="R")
    pdf.cell(20, 6, "Custo Un", border=1, align="R")
    pdf.cell(24, 6, "Total", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    for it in inv["itens"]:
        pdf.cell(24, 5.5, _pdf_safe(str(it["codigo"])[:14]), border=1)
        pdf.cell(68, 5.5, _pdf_safe(it["nome"][:38]), border=1)
        pdf.cell(22, 5.5, _pdf_safe(it["ncm"][:12]), border=1)
        pdf.cell(14, 5.5, _pdf_safe(it["unidade"][:6]), border=1, align="C")
        pdf.cell(18, 5.5, f"{it['quantidade']:.2f}", border=1, align="R")
        pdf.cell(20, 5.5, f"{it['custo_unitario']:.2f}", border=1, align="R")
        pdf.cell(24, 5.5, f"{it['valor_total']:.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, _pdf_safe(f"VALOR TOTAL DO INVENTARIO REGULAR (CUSTO HISTORICO): R$ {inv['valor_total_inventario']:,.2f}"), new_x="LMARGIN", new_y="NEXT", align="R")

    if inv.get("itens_vencidos"):
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, _pdf_safe(f"ITENS VENCIDOS / AGUARDANDO DESCARTE (SEPARADOS): R$ {inv.get('valor_total_vencidos', 0):,.2f}"), new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8)
        for iv in inv["itens_vencidos"]:
            pdf.cell(0, 5, _pdf_safe(f"- {iv['nome']} (NCM {iv['ncm']}): {iv['quantidade']:.2f} {iv['unidade']} x R$ {iv['custo_unitario']:.2f} = R$ {iv['valor_total']:.2f}"), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(5)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(0, 5, _pdf_safe("TERMO DE ENCERRAMENTO"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    pdf.multi_cell(
        0,
        4.5,
        _pdf_safe(
            f"Encerra-se o presente Livro Registro de Inventario com {inv['produtos_com_estoque']} item(ns) regular(es) totalizando "
            f"R$ {inv['valor_total_inventario']:,.2f} na data de {inv['data_corte']}. Declaramos a exatidao das quantidades e valores acima."
        ),
    )
    pdf.ln(8)
    pdf.cell(90, 5, "________________________________________", align="C")
    pdf.cell(90, 5, "________________________________________", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.cell(90, 5, _pdf_safe("Responsavel Legal / Administrador"), align="C")
    pdf.cell(90, 5, _pdf_safe("Contador Responsavel (CRC)"), new_x="LMARGIN", new_y="NEXT", align="C")
    return bytes(pdf.output())


def render_livro_caixa_csv(db: Session, *, data_inicio: date | None, data_fim: date | None) -> bytes:
    lc = get_livro_caixa(db, data_inicio=data_inicio, data_fim=data_fim)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow(["Data", "Tipo", "Origem", "Descricao", "Valor", "Saldo_Acumulado"])
    writer.writerow([lc["data_inicio"], "SALDO", "ANTERIOR", "Saldo transportado do periodo anterior", "0.00", f"{lc['saldo_anterior']:.2f}"])
    for item in lc["lancamentos"]:
        writer.writerow([
            item["data"], item["tipo"], item["origem"], item["descricao"],
            f"{item['valor']:.2f}", f"{item['saldo_acumulado']:.2f}",
        ])
    return buf.getvalue().encode("utf-8-sig")


def render_livro_caixa_pdf(db: Session, *, data_inicio: date | None, data_fim: date | None) -> bytes:
    lc = get_livro_caixa(db, data_inicio=data_inicio, data_fim=data_fim)
    st = get_or_create_store_settings(db)
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 7, _pdf_safe("LIVRO CAIXA - NortePDV"), new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 5, _pdf_safe(f"{st.razao_social} | CNPJ: {st.cnpj}"), new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.cell(
        0,
        5,
        _pdf_safe(
            f"Periodo: {lc['data_inicio']} a {lc['data_fim']} | Saldo Anterior: R$ {lc['saldo_anterior']:.2f} | "
            f"Entradas: R$ {lc['total_entradas']:.2f} | Saidas: R$ {lc['total_saidas']:.2f} | Saldo Final: R$ {lc['saldo_final']:.2f}"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
        align="C",
    )
    pdf.ln(4)

    pdf.set_font("Helvetica", "B", 8)
    pdf.cell(30, 6, "Data", border=1)
    pdf.cell(20, 6, "Tipo", border=1)
    pdf.cell(86, 6, "Descricao", border=1)
    pdf.cell(26, 6, "Valor", border=1, align="R")
    pdf.cell(28, 6, "Saldo", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    pdf.cell(30, 5.5, lc["data_inicio"], border=1)
    pdf.cell(20, 5.5, "SALDO ANT.", border=1)
    pdf.cell(86, 5.5, "Saldo transportado do periodo anterior", border=1)
    pdf.cell(26, 5.5, "-", border=1, align="R")
    pdf.cell(28, 5.5, f"{lc['saldo_anterior']:.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    for item in lc["lancamentos"]:
        pdf.cell(30, 5.5, _pdf_safe(item["data"][:16].replace("T", " ")), border=1)
        pdf.cell(20, 5.5, _pdf_safe(item["tipo"]), border=1)
        pdf.cell(86, 5.5, _pdf_safe(item["descricao"][:46]), border=1)
        pdf.cell(26, 5.5, f"{item['valor']:.2f}", border=1, align="R")
        pdf.cell(28, 5.5, f"{item['saldo_acumulado']:.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())
