"""Testes da Seção 3 (Estoque/Kardex) e Seção 4 (Validade Diferenciada: Promoção vs Descarte)."""

from __future__ import annotations

from datetime import date, timedelta

from tests.conftest import login_headers


def test_kardex_low_stock_and_manual_adjustment(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Agua Mineral 500ml",
            "ean": "7891112223334",
            "custo_atual": 1.0,
            "preco_venda": 3.0,
            "estoque_minimo": 5,
            "estoque_atual": 6,
        },
    ).json()

    # Ajuste manual -3 (estoque cai para 3 <= mínimo 5)
    adj = client.post(
        f"/produtos/{prod['id']}/ajuste",
        headers=gerente,
        json={"quantidade": -3, "motivo": "Garrafas avariadas no transporte"},
    )
    assert adj.status_code == 200
    assert adj.json()["estoque_atual"] == 3.0

    # Alerta de estoque baixo
    low = client.get("/produtos/estoque-baixo", headers=gerente).json()
    assert any(p["id"] == prod["id"] for p in low)

    # Kardex com saldo acumulado (6 -> -3 => 3)
    kardex = client.get(f"/produtos/{prod['id']}/kardex", headers=gerente).json()
    assert len(kardex["movimentacoes"]) == 2
    assert kardex["movimentacoes"][0]["saldo_acumulado"] == 6.0
    assert kardex["movimentacoes"][1]["tipo"] == "AJUSTE"
    assert kardex["movimentacoes"][1]["saldo_anterior"] == 6.0
    assert kardex["movimentacoes"][1]["saldo_acumulado"] == 3.0


def test_expiry_differentiated_rules_promo_vs_discard(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    hoje = date.today()

    # Produto 1: CONSUMO_IMEDIATO com fator_piso padrão 0.7 e custo 10.00 -> promo = 7.00
    p_imediato = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Salada Pronta",
            "custo_atual": 10.0,
            "preco_venda": 18.0,
            "fator_piso": 0.7,
            "tipo_produto": "CONSUMO_IMEDIATO",
        },
    ).json()
    lote_imediato = client.post(
        f"/produtos/{p_imediato['id']}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "SAL-1D",
            "quantidade": 5,
            "data_validade": (hoje + timedelta(days=1)).isoformat(),
            "custo_unitario": 10.0,
        },
    ).json()

    # Produto 2: CONSUMO_IMEDIATO com fator_piso customizado 0.85 e custo 10.00 -> promo = 8.50
    p_custom = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Suco Detox",
            "custo_atual": 10.0,
            "preco_venda": 16.0,
            "fator_piso": 0.85,
            "tipo_produto": "CONSUMO_IMEDIATO",
        },
    ).json()
    lote_custom = client.post(
        f"/produtos/{p_custom['id']}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "SUC-HOJE",
            "quantidade": 3,
            "data_validade": hoje.isoformat(),
            "custo_unitario": 10.0,
        },
    ).json()

    # Produto 3: PREPARO com validade em 4 dias (<= 5 dias) -> DEVE marcar DESCARTAR e bloquear promoção
    p_preparo = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Carne Moida para Preparo",
            "custo_atual": 25.0,
            "preco_venda": 42.0,
            "tipo_produto": "PREPARO",
        },
    ).json()
    lote_preparo = client.post(
        f"/produtos/{p_preparo['id']}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "CARNE-4D",
            "quantidade": 4,
            "data_validade": (hoje + timedelta(days=4)).isoformat(),
            "custo_unitario": 25.0,
        },
    ).json()

    # Executa check_expiry()
    chk = client.post("/validade/verificar", headers=gerente)
    assert chk.status_code == 200, chk.text
    res = chk.json()
    assert res["promocoes_ativadas"] == 2
    assert res["marcados_descarte"] == 1

    alert_map = {a["batch_id"]: a for a in res["alertas"]}
    # Consumo imediato padrão (0.7)
    assert alert_map[lote_imediato["id"]]["acao_sugerida"] == "PROMOCAO"
    assert alert_map[lote_imediato["id"]]["preco_promocional"] == 7.0
    assert alert_map[lote_imediato["id"]]["promocao_ativa"] is True
    # Consumo imediato custom (0.85)
    assert alert_map[lote_custom["id"]]["acao_sugerida"] == "PROMOCAO"
    assert alert_map[lote_custom["id"]]["preco_promocional"] == 8.5
    # Preparo (<= 5 dias): bloqueia promoção e exige descarte
    assert alert_map[lote_preparo["id"]]["acao_sugerida"] == "DESCARTE"
    assert alert_map[lote_preparo["id"]]["status"] == "DESCARTAR"
    assert alert_map[lote_preparo["id"]]["promocao_ativa"] is False
    assert alert_map[lote_preparo["id"]]["preco_promocional"] is None

    # Verifica que lote DESCARTAR não pode ser vendido no checkout
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    blocked_sale = client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [{"produto_id": p_preparo["id"], "quantidade": 1}],
            "pagamentos": [{"forma": "DINHEIRO", "valor": 42.0}],
        },
    )
    assert blocked_sale.status_code == 400

    # Confirma descarte -> gera StockMovement PERDA e zera estoque
    disc = client.post(
        f"/validade/lotes/{lote_preparo['id']}/descartar",
        headers=gerente,
        json={"motivo": "Insumo de preparo abaixo de 5 dias"},
    )
    assert disc.status_code == 200
    assert disc.json()["status"] == "DESCARTADO"
    assert disc.json()["valor_perda"] == 100.0
    assert disc.json()["estoque_atual_produto"] == 0.0

    kardex_preparo = client.get(f"/produtos/{p_preparo['id']}/kardex", headers=gerente).json()
    assert kardex_preparo["movimentacoes"][-1]["tipo"] == "PERDA"
    assert kardex_preparo["movimentacoes"][-1]["saldo_acumulado"] == 0.0

    # Avança referência em +2 dias -> promoções de lote_imediato e lote_custom expiram automaticamente
    chk_future = client.post(
        f"/validade/verificar?data_referencia={(hoje + timedelta(days=2)).isoformat()}",
        headers=gerente,
    ).json()
    assert chk_future["promocoes_encerradas"] == 2
