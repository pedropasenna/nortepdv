"""Testes de regressão cobrindo todos os achados da Auditoria NortePDV — Reteste Dezembro 2026."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, timedelta

from tests.conftest import login_headers


def test_retest_blind_close_manager_pin_and_unpredictable_badge(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")

    # 1. Cartão previsível é bloqueado; geração automática cria código NP-... aleatório + PIN 4-6 dígitos
    users = client.get("/auth/usuarios", headers=admin).json()
    ger_id = next(u["id"] for u in users if u["username"] == "gerente")

    r_triv = client.put(
        f"/auth/usuarios/{ger_id}/cartao-gerente",
        headers=admin,
        json={"card_code": "123456"},
    )
    assert r_triv.status_code == 400

    r_gen = client.put(
        f"/auth/usuarios/{ger_id}/cartao-gerente",
        headers=admin,
        json={"gerar_automatico": True, "manager_pin": "2580"},
    )
    assert r_gen.status_code == 200, r_gen.text
    gen_data = r_gen.json()
    assert gen_data["codigo_gerado"].startswith("NP-")
    assert len(gen_data["codigo_gerado"]) >= 15
    assert gen_data["user"]["tem_pin_gerente"] is True
    badge_code = gen_data["codigo_gerado"]

    # Autorização via crachá exige o PIN configurado
    r_nopin = client.post("/auth/autorizar-gerente", headers=operador, json={"manager_card_code": badge_code})
    assert r_nopin.status_code == 403
    r_badpin = client.post("/auth/autorizar-gerente", headers=operador, json={"manager_card_code": badge_code, "manager_pin": "0000"})
    assert r_badpin.status_code == 403
    r_okpin = client.post("/auth/autorizar-gerente", headers=operador, json={"manager_card_code": badge_code, "manager_pin": "2580"})
    assert r_okpin.status_code == 200, r_okpin.text

    # 2. Fechamento cego com divergência > R$ 50: 1ª tentativa 409, 2ª sem gerente 403, com crachá+PIN 200
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 100.0}).status_code == 201
    r1 = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 10.0})
    assert r1.status_code == 409
    r2 = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 10.0, "confirmar_diferenca": True})
    assert r2.status_code == 403
    assert "valor_esperado" not in r2.text and "90.0" not in r2.text

    r3 = client.post(
        "/caixa/fechar",
        headers=operador,
        json={
            "valor_contado": 10.0,
            "confirmar_diferenca": True,
            "manager_card_code": badge_code,
            "manager_pin": "2580",
        },
    )
    assert r3.status_code == 200, r3.text
    body = r3.json()
    assert body["fechamento_cego"] is True
    assert body["valor_esperado"] is None
    assert body["diferenca"] is None


def test_retest_fiscal_groups_cesta_higiene_contador_edit_and_xml_fields(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    contador = login_headers(client, "contador", "contador123")
    gerente = login_headers(client, "gerente", "gerente123")

    # 1. Grupos fiscais: Higiene fora Anexo VIII vs Higiene Essencial (Anexo VIII) e Cesta Básica CSOSN 102
    groups_resp = client.get("/tributacao/grupos", headers=admin).json()
    groups = groups_resp["grupos"] if isinstance(groups_resp, dict) else groups_resp
    g_hig_fora = next(g for g in groups if "fora anexo viii" in g["nome"].lower())
    g_hig_anexo = next(g for g in groups if "higiene essencial" in g["nome"].lower())
    g_cesta = next(g for g in groups if g["aliquota_zero_pis_cofins"])
    assert g_hig_fora["ibs_cbs_beneficio"] == "PADRAO"
    assert g_hig_anexo["ibs_cbs_beneficio"] == "REDUCAO_60"
    assert g_cesta["csosn_cst"] == "102"

    # Produto ST sem CEST: aparece em ?sem_cest=true e Contador corrige via PUT /produtos/{id}/fiscal
    p_des = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Desodorante Reteste",
            "custo_atual": 8.0,
            "preco_venda": 15.0,
            "estoque_atual": 10,
            "ncm": "33072010",
            "fiscal_group_id": g_hig_fora["id"],
        },
    ).json()

    sem_cest = client.get("/produtos?sem_cest=true", headers=contador)
    assert sem_cest.status_code == 200
    assert any(p["id"] == p_des["id"] for p in sem_cest.json())

    # Contador NÃO pode alterar preço via PUT /produtos/{id} (403), mas PODE corrigir CEST/NCM/grupo em /fiscal
    assert client.put(f"/produtos/{p_des['id']}", headers=contador, json={"preco_venda": 99.0}).status_code == 403
    r_fisc = client.put(
        f"/produtos/{p_des['id']}/fiscal",
        headers=contador,
        json={"ncm": "33072010", "cest": "2002800", "origem": "0", "fiscal_group_id": g_hig_fora["id"]},
    )
    assert r_fisc.status_code == 200, r_fisc.text
    assert r_fisc.json()["cest"] == "2002800"

    # Simulador R$ 100 por produto respeita NCM para IBS/CBS: 33072010 = PADRAO (fora Anexo VIII), 34011190 = REDUCAO_60
    sim_des = client.get(f"/tributacao/simular-produto/{p_des['id']}", headers=admin).json()
    assert sim_des["campos"]["ibs_cbs_beneficio"] == "PADRAO"
    assert sim_des["sugestao_ncm"]["ibs_cbs_beneficio"] == "PADRAO"

    p_sab = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Sabonete Reteste",
            "custo_atual": 2.0,
            "preco_venda": 4.0,
            "estoque_atual": 10,
            "ncm": "34011190",
            "cest": "2003400",
            "fiscal_group_id": g_hig_anexo["id"],
        },
    ).json()
    sim_sab = client.get(f"/tributacao/simular-produto/{p_sab['id']}", headers=admin).json()
    assert sim_sab["campos"]["ibs_cbs_beneficio"] == "REDUCAO_60"
    assert sim_sab["sugestao_ncm"]["ibs_cbs_beneficio"] == "REDUCAO_60"

    # 2. Emissão NFC-e XML completo (<enderEmit>, <IE>, <vTotTrib>, <infNFeSupl><qrCode>) + cancelar NFC-e cancela venda
    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 50.0})
    sale = client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [
                {"produto_id": p_des["id"], "quantidade": 2},
                {"descricao_avulsa": "Item Avulso Fiscal", "preco_unitario": 10.0, "quantidade": 1, "ncm_avulso": "19059090"},
            ],
            "pagamentos": [{"forma": "PIX", "valor": 40.0}],
        },
    )
    assert sale.status_code == 201, sale.text
    sale_data = sale.json()
    nf = client.post("/fiscal/emitir", headers=gerente, json={"sale_id": sale_data["id"], "modelo": "65"})
    assert nf.status_code == 201, nf.text
    nf_id = nf.json()["id"]

    xml_resp = client.get(f"/fiscal/documentos/{nf_id}/xml", headers=contador)
    assert xml_resp.status_code == 200
    xml_text = xml_resp.text
    root = ET.fromstring(xml_text)
    ns = {"nfe": "http://www.portalfiscal.inf.br/nfe"}
    assert root.find(".//nfe:enderEmit", ns) is not None
    assert root.find(".//nfe:emit/nfe:IE", ns) is not None
    assert root.find(".//nfe:ICMSTot/nfe:vTotTrib", ns) is not None
    assert root.find(".//nfe:infNFeSupl/nfe:qrCode", ns) is not None
    assert root.find(".//nfe:infNFeSupl/nfe:urlChave", ns) is not None

    # Contador cancela NFC-e (cancelar_venda=True default) -> venda é cancelada e estoque estornado
    canc_nf = client.post(
        "/fiscal/cancelar",
        headers=contador,
        json={"fiscal_id": nf_id, "justificativa": "Cancelamento completo NFC-e e venda pelo contador"},
    )
    assert canc_nf.status_code == 200, canc_nf.text
    p_after = client.get(f"/produtos/{p_des['id']}", headers=gerente).json()
    assert p_after["estoque_atual"] == 10.0

    # 3. Inutilização com salto não desloca _next_number para 5001
    inut = client.post(
        "/fiscal/inutilizar",
        headers=contador,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 5000,
            "numero_final": 5000,
            "justificativa": "Teste salto isolado que nao pode deslocar sequencia",
            "confirmar_salto": True,
        },
    )
    assert inut.status_code == 201, inut.text
    sale2 = client.post(
        "/venda",
        headers=gerente,
        json={"itens": [{"produto_id": p_sab["id"], "quantidade": 1}], "pagamentos": [{"forma": "PIX", "valor": 4.0}]},
    ).json()
    nf2 = client.post("/fiscal/emitir", headers=gerente, json={"sale_id": sale2["id"], "modelo": "65"})
    assert nf2.status_code == 201, nf2.text
    assert nf2.json()["numero"] < 5000


def test_retest_price_guard_cost_lock_scale_stock_promo_stop_tema69_and_csv_dimp(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    operador = login_headers(client, "operador", "operador123")
    hoje = date.today()

    # 1. Preço abaixo do custo exige confirmação + motivo; custo médio travado para gerente; alteração de preço auditada
    prod = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Queijo Reteste KG",
            "custo_atual": 30.0,
            "preco_venda": 45.0,
            "unidade": "KG",
            "vendido_por_peso": True,
            "codigo_balanca": "00099",
            "estoque_atual": 1.0,
            "data_validade_inicial": (hoje + timedelta(days=5)).isoformat(),
            "codigo_lote_inicial": "L-QR-01",
        },
    ).json()

    # Gerente tenta baixar preço abaixo do custo sem confirmar -> 400
    assert client.put(f"/produtos/{prod['id']}", headers=gerente, json={"preco_venda": 25.0}).status_code == 400
    # Gerente tenta alterar custo_atual manualmente -> 400 ou 403
    assert client.put(f"/produtos/{prod['id']}", headers=gerente, json={"custo_atual": 10.0}).status_code in (400, 403)
    # Com confirmação e motivo -> 200 e gera ALTERACAO_PRECO na Auditoria
    ok_low = client.put(
        f"/produtos/{prod['id']}",
        headers=gerente,
        json={
            "preco_venda": 28.0,
            "confirmar_abaixo_custo": True,
            "motivo_preco": "Queima de estoque semanal autorizada",
        },
    )
    assert ok_low.status_code == 200, ok_low.text
    logs = client.get("/auditoria?acao=ALTERACAO_PRECO", headers=admin).json()
    assert any(l["acao"] == "ALTERACAO_PRECO" for l in logs)

    # 2. Etiqueta de balança acima do estoque disponível (estoque 1.0 kg; etiqueta de 2.5 kg -> 400)
    # 2 + 00099 + 0 + 02500 -> calcule DV EAN-13 mod 10
    base12 = "200099002500"
    digits = [int(ch) for ch in base12]
    dv = (10 - (sum(digits[0::2]) + 3 * sum(digits[1::2])) % 10) % 10
    ean_over = f"{base12}{dv}"
    r_over = client.get(f"/caixa/ler-etiqueta?codigo={ean_over}", headers=operador)
    assert r_over.status_code == 400
    assert "estoque" in r_over.json()["detail"].lower()

    # 3. Encerrar promoção em lote via DELETE /validade/lotes/{id}/promocao
    lotes = client.get(f"/produtos/{prod['id']}/lotes", headers=gerente).json()
    lot_id = lotes[0]["id"]
    assert client.post(f"/validade/lotes/{lot_id}/promocao", headers=gerente, json={"preco_promocional": 24.0}).status_code == 200
    r_stop = client.delete(f"/validade/lotes/{lot_id}/promocao", headers=gerente)
    assert r_stop.status_code == 200
    assert r_stop.json()["promocao_ativa"] is False

    # 4. Tema 69 STF no Lucro Presumido (base PIS/COFINS exclui ICMS destacado no comparativo)
    sim_pres = client.post(
        "/impostos/comparar",
        headers=contador,
        json={
            "receita_mes": 100000.0,
            "faturamento_12m": 1200000.0,
            "aliquota_icms_liquida_pct": 18.0,
            "pct_st": 0.0,
            "pct_monofasico_zero": 0.0,
        },
    )
    assert sim_pres.status_code == 200, sim_pres.text
    pres = next(r for r in sim_pres.json()["comparativo"] if r["regime"] == "LUCRO_PRESUMIDO")
    # PIS/COFINS cumulativo 3.65% sobre (100000 - 18000 = 82000) = 2993.00 (não 3650.00)
    pis_cofins_pres = round(pres["detalhamento"]["pis"] + pres["detalhamento"]["cofins"], 2)
    assert abs(pis_cofins_pres - 2993.0) < 1.0

    # 5. Conciliação externa CSV de extrato Cartão/PIX (DIMP)
    csv_body = f"data;meio;valor\n{hoje.isoformat()};PIX;250,00\n{hoje.isoformat()};CREDITO;150,00\n"
    r_ext = client.post(
        f"/contador/cruzamento-fiscal/extrato?ano={hoje.year}&mes={hoje.month}",
        headers=contador,
        json={"csv_content": csv_body},
    )
    assert r_ext.status_code == 200, r_ext.text
    ext_data = r_ext.json()
    assert ext_data["total_extrato_geral"] == 400.0
    assert ext_data["total_extrato_pix"] == 250.0
    assert ext_data["total_extrato_cartao"] == 150.0
    assert ext_data["status_conciliacao"] == "DIVERGENTE"

    # 6. /docs e /openapi.json fechados por padrão (PDV_ENABLE_DOCS=false)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_v6_redteam_r1_security_fiscal_and_edge_cases(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    operador = login_headers(client, "operador", "operador123")
    hoje = date.today()

    # 1. Anexo VIII LC 214/2025 fora de 3303-3307 (papel higiênico 48181000 e fraldas 96190000) + medicamentos 30049099 conservador
    c_papel = client.get("/tributacao/classificar-ncm?ncm=48181000", headers=contador)
    assert c_papel.status_code == 200
    assert c_papel.json()["ibs_cbs_beneficio"] == "REDUCAO_60"
    assert c_papel.json()["monofasico"] is False
    assert c_papel.json()["grupo_sugerido_chave"] == "HIGIENE_ESSENCIAL_TRIBUTADO"

    c_farma = client.get("/tributacao/classificar-ncm?ncm=30049099", headers=contador)
    assert c_farma.status_code == 200
    assert c_farma.json()["monofasico"] is False
    assert c_farma.json()["grupo_sugerido_chave"] == "REVENDA_COMUM"

    # 2. Simples Nacional: Cesta Básica NÃO deduz PIS/COFINS do DAS (SC COSIT 173/2017) e emite CST 49
    c_arroz = client.get("/tributacao/classificar-ncm?ncm=10063021", headers=contador).json()
    assert c_arroz["pis_cofins_cst"] == "49"
    p_arroz = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Arroz 5kg Simples", "ncm": "10063021", "custo_atual": 20.0, "preco_venda": 30.0, "estoque_atual": 10},
    ).json()
    p_normal = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Biscoito Comum", "ncm": "19053100", "custo_atual": 3.0, "preco_venda": 6.0, "estoque_atual": 10},
    ).json()
    sim_arroz = client.get(f"/tributacao/simular-produto/{p_arroz['id']}", headers=contador).json()
    sim_norm = client.get(f"/tributacao/simular-produto/{p_normal['id']}", headers=contador).json()
    assert sim_arroz["tributos_venda_100"]["das_estimado"] == sim_norm["tributos_venda_100"]["das_estimado"]

    # 3. Faixa de inutilização (10..15) bloqueia re-inutilização no meio da faixa e não gera falso positivo
    r_inut = client.post(
        "/fiscal/inutilizar",
        headers=contador,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 10,
            "numero_final": 15,
            "justificativa": "Faixa pulada por queda de energia no caixa",
            "confirmar_salto": True,
        },
    )
    assert r_inut.status_code in (200, 201), r_inut.text
    r_inut_dup = client.post(
        "/fiscal/inutilizar",
        headers=contador,
        json={
            "modelo": "65",
            "serie": 1,
            "numero_inicial": 12,
            "numero_final": 13,
            "justificativa": "Tentativa duplicada dentro da faixa inutilizada",
            "confirmar_salto": True,
        },
    )
    assert r_inut_dup.status_code == 409

    # 4. Etiqueta de balança prefixo 21 (por preço) casa PLU corretamente
    p_bal = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Presunto Fatiado",
            "custo_atual": 25.0,
            "preco_venda": 50.0,
            "unidade": "KG",
            "vendido_por_peso": True,
            "codigo_balanca": "42",
            "estoque_atual": 5.0,
        },
    ).json()
    # Prefixo 21 + PLU 00042 + valor 01250 (R$ 12,50 -> 0.250 kg) + DV mod 10
    base12 = "210004201250"
    digs = [int(c) for c in base12]
    dv = (10 - (sum(digs[0::2]) + 3 * sum(digs[1::2])) % 10) % 10
    r_scale21 = client.get(f"/caixa/ler-etiqueta?codigo={base12}{dv}", headers=operador)
    assert r_scale21.status_code == 200, r_scale21.text
    assert r_scale21.json()["produto_id"] == p_bal["id"]
    assert abs(r_scale21.json()["quantidade_kg"] - 0.25) < 0.002

    # 5. Operador pode listar grupos fiscais para Produto Diverso via /caixa/grupos-fiscais
    r_fg_op = client.get("/caixa/grupos-fiscais", headers=operador)
    assert r_fg_op.status_code == 200
    assert len(r_fg_op.json()["grupos"]) >= 1

    # 6. Fechamento cego sem oráculo: após 409 (recontagem_solicitada=True), mesmo enviando o valor exato sem gerente exige 403
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 100.0}).status_code == 201
    assert client.post("/caixa/fechar", headers=operador, json={"valor_contado": 10.0}).status_code == 409
    r_oracle = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 100.0, "confirmar_diferenca": True})
    assert r_oracle.status_code == 403

    # 7. Extrato CSV DIMP com delimitador excedente, data fora do mês, estorno negativo e formato US (1,234.56)
    other_month = (hoje.replace(day=1) - timedelta(days=5)).isoformat()
    csv_tricky = (
        f"data;meio;valor\n"
        f"{hoje.isoformat()};PIX;1,234.56;extra_col\n"
        f"{hoje.isoformat()};CREDITO;-34.56\n"
        f"{other_month};PIX;999,00\n"
    )
    r_csv = client.post(
        f"/contador/cruzamento-fiscal/extrato?ano={hoje.year}&mes={hoje.month}",
        headers=contador,
        json={"csv_content": csv_tricky},
    )
    assert r_csv.status_code == 200, r_csv.text
    jd = r_csv.json()
    assert abs(jd["total_extrato_pix"] - 1234.56) < 0.01
    assert abs(jd["total_estornos_extrato"] - 34.56) < 0.01
    assert jd["qtd_fora_competencia"] == 1


def test_v6_redteam_r2_all_fixes(test_env):
    """Regressão completa para todos os achados da Rodada 2 do Red Team (C1-R2..B4-R2)."""
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    operador = login_headers(client, "operador", "operador123")
    hoje = date.today()

    # [C1-R2 + A1-R3] Fechamento cego com confirmar_diferenca=True e token fictício NÃO permite oráculo
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 200.0}).status_code == 201
    r_probe1 = client.post(
        "/caixa/fechar",
        headers=operador,
        json={"valor_contado": 10.0, "confirmar_diferenca": True, "manager_auth_tokens": ["token-ficticio-probe"]},
    )
    assert r_probe1.status_code == 403
    # Mesmo acertando o valor exato na tentativa seguinte, recontagem_solicitada=True já trava e exige gerente
    r_probe2 = client.post("/caixa/fechar", headers=operador, json={"valor_contado": 200.0, "confirmar_diferenca": True})
    assert r_probe2.status_code == 403
    # Com gerente fecha normalmente
    r_close_ok = client.post(
        "/caixa/fechar",
        headers=operador,
        json={"valor_contado": 200.0, "confirmar_diferenca": True, "manager_username": "gerente", "manager_password": "gerente123"},
    )
    assert r_close_ok.status_code == 200, r_close_ok.text

    # [C2-R2] 5 NCMs Anexo VIII NÃO monofásicos mapeiam para grupo TRIBUTADO (não CST 04/CSOSN 500)
    r_sync = client.post("/tributacao/sincronizar-regime", headers=contador)
    assert r_sync.status_code == 200
    grps = client.get("/tributacao/grupos", headers=contador).json()["grupos"]
    grp_trib = next((g for g in grps if g.get("ibs_cbs_beneficio") == "REDUCAO_60" and not g.get("monofasico")), None)
    assert grp_trib is not None, grps
    assert grp_trib["st_recolhida"] is False
    assert grp_trib["pis_cofins_cst"] != "04"

    # [A1-R2] + [M3-R2] XML simulado no Simples (Cesta Básica -> CST 49 + ICMSSN102) e contingência tpEmis=9 na chave
    cesta_grp = next((g for g in grps if "cesta" in g["nome"].lower()), None)
    assert cesta_grp is not None
    assert cesta_grp["pis_cofins_cst"] == "49"
    p_cesta = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Feijão 1kg", "ncm": "07133319", "custo_atual": 5.0, "preco_venda": 9.0, "estoque_atual": 10, "fiscal_group_id": cesta_grp["id"]},
    ).json()
    assert client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 50.0}).status_code == 201
    sale = client.post(
        "/venda",
        headers=operador,
        json={"itens": [{"produto_id": p_cesta["id"], "quantidade": 1}], "pagamentos": [{"forma": "PIX", "valor": 9.0}]},
    ).json()
    nfce = client.post("/fiscal/emitir", headers=operador, json={"sale_id": sale["id"], "modelo": "65", "contingencia_offline": True})
    assert nfce.status_code == 201, nfce.text
    nfce_data = nfce.json()
    assert nfce_data["chave_acesso"][34] == "9", nfce_data["chave_acesso"]
    with open(nfce_data["xml_path"], "r", encoding="utf-8") as fh:
        xml_txt = fh.read()
    assert "<CST>49</CST>" in xml_txt
    assert "<CST>06</CST>" not in xml_txt
    assert "<ICMSSN400>" not in xml_txt
    assert "<ICMSSN102>" in xml_txt

    # [A2-R2] + [B3-R2] remover_cartao=True não devolve codigo_gerado e seed_default_users não recria crachá revogado
    users_list = client.get("/auth/usuarios", headers=admin).json()
    ger_id = next(u["id"] for u in users_list if u["username"] == "gerente")
    r_rm = client.put(
        f"/auth/usuarios/{ger_id}/cartao-gerente",
        headers=admin,
        json={"remover_cartao": True, "gerar_automatico": True},
    )
    assert r_rm.status_code == 200, r_rm.text
    assert r_rm.json()["operacao"] == "REMOVIDO"
    assert r_rm.json()["codigo_gerado"] is None
    from app.auth import seed_default_users
    from app.database import SessionLocal
    from app.models.user import User

    with SessionLocal() as db:
        seed_default_users(db)
        u_ger = db.query(User).filter(User.username == "gerente").first()
        assert u_ger.manager_card_hash is None

    # [A3-R2] + [M5-R2] PUT /produtos/{id} com null em NOT NULL / FK inválida / promo com preco_venda=0 não retorna 500
    assert client.put(f"/produtos/{p_cesta['id']}", headers=gerente, json={"preco_venda": None}).status_code in (400, 422)
    assert client.put(f"/produtos/{p_cesta['id']}", headers=gerente, json={"nome": None}).status_code in (400, 422)
    assert client.put(f"/produtos/{p_cesta['id']}", headers=gerente, json={"fiscal_group_id": 999999}).status_code == 404
    r_zero_promo = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Zero Promo", "custo_atual": 0.0, "preco_venda": 0.0, "preco_promocional": 5.0},
    )
    assert r_zero_promo.status_code == 422

    # [A4-R2] CSV planilha com coluna extra, JSON inválido no /nfe/preview e FK inválida em /nfe/mapeamentos não retornam 500
    r_csv_plan = client.post(
        "/nfe/importar-planilha",
        headers={**gerente, "Content-Type": "text/csv"},
        content="nome;quantidade;custo_unitario;preco_venda\nItem Extra CSV;2;5,00;10,00;coluna_sobrando\n".encode("utf-8"),
    )
    assert r_csv_plan.status_code in (200, 201), r_csv_plan.text
    assert client.post("/nfe/preview", headers={**gerente, "Content-Type": "application/json"}, content=b"[1, 2]").status_code == 400
    assert client.post("/nfe/preview", headers={**gerente, "Content-Type": "application/json"}, content=b"{invalid").status_code == 400
    assert client.post(
        "/nfe/mapeamentos",
        headers=gerente,
        json={"fornecedor_cnpj": "11222333000181", "codigo_fornecedor": "X1", "produto_id": 999999},
    ).status_code == 404

    # [M5-R2] Etiqueta balança prefixo 21 com produto preco=0 retorna 400 (não cai em PESO)
    p_zero = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Peso Sem Preco", "custo_atual": 0.0, "preco_venda": 0.0, "unidade": "KG", "vendido_por_peso": True, "codigo_balanca": "77", "estoque_atual": 5.0},
    ).json()
    b12 = "210007701000"
    dg = [int(c) for c in b12]
    dv = (10 - (sum(dg[0::2]) + 3 * sum(dg[1::2])) % 10) % 10
    assert client.get(f"/caixa/ler-etiqueta?codigo={b12}{dv}", headers=operador).status_code == 400

    # [M4-R2] Busca global retorna produtos para CONTADOR
    r_bg = client.get("/busca-global?q=Feij", headers=contador)
    assert r_bg.status_code == 200
    assert any(x["id"] == p_cesta["id"] for x in r_bg.json()["produtos"])

    # [B4-R2] Estorno negativo em PIX/Cartão abate dos subtotais fechando soma = liquido
    csv_est = f"data;meio;valor\n{hoje.isoformat()};PIX;200,00\n{hoje.isoformat()};PIX;-50,00\n{hoje.isoformat()};CREDITO;100,00\n"
    r_est = client.post(
        f"/contador/cruzamento-fiscal/extrato?ano={hoje.year}&mes={hoje.month}",
        headers=contador,
        json={"csv_content": csv_est},
    )
    assert r_est.status_code == 200, r_est.text
    je = r_est.json()
    assert abs(je["total_extrato_pix"] - 150.0) < 0.01
    assert abs(je["total_extrato_cartao"] - 100.0) < 0.01
    assert abs((je["total_extrato_pix"] + je["total_extrato_cartao"]) - je["total_extrato_liquido"]) < 0.01

    # [M1-R3 + M2-R3] NOT NULL (origem, StoreSettings, FiscalGroup) e FK inexistente no Financeiro nunca retornam 500
    assert client.put(f"/produtos/{p_cesta['id']}", headers=gerente, json={"origem": None}).status_code == 422
    assert client.put(f"/produtos/{p_cesta['id']}/fiscal", headers=contador, json={"origem": None}).status_code == 422
    assert client.put("/configuracoes/loja", headers=admin, json={"nome_fantasia": None}).status_code == 422
    assert client.put(f"/tributacao/grupos/{grp_trib['id']}", headers=contador, json={"nome": None}).status_code == 422
    assert client.post(
        "/financeiro/despesas",
        headers=admin,
        json={"descricao": "Teste FK", "categoria": "Outros", "valor": 10.0, "data_vencimento": hoje.isoformat(), "fornecedor_id": 999999},
    ).status_code == 404
    assert client.post(
        "/financeiro/contas-pagar",
        headers=admin,
        json={"numero_documento": "DOC-FK-1", "valor_original": 10.0, "data_vencimento": hoje.isoformat(), "fornecedor_id": 999999},
    ).status_code == 404
    assert client.post(
        "/financeiro/contas-pagar",
        headers=admin,
        json={"numero_documento": "DOC-FK-2", "valor_original": 10.0, "data_vencimento": hoje.isoformat(), "expense_id": 999999},
    ).status_code == 404
