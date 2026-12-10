"""Testes da Seção 1 (Health), Seção 2 (Caixa/Balcão) e FEFO no checkout."""

from __future__ import annotations

from datetime import date, timedelta

from tests.conftest import login_headers


def test_health_and_frontend_served(test_env):
    client = test_env["client"]
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}

    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "PDV Próprio" in r_idx.text


def test_cash_flow_split_payment_fefo_and_blind_close(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    # 1. Cadastra produto com 2 lotes para testar baixa FEFO
    p_resp = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Iogurte Natural 170g",
            "ean": "7890001112223",
            "codigo_interno": "IOG-170",
            "custo_atual": 2.00,
            "preco_venda": 5.00,
            "estoque_minimo": 3,
            "estoque_atual": 0,
            "tipo_produto": "CONSUMO_IMEDIATO",
        },
    )
    assert p_resp.status_code == 201, p_resp.text
    prod_id = p_resp.json()["id"]

    hoje = date.today()
    # Lote B vence depois (10 dias), adicionado primeiro para provar ordenação por validade (não por ID!)
    b_later = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "LOTE-DEPOIS",
            "quantidade": 10,
            "data_validade": (hoje + timedelta(days=10)).isoformat(),
            "custo_unitario": 2.50,
        },
    )
    assert b_later.status_code == 201

    # Lote A vence antes (3 dias)
    b_first = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "LOTE-ANTES",
            "quantidade": 4,
            "data_validade": (hoje + timedelta(days=3)).isoformat(),
            "custo_unitario": 2.00,
        },
    )
    assert b_first.status_code == 201
    lote_antes_id = b_first.json()["id"]
    lote_depois_id = b_later.json()["id"]

    # 2. Consulta rápida de preço sem iniciar venda (mesmo com caixa fechado)
    lookup = client.get("/caixa/consulta-preco?q=7890001112223", headers=operador)
    assert lookup.status_code == 200
    assert len(lookup.json()) == 1
    assert lookup.json()[0]["preco_efetivo"] == 5.00

    # 3. Abre caixa com R$ 100,00
    open_r = client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 100.0})
    assert open_r.status_code == 201
    # Segunda abertura simultânea deve falhar (409)
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 50.0}).status_code == 409

    # 4. Venda de 6 unidades (total R$ 30,00) com pagamento dividido: R$ 10 PIX + R$ 10 CREDITO 2x + R$ 20 DINHEIRO (troco R$ 10)
    sale_r = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod_id, "quantidade": 6, "desconto_item": 0.0}],
            "desconto_geral_pct": 0.0,
            "pagamentos": [
                {"forma": "PIX", "valor": 10.0, "parcelas": 1},
                {"forma": "CREDITO", "valor": 10.0, "parcelas": 2},
                {"forma": "DINHEIRO", "valor": 20.0, "parcelas": 1},
            ],
        },
    )
    assert sale_r.status_code == 201, sale_r.text
    sale_data = sale_r.json()
    assert sale_data["total"] == 30.0
    assert sale_data["troco"] == 10.0
    assert sale_data["itens"][0]["batch_id"] == lote_antes_id

    # Verifica baixa FEFO exata: LOTE-ANTES esgotado (4->0, ESGOTADO), LOTE-DEPOIS (10->8, ATIVO)
    lotes = client.get(f"/produtos/{prod_id}/lotes", headers=gerente).json()
    lote_map = {l["id"]: l for l in lotes}
    assert lote_map[lote_antes_id]["quantidade"] == 0.0
    assert lote_map[lote_antes_id]["status"] == "ESGOTADO"
    assert lote_map[lote_depois_id]["quantidade"] == 8.0
    assert lote_map[lote_depois_id]["status"] == "ATIVO"

    # 5. Suprimento (+50) e Sangria (-20, operador autorizado pelo gerente)
    sup_r = client.post("/suprimento", headers=operador, json={"valor": 50.0, "motivo": "Troco adicional"})
    assert sup_r.status_code == 201

    san_r = client.post(
        "/sangria",
        headers=operador,
        json={
            "valor": 20.0,
            "motivo": "Envio ao cofre",
            "manager_username": "gerente",
            "manager_password": "gerente123",
        },
    )
    assert san_r.status_code == 201

    # 6. Relatório diário agrupado por forma de pagamento
    rel = client.get("/caixa/relatorio-dia", headers=operador).json()
    assert rel["total_vendas"] == 30.0
    assert rel["por_forma_mapa"]["PIX"] == 10.0
    assert rel["por_forma_mapa"]["CREDITO"] == 10.0
    assert rel["por_forma_mapa"]["DINHEIRO"] == 10.0  # R$ 20 recebidos - R$ 10 troco = R$ 10 líquidos
    assert rel["total_suprimentos"] == 50.0
    assert rel["total_sangrias"] == 20.0

    # 7. Fechamento cego: esperado = 100 (inicial) + 10 (dinheiro líquido) + 50 (suprimento) - 20 (sangria) = 140.0
    # Operador conta R$ 138.50 -> diferença = -1.50
    close_r = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 138.50})
    assert close_r.status_code == 200, close_r.text
    closed = close_r.json()
    assert closed["status"] == "FECHADO"
    assert closed["valor_esperado"] == 140.0
    assert closed["valor_contado"] == 138.5
    assert closed["diferenca"] == -1.5


def test_cancel_item_and_cancel_sale_restores_stock(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    p1 = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Suco Laranja", "custo_atual": 4.0, "preco_venda": 8.0, "estoque_atual": 10},
    ).json()
    p2 = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Sanduiche Natural", "custo_atual": 6.0, "preco_venda": 12.0, "estoque_atual": 5},
    ).json()

    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 50.0})

    sale = client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [
                {"produto_id": p1["id"], "quantidade": 2},
                {"produto_id": p2["id"], "quantidade": 1},
            ],
            "pagamentos": [{"forma": "PIX", "valor": 28.0}],
        },
    ).json()
    assert sale["total"] == 28.0

    # Cancela apenas 1 item (Sanduiche)
    item_sanduiche = next(i for i in sale["itens"] if i["produto_id"] == p2["id"])
    c_item = client.post(
        f"/venda/{sale['id']}/itens/{item_sanduiche['id']}/cancelar",
        headers=gerente,
        json={"motivo": "Cliente desistiu do lanche"},
    )
    assert c_item.status_code == 200
    assert c_item.json()["total"] == 16.0
    assert client.get(f"/produtos/{p2['id']}", headers=gerente).json()["estoque_atual"] == 5.0

    # Cancela o restante da venda
    c_sale = client.post(
        f"/venda/{sale['id']}/cancelar",
        headers=gerente,
        json={"motivo": "Erro de lançamento completo"},
    )
    assert c_sale.status_code == 200
    assert c_sale.json()["status"] == "CANCELADA"
    assert client.get(f"/produtos/{p1['id']}", headers=gerente).json()["estoque_atual"] == 10.0
