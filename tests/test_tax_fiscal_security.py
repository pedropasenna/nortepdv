"""Testes das Seções 7 (Impostos), 8 (Fiscal Focus/Simulador), 9 (Segurança/AuditLog/Backup), 10 (PDF) e 11 (Rastreabilidade)."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from scripts.gerar_especificacao_pdf import gerar_pdf
from tests.conftest import login_headers


def test_tax_calculator_all_regimes_and_comparison(test_env):
    client = test_env["client"]
    contador = login_headers(client, "contador", "contador123")
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    # Operador e Gerente não podem acessar o motor de impostos (exclusivo Contador e Admin)
    for blocked_hdr in (operador, gerente):
        assert (
            client.post(
                "/impostos/calcular",
                headers=blocked_hdr,
                json={"regime": "MEI", "receita_mes": 5000.0, "atividade": "COMERCIO"},
            ).status_code
            == 403
        )

    # 1. MEI
    mei = client.post(
        "/impostos/calcular",
        headers=contador,
        json={"regime": "MEI", "receita_mes": 5000.0, "atividade": "COMERCIO"},
    ).json()
    assert mei["imposto"] == 76.90  # 75.90 INSS + 1.00 ICMS
    assert "contador" in mei["aviso_contador"].lower()

    # 2. Simples Nacional Anexo I - Faixa 2 (RBT12 = 300.000 -> 7.3%, PD = 5.940 -> aliq efetiva = 5.32%)
    simples = client.post(
        "/impostos/calcular",
        headers=contador,
        json={"regime": "SIMPLES", "faturamento_12m": 300000.0, "anexo": "I", "receita_mes": 25000.0},
    ).json()
    assert simples["aliquota"] == 5.32
    assert simples["imposto"] == 1330.0
    assert simples["detalhamento"]["faixa"] == 2

    # 3. Lucro Presumido (Serviços 32% sobre R$ 100.000 -> base 32.000 -> IRPJ 4.800 + adic 1.200 = 6.000; CSLL 2.880; PIS 650; COFINS 3.000 => 12.530)
    pres = client.post(
        "/impostos/calcular",
        headers=contador,
        json={"regime": "PRESUMIDO", "receita_mes": 100000.0, "atividade": "SERVICOS"},
    ).json()
    assert pres["detalhamento"]["irpj_adicional"] == 1200.0
    assert pres["imposto"] == 12530.0

    # 4. Lucro Real (Receita 100.000, despesas 85.000 -> lucro 15.000; IRPJ 2.250; CSLL 1.350; PIS/COFINS 9.250 - 3.250 = 6.000 => 9.600)
    real = client.post(
        "/impostos/calcular",
        headers=contador,
        json={
            "regime": "REAL",
            "receita_mes": 100000.0,
            "despesas_dedutiveis": 85000.0,
            "creditos_pis_cofins": 3250.0,
        },
    ).json()
    assert real["imposto"] == 9600.0

    # 5. Comparativo
    comp = client.post(
        "/impostos/comparar",
        headers=contador,
        json={
            "receita_mes": 30000.0,
            "faturamento_12m": 360000.0,
            "anexo": "I",
            "atividade": "COMERCIO",
            "despesas_dedutiveis": 24000.0,
            "creditos_pis_cofins": 1000.0,
        },
    ).json()
    assert comp["melhor_regime"] in ("SIMPLES_ANEXO_I", "LUCRO_PRESUMIDO", "LUCRO_REAL")
    assert len(comp["comparativo"]) == 4
    assert "aviso_contador" in comp


def test_fiscal_simulator_xml_danfe_cancel_and_inutilizar(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Chocolate 70%", "ncm": "18063210", "custo_atual": 5.0, "preco_venda": 12.0, "estoque_atual": 10},
    ).json()
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    sale = client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 2}],
            "pagamentos": [{"forma": "PIX", "valor": 24.0}],
        },
    ).json()

    # Emite NFC-e no modo simulador local automático
    emit = client.post(
        "/fiscal/emitir",
        headers=gerente,
        json={"sale_id": sale["id"], "cpf_cnpj": "12345678901", "modelo": "65"},
    )
    assert emit.status_code == 201, emit.text
    doc = emit.json()
    assert doc["modo"] == "SIMULADOR"
    assert doc["status"] == "AUTORIZADO"
    assert len(doc["chave_acesso"]) == 44
    assert Path(doc["xml_path"]).exists()
    assert Path(doc["danfe_path"]).exists()

    # Download XML e DANFE PDF
    xml_r = client.get(f"/fiscal/documentos/{doc['id']}/xml", headers=gerente)
    assert xml_r.status_code == 200
    assert "<nfeProc" in xml_r.text

    pdf_r = client.get(f"/fiscal/documentos/{doc['id']}/danfe", headers=gerente)
    assert pdf_r.status_code == 200
    assert pdf_r.content.startswith(b"%PDF-")

    # Cancelamento com justificativa >= 15 chars
    canc = client.post(
        "/fiscal/cancelar",
        headers=gerente,
        json={"fiscal_id": doc["id"], "justificativa": "Cancelamento solicitado pelo consumidor no caixa"},
    )
    assert canc.status_code == 200
    assert canc.json()["status"] == "CANCELADO"

    # Inutilização de faixa
    inut = client.post(
        "/fiscal/inutilizar",
        headers=gerente,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 50,
            "numero_final": 55,
            "justificativa": "Salto de numeracao por falha de energia local",
        },
    )
    assert inut.status_code == 201
    assert inut.json()["status"] == "INUTILIZADO"


def test_security_manager_override_audit_log_and_sqlite_backup(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Cafe Espresso", "custo_atual": 3.0, "preco_venda": 10.0, "estoque_atual": 10},
    ).json()

    # Operador não visualiza custo diretamente em GET /produtos nem em /custo sem credenciais de gerente
    prod_op = client.get(f"/produtos/{prod['id']}", headers=operador).json()
    assert prod_op["custo_atual"] is None
    assert client.get(f"/produtos/{prod['id']}/custo", headers=operador).status_code == 403
    custo_ok = client.get(
        f"/produtos/{prod['id']}/custo?manager_username=gerente&manager_password=gerente123",
        headers=operador,
    )
    assert custo_ok.status_code == 200
    assert custo_ok.json()["custo_atual"] == 3.0

    # Operador bloqueado (403) ao tentar sangria, ajuste de estoque ou desconto > 10% sem gerente
    client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 100.0})
    assert client.post("/sangria", headers=operador, json={"valor": 10.0, "motivo": "Teste"}).status_code == 403
    assert (
        client.post(f"/produtos/{prod['id']}/ajuste", headers=operador, json={"quantidade": -1, "motivo": "Perda"}).status_code
        == 403
    )
    assert (
        client.post(
            "/venda",
            headers=operador,
            json={
                "itens": [{"produto_id": prod["id"], "quantidade": 1}],
                "desconto_geral_pct": 25.0,
                "pagamentos": [{"forma": "DINHEIRO", "valor": 7.50}],
            },
        ).status_code
        == 403
    )

    # Com credenciais de gerente, desconto de 25% é autorizado e registrado no AuditLog
    sale_ok = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 1}],
            "desconto_geral_pct": 25.0,
            "pagamentos": [{"forma": "DINHEIRO", "valor": 7.50}],
            "manager_username": "gerente",
            "manager_password": "gerente123",
        },
    )
    assert sale_ok.status_code == 201
    assert sale_ok.json()["total"] == 7.50

    # Consulta AuditLog por período (exclusivo ADMIN; GERENTE recebe 403)
    hoje = date.today().isoformat()
    assert client.get(f"/auditoria?data_inicio={hoje}&data_fim={hoje}", headers=gerente).status_code == 403
    admin = login_headers(client, "admin", "admin123")
    logs = client.get(f"/auditoria?data_inicio={hoje}&data_fim={hoje}", headers=admin).json()
    desconto_logs = [l for l in logs if l["acao"] == "DESCONTO_ACIMA_LIMITE"]
    assert len(desconto_logs) == 1
    assert desconto_logs[0]["username"] == "operador"
    assert desconto_logs[0]["usuario_nome"] == "Operador de Caixa"
    assert desconto_logs[0]["autorizado_por"] == "gerente"
    assert desconto_logs[0]["autorizado_por_nome"] == "Gerente de Loja"
    assert desconto_logs[0]["acao_legivel"] == "Desconto especial"
    assert "Desconto de 25%" in desconto_logs[0]["detalhes_legiveis"]
    assert "Cafe Espresso" in desconto_logs[0]["detalhes_legiveis"]
    assert "{" not in desconto_logs[0]["detalhes_legiveis"]

    # Cancela item da venda e verifica texto legível com produto e valor
    sale_id = sale_ok.json()["id"]
    item_id = sale_ok.json()["itens"][0]["id"]
    cancel_item = client.post(
        f"/venda/{sale_id}/itens/{item_id}/cancelar",
        headers=operador,
        json={"motivo": "Cliente desistiu no balcao", "manager_username": "gerente", "manager_password": "gerente123"},
    )
    assert cancel_item.status_code == 200
    logs_after = client.get(f"/auditoria?data_inicio={hoje}&data_fim={hoje}", headers=admin).json()
    cancel_item_logs = [l for l in logs_after if l["acao"] == "CANCELAR_ITEM"]
    assert len(cancel_item_logs) == 1
    assert cancel_item_logs[0]["acao_legivel"] == "Item cancelado"
    assert "Item Cafe Espresso" in cancel_item_logs[0]["detalhes_legiveis"]
    assert "R$ 10,00" in cancel_item_logs[0]["detalhes_legiveis"]
    assert "Cliente desistiu no balcao" in cancel_item_logs[0]["detalhes_legiveis"]

    # Backup seguro do SQLite
    bkp = client.post("/backup", headers=gerente)
    assert bkp.status_code == 200, bkp.text
    bkp_data = bkp.json()
    bkp_path = Path(bkp_data["caminho"])
    assert bkp_path.exists()
    assert bkp_data["arquivo"].startswith("backup_") and bkp_data["arquivo"].endswith(".db")
    # Verifica integridade real do arquivo SQLite gerado
    conn = sqlite3.connect(str(bkp_path))
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert {"users", "products", "sales", "audit_logs"}.issubset(tables)
    finally:
        conn.close()


def test_traceability_25_points_and_pdf_generator(test_env, tmp_path):
    client = test_env["client"]
    r = client.get("/rastreabilidade")
    assert r.status_code == 200
    data = r.json()
    assert data["total_pontos"] == 25
    assert data["total_mvp"] == 13
    assert data["total_v2"] == 12
    assert len(data["pontos"]) == 25
    assert {p["numero"] for p in data["pontos"]} == set(range(1, 26))

    # Testa geração do PDF de especificação (Seção 10)
    out_pdf = tmp_path / "spec_test.pdf"
    generated = gerar_pdf(output_path=out_pdf)
    assert generated.exists()
    assert generated.read_bytes().startswith(b"%PDF-")
