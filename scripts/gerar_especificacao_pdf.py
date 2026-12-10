"""Script gerador da especificação técnica oficial especificacao_pdv.pdf (Seção 10).

Uso:
    uv run python scripts/gerar_especificacao_pdf.py
"""

from __future__ import annotations

import sys
import unicodedata
from datetime import date
from pathlib import Path

from fpdf import FPDF

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.traceability_service import MATRIZ_25_PONTOS


def safe(text: str) -> str:
    """Converte texto para Latin-1 compatível com fontes padrão Helvetica do fpdf2."""
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2022": "*",
        "\u2264": "<=",
        "\u2265": ">=",
        "\u2192": "->",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    normalized = unicodedata.normalize("NFC", text)
    return normalized.encode("latin-1", "ignore").decode("latin-1")


class SpecPDF(FPDF):
    def header(self) -> None:
        if self.page_no() == 1:
            return
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(100, 116, 139)
        self.cell(0, 6, safe("Especificacao Tecnica - PDV Proprio (Offline-First) v1.0"), align="L")
        self.cell(0, 6, safe(f"Pagina {self.page_no()}"), align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(203, 213, 225)
        self.line(15, 16, 195, 16)
        self.ln(4)

    def footer(self) -> None:
        if self.page_no() == 1:
            return
        self.set_y(-13)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(148, 163, 184)
        self.cell(
            0,
            6,
            safe("PDV Proprio Offline-First | Arquitetura Python + FastAPI + SQLite + HTML/CSS/JS Puro"),
            align="C",
        )

    def section_title(self, number: int, title: str, link_id: int) -> None:
        self.set_link(link_id)
        self.ln(2)
        self.set_fill_color(29, 78, 216)
        self.set_text_color(255, 255, 255)
        self.set_font("Helvetica", "B", 12)
        self.cell(0, 9, safe(f"  Secao {number} - {title}"), fill=True, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(15, 23, 42)
        self.ln(3)

    def paragraph(self, text: str) -> None:
        self.set_font("Helvetica", "", 10)
        self.set_text_color(30, 41, 59)
        self.multi_cell(0, 5.5, safe(text))
        self.ln(2)

    def bullet_list(self, items: list[str]) -> None:
        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(30, 41, 59)
        for item in items:
            self.set_x(18)
            self.multi_cell(177, 5.2, safe(f"- {item}"))
        self.ln(2)


SECTIONS: list[tuple[int, str, str, list[str]]] = [
    (
        1,
        "Stack Tecnologica e Arquitetura Offline-First",
        "O sistema foi projetado com arquitetura 100% local-first (offline-first) para garantir operacao ininterrupta no balcao mesmo sem conexao com a internet.",
        [
            "Backend: Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.x e banco SQLite local (data/pdv.db) em modo WAL.",
            "Frontend: HTML5, CSS3 e JavaScript puro em static/, servido diretamente pelo FastAPI sem etapa de build.",
            "Bibliotecas complementares: fpdf2 (DANFE PDF e especificacao), requests (Focus NFe), python-multipart (upload XML), pytest + httpx.",
            "Estrutura modular: app/models, app/schemas, app/services, app/routes, static/, data/(xml, danfe, backups), scripts/ e tests/.",
            "Monitoramento de disponibilidade via endpoint publico GET /health retornando {\"status\": \"ok\"}.",
        ],
    ),
    (
        2,
        "Modulo de Caixa (Balcao)",
        "Cobre todo o ciclo operacional da frente de caixa, desde a abertura do turno ate o fechamento cego com apuracao de quebra de caixa.",
        [
            "Modelos: CashSession, Sale, SaleItem, SalePayment e CashMovement (SANGRIA / SUPRIMENTO).",
            "POST /caixa/abrir e POST /caixa/fechar (fechamento cego: operador informa valor_contado sem visualizar valor_esperado; o sistema apura diferenca).",
            "POST /venda: itens com preco efetivo automatico, desconto por item e desconto geral em %, pagamento dividido em multiplas formas e parcelamento.",
            "Cancelamento de venda (POST /venda/{id}/cancelar) e de item (POST /venda/{id}/itens/{item_id}/cancelar) com motivo obrigatorio, estorno FEFO e AuditLog.",
            "POST /sangria, POST /suprimento, GET /caixa/relatorio-dia (agrupado por forma de pagamento) e GET /caixa/consulta-preco sem iniciar venda.",
        ],
    ),
    (
        3,
        "Modulo de Estoque e Produtos",
        "Controla o catalogo de produtos, precificacao com margem e fator piso, alertas de reposicao e ficha Kardex completa.",
        [
            "Product: nome, ean, codigo_interno, ncm, custo_atual, preco_venda, preco_promocional, fator_piso (padrao 0.7), margem, categoria, unidade, estoque_minimo, estoque_atual, tipo_produto (CONSUMO_IMEDIATO | PREPARO), status (ATIVO | PENDENTE_REVISAO).",
            "Relacionamento 1:N entre Product e Batch (lotes com validade e custo unitario proprios).",
            "StockMovement: ENTRADA, SAIDA_VENDA, AJUSTE, PERDA e DEVOLUCAO.",
            "Endpoints: CRUD /produtos, POST /produtos/{id}/ajuste (motivo obrigatorio + auditoria), GET /produtos/estoque-baixo e GET /produtos/{id}/kardex com saldo acumulado.",
        ],
    ),
    (
        4,
        "Modulo de Validade e Promocoes (Regra Diferenciada e FEFO)",
        "Implementa controle rigoroso de validade por lote com politica diferenciada por natureza do produto e baixa automatica FEFO.",
        [
            "Batch: codigo_lote, quantidade, data_validade, custo_unitario, preco_promocional, promocao_ativa, status (ATIVO, PROMOCAO, DESCARTAR, DESCARTADO, ESGOTADO).",
            "check_expiry() para CONSUMO_IMEDIATO (validade <= 1 dia): ativa promocao automatica com preco_promocional = round(max(custo_unitario * fator_piso, custo_unitario * 0.7), 2) e encerra promocoes vencidas ou esgotadas.",
            "check_expiry() para PREPARO (validade <= 5 dias): bloqueia promocao, marca lote como DESCARTAR e gera alerta operacional.",
            "Confirmacao de descarte via POST /validade/lotes/{batch_id}/descartar gerando StockMovement tipo PERDA e registro no AuditLog.",
            "Baixa FEFO (First Expired, First Out) automatica no checkout, consumindo primeiro os lotes ativos com vencimento mais proximo.",
        ],
    ),
    (
        5,
        "Modulo Financeiro (Despesas, Contas a Pagar, DRE e Livro Caixa)",
        "Integra receitas do balcao, CMV dos lotes vendidos, fornecedores, despesas operacionais e contas a pagar.",
        [
            "Modelos: Supplier (cnpj, nome, contato, prazo_pagamento), Expense (categoria, valor, vencimento, recorrencia) e Payable (valor_original, valor_pago, status).",
            "CRUD completo de fornecedores, despesas e baixas totais ou parciais de contas a pagar.",
            "get_dre(ano, mes): apura receita_total, cmv, despesas_total, despesas_por_categoria, lucro_bruto, impostos e lucro_liquido.",
            "Endpoints: GET /financeiro/dre?ano=2026&mes=12 e GET /financeiro/livro-caixa com saldo acumulado cronologico.",
        ],
    ),
    (
        6,
        "Modulo de Importacao de NF-e (XML -> Estoque)",
        "Automatiza a entrada de mercadorias e duplicatas a partir do XML padrao da Nota Fiscal Eletronica.",
        [
            "Modelos ImportedNFe (bloqueio de chave duplicada com HTTP 409) e ProductSupplierMapping (fornecedor_cnpj + codigo_fornecedor -> produto_id).",
            "Parser via xml.etree.ElementTree extraindo chave, emitente, itens (cProd, xProd, qCom, vUnCom, NCM, CFOP, rastro/lote/validade) e duplicatas (nDup, dVenc, vDup).",
            "Cadastro automatico de fornecedor; criacao de produto PENDENTE_REVISAO quando nao mapeado.",
            "Recalculo automatico do custo medio ponderado: (estoque_atual * custo_atual + qtd_nova * custo_novo) / (estoque_atual + qtd_nova).",
            "Geracao automatica de contas a pagar para todas as duplicatas via POST /nfe/importar.",
        ],
    ),
    (
        7,
        "Motor de Impostos (Calculo Proprio)",
        "Fornece simulacao tributaria transparente e comparativa entre regimes brasileiros com memoria de calculo detalhada.",
        [
            "TaxCalculator: calcular_mei, calcular_simples (Anexos I a V com todas as 6 faixas, aliquotas nominais e parcelas a deduzir), calcular_presumido (8% comercio / 32% servicos, IRPJ 15% + adicional 10%, CSLL 9%, PIS 0,65%, COFINS 3%) e calcular_real (lucro real + creditos PIS/COFINS).",
            "Retorno padronizado: imposto, detalhamento, base_calculo, aliquota, memoria e aviso obrigatorio de validacao com contador.",
            "Endpoints: POST /impostos/calcular e POST /impostos/comparar (ranking e economia mensal estimada).",
        ],
    ),
    (
        8,
        "Modulo Fiscal (NFC-e / NF-e) via Focus NFe",
        "Permite emissao, cancelamento e inutilizacao de documentos fiscais com fallback automatico para simulador local.",
        [
            "Integracao oficial Focus NFe API v2 (/v2/nfce e /v2/nfe) via Basic Auth com FOCUS_NFE_TOKEN.",
            "Modo simulador local automatico quando FOCUS_NFE_TOKEN nao esta configurado: gera XML valido em data/xml/ e DANFE PDF em data/danfe/ via fpdf2.",
            "Endpoints: POST /fiscal/emitir, POST /fiscal/cancelar (justificativa >= 15 caracteres), POST /fiscal/inutilizar e download de XML e DANFE PDF.",
        ],
    ),
    (
        9,
        "Seguranca, Permissoes e Auditoria (MVP)",
        "Protege operacoes sensiveis do balcao com autenticacao local, elevacao pontual de gerente, trilha imutavel e backup seguro.",
        [
            "Modelos User (OPERADOR, GERENTE, ADMIN) e AuditLog (user_id, acao, detalhes, autorizado_por, data).",
            "Seed inicial documentado: admin/admin123 (ADMIN), gerente/gerente123 (GERENTE) e operador/operador123 (OPERADOR).",
            "Decorador @require_permission(...) com suporte a credenciais de gerente (manager_username/manager_password) para cancelamentos, descontos acima do limite, sangrias, ajustes e visualizacao de custo.",
            "GET /auditoria?data_inicio=AAAA-MM-DD&data_fim=AAAA-MM-DD e POST /backup criando copia online segura em data/backups/backup_YYYY-MM-DD_HHMMSS.db.",
        ],
    ),
    (
        10,
        "Geracao Automatizada da Especificacao em PDF",
        "Esta especificacao e gerada de forma deterministica e versionavel pelo script scripts/gerar_especificacao_pdf.py utilizando fpdf2.",
        [
            "Inclui capa institucional, sumario com links internos clicaveis para todas as 11 secoes, cabecalho e rodape padronizados.",
            "Sincronizado diretamente com a matriz oficial de rastreabilidade (app/services/traceability_service.py).",
            "Regeneravel a qualquer momento via: uv run python scripts/gerar_especificacao_pdf.py.",
        ],
    ),
]


def gerar_pdf(output_path: Path | None = None) -> Path:
    dest = output_path or (ROOT_DIR / "especificacao_pdv.pdf")
    pdf = SpecPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(15, 18, 15)
    pdf.set_auto_page_break(auto=True, margin=18)

    # --- CAPA ---
    pdf.add_page()
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 95, style="F")
    pdf.set_y(28)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 26)
    pdf.cell(0, 12, safe("PDV Proprio (Offline-First)"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 13)
    pdf.set_text_color(191, 219, 254)
    pdf.cell(0, 8, safe("Especificacao Tecnica Completa - Versao 1.0"), align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(8)
    pdf.set_font("Helvetica", "B", 10)
    pdf.set_text_color(226, 232, 240)
    pdf.cell(0, 6, safe("11 Secoes Arquiteturais  |  25 Pontos Rastreados (13 MVP + 12 v2)"), align="C", new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(115)
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, safe("Resumo Executivo"), new_x="LMARGIN", new_y="NEXT")
    pdf.paragraph(
        "Documento de especificacao tecnica do sistema PDV Proprio (Offline-First), desenvolvido em Python "
        "com FastAPI, SQLAlchemy 2.x, SQLite local e interface web em HTML/CSS/JavaScript puro. "
        "Projetado para operacao de varejo com controle rigoroso de validade FEFO, promocoes automaticas, "
        "gestao financeira/DRE, importacao de NF-e XML, motor tributario proprio, emissao fiscal via Focus NFe "
        "(com simulador local) e auditoria de seguranca."
    )

    pdf.ln(6)
    pdf.set_draw_color(203, 213, 225)
    pdf.set_fill_color(248, 250, 252)
    pdf.set_font("Helvetica", "B", 10)
    meta_rows = [
        ("Versao", "1.0"),
        ("Data de Geracao", date.today().strftime("%d/%m/%Y")),
        ("Stack Principal", "Python 3.11+ / FastAPI / SQLAlchemy 2.x / SQLite / HTML-CSS-JS Puro"),
        ("Cobertura MVP", "13 pontos entregues no MVP + 12 pontos mapeados para v2"),
        ("API & Documentacao", "http://127.0.0.1:8000 (Swagger em /docs, Rastreabilidade em /rastreabilidade)"),
    ]
    for label, value in meta_rows:
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(48, 7.5, safe(f" {label}"), border=1, fill=True)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.cell(132, 7.5, safe(f" {value}"), border=1, new_x="LMARGIN", new_y="NEXT")

    # --- SUMARIO COM LINKS CLICAVEIS ---
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(0, 10, safe("Sumario (Links Clicaveis)"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    section_links: dict[int, int] = {}
    toc_entries = [(num, title) for num, title, _, _ in SECTIONS] + [
        (11, "Matriz de Rastreabilidade dos 25 Pontos (13 MVP + 12 v2)")
    ]
    for num, title in toc_entries:
        link_id = pdf.add_link()
        section_links[num] = link_id
        pdf.set_font("Helvetica", "", 10.5)
        pdf.set_text_color(29, 78, 216)
        pdf.cell(0, 8, safe(f"Secao {num:02d} - {title}"), link=link_id, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(6)
    pdf.set_text_color(71, 85, 105)
    pdf.set_font("Helvetica", "I", 9)
    pdf.cell(0, 6, safe("Referencia externa Focus NFe API v2: https://focusnfe.com.br/doc/"), link="https://focusnfe.com.br/doc/", new_x="LMARGIN", new_y="NEXT")

    # --- SECOES 1 A 10 ---
    pdf.add_page()
    for num, title, intro, bullets in SECTIONS:
        if pdf.get_y() > 235:
            pdf.add_page()
        pdf.section_title(num, title, section_links[num])
        pdf.paragraph(intro)
        pdf.bullet_list(bullets)

    # --- SECAO 11: RASTREABILIDADE DOS 25 PONTOS ---
    pdf.add_page()
    pdf.section_title(11, "Matriz de Rastreabilidade dos 25 Pontos (Pratech)", section_links[11])
    pdf.paragraph(
        "Matriz consolidada dos 25 pontos rastreados entre o escopo entregue no MVP (13 pontos) e evolucoes "
        "planejadas para a versao 2 (12 pontos). Disponivel tambem em JSON via GET /rastreabilidade."
    )

    pdf.set_font("Helvetica", "B", 8.5)
    pdf.set_fill_color(226, 232, 240)
    pdf.set_text_color(15, 23, 42)
    pdf.cell(10, 7, "#", border=1, fill=True, align="C")
    pdf.cell(112, 7, "Ponto Rastreado", border=1, fill=True)
    pdf.cell(38, 7, "Secao", border=1, fill=True)
    pdf.cell(20, 7, "Status", border=1, fill=True, align="C", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Helvetica", "", 8)
    for item in MATRIZ_25_PONTOS:
        if pdf.get_y() > 268:
            pdf.add_page()
        is_mvp = item["status_mvp"] == "MVP"
        pdf.set_fill_color(236, 253, 245) if is_mvp else pdf.set_fill_color(248, 250, 252)
        ponto_txt = safe(item["ponto"])
        if len(ponto_txt) > 74:
            ponto_txt = ponto_txt[:71] + "..."
        pdf.cell(10, 6.2, str(item["numero"]), border=1, fill=True, align="C")
        pdf.cell(112, 6.2, f" {ponto_txt}", border=1, fill=True)
        pdf.cell(38, 6.2, safe(f" {item['secao']}"), border=1, fill=True)
        pdf.cell(20, 6.2, safe(item["status_mvp"]), border=1, fill=True, align="C", new_x="LMARGIN", new_y="NEXT")

    pdf.output(str(dest))
    return dest


if __name__ == "__main__":
    path = gerar_pdf()
    print(f"PDF gerado com sucesso: {path} ({path.stat().st_size} bytes)")
