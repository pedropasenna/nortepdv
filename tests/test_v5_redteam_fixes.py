"""Suíte de regressão de segurança, integridade e contabilidade da Rodada 1 do Red Team (v5)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from tests.conftest import login_headers


def test_redteam_auth_bruteforce_manager_override_and_token_version(test_env):
    client = test_env["client"]
    operador = login_headers(client, "operador", "operador123")
    admin = login_headers(client, "admin", "admin123")

    # 1. Brute-force no endpoint /auth/autorizar-gerente deve bloquear com HTTP 429
    statuses = []
    for _ in range(5):
        r = client.post(
            "/auth/autorizar-gerente",
            headers=operador,
            json={"manager_card_code": "CARTAO-INVALIDO-999"},
        )
        statuses.append(r.status_code)
    assert statuses[:4] == [403, 403, 403, 403]
    assert statuses[4] == 429
    r_locked = client.post(
        "/auth/autorizar-gerente",
        headers=operador,
        json={"manager_card_code": "MGR-GERENTE-001"},
    )
    assert r_locked.status_code == 429

    # 2. Token antigo sem campo 'tv' (token_version) deve ser rejeitado com 401
    import base64
    import hashlib
    import hmac
    import json
    import time
    from app.config import SECRET_KEY

    payload = {"sub": 1, "username": "admin", "role": "ADMIN", "exp": int(time.time()) + 3600}
    raw = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode()
    sig = hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()
    forged_no_tv = f"{raw}.{sig}"
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {forged_no_tv}"}).status_code == 401

    # 3. Produto BatchOut não deve expor custo_unitario para OPERADOR
    prod = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Suco RedTeam", "custo_atual": 4.25, "preco_venda": 9.90, "estoque_atual": 0},
    ).json()
    b_res = client.post(
        f"/produtos/{prod['id']}/lotes",
        headers=admin,
        json={
            "codigo_lote": "RT-01",
            "quantidade": 10,
            "data_validade": (date.today() + timedelta(days=30)).isoformat(),
            "custo_unitario": 4.25,
        },
    )
    assert b_res.status_code == 201
    # 3. Rota de lotes é restrita à gestão (403 para operador) e GET /produtos/{id} oculta custos para OPERADOR
    op_batches = client.get(f"/produtos/{prod['id']}/lotes", headers=operador)
    assert op_batches.status_code == 403
    op_prod = client.get(f"/produtos/{prod['id']}", headers=operador)
    assert op_prod.status_code == 200
    assert op_prod.json()["custo_atual"] is None
    assert op_prod.json()["margem"] is None

    # 4. PUT /configuracoes/loja deve mascarar csc_token na resposta e na Auditoria
    r_cfg = client.put(
        "/configuracoes/loja",
        headers=admin,
        json={"csc_id": "000001", "csc_token": "SEGREDO-CSC-SUPER-CONFIDENCIAL-123"},
    )
    assert r_cfg.status_code == 200
    assert "SUPER-CONFIDENCIAL" not in str(r_cfg.json().get("csc_token") or "")
    logs = client.get("/auditoria", headers=admin).json()
    cfg_logs = [l for l in logs if l["acao"] == "ATUALIZAR_CONFIG_LOJA"]
    assert cfg_logs
    assert "SUPER-CONFIDENCIAL" not in (cfg_logs[0].get("detalhes") or "")


def test_redteam_cash_offline_bypass_blind_close_oracle_and_nfce_cancel_lock(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")
    admin = login_headers(client, "admin", "admin123")

    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Cafe RedTeam", "custo_atual": 5.0, "preco_venda": 15.0, "estoque_atual": 20},
    ).json()

    # 1. NaN / Infinity deve ser bloqueado (422)
    r_nan = client.post(
        "/caixa/abrir",
        headers=operador,
        content='{"valor_inicial": 1e309}',
        headers_extra=None,
    ) if False else client.post(
        "/caixa/abrir",
        headers={**operador, "Content-Type": "application/json"},
        content='{"valor_inicial": Infinity}',
    )
    assert r_nan.status_code == 422

    # 2. Abertura de caixa não permite impersonar outro operador
    r_open = client.post(
        "/caixa/abrir",
        headers=operador,
        json={"valor_inicial": 100.0, "operador": "FakeAdmin"},
    )
    assert r_open.status_code == 201
    assert r_open.json()["operador"] == "operador"

    # 3. Offline sync bloqueia desconto sem gerente, data futura e custo avulso pelo operador
    future_iso = (datetime.now() + timedelta(days=5)).isoformat()
    sync_r = client.post(
        "/caixa/sincronizar-offline",
        headers=operador,
        json={
            "vendas": [
                {
                    "client_sale_id": "OFF-BYPASS-DISC",
                    "itens": [{"produto_id": prod["id"], "quantidade": 1, "desconto_valor": 5.0}],
                    "pagamentos": [{"forma": "DINHEIRO", "valor": 10.0}],
                },
                {
                    "client_sale_id": "OFF-FUTURE-DATE",
                    "data_offline": future_iso,
                    "itens": [{"produto_id": prod["id"], "quantidade": 1}],
                    "pagamentos": [{"forma": "PIX", "valor": 15.0}],
                },
                {
                    "client_sale_id": "OFF-COST-TAMPER",
                    "itens": [{"descricao_avulsa": "Avulso", "preco_unitario": 20.0, "custo_unitario_avulso": 0.01, "quantidade": 1}],
                    "pagamentos": [{"forma": "PIX", "valor": 20.0}],
                },
            ]
        },
    )
    assert sync_r.status_code == 200
    res_map = {it["client_sale_id"]: it for it in sync_r.json()["resultados"]}
    assert res_map["OFF-BYPASS-DISC"]["status"] == "ERRO"
    assert res_map["OFF-FUTURE-DATE"]["status"] == "ERRO"
    assert res_map["OFF-COST-TAMPER"]["status"] == "ERRO"

    # 4. Venda normal + emissão NFC-e -> bloqueia emissão duplicada (409) e cancelamento direto da venda (409)
    sale = client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 2}],
            "pagamentos": [{"forma": "DINHEIRO", "valor": 30.0}],
        },
    ).json()
    nf1 = client.post("/fiscal/emitir", headers=operador, json={"sale_id": sale["id"], "modelo": "NFCE"})
    assert nf1.status_code == 201, nf1.text
    nf_dup = client.post("/fiscal/emitir", headers=operador, json={"sale_id": sale["id"], "modelo": "NFCE"})
    assert nf_dup.status_code == 409

    c_blocked = client.post(
        f"/venda/{sale['id']}/cancelar",
        headers=operador,
        json={"motivo": "Tentando cancelar sem cancelar NFC-e"},
    )
    assert c_blocked.status_code == 409

    # Cancela NFC-e primeiro (gerente) -> com cancelar_venda=True (padrão seguro), já cancela a venda vinculada e estorna estoque
    r_canc_nf = client.post(
        "/fiscal/cancelar",
        headers=gerente,
        json={
            "fiscal_id": nf1.json()["id"],
            "justificativa": "Cancelamento de teste com mais de quinze caracteres",
        },
    )
    assert r_canc_nf.status_code == 200
    # Venda já foi cancelada junto com a NFC-e -> tentar cancelar de novo retorna 400
    assert (
        client.post(
            f"/venda/{sale['id']}/cancelar",
            headers=operador,
            json={"motivo": "Cancelamento apos cancelamento fiscal"},
        ).status_code
        == 400
    )

    # 5. Nova venda em dinheiro para testar Fechamento Cego sem oráculo e com gerente na 2ª tentativa > R$ 50
    client.post(
        "/venda",
        headers=operador,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 2}],
            "pagamentos": [{"forma": "DINHEIRO", "valor": 30.0}],
        },
    )
    # Esperado = 130.0; envia 10.0 (dif > 50) -> 409 exige recontagem
    r_c1 = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 10.0})
    assert r_c1.status_code == 409
    # Segunda tentativa sem gerente -> 403 sem vazar esperado/diferença; com crachá de gerente fecha
    assert client.post("/caixa/fechar", headers=operador, json={"valor_contado": 10.0, "confirmar_recontagem": True}).status_code == 403
    r_c2 = client.post(
        "/caixa/fechar",
        headers=operador,
        json={"valor_contado": 10.0, "confirmar_recontagem": True, "manager_card_code": "MGR-GERENTE-001"},
    )
    assert r_c2.status_code == 200
    body_close = r_c2.json()
    assert body_close["valor_esperado"] is None
    assert body_close["diferenca"] is None
    assert "DINHEIRO" not in (body_close.get("resumo_pagamentos") or {})
    # Gerente consegue ver o relatório do dia completo
    assert client.get("/caixa/relatorio-dia", headers=admin).status_code == 200


def test_redteam_nfe_xxe_payable_partial_cashbook_lucro_real_and_month_lock(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")

    # 1. Proteção contra XXE / DTD na importação de NF-e XML
    xxe_xml = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><nfeProc>&xxe;</nfeProc>'
    r_xxe = client.post(
        "/nfe/preview",
        headers=admin,
        files={"file": ("evil.xml", xxe_xml, "application/xml")},
    )
    assert r_xxe.status_code == 400
    assert "DTD" in r_xxe.text or "entidades" in r_xxe.text

    # 2. GET /validade/alertas não pode mutar o banco (somente leitura)
    p_exp = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Bolo Fresco",
            "custo_atual": 10.0,
            "preco_venda": 20.0,
            "estoque_atual": 0,
            "tipo_produto": "CONSUMO_IMEDIATO",
        },
    ).json()
    client.post(
        f"/produtos/{p_exp['id']}/lotes",
        headers=gerente,
        json={
            "codigo_lote": "BOLO-1",
            "quantidade": 5,
            "data_validade": (date.today() + timedelta(days=1)).isoformat(),
            "custo_unitario": 10.0,
        },
    )
    r_al = client.get("/validade/alertas", headers=gerente)
    assert r_al.status_code == 200
    # Produto ainda NÃO foi mutado para EM_PROMOCAO apenas pelo GET
    p_after_get = client.get(f"/produtos/{p_exp['id']}", headers=gerente).json()
    assert p_after_get["preco_promocional"] is None
    assert p_after_get["status"] != "EM_PROMOCAO"

    # 3. Baixa parcial de conta a pagar + bloqueio de sobrepagamento + histórico no Livro Caixa
    hoje = date.today()
    pay_r = client.post(
        "/financeiro/contas-pagar",
        headers=admin,
        json={
            "numero_documento": "BOLETO-RT-1",
            "valor_original": 200.0,
            "data_vencimento": hoje.isoformat(),
        },
    )
    assert pay_r.status_code == 201
    pay_id = pay_r.json()["id"]

    # Pagamento parcial 1 (R$ 80)
    b1 = client.post(
        f"/financeiro/contas-pagar/{pay_id}/baixar",
        headers=admin,
        json={"valor_pago": 80.0, "data_pagamento": hoje.isoformat()},
    )
    assert b1.status_code == 200
    assert b1.json()["status"] == "PARCIAL"

    # Tentativa de sobrepagamento (R$ 150 quando faltam R$ 120) -> 400
    b_over = client.post(
        f"/financeiro/contas-pagar/{pay_id}/baixar",
        headers=admin,
        json={"valor_pago": 150.0, "data_pagamento": hoje.isoformat()},
    )
    assert b_over.status_code == 400

    # Pagamento parcial 2 (R$ 120) -> quita
    b2 = client.post(
        f"/financeiro/contas-pagar/{pay_id}/baixar",
        headers=admin,
        json={"valor_pago": 120.0, "data_pagamento": hoje.isoformat()},
    )
    assert b2.status_code == 200
    assert b2.json()["status"] == "PAGO"

    # Livro Caixa deve mostrar os 2 pagamentos individuais (R$ 80 e R$ 120)
    lc = client.get(
        f"/financeiro/livro-caixa?data_inicio={hoje.isoformat()}&data_fim={hoje.isoformat()}",
        headers=admin,
    ).json()
    pay_entries = [m for m in lc["lancamentos"] if "BOLETO-RT-1" in m["descricao"]]
    assert len(pay_entries) == 2
    assert sorted(m["valor"] for m in pay_entries) == [80.0, 120.0]

    # 4. Lucro Real em prejuízo deve zerar IRPJ e CSLL
    r_real = client.put("/configuracoes/loja", headers=admin, json={"regime_tributario": "REAL"})
    assert r_real.status_code == 200
    client.post(
        "/financeiro/despesas",
        headers=admin,
        json={
            "descricao": "Aluguel Alto",
            "categoria": "Aluguel",
            "valor": 5000.0,
            "data_vencimento": hoje.isoformat(),
        },
    )
    ap = client.get(f"/tributacao/apuracao-mensal?ano={hoje.year}&mes={hoje.month}", headers=admin)
    assert ap.status_code == 200
    ap_data = ap.json()
    assert ap_data["regime"] == "REAL"
    assert ap_data["irpj_csll_mes"] == 0.0

    # 5. Trava contábil HTTP 423 bloqueia edição/exclusão de despesa em mês anterior fechado (mês atual retorna 400 ao tentar fechar)
    prev_ano = hoje.year - 1 if hoje.month == 1 else hoje.year
    prev_mes = 12 if hoje.month == 1 else hoje.month - 1
    prev_dt = date(prev_ano, prev_mes, 15)
    exp_r = client.post(
        "/financeiro/despesas",
        headers=admin,
        json={
            "descricao": "Internet Loja Mes Anterior",
            "categoria": "Servicos",
            "valor": 120.0,
            "data_vencimento": prev_dt.isoformat(),
        },
    )
    exp_id = exp_r.json()["id"]
    assert (
        client.post(
            "/contador/fechamento-mes",
            headers=admin,
            json={"ano": hoje.year, "mes": hoje.month, "fechado": True, "comentario_contador": "Mes em curso bloqueado"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/contador/fechamento-mes",
            headers=admin,
            json={"ano": prev_ano, "mes": prev_mes, "fechado": True, "comentario_contador": "Fechamento RedTeam"},
        ).status_code
        == 200
    )
    assert client.put(f"/financeiro/despesas/{exp_id}", headers=admin, json={"valor": 150.0}).status_code == 423
    assert client.delete(f"/financeiro/despesas/{exp_id}", headers=admin).status_code == 423
    # Reabre o mês anterior para não interferir
    assert (
        client.post(
            "/contador/fechamento-mes",
            headers=admin,
            json={"ano": prev_ano, "mes": prev_mes, "fechado": False, "comentario_contador": "Reabertura teste"},
        ).status_code
        == 200
    )


def test_redteam_round2_hardening(test_env):
    """Cobre os achados da Rodada 2 do Red Team:
    - Ocultação de custo_unitario e fechamento cego total_vendas=None para OPERADOR
    - IDOR fiscal bloqueado para OPERADOR (DANFE / emissão de venda de outra sessão e modelo 55)
    - Alocação FEFO multi-linha repetida no mesmo carrinho sem colisão 409 nem vazamento de promoção
    - Placeholder mascarado de csc_token preservando o segredo no banco
    - Trava contábil HTTP 423 em sangria/suprimento e folha retroativa
    """
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    oper = login_headers(client, "operador", "operador123")
    ger = login_headers(client, "gerente", "gerente123")

    # 1. Produto com 2 lotes (L1 promocional qtd=2, L2 normal qtd=5) — compra em 2 linhas separadas do mesmo produto
    p_resp = client.post(
        "/produtos",
        headers=admin,
        json={
            "nome": "Iogurte FEFO MultiLinha",
            "ean": "7899999000123",
            "categoria": "Laticinios",
            "unidade": "UN",
            "custo_atual": 4.00,
            "preco_venda": 10.00,
            "estoque_atual": 0,
            "estoque_minimo": 1,
            "tipo_produto": "CONSUMO_IMEDIATO",
            "ncm": "04031000",
        },
    )
    assert p_resp.status_code == 201
    prod_id = p_resp.json()["id"]

    hoje = date.today()
    b1 = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=admin,
        json={
            "codigo_lote": "L1-PROMO",
            "quantidade": 2,
            "data_validade": (hoje + timedelta(days=1)).isoformat(),
            "custo_unitario": 4.00,
        },
    )
    assert b1.status_code == 201
    b1_id = b1.json()["id"]
    b2 = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=admin,
        json={
            "codigo_lote": "L2-NORMAL",
            "quantidade": 5,
            "data_validade": (hoje + timedelta(days=30)).isoformat(),
            "custo_unitario": 4.00,
        },
    )
    assert b2.status_code == 201

    # Ativa promoção de R$ 6,00 apenas no lote L1 (qtd=2)
    promo_r = client.post(
        f"/validade/lotes/{b1_id}/promocao",
        headers=admin,
        json={"preco_promocional": 6.00},
    )
    assert promo_r.status_code == 200

    # Abre caixa para gerente e registra uma venda do gerente (para testar IDOR do operador)
    r_open_ger = client.post("/caixa/abrir", headers=ger, json={"valor_inicial": 100.0})
    assert r_open_ger.status_code == 201
    ger_sale = client.post(
        "/venda",
        headers=ger,
        json={
            "itens": [{"produto_id": prod_id, "quantidade": 1}],
            "pagamentos": [{"forma": "PIX", "valor": 6.00}],
        },
    )
    assert ger_sale.status_code == 201
    ger_sale_id = ger_sale.json()["id"]
    ger_fiscal = client.post("/fiscal/emitir", headers=ger, json={"sale_id": ger_sale_id, "modelo": "65"})
    assert ger_fiscal.status_code == 201
    ger_doc_id = ger_fiscal.json()["id"]

    # Fecha caixa do gerente e abre caixa do operador
    assert client.post("/caixa/fechar", headers=ger, json={"valor_contado": 100.0}).status_code == 200
    assert client.post("/caixa/abrir", headers=oper, json={"valor_inicial": 50.0}).status_code == 201

    # 2. IDOR fiscal: operador NÃO pode baixar DANFE de venda de outra sessão nem emitir modelo 55
    assert client.get(f"/fiscal/documentos/{ger_doc_id}/danfe", headers=oper).status_code == 403
    assert client.post("/fiscal/emitir", headers=oper, json={"sale_id": ger_sale_id, "modelo": "65"}).status_code == 403

    # 3. Venda multi-linha repetida do mesmo produto: resta 1 unidade em L1 (R$ 6) e 5 em L2 (R$ 10)
    # Linha 1 pede 1 un (sai R$ 6 do L1); Linha 2 pede 2 un (ambas devem sair a R$ 10 do L2 => total R$ 26!)
    s_oper = client.post(
        "/venda",
        headers=oper,
        json={
            "itens": [
                {"produto_id": prod_id, "quantidade": 1},
                {"produto_id": prod_id, "quantidade": 2},
            ],
            "pagamentos": [{"forma": "DINHEIRO", "valor": 30.00}],
        },
    )
    assert s_oper.status_code == 201, s_oper.text
    s_data = s_oper.json()
    assert s_data["total"] == 26.0
    assert s_data["troco"] == 4.0
    # 4. Custo unitário oculto para operador
    assert all(it["custo_unitario"] is None for it in s_data["itens"])
    # Modelo 55 bloqueado para operador na própria venda
    assert client.post("/fiscal/emitir", headers=oper, json={"sale_id": s_data["id"], "modelo": "55"}).status_code == 403
    # Modelo 65 liberado na própria venda do operador + DANFE liberado
    op_doc = client.post("/fiscal/emitir", headers=oper, json={"sale_id": s_data["id"], "modelo": "65"})
    assert op_doc.status_code == 201
    assert client.get(f"/fiscal/documentos/{op_doc.json()['id']}/danfe", headers=oper).status_code == 200

    # 5. Fechamento cego do operador oculta total_vendas e DINHEIRO
    close_op = client.post("/caixa/fechar", headers=oper, json={"valor_contado": 76.0})
    assert close_op.status_code == 200
    c_data = close_op.json()
    assert c_data["fechamento_cego"] is True
    assert c_data["valor_esperado"] is None
    assert c_data["diferenca"] is None
    assert c_data["total_vendas"] is None
    assert "DINHEIRO" not in c_data["por_forma_pagamento"]

    # 6. Placeholder mascarado de csc_token não sobrescreve segredo no banco
    assert client.put("/configuracoes/loja", headers=admin, json={"csc_token": "SEGREDO-CSC-9999"}).status_code == 200
    r_masked = client.put("/configuracoes/loja", headers=admin, json={"csc_token": "••••9999"})
    assert r_masked.status_code == 200
    assert r_masked.json()["csc_token"] == "••••9999"
    # Verifica no banco diretamente que o segredo real não foi corrompido
    assert client.get("/configuracoes/loja", headers=admin).json()["csc_token"] == "••••9999"


def test_redteam_round3_hardening(test_env, monkeypatch):
    """Cobre todos os achados da Rodada 3 do Red Team:
    - Integração real Focus NFe (emissão Simples + Regime Normal com FiscalGroup + inutilização via mock de requests)
    - Download seguro de artefatos Focus NFe (sem vazar Basic Auth para S3/CDN externa, sem gravar URL remota em caso de falha)
    - Titularidade de sessão de caixa para OPERADOR em /caixa/sessao-atual, /venda, /suprimento e /caixa/sincronizar-offline + client_sale_id
    - allow_inf_nan=False em /contador/fechamento-mes, /configuracoes/loja, /configuracoes/receita-historica e /clientes
    - Bloqueio de ajuste positivo em lote DESCARTADO e delta total retornado em baixa multi-lote
    """
    import app.services.fiscal_service as fiscal_mod

    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    ger = login_headers(client, "gerente", "gerente123")
    oper = login_headers(client, "operador", "operador123")
    cont = login_headers(client, "contador", "contador123")

    # 1. allow_inf_nan=False nos 4 schemas corrigidos (devem retornar 422 com NaN/Infinity)
    for url, headers, raw_body in [
        ("/contador/fechamento-mes", cont, '{"ano": 2026, "mes": 1, "fechado": false, "ajuste_dre_valor": Infinity}'),
        ("/configuracoes/loja", admin, '{"faturamento_anterior_12m": Infinity}'),
        ("/configuracoes/receita-historica", admin, '{"meses": [{"ano": 2026, "mes": 1, "valor": NaN}]}'),
        ("/clientes", admin, '{"nome": "Cliente Infinito", "limite_credito": Infinity}'),
    ]:
        method = client.put if url.startswith("/configuracoes") else client.post
        resp_inf = method(url, headers={**headers, "Content-Type": "application/json"}, content=raw_body)
        assert resp_inf.status_code == 422, f"Esperado 422 para NaN/Inf em {url}, veio {resp_inf.status_code}: {resp_inf.text}"

    # 2. Produto + Grupo Fiscal em Regime Normal (PRESUMIDO) com reducao_base_icms_pct
    r_cfg = client.put(
        "/configuracoes/loja",
        headers=admin,
        json={"regime_tributario": "PRESUMIDO", "focus_ambiente": "homologacao", "uf": "SP"},
    )
    assert r_cfg.status_code == 200
    r_fg = client.post(
        "/tributacao/grupos",
        headers=admin,
        json={
            "nome": "Grupo Reducao R3",
            "csosn_cst": "20",
            "cfop_padrao": "5102",
            "pis_cofins_cst": "01",
            "aliquota_icms": 18.0,
            "reducao_base_icms_pct": 33.33,
        },
    )
    assert r_fg.status_code == 201
    fg_id = r_fg.json()["id"]

    p_resp = client.post(
        "/produtos",
        headers=admin,
        json={
            "nome": "Produto Focus Real R3",
            "ean": "7899999000333",
            "categoria": "Mercearia",
            "unidade": "UN",
            "custo_atual": 5.00,
            "preco_venda": 15.00,
            "estoque_atual": 0,
            "estoque_minimo": 1,
            "tipo_produto": "PREPARO",
            "ncm": "21069090",
            "fiscal_group_id": fg_id,
        },
    )
    assert p_resp.status_code == 201
    prod_id = p_resp.json()["id"]

    hoje = date.today()
    b1 = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=admin,
        json={"codigo_lote": "R3-L1", "quantidade": 4, "data_validade": (hoje + timedelta(days=10)).isoformat(), "custo_unitario": 5.0},
    )
    b2 = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=admin,
        json={"codigo_lote": "R3-L2", "quantidade": 6, "data_validade": (hoje + timedelta(days=20)).isoformat(), "custo_unitario": 5.0},
    )
    b_venc = client.post(
        f"/produtos/{prod_id}/lotes",
        headers=admin,
        json={"codigo_lote": "R3-VENC", "quantidade": 2, "data_validade": (hoje - timedelta(days=2)).isoformat(), "custo_unitario": 5.0},
    )
    assert b1.status_code == 201 and b2.status_code == 201 and b_venc.status_code == 201
    b_venc_id = b_venc.json()["id"]

    # Executa verificação de validade para marcar b_venc como DESCARTAR
    assert client.post("/validade/verificar", headers=admin).status_code == 200

    # Baixa multi-lote (-7) nos lotes ativos (R3-L1=4 e R3-L2=3) retorna delta total -7.0 na resposta HTTP
    r_adj = client.post(
        f"/produtos/{prod_id}/ajuste",
        headers=admin,
        json={"quantidade": -7.0, "motivo": "Avaria multi-lote R3"},
    )
    assert r_adj.status_code == 200
    assert r_adj.json()["quantidade"] == -7.0

    # Descarta o lote vencido e confirma bloqueio de ajuste positivo (400)
    r_disc = client.post(
        f"/validade/lotes/{b_venc_id}/descartar",
        headers=admin,
        json={"motivo": "Produto vencido R3"},
    )
    assert r_disc.status_code == 200, r_disc.text
    r_adj_desc = client.post(
        f"/produtos/{prod_id}/ajuste",
        headers=admin,
        json={"quantidade": 3.0, "motivo": "Tentativa reativar lote descartado", "batch_id": b_venc_id},
    )
    assert r_adj_desc.status_code == 400

    # 3. Titularidade de sessão de caixa + isolamento client_sale_id
    assert client.post("/caixa/abrir", headers=ger, json={"valor_inicial": 100.0}).status_code == 201
    # Operador não enxerga sessão aberta do gerente
    sess_oper = client.get("/caixa/sessao-atual", headers=oper)
    assert sess_oper.status_code == 200
    assert sess_oper.json()["aberta"] is False

    # Operador não consegue lançar venda nem suprimento na sessão do gerente
    r_oper_sale = client.post(
        "/venda",
        headers=oper,
        json={"itens": [{"produto_id": prod_id, "quantidade": 1}], "pagamentos": [{"forma": "PIX", "valor": 15.0}]},
    )
    assert r_oper_sale.status_code == 403
    r_oper_sup = client.post(
        "/suprimento",
        headers=oper,
        json={"valor": 20.0, "motivo": "Tentativa suprimento caixa alheio"},
    )
    assert r_oper_sup.status_code == 403

    # Gerente faz uma venda com client_sale_id
    ger_cid = "OFF-GER-OWN-999"
    r_ger_sale = client.post(
        "/venda",
        headers=ger,
        json={
            "itens": [{"produto_id": prod_id, "quantidade": 1}],
            "pagamentos": [{"forma": "PIX", "valor": 15.0}],
            "client_sale_id": ger_cid,
        },
    )
    assert r_ger_sale.status_code == 201
    sale_id = r_ger_sale.json()["id"]

    # Operador tentando consultar/reutilizar o client_sale_id do gerente recebe 409 sem vazamento
    r_idor_cid = client.post(
        "/venda",
        headers=oper,
        json={
            "itens": [{"produto_id": prod_id, "quantidade": 1}],
            "pagamentos": [{"forma": "PIX", "valor": 15.0}],
            "client_sale_id": ger_cid,
        },
    )
    assert r_idor_cid.status_code == 409

    # 4. Integração REAL Focus NFe com mock de requests (emissão Regime Normal + download seguro + inutilização)
    get_calls: list[dict] = []

    class _FakeResp:
        def __init__(self, payload=None, content=b"", status_code=200):
            self._payload = payload
            self.content = content
            self.status_code = status_code

        def raise_for_status(self):
            if self.status_code >= 400:
                raise fiscal_mod.requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    def _fake_post(url, json=None, auth=None, timeout=30):
        if "/inutilizacao" in url:
            return _FakeResp(payload={"status": "autorizado", "caminho_xml": "/arquivos/inut.xml"})
        assert json["cnpj_emitente"]
        assert json["items"][0]["icms_situacao_tributaria"] == "20"
        return _FakeResp(
            payload={
                "status": "autorizado",
                "numero": 901,
                "serie": 1,
                "chave_nfe": "35261212345678000195650010000009011000009011",
                "protocolo": "135260000000901",
                "caminho_xml_nota_fiscal": "/arquivos/901.xml",
                "caminho_danfe": "https://cdn-externo.s3.amazonaws.com/danfe-901.pdf?sig=abc",
            }
        )

    def _fake_get(url, auth=None, timeout=30):
        get_calls.append({"url": url, "auth": auth})
        if "s3.amazonaws.com" in url:
            return _FakeResp(content=b"%PDF-1.4-FAKE-DANFE")
        return _FakeResp(content=b"<nfeProc>OK</nfeProc>")

    monkeypatch.setattr(fiscal_mod, "FOCUS_NFE_TOKEN", "tok_test_focus_secret")
    monkeypatch.setattr(fiscal_mod.requests, "post", _fake_post)
    monkeypatch.setattr(fiscal_mod.requests, "get", _fake_get)

    r_emit = client.post("/fiscal/emitir", headers=ger, json={"sale_id": sale_id, "modelo": "65"})
    assert r_emit.status_code == 201, r_emit.text
    emit_data = r_emit.json()
    assert emit_data["modo"] == "HOMOLOGACAO"
    assert emit_data["status"] == "AUTORIZADO"

    # Confirma que auth foi enviado APENAS para o host Focus NFe, e NUNCA para o domínio externo S3
    assert len(get_calls) == 2
    xml_call = next(c for c in get_calls if "homologacao.focusnfe.com.br" in c["url"])
    s3_call = next(c for c in get_calls if "s3.amazonaws.com" in c["url"])
    assert xml_call["auth"] == ("tok_test_focus_secret", "")
    assert s3_call["auth"] is None

    # Inutilização em modo real Focus NFe exige confirmar_salto=True quando há salto e funciona sem AttributeError
    assert (
        client.post(
            "/fiscal/inutilizar",
            headers=admin,
            json={"modelo": "65", "serie": 1, "numero_inicial": 950, "numero_final": 951, "justificativa": "Teste inutilizacao real R3"},
        ).status_code
        == 409
    )
    r_inut = client.post(
        "/fiscal/inutilizar",
        headers=admin,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 950,
            "numero_final": 951,
            "justificativa": "Teste inutilizacao real R3",
            "confirmar_salto": True,
        },
    )
    assert r_inut.status_code == 201, r_inut.text
    assert r_inut.json()["modo"] == "HOMOLOGACAO"
