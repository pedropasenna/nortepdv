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

    # 1. MEI 2026 (SM R$ 1.621,00 -> 5% = R$ 81,05 + R$ 1,00 ICMS = R$ 82,05)
    mei = client.post(
        "/impostos/calcular",
        headers=contador,
        json={"regime": "MEI", "receita_mes": 5000.0, "atividade": "COMERCIO"},
    ).json()
    assert mei["imposto"] == 82.05  # 81.05 INSS (5% de 1.621) + 1.00 ICMS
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

    # Inutilização de faixa com salto exige confirmar_salto=True (409 sem confirmação)
    inut_block = client.post(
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
    assert inut_block.status_code == 409

    inut = client.post(
        "/fiscal/inutilizar",
        headers=gerente,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 50,
            "numero_final": 55,
            "justificativa": "Salto de numeracao por falha de energia local",
            "confirmar_salto": True,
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

    # Operador não visualiza custo diretamente em GET /produtos nem em /custo (inclusive rejeita senha em query string)
    prod_op = client.get(f"/produtos/{prod['id']}", headers=operador).json()
    assert prod_op["custo_atual"] is None
    assert client.get(f"/produtos/{prod['id']}/custo", headers=operador).status_code == 403
    assert (
        client.get(
            f"/produtos/{prod['id']}/custo?manager_username=gerente&manager_password=gerente123",
            headers=operador,
        ).status_code
        == 403
    )
    custo_ok = client.get(f"/produtos/{prod['id']}/custo", headers=gerente)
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


def test_operator_cancel_without_manager_and_one_time_discount_card_auth(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    p1 = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Suco Laranja 1L", "custo_atual": 5.0, "preco_venda": 10.0, "estoque_atual": 20},
    ).json()
    p2 = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Bolo Fuba", "custo_atual": 6.0, "preco_venda": 20.0, "estoque_atual": 20},
    ).json()
    client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 50.0})

    # 1. Operador NÃO pode aplicar nenhum desconto (nem 5%) sem autorização do gerente
    r_no_auth = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": p1["id"], "quantidade": 1, "desconto_item": 0.5}],
            "pagamentos": [{"forma": "PIX", "valor": 9.5}],
        },
    )
    assert r_no_auth.status_code == 403

    # 2. Admin gera/atualiza cartão do gerente e valida que o cartão novo funciona
    users = client.get("/auth/usuarios", headers=admin).json()
    gerente_user = next(u for u in users if u["username"] == "gerente")
    r_card = client.put(
        f"/auth/usuarios/{gerente_user['id']}/cartao-gerente",
        headers=admin,
        json={"card_code": "MGR-CARTAO-TESTE-99"},
    )
    assert r_card.status_code == 200, r_card.text
    assert r_card.json()["codigo_gerado"] == "MGR-CARTAO-TESTE-99"

    # 3. Operador obtém 1 autorização via cartão (sem trocar a sessão do operador!)
    r_grant1 = client.post(
        "/auth/autorizar-gerente",
        headers=operador,
        json={"permission": "DESCONTO_ACIMA_LIMITE", "manager_card_code": "MGR-CARTAO-TESTE-99"},
    )
    assert r_grant1.status_code == 200, r_grant1.text
    grant1 = r_grant1.json()
    assert grant1["metodo"] == "CARTAO"
    assert grant1["manager_username"] == "gerente"
    # Sessão conectada continua sendo do operador
    assert client.get("/auth/me", headers=operador).json()["username"] == "operador"

    # 4. Tentar aplicar 2 descontos com apenas 1 autorização deve falhar (403)
    r_two_with_one = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [
                {"produto_id": p1["id"], "quantidade": 1, "desconto_item": 1.0},
                {"produto_id": p2["id"], "quantidade": 1, "desconto_item": 2.0},
            ],
            "manager_auth_tokens": [grant1["auth_token"]],
            "pagamentos": [{"forma": "PIX", "valor": 27.0}],
        },
    )
    assert r_two_with_one.status_code == 403

    # 5. Obtém 2ª autorização via login/senha do gerente e conclui venda com 2 descontos
    r_grant2 = client.post(
        "/auth/autorizar-gerente",
        headers=operador,
        json={
            "permission": "DESCONTO_ACIMA_LIMITE",
            "manager_username": "gerente",
            "manager_password": "gerente123",
        },
    )
    assert r_grant2.status_code == 200, r_grant2.text
    grant2 = r_grant2.json()
    assert grant2["metodo"] == "SENHA"

    r_sale_ok = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [
                {"produto_id": p1["id"], "quantidade": 1, "desconto_item": 1.0},
                {"produto_id": p2["id"], "quantidade": 1, "desconto_item": 2.0},
            ],
            "manager_auth_tokens": [grant1["auth_token"], grant2["auth_token"]],
            "pagamentos": [{"forma": "PIX", "valor": 27.0}],
        },
    )
    assert r_sale_ok.status_code == 201, r_sale_ok.text
    sale_id = r_sale_ok.json()["id"]
    item1_id = r_sale_ok.json()["itens"][0]["id"]

    # 6. Reutilizar qualquer token já usado em novo desconto deve falhar (403 — uso único!)
    r_reuse = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": p1["id"], "quantidade": 1, "desconto_item": 1.0}],
            "manager_auth_tokens": [grant1["auth_token"]],
            "pagamentos": [{"forma": "PIX", "valor": 9.0}],
        },
    )
    assert r_reuse.status_code == 403

    # 7. Operador cancela item da venda e venda inteira SEM gerente (apenas motivo obrigatório)
    r_cancel_item = client.post(
        f"/venda/{sale_id}/itens/{item1_id}/cancelar",
        headers=operador,
        json={"motivo": "Cliente desistiu do suco"},
    )
    assert r_cancel_item.status_code == 200, r_cancel_item.text

    r_cancel_sale = client.post(
        f"/venda/{sale_id}/cancelar",
        headers=operador,
        json={"motivo": "Cliente desistiu da compra"},
    )
    assert r_cancel_sale.status_code == 200, r_cancel_sale.text

    # 8. Operador registra cancelamento de item no carrinho antes de finalizar (sem gerente)
    r_cart_cancel = client.post(
        "/caixa/auditar-cancelamento-carrinho",
        headers=operador,
        json={
            "tipo": "ITEM",
            "motivo": "Bipado em duplicidade",
            "produto_id": p2["id"],
            "produto_nome": "Bolo Fuba",
            "quantidade": 1,
            "valor": 20.0,
        },
    )
    assert r_cart_cancel.status_code == 201

    # 9. Confere registros legíveis na Auditoria (Admin)
    logs = client.get("/auditoria", headers=admin).json()
    cart_logs = [l for l in logs if l["acao"] == "CANCELAR_ITEM_CARRINHO"]
    assert len(cart_logs) == 1
    assert "Bolo Fuba" in cart_logs[0]["detalhes_legiveis"]
    assert "Bipado em duplicidade" in cart_logs[0]["detalhes_legiveis"]

    disc_logs = [l for l in logs if l["acao"] == "DESCONTO_ACIMA_LIMITE"]
    assert len(disc_logs) >= 1
    assert "cartão do gerente" in disc_logs[0]["detalhes_legiveis"]
    assert disc_logs[0]["autorizado_por"] == "gerente"

    # 10. Download do crachá em PDF vetorial (tamanho real CR80) — apenas Admin e código válido
    r_pdf_ok = client.post(
        f"/auth/usuarios/{gerente_user['id']}/cartao-gerente/pdf",
        headers=admin,
        json={"card_code": "MGR-CARTAO-TESTE-99"},
    )
    assert r_pdf_ok.status_code == 200, r_pdf_ok.text
    assert r_pdf_ok.headers["content-type"].startswith("application/pdf")
    assert r_pdf_ok.content.startswith(b"%PDF-")
    assert len(r_pdf_ok.content) > 1000

    # Código não vinculado retorna 400
    r_pdf_wrong = client.post(
        f"/auth/usuarios/{gerente_user['id']}/cartao-gerente/pdf",
        headers=admin,
        json={"card_code": "MGR-CODIGO-ERRADO"},
    )
    assert r_pdf_wrong.status_code == 400

    # Operador/Gerente não podem baixar PDF administrativo
    r_pdf_forbidden = client.post(
        f"/auth/usuarios/{gerente_user['id']}/cartao-gerente/pdf",
        headers=gerente,
        json={"card_code": "MGR-CARTAO-TESTE-99"},
    )
    assert r_pdf_forbidden.status_code == 403


def test_admin_edit_users_and_reset_password(test_env):
    """Admin pode editar nome, username, senha, perfil e status de outros usuários; não-Admin é bloqueado."""
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    operador = login_headers(client, "operador", "operador123")

    users = client.get("/auth/usuarios", headers=admin).json()
    op_user = next(u for u in users if u["username"] == "operador")
    admin_user = next(u for u in users if u["username"] == "admin")

    # 1. Perfis não-Admin recebem 403 ao tentar editar usuários
    for hdr in (gerente, contador, operador):
        r_forb = client.put(
            f"/auth/usuarios/{op_user['id']}",
            headers=hdr,
            json={"nome": "Tentativa"},
        )
        assert r_forb.status_code == 403

    # 2. Admin altera nome, username e redefine senha do operador
    r_upd = client.put(
        f"/auth/usuarios/{op_user['id']}",
        headers=admin,
        json={
            "username": "caixa01",
            "nome": "Joao da Silva",
            "password": "novaSenha99",
        },
    )
    assert r_upd.status_code == 200, r_upd.text
    upd = r_upd.json()
    assert upd["username"] == "caixa01"
    assert upd["nome"] == "Joao da Silva"

    # Login antigo falha e login novo com nova senha funciona
    assert client.post("/auth/login", json={"username": "operador", "password": "operador123"}).status_code == 401
    assert client.post("/auth/login", json={"username": "caixa01", "password": "operador123"}).status_code == 401
    r_new_login = client.post("/auth/login", json={"username": "caixa01", "password": "novaSenha99"})
    assert r_new_login.status_code == 200

    # 3. Editar apenas o nome sem enviar senha preserva a senha atual
    r_upd_name = client.put(
        f"/auth/usuarios/{op_user['id']}",
        headers=admin,
        json={"nome": "Joao Silva Atualizado"},
    )
    assert r_upd_name.status_code == 200
    assert client.post("/auth/login", json={"username": "caixa01", "password": "novaSenha99"}).status_code == 200

    # 4. Conflito 409 se tentar usar username que já pertence a outro usuário
    r_dup = client.put(
        f"/auth/usuarios/{op_user['id']}",
        headers=admin,
        json={"username": "gerente"},
    )
    assert r_dup.status_code == 409

    # 5. Admin não pode desativar ou rebaixar a própria conta
    assert client.put(f"/auth/usuarios/{admin_user['id']}", headers=admin, json={"ativo": False}).status_code == 400
    assert client.put(f"/auth/usuarios/{admin_user['id']}", headers=admin, json={"role": "GERENTE"}).status_code == 400

    # 6. Admin pode desativar e reativar outro usuário (desativado não faz login)
    assert client.put(f"/auth/usuarios/{op_user['id']}", headers=admin, json={"ativo": False}).status_code == 200
    assert client.post("/auth/login", json={"username": "caixa01", "password": "novaSenha99"}).status_code == 401
    assert client.put(f"/auth/usuarios/{op_user['id']}", headers=admin, json={"ativo": True}).status_code == 200
    assert client.post("/auth/login", json={"username": "caixa01", "password": "novaSenha99"}).status_code == 200

    # 7. Auditoria registra ATUALIZAR_USUARIO em português legível sem expor a senha
    logs = client.get("/auditoria", headers=admin).json()
    upd_logs = [l for l in logs if l["acao"] == "ATUALIZAR_USUARIO"]
    assert len(upd_logs) >= 1
    all_text = " ".join(l["detalhes_legiveis"] for l in upd_logs)
    assert "senha redefinida" in all_text
    assert "novaSenha99" not in all_text
    assert "novaSenha99" not in " ".join(l["detalhes"] for l in upd_logs)


def test_offline_sales_sync_idempotent_and_auto_open(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    operador = login_headers(client, "operador", "operador123")
    contador = login_headers(client, "contador", "contador123")

    prod = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Agua Mineral 500ml", "custo_atual": 1.0, "preco_venda": 3.5, "estoque_atual": 20},
    ).json()

    # 1. Contador não pode sincronizar vendas do caixa
    r_forb = client.post(
        "/caixa/sincronizar-offline",
        headers=contador,
        json={
            "vendas": [
                {
                    "client_sale_id": "OFF-FORB-1",
                    "itens": [{"produto_id": prod["id"], "quantidade": 1}],
                    "pagamentos": [{"forma": "PIX", "valor": 3.5}],
                }
            ]
        },
    )
    assert r_forb.status_code == 403

    # 2. Mesmo com o caixa fechado, sync offline abre sessão automaticamente e processa o lote
    batch_payload = {
        "abrir_caixa_se_fechado": True,
        "vendas": [
            {
                "client_sale_id": "OFF-TESTE-001",
                "data_offline": "2026-12-10T14:25:00",
                "itens": [{"produto_id": prod["id"], "quantidade": 2}],
                "pagamentos": [{"forma": "DINHEIRO", "valor": 10.0}],
            },
            {
                "client_sale_id": "OFF-TESTE-002",
                "data_offline": "2026-12-10T14:30:00",
                "itens": [{"descricao_avulsa": "Gelo 5kg", "quantidade": 1, "preco_unitario": 12.0}],
                "pagamentos": [{"forma": "PIX", "valor": 12.0}],
            },
            {
                # Item propositalmente inválido (pagamento insuficiente) não deve travar os outros
                "client_sale_id": "OFF-TESTE-ERR",
                "itens": [{"produto_id": prod["id"], "quantidade": 1}],
                "pagamentos": [{"forma": "PIX", "valor": 1.0}],
            },
        ],
    }
    r_sync1 = client.post("/caixa/sincronizar-offline", headers=operador, json=batch_payload)
    assert r_sync1.status_code == 200, r_sync1.text
    d1 = r_sync1.json()
    assert d1["total_recebidas"] == 3
    assert d1["sincronizadas"] == 2
    assert d1["ja_sincronizadas"] == 0
    assert d1["com_erro"] == 1
    assert d1["resultados"][0]["status"] == "SINCRONIZADA"
    assert d1["resultados"][1]["status"] == "SINCRONIZADA"
    assert d1["resultados"][2]["status"] == "ERRO"

    sale1_id = d1["resultados"][0]["sale_id"]
    # Estoque deve ter baixado exatamente 2 unidades (20 -> 18)
    p_after1 = next(p for p in client.get("/produtos", headers=admin).json() if p["id"] == prod["id"])
    assert p_after1["estoque_atual"] == 18.0

    # 3. Reenviar o mesmo lote (simula oscilação de rede) é 100% idempotente
    r_sync2 = client.post(
        "/caixa/sincronizar-offline",
        headers=operador,
        json={"abrir_caixa_se_fechado": True, "vendas": batch_payload["vendas"][:2]},
    )
    assert r_sync2.status_code == 200
    d2 = r_sync2.json()
    assert d2["sincronizadas"] == 0
    assert d2["ja_sincronizadas"] == 2
    assert d2["resultados"][0]["sale_id"] == sale1_id

    # Estoque continua exatamente 18 (nenhuma baixa duplicada!)
    p_after2 = next(p for p in client.get("/produtos", headers=admin).json() if p["id"] == prod["id"])
    assert p_after2["estoque_atual"] == 18.0

    # 4. Chamada direta em /venda com mesmo client_sale_id também é idempotente
    r_dup = client.post("/venda", headers=operador, json=batch_payload["vendas"][0])
    assert r_dup.status_code == 201
    assert r_dup.json()["id"] == sale1_id

    # 5. Auditoria registra SINCRONIZACAO_OFFLINE em português legível
    logs = client.get("/auditoria", headers=admin).json()
    sync_logs = [l for l in logs if l["acao"] == "SINCRONIZACAO_OFFLINE"]
    assert len(sync_logs) == 1
    assert "Sincronizou 2 venda(s) registrada(s) offline" in sync_logs[0]["detalhes_legiveis"]
