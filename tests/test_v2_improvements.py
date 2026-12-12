"""Testes automatizados das melhorias v2 do NortePDV:
Painel com gráficos, Clientes/Fiado, Produto Diverso, Mais Vendidos,
Configurações da Loja/Saúde Fiscal, Grupos Fiscais, Contador (ZIP/Inventário/Livro Caixa com saldo anterior),
NF-e Preview (IPI+frete-desc) + Planilha CSV, Validade financeira + ajuste de promoção, Estoque KPIs e PWA.
"""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta

from tests.conftest import login_headers


def test_store_settings_fiscal_health_and_groups(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")

    # Rota pública mínima (tela de login, sem CNPJ/faturamento) + /configuracoes/loja protegida por autenticação
    assert client.get("/configuracoes/loja").status_code == 401
    r_pub = client.get("/configuracoes/publico")
    assert r_pub.status_code == 200
    assert "nome_fantasia" in r_pub.json() and "cnpj" not in r_pub.json()
    r_auth_cfg = client.get("/configuracoes/loja", headers=contador)
    assert r_auth_cfg.status_code == 200
    assert r_auth_cfg.json()["regime_tributario"] == "SIMPLES"

    # Gerente altera apenas regras operacionais da loja (A Loja); tentar alterar Empresa/Fiscal deve falhar com 403
    assert client.put("/configuracoes/loja", headers=gerente, json={"nome_fantasia": "Bloqueado"}).status_code == 403
    r_upd_loja = client.put(
        "/configuracoes/loja",
        headers=gerente,
        json={
            "margem_padrao_pct": 40.0,
            "dias_aviso_validade": 20,
            "emitir_nfce_ao_cobrar": True,
        },
    )
    assert r_upd_loja.status_code == 200, r_upd_loja.text
    assert r_upd_loja.json()["margem_padrao_pct"] == 40.0
    assert r_upd_loja.json()["emitir_nfce_ao_cobrar"] is True

    # Contador altera dados de Empresa e Fiscal; tentar alterar regra operacional da loja deve falhar com 403
    assert client.put("/configuracoes/loja", headers=contador, json={"margem_padrao_pct": 50.0}).status_code == 403
    r_upd_fiscal = client.put(
        "/configuracoes/loja",
        headers=contador,
        json={"nome_fantasia": "Supermercado Norte Teste"},
    )
    assert r_upd_fiscal.status_code == 200, r_upd_fiscal.text
    assert r_upd_fiscal.json()["nome_fantasia"] == "Supermercado Norte Teste"

    # Checklist de saúde fiscal e teste SEFAZ (Contador / Admin)
    r_health = client.get("/configuracoes/saude-fiscal", headers=contador)
    assert r_health.status_code == 200
    assert len(r_health.json()["itens"]) >= 5
    r_sefaz = client.post("/configuracoes/testar-sefaz", headers=contador)
    assert r_sefaz.status_code == 200
    assert r_sefaz.json()["ok"] is True

    # Grupos fiscais + presets por ramo + vínculo em massa (Contador / Admin)
    r_grps = client.get("/tributacao/grupos", headers=contador)
    assert r_grps.status_code == 200
    assert r_grps.json()["total_grupos"] >= 4

    r_preset = client.post("/tributacao/grupos/modelos-ramo", headers=contador, json={"ramo": "PADARIA"})
    assert r_preset.status_code == 200
    assert r_preset.json()["criados"] >= 1

    # Cadastra produto sem grupo (gerente) e aplica grupo em massa (contador)
    p = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Refrigerante Cola 2L", "custo_atual": 5.0, "preco_venda": 8.5, "estoque_atual": 10},
    ).json()
    bebida_grp = next(g for g in r_grps.json()["grupos"] if g["monofasico"])
    r_bulk = client.post(
        "/tributacao/grupos/aplicar-em-massa",
        headers=contador,
        json={"fiscal_group_id": bebida_grp["id"], "somente_sem_grupo": True},
    )
    assert r_bulk.status_code == 200
    assert r_bulk.json()["produtos_atualizados"] == 1
    assert client.get(f"/produtos/{p['id']}", headers=contador).json()["fiscal_group_id"] == bebida_grp["id"]


def test_customers_fiado_blocked_diverso_bestsellers_dashboard_and_livro_caixa_saldo_anterior(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    # 1. Cadastra cliente (com CPF válido) e produto
    cust_resp = client.post(
        "/clientes",
        headers=gerente,
        json={"nome": "Maria Silva", "cpf_cnpj": "529.982.247-25", "telefone": "(11) 99999-0000"},
    )
    assert cust_resp.status_code == 201, cust_resp.text
    cust = cust_resp.json()
    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Cafe Torrado 500g", "ean": "7891112223334", "custo_atual": 12.0, "preco_venda": 20.0, "estoque_atual": 15, "estoque_minimo": 5},
    ).json()

    # 2. Abre caixa e confirma que pagamento FIADO é rejeitado com HTTP 400
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 50.0})
    blocked_fiado = client.post(
        "/venda",
        headers=gerente,
        json={
            "customer_id": cust["id"],
            "itens": [{"produto_id": prod["id"], "quantidade": 1}],
            "pagamentos": [{"forma": "FIADO", "valor": 20.0}],
        },
    )
    assert blocked_fiado.status_code in (400, 422)

    # 3. Faz venda com item normal + Produto Diverso (avulso) + pagamento dividido (PIX + DINHEIRO)
    sale_r = client.post(
        "/venda",
        headers=gerente,
        json={
            "customer_id": cust["id"],
            "itens": [
                {"produto_id": prod["id"], "quantidade": 2},
                {"produto_id": None, "descricao_avulsa": "Saco de Gelo 5kg", "quantidade": 1, "preco_unitario": 10.0},
            ],
            "pagamentos": [
                {"forma": "PIX", "valor": 20.0},
                {"forma": "DINHEIRO", "valor": 30.0},
            ],
        },
    )
    assert sale_r.status_code == 201, sale_r.text
    sale = sale_r.json()
    assert sale["total"] == 50.0
    assert sale["customer_id"] == cust["id"]
    assert any(it["produto_nome"] == "Saco de Gelo 5kg" for it in sale["itens"])

    # Verifica que __DIVERSO__ não vaza na listagem normal de produtos
    prods_list = client.get("/produtos", headers=gerente).json()
    assert all(p["codigo_interno"] != "__DIVERSO__" for p in prods_list)

    # Mais vendidos inclui o Café
    best = client.get("/caixa/mais-vendidos", headers=gerente).json()
    assert any(b["id"] == prod["id"] for b in best)

    # 4. Verifica resumo e histórico de compras do cliente (sem rotas de fiado)
    resumo = client.get("/clientes/resumo", headers=gerente).json()
    assert resumo["total_cadastrados"] == 1
    assert resumo["com_documento"] == 1

    hist = client.get(f"/clientes/{cust['id']}/compras", headers=gerente).json()
    assert hist["total_compras"] == 1
    assert hist["total_gasto"] == 50.0

    # 5. Livro Caixa (Contador/Admin): hoje deve conter VENDA (R$ 50); amanhã deve transportar saldo_anterior = 50.0
    contador = login_headers(client, "contador", "contador123")
    hoje = date.today()
    lc_today = client.get(
        f"/financeiro/livro-caixa?data_inicio={hoje.isoformat()}&data_fim={hoje.isoformat()}",
        headers=contador,
    ).json()
    assert lc_today["saldo_anterior"] == 0.0
    assert lc_today["total_entradas"] == 50.0

    amanha = hoje + timedelta(days=1)
    lc_tomorrow = client.get(
        f"/financeiro/livro-caixa?data_inicio={amanha.isoformat()}&data_fim={amanha.isoformat()}",
        headers=contador,
    ).json()
    assert lc_tomorrow["saldo_anterior"] == 50.0
    assert lc_tomorrow["saldo_final"] == 50.0

    # 6. Painel Gerencial com gráficos, KPI de estoque e Busca Global (Ctrl+K)
    painel = client.get("/painel?periodo=30d", headers=gerente).json()
    assert painel["kpis"]["faturado"] == 50.0
    assert painel["kpis"]["vendas"] == 1
    assert painel["kpis"]["valor_estoque_venda"] > 0
    assert "fiado_a_receber" not in painel["kpis"]
    assert len(painel["faturamento_por_dia"]) == 30
    assert len(painel["movimento_por_hora"]) == 17

    bg = client.get("/busca-global?q=Maria", headers=gerente).json()
    assert any(c["id"] == cust["id"] for c in bg["clientes"])


def test_accountant_zip_inventory_nfe_preview_csv_and_expiry_financials(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    # 1. Entrada por Planilha CSV (download modelo + importação)
    tpl = client.get("/nfe/modelo-planilha")
    assert tpl.status_code == 200
    assert "custo_unitario" in tpl.text

    csv_data = (
        "codigo;ean;nome;ncm;unidade;quantidade;custo_unitario;preco_venda;categoria;validade;lote\n"
        f"SUC-01;7890009998881;Suco Uva 1L;20096900;UN;10;5.00;9.00;Bebidas;{(date.today() + timedelta(days=3)).isoformat()};L-UVA1\n"
    )
    r_csv = client.post("/nfe/importar-planilha", headers=gerente, json={"csv_content": csv_data})
    assert r_csv.status_code == 201, r_csv.text
    assert r_csv.json()["criados"] == 1
    prod_id = r_csv.json()["itens"][0]["produto_id"]

    # 2. NF-e Preview com IPI + Frete e alerta de prejuízo + Confirmação com override de preço
    xml_nfe = """<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe><infNFe Id="NFe35261211222333000181550010000077771000000001" versao="4.00">
    <ide><nNF>7777</nNF><serie>1</serie><dhEmi>2026-12-10T09:00:00-03:00</dhEmi></ide>
    <emit><CNPJ>11222333000181</CNPJ><xNome>ATACADO NORTE LTDA</xNome></emit>
    <det nItem="1"><prod><cProd>SUC-FORN</cProd><cEAN>7890009998881</cEAN><xProd>Suco Uva 1L</xProd><NCM>20096900</NCM><CFOP>5102</CFOP><uCom>UN</uCom><qCom>10</qCom><vUnCom>8.50</vUnCom><vProd>85.00</vProd><vFrete>10.00</vFrete></prod><imposto><IPI><IPITrib><vIPI>5.00</vIPI></IPITrib></IPI></imposto></det>
    <total><ICMSTot><vNF>100.00</vNF></ICMSTot></total>
  </infNFe></NFe>
</nfeProc>"""

    r_prev = client.post("/nfe/preview", headers=gerente, json={"xml_content": xml_nfe})
    assert r_prev.status_code == 200, r_prev.text
    prev = r_prev.json()
    # Custo real = (85 + 10 frete + 5 IPI) / 10 = R$ 10,00 -> maior que preco_venda atual (R$ 9,00) => alerta de prejuízo!
    assert prev["itens"][0]["custo_real_unitario"] == 10.0
    assert prev["itens"][0]["alerta_prejuizo"] is True
    assert prev["alertas_prejuizo"] == 1

    r_conf = client.post(
        "/nfe/confirmar",
        headers=gerente,
        json={"xml_content": xml_nfe, "overrides": {"SUC-FORN": {"preco_venda": 13.90}}},
    )
    assert r_conf.status_code == 201, r_conf.text
    p_after = client.get(f"/produtos/{prod_id}", headers=gerente).json()
    assert p_after["preco_venda"] == 13.90
    assert p_after["estoque_atual"] == 20.0

    # 3. Estoque KPIs (valor total a venda e a custo)
    r_est = client.get("/produtos/resumo-estoque", headers=gerente)
    assert r_est.status_code == 200
    assert r_est.json()["kpis"]["valor_total_venda"] > 0
    assert r_est.json()["kpis"]["valor_total_custo"] > 0

    # 4. Validade financeira + ajuste manual de preço promocional
    r_val = client.get("/validade/resumo?janela_dias=7", headers=gerente)
    assert r_val.status_code == 200
    val_data = r_val.json()
    assert val_data["kpis"]["lotes_a_vencer"] == 1
    assert val_data["kpis"]["dinheiro_em_risco"] == 50.0  # 10 * R$ 5,00
    batch_id = val_data["lotes"][0]["batch_id"]

    r_promo = client.post(f"/validade/lotes/{batch_id}/promocao", headers=gerente, json={"preco_promocional": 6.50})
    assert r_promo.status_code == 200
    assert r_promo.json()["preco_promocional"] == 6.50

    # 5. Emite 1 NFC-e simulada e baixa Pacote ZIP do Contador + Livro de Inventário (JSON/PDF/CSV) + Livro Caixa PDF/CSV
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    sale = client.post(
        "/venda",
        headers=gerente,
        json={"itens": [{"produto_id": prod_id, "quantidade": 1}], "pagamentos": [{"forma": "PIX", "valor": 6.50}]},
    ).json()
    client.post("/fiscal/emitir", headers=gerente, json={"sale_id": sale["id"], "modelo": "65"})

    contador = login_headers(client, "contador", "contador123")
    hoje = date.today()
    r_zip = client.get(f"/contador/pacote-zip?ano={hoje.year}&mes={hoje.month}", headers=contador)
    assert r_zip.status_code == 200
    assert r_zip.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
        names = zf.namelist()
        assert any(n.endswith(".xml") for n in names)
        assert any("resumo_notas" in n for n in names)

    r_inv = client.get(f"/contador/inventario?data_corte={hoje.isoformat()}", headers=contador)
    assert r_inv.status_code == 200
    assert r_inv.json()["produtos_com_estoque"] >= 1
    assert client.get(f"/contador/inventario/pdf?data_corte={hoje.isoformat()}", headers=contador).status_code == 200
    assert client.get(f"/contador/inventario/csv?data_corte={hoje.isoformat()}", headers=contador).status_code == 200
    assert client.get("/contador/livro-caixa/pdf", headers=contador).status_code == 200
    assert client.get("/contador/livro-caixa/csv", headers=contador).status_code == 200

    # 6. Pendentes de inutilização e PWA manifest/sw
    assert client.get("/fiscal/pendentes-inutilizacao", headers=gerente).status_code == 200
    assert client.get("/static/manifest.json").status_code == 200
    assert client.get("/static/sw.js").status_code == 200


def test_operador_balcao_only_and_gestao_restricted_to_gerente_admin(test_env):
    """Testa matriz completa de permissões dos 4 perfis: ADMIN, GERENTE, CONTADOR e OPERADOR."""
    client = test_env["client"]
    operador = login_headers(client, "operador", "operador123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    admin = login_headers(client, "admin", "admin123")

    # Setup pelo gerente: produto e cliente
    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Agua Mineral 500ml", "ean": "7899998887776", "custo_atual": 1.2, "preco_venda": 3.0, "estoque_atual": 20},
    ).json()
    cust = client.post(
        "/clientes",
        headers=gerente,
        json={"nome": "Carlos Balcao", "telefone": "(11) 98888-7777", "limite_credito": 100.0},
    ).json()

    # Grupos de rotas GET por perfil
    operacao_gets = [
        "/painel?periodo=30d",
        "/caixa/painel-caixas",
        "/clientes/resumo",
        f"/clientes/{cust['id']}/compras",
        "/produtos/resumo-estoque",
        "/produtos/estoque-baixo",
        f"/produtos/{prod['id']}/lotes",
        f"/produtos/{prod['id']}/kardex",
        "/validade/resumo",
        "/validade/alertas",
    ]
    notas_entrada_gets = [
        "/fiscal/documentos",
        "/fiscal/pendentes-inutilizacao",
        "/nfe/importadas",
        "/nfe/mapeamentos",
    ]
    contabil_fiscal_gets = [
        "/financeiro/fornecedores",
        "/financeiro/despesas",
        "/financeiro/contas-pagar",
        "/financeiro/dre",
        "/financeiro/livro-caixa",
        "/financeiro/funcionarios",
        "/tributacao/grupos",
        "/tributacao/apuracao-mensal",
        f"/tributacao/simular-produto/{prod['id']}",
        "/configuracoes/saude-fiscal",
        "/contador/inventario",
        "/contador/cruzamento-fiscal",
        "/contador/fechamentos",
    ]
    admin_only_gets = ["/auth/usuarios", "/auditoria"]

    all_gestao_gets = operacao_gets + notas_entrada_gets + contabil_fiscal_gets + admin_only_gets + ["/busca-global?q=agua"]

    # 1. ADMIN acessa 100% de todas as rotas
    for path in all_gestao_gets:
        assert client.get(path, headers=admin).status_code == 200, f"ADMIN falhou em GET {path}"

    # 2. OPERADOR recebe 403 em TODAS as rotas de Gestão
    for path in all_gestao_gets:
        r_op = client.get(path, headers=operador)
        assert r_op.status_code == 403, f"OPERADOR deveria receber 403 em GET {path}, recebeu {r_op.status_code}"

    # 3. GERENTE acessa Operação + Notas/Entrada + busca-global, mas recebe 403 em Financeiro/DRE, Tributação, Contador, Empresa/Fiscal e Usuários
    for path in operacao_gets + notas_entrada_gets + ["/busca-global?q=agua"]:
        assert client.get(path, headers=gerente).status_code == 200, f"GERENTE falhou em GET {path}"
    for path in contabil_fiscal_gets + admin_only_gets:
        r_ger = client.get(path, headers=gerente)
        assert r_ger.status_code == 403, f"GERENTE deveria receber 403 em GET {path}, recebeu {r_ger.status_code}"

    # Painel do GERENTE não vaza DRE nem RBT12
    painel_ger = client.get("/painel?periodo=30d", headers=gerente).json()
    assert painel_ger["dre_mes"] is None
    assert painel_ger["rbt12"] is None
    assert painel_ger["projecao_mes"]["lucro_liquido_dre_atual"] is None

    # 4. CONTADOR acessa Fiscal & Compras (Notas, Entrada, Financeiro/DRE, Tributação, Contador) + Empresa e Fiscal, e recebe 403 em Operação, Balcão, Auditoria, Backup e Usuários
    for path in notas_entrada_gets + contabil_fiscal_gets + ["/busca-global?q=agua"]:
        assert client.get(path, headers=contador).status_code == 200, f"CONTADOR falhou em GET {path}"
    for path in operacao_gets + admin_only_gets:
        r_cnt = client.get(path, headers=contador)
        assert r_cnt.status_code == 403, f"CONTADOR deveria receber 403 em GET {path}, recebeu {r_cnt.status_code}"

    # CONTADOR bloqueado no Balcão, Caixa, Clientes, Produtos (escrita) e Backup
    assert client.post("/caixa/abrir", headers=contador, json={"valor_inicial": 50.0}).status_code == 403
    assert client.get("/caixa/sessao-atual", headers=contador).status_code == 403
    assert client.get("/caixa/mais-vendidos", headers=contador).status_code == 403
    assert client.get("/clientes?filtro=ativos", headers=contador).status_code == 403
    assert client.post("/clientes", headers=contador, json={"nome": "Bloqueado"}).status_code == 403
    assert client.post("/produtos", headers=contador, json={"nome": "Bloqueado", "custo_atual": 1, "preco_venda": 2}).status_code == 403
    assert client.post("/backup", headers=contador).status_code == 403

    # POSTs de Gestão bloqueados para OPERADOR e GERENTE (contábil/fiscal)
    assert client.post("/clientes", headers=operador, json={"nome": "Bloqueado"}).status_code == 403
    assert client.post("/validade/verificar", headers=operador).status_code == 403
    assert client.post("/configuracoes/testar-sefaz", headers=operador).status_code == 403
    assert client.post("/configuracoes/testar-sefaz", headers=gerente).status_code == 403
    assert (
        client.post(
            "/impostos/comparar",
            headers=operador,
            json={"receita_mes": 10000.0, "faturamento_12m": 120000.0},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/impostos/comparar",
            headers=gerente,
            json={"receita_mes": 10000.0, "faturamento_12m": 120000.0},
        ).status_code
        == 403
    )
    assert client.put("/configuracoes/loja", headers=operador, json={"nome_fantasia": "Hack"}).status_code == 403

    # 5. Fluxo completo do Balcão continua 100% funcional para OPERADOR
    assert client.get("/configuracoes/publico").status_code == 200
    assert client.get("/configuracoes/loja", headers=operador).status_code == 200
    assert client.get("/produtos", headers=operador).status_code == 200
    assert client.get("/caixa/consulta-preco?q=Agua", headers=operador).status_code == 200
    assert client.get("/caixa/mais-vendidos", headers=operador).status_code == 200
    # Operador não pode baixar base completa de clientes sem filtro; busca pontual funciona com dados mínimos
    # Operador não pode baixar base completa de clientes/CPFs sem termo de busca (retorna vazio)
    r_op_cli_empty = client.get("/clientes?filtro=ativos", headers=operador)
    assert r_op_cli_empty.status_code == 200
    assert r_op_cli_empty.json() == []
    # Busca específica funciona, retornando apenas nome/id e CPF mascarado
    r_op_cli_search = client.get("/clientes?q=Carlos", headers=operador)
    assert r_op_cli_search.status_code == 200
    assert len(r_op_cli_search.json()) == 1
    assert client.get("/clientes?q=Carlos", headers=operador).status_code == 200
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 50.0}).status_code == 201

    r_sale = client.post(
        "/venda",
        headers=operador,
        json={
            "customer_id": cust["id"],
            "itens": [{"produto_id": prod["id"], "quantidade": 2}],
            "pagamentos": [{"forma": "PIX", "valor": 6.0}],
        },
    )
    assert r_sale.status_code == 201, r_sale.text
    # Relatório do dia é restrito à gestão para preservar o fechamento cego do operador
    assert client.get("/caixa/relatorio-dia", headers=operador).status_code == 403
    assert client.get("/caixa/relatorio-dia", headers=gerente).status_code == 200
    assert client.post("/caixa/fechar", headers=operador, json={"valor_contado": 50.0}).status_code == 200
