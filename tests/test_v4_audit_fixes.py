"""Suíte de testes dedicada às correções críticas da Auditoria NortePDV (v4)."""

from __future__ import annotations

from datetime import date, timedelta

from tests.conftest import login_headers


def test_v4_price_tampering_payment_enum_and_sangria_limit(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Azeite 500ml", "custo_atual": 18.0, "preco_venda": 30.0, "estoque_atual": 10},
    ).json()

    client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 50.0})

    # 1. Bloqueio de adulteração de preco_unitario pelo cliente
    tamper = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 1, "preco_unitario": 0.01}],
            "pagamentos": [{"forma": "PIX", "valor": 0.01}],
        },
    )
    assert tamper.status_code == 403, tamper.text

    # 2. Forma de pagamento fora do enum estrito deve falhar com 422
    bad_pay = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 1}],
            "pagamentos": [{"forma": "CRIPTOMOEDA", "valor": 30.0}],
        },
    )
    assert bad_pay.status_code == 422

    # 3. Sangria acima do saldo físico em dinheiro (fundo R$ 50) deve ser bloqueada com 400
    over_san = client.post(
        "/sangria",
        headers=operador,
        json={
            "valor": 80.0,
            "motivo": "Tentativa acima do saldo",
            "manager_card_code": "MGR-GERENTE-001",
        },
    )
    assert over_san.status_code == 400

    # 4. Sangria válida com cartão do gerente dentro do saldo físico funciona
    ok_san = client.post(
        "/sangria",
        headers=operador,
        json={
            "valor": 30.0,
            "motivo": "Cofre parcial",
            "manager_card_code": "MGR-GERENTE-001",
        },
    )
    assert ok_san.status_code == 201, ok_san.text

    # 5. Fechamento cego com divergência > R$ 50 exige recontagem (409) e autorização de gerente na 2ª tentativa (403 sem gerente)
    recount = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 100.0})
    assert recount.status_code == 409
    no_mgr = client.post(
        "/caixa/fechar",
        headers=operador,
        json={"valor_contado": 100.0, "confirmar_diferenca": True},
    )
    assert no_mgr.status_code == 403
    confirmed = client.post(
        "/caixa/fechar",
        headers=operador,
        json={"valor_contado": 100.0, "confirmar_diferenca": True, "manager_card_code": "MGR-GERENTE-001"},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["fechamento_cego"] is True
    assert confirmed.json()["valor_esperado"] is None
    assert confirmed.json()["diferenca"] is None


def test_v4_fefo_promo_ends_with_batch_and_partial_discard_cfop_5927(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    hoje = date.today()

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Iogurte Grego", "custo_atual": 3.0, "preco_venda": 6.0, "estoque_atual": 0, "tipo_produto": "CONSUMO_IMEDIATO"},
    ).json()
    b1 = client.post(
        f"/produtos/{prod['id']}/lotes",
        headers=gerente,
        json={"codigo_lote": "L-PROMO", "quantidade": 2, "data_validade": (hoje + timedelta(days=1)).isoformat(), "custo_unitario": 3.0},
    ).json()
    b2 = client.post(
        f"/produtos/{prod['id']}/lotes",
        headers=gerente,
        json={"codigo_lote": "L-NORMAL", "quantidade": 5, "data_validade": (hoje + timedelta(days=25)).isoformat(), "custo_unitario": 3.0},
    ).json()
    # Lote já vencido não pode entrar no estoque vendável
    b_exp = client.post(
        f"/produtos/{prod['id']}/lotes",
        headers=gerente,
        json={"codigo_lote": "L-VENC", "quantidade": 3, "data_validade": (hoje - timedelta(days=2)).isoformat(), "custo_unitario": 3.0},
    ).json()

    p_check = client.get(f"/produtos/{prod['id']}", headers=gerente).json()
    assert p_check["estoque_atual"] == 7.0  # 2 + 5 (os 3 vencidos ficam de fora do estoque vendável)

    # Ativa promoção de R$ 4,00 no lote L-PROMO (2 unidades)
    r_pr = client.post(f"/validade/lotes/{b1['id']}/promocao", headers=gerente, json={"preco_promocional": 4.0})
    assert r_pr.status_code == 200

    # Compra 3 unidades: 2 saem a R$ 4,00 (L-PROMO) e 1 sai a R$ 6,00 (L-NORMAL) => Total R$ 14,00!
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    sale = client.post(
        "/venda",
        headers=gerente,
        json={"itens": [{"produto_id": prod["id"], "quantidade": 3}], "pagamentos": [{"forma": "PIX", "valor": 14.0}]},
    )
    assert sale.status_code == 201, sale.text
    assert sale.json()["total"] == 14.0
    assert len(sale.json()["itens"]) == 2

    # Após zerar L-PROMO, o preço efetivo do produto volta imediatamente ao normal (R$ 6,00)
    p_after = client.get(f"/produtos/{prod['id']}", headers=gerente).json()
    assert p_after["preco_efetivo"] == 6.0
    assert p_after["preco_promocional"] is None

    # Descarte parcial do lote vencido (2 de 3 un) + emissão automática NF-e de perda CFOP 5927
    disc = client.post(
        f"/validade/lotes/{b_exp['id']}/descartar",
        headers=gerente,
        json={"quantidade": 2, "motivo": "Produto vencido na gôndola"},
    )
    assert disc.status_code == 200, disc.text
    d_json = disc.json()
    assert d_json["quantidade_descartada"] == 2.0
    assert d_json["saldo_restante_lote"] == 1.0
    assert d_json["nota_baixa_cfop_5927_id"] is not None


def test_v4_security_bruteforce_token_invalidation_and_validators(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")

    # 1. Senha < 8 chars bloqueada na criação
    short_pw = client.post(
        "/auth/usuarios",
        headers=admin,
        json={"username": "novo_op", "nome": "Novo Op", "password": "1234567", "role": "OPERADOR"},
    )
    assert short_pw.status_code == 422

    # 2. Cria usuário válido, loga, troca a senha -> token antigo é imediatamente invalidado (401)
    u = client.post(
        "/auth/usuarios",
        headers=admin,
        json={"username": "temp_user", "nome": "Temp User", "password": "Password123", "role": "OPERADOR"},
    ).json()
    old_hdr = login_headers(client, "temp_user", "Password123")
    assert client.get("/auth/me", headers=old_hdr).status_code == 200

    upd = client.put(f"/auth/usuarios/{u['id']}", headers=admin, json={"password": "NewPassword456"})
    assert upd.status_code == 200
    assert client.get("/auth/me", headers=old_hdr).status_code == 401

    # 3. Força bruta: 4 tentativas erradas (401) + 5ª bloqueia imediatamente com 429; 6ª com senha certa continua 429
    for _ in range(4):
        r_bad = client.post("/auth/login", json={"username": "temp_user", "password": "WrongPassword"})
        assert r_bad.status_code == 401
    r_5th = client.post("/auth/login", json={"username": "temp_user", "password": "WrongPassword"})
    assert r_5th.status_code == 429
    r_lock = client.post("/auth/login", json={"username": "temp_user", "password": "NewPassword456"})
    assert r_lock.status_code == 429

    # 4. CPF/CNPJ inválido (400) e duplicado (409)
    assert client.post("/clientes", headers=gerente, json={"nome": "Invalido", "cpf_cnpj": "111.111.111-11"}).status_code == 400
    assert client.post("/clientes", headers=gerente, json={"nome": "Valido 1", "cpf_cnpj": "529.982.247-25"}).status_code == 201
    assert client.post("/clientes", headers=gerente, json={"nome": "Duplicado", "cpf_cnpj": "52998224725"}).status_code == 409

    # 5. Contador não pode alterar estoque/contas a pagar via importação de NF-e (403)
    assert client.post("/nfe/confirmar", headers=contador, json={"xml_content": "<xml/>"}).status_code == 403
    assert client.post("/nfe/importar-planilha", headers=contador, json={"csv_content": "a;b"}).status_code == 403


def test_v4_tax_ncm_validation_ibs_cbs_simples_historical_rbt12_and_xml_nfce(test_env):
    client = test_env["client"]
    contador = login_headers(client, "contador", "contador123")
    gerente = login_headers(client, "gerente", "gerente123")

    # 1. NCM inválido (< 8 dígitos) rejeitado com 400 no classificador e no cadastro de produto
    assert client.get("/tributacao/classificar-ncm?ncm=1234", headers=contador).status_code == 400
    assert (
        client.post(
            "/produtos",
            headers=gerente,
            json={"nome": "NCM Ruim", "ncm": "123", "custo_atual": 1.0, "preco_venda": 2.0},
        ).status_code
        in (400, 422)
    )

    # 2. Combustível 2710 cita Lei 11.116/2005 (não 10.147) e pão comum 19059090 cita Ex 01
    comb = client.get("/tributacao/classificar-ncm?ncm=27101259", headers=contador).json()
    assert "11.116" in comb["base_legal"]
    pao = client.get("/tributacao/classificar-ncm?ncm=19059090", headers=contador).json()
    assert "Ex 01" in pao["base_legal"] or "Ex 01" in (pao.get("aviso_ex_tarifario") or "")

    # 3. Histórico 12 meses de receita e RBT12 em janela móvel + IBS/CBS = 0 para Simples Nacional
    hoje = date.today()
    prev_y = hoje.year - 1 if hoje.month == 1 else hoje.year
    prev_m = 12 if hoje.month == 1 else hoje.month - 1
    r_hist = client.put(
        "/configuracoes/receita-historica",
        headers=contador,
        json={"meses": [{"ano": prev_y, "mes": prev_m, "valor": 250000.0}]},
    )
    assert r_hist.status_code == 200
    apur = client.get(f"/tributacao/apuracao-mensal?ano={hoje.year}&mes={hoje.month}", headers=contador).json()
    assert apur["rbt12"]["rbt12_total"] >= 250000.0
    assert apur["reforma_tributaria_2026"]["dispensado_simples_mei"] is True
    assert apur["reforma_tributaria_2026"]["cbs_0_9_pct_informativo"] == 0.0
    assert apur["reforma_tributaria_2026"]["ibs_0_1_pct_informativo"] == 0.0

    # 4. XML da NFC-e contém <imposto>, <pag>, <vDesc> e fuso -03:00, e inutilizar número já usado é bloqueado (409)
    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Cafe Especial", "ncm": "09012100", "custo_atual": 10.0, "preco_venda": 20.0, "estoque_atual": 10},
    ).json()
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    sale = client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 1}],
            "desconto_geral_pct": 10.0,
            "pagamentos": [{"forma": "DINHEIRO", "valor": 20.0}],
        },
    ).json()
    doc = client.post("/fiscal/emitir", headers=gerente, json={"sale_id": sale["id"], "modelo": "65"}).json()
    xml_txt = client.get(f"/fiscal/documentos/{doc['id']}/xml", headers=contador).text
    assert "<imposto>" in xml_txt
    assert "<pag>" in xml_txt
    assert "<vDesc>" in xml_txt
    assert "<vTroco>" in xml_txt
    assert "-03:00" in xml_txt

    inut_used = client.post(
        "/fiscal/inutilizar",
        headers=contador,
        json={
            "modelo": "65",
            "serie": doc["serie"],
            "numero_inicial": doc["numero"],
            "numero_final": doc["numero"],
            "justificativa": "Tentativa de inutilizar numero ja autorizado",
        },
    )
    assert inut_used.status_code == 409

    # 5. Service Worker servido na raiz /sw.js
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "nortepdv-shell" in sw.text


def test_v4_dre_no_double_count_livro_caixa_split_and_historical_inventory(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    hoje = date.today()

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Macarrao 500g", "custo_atual": 4.0, "preco_venda": 10.0, "estoque_atual": 10},
    ).json()

    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 100.0})
    client.post(
        "/venda",
        headers=gerente,
        json={"itens": [{"produto_id": prod["id"], "quantidade": 5}], "pagamentos": [{"forma": "DINHEIRO", "valor": 50.0}]},
    )
    # Sangria de R$ 40 deve aparecer como TRANSFERENCIA neutra no Livro Caixa (não reduz saldo consolidado)
    client.post("/sangria", headers=gerente, json={"valor": 40.0, "motivo": "Deposito bancario"})

    # Despesa de compra de mercadoria não deve ser somada na DRE (evita dupla contagem com CMV)
    client.post(
        "/financeiro/despesas",
        headers=contador,
        json={
            "descricao": "Compra NF-e 999",
            "categoria": "Fornecedores / Compras",
            "valor": 200.0,
            "data_vencimento": hoje.isoformat(),
        },
    )
    dre = client.get(f"/financeiro/dre?ano={hoje.year}&mes={hoje.month}", headers=contador).json()
    assert dre["despesas_total"] == 0.0
    assert dre["compras_excluidas_dre_via_cmv"] == 200.0
    assert len(dre["cascata_dre"]) >= 6

    # Livro Caixa separado em Caixa Físico vs Bancos/Recebíveis
    lc = client.get(
        f"/financeiro/livro-caixa?data_inicio={hoje.isoformat()}&data_fim={hoje.isoformat()}",
        headers=contador,
    ).json()
    assert any(l["tipo"] == "TRANSFERENCIA" for l in lc["lancamentos"])
    assert lc["total_saidas"] == 0.0  # sangria é transferência interna, não saída
    assert lc["saldo_final_caixa_fisico"] == 10.0  # +50 venda dinheiro -40 sangria
    assert lc["saldo_final_bancos"] == 40.0  # +40 depósito da sangria
    assert lc["saldo_final"] == 50.0
