"""Testes automatizados das melhorias v3 baseadas nos Relatórios 1 (Análise Contábil) e 2 (Visão do Comerciante)."""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta

from tests.conftest import login_headers


def test_v3_ncm_intelligence_regime_sync_apuration_and_product_simulation(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    hoje = date.today()

    # 1. Muda regime para LUCRO_PRESUMIDO e sincroniza grupos fiscais (deve usar CST 00/20/60 e PIS/COFINS 01/04/06, nunca CSOSN 102 / CST 49 em tributado)
    up = client.put(
        "/configuracoes/loja",
        headers=admin,
        json={"regime_tributario": "PRESUMIDO", "uf": "SP"},
    )
    assert up.status_code == 200

    sync = client.post("/tributacao/sincronizar-regime?reclassificar_produtos_ncm=true", headers=admin)
    assert sync.status_code == 200
    grupos = sync.json()["grupos"]["grupos"]
    assert any(g["pis_cofins_cst"] == "01" for g in grupos)
    assert any(g["pis_cofins_cst"] == "04" and g["monofasico"] for g in grupos)
    assert any(g["pis_cofins_cst"] == "06" and g["aliquota_zero_pis_cofins"] for g in grupos)

    # 2. Classificação automática por NCM: Arroz (cesta básica 1006 -> CST 06), Desodorante (3307 -> Monofásico CST 04)
    arroz_ncm = client.get("/tributacao/classificar-ncm?ncm=10063021", headers=admin).json()
    assert arroz_ncm["aliquota_zero_pis_cofins"] is True
    assert arroz_ncm["pis_cofins_cst"] == "06"
    assert arroz_ncm["ibs_cbs_beneficio"] == "ALIQUOTA_ZERO"

    desod_ncm = client.get("/tributacao/classificar-ncm?ncm=33072010", headers=admin).json()
    assert desod_ncm["monofasico"] is True
    assert desod_ncm["pis_cofins_cst"] == "04"

    # 3. Cadastra 3 produtos (arroz cesta básica, desodorante monofásico, biscoito tributado) e reclassifica por NCM
    p_arroz = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Arroz 5kg", "ncm": "10063021", "custo_atual": 18.0, "preco_venda": 30.0, "estoque_atual": 20},
    ).json()
    p_desod = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Desodorante Aerosol", "ncm": "33072010", "custo_atual": 9.0, "preco_venda": 20.0, "estoque_atual": 20},
    ).json()
    p_bisc = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Biscoito Recheado", "ncm": "19053100", "custo_atual": 2.0, "preco_venda": 10.0, "estoque_atual": 30},
    ).json()
    client.post("/tributacao/sincronizar-regime?reclassificar_produtos_ncm=true", headers=admin)

    # 4. Realiza venda com os 3 itens e verifica apuração por CST + IRPJ/CSLL trimestral + simulação R$ 100
    client.post("/caixa/abrir", headers=admin, json={"valor_inicial": 100.0})
    sale = client.post(
        "/venda",
        headers=admin,
        json={
            "itens": [
                {"produto_id": p_arroz["id"], "quantidade": 2},   # R$ 60 CST 06
                {"produto_id": p_desod["id"], "quantidade": 3},   # R$ 60 CST 04
                {"produto_id": p_bisc["id"], "quantidade": 8},    # R$ 80 CST 01
            ],
            "pagamentos": [{"forma": "PIX", "valor": 200.0}],
        },
    )
    assert sale.status_code == 201

    apur = client.get(f"/tributacao/apuracao-mensal?ano={hoje.year}&mes={hoje.month}", headers=admin).json()
    assert apur["receita_bruta"] == 200.0
    assert apur["segregacao_cst"]["vendas_aliquota_zero_cst06"] == 60.0
    assert apur["segregacao_cst"]["vendas_monofasicas_cst04"] == 60.0
    assert apur["segregacao_cst"]["vendas_tributadas_cst01"] == 80.0
    assert apur["trimestre_irpj_csll"] is not None
    assert apur["trimestre_irpj_csll"]["receita_acumulada_trimestre"] >= 200.0
    assert len(apur["guias"]) >= 2

    sim = client.get(f"/tributacao/simular-produto/{p_desod['id']}", headers=admin).json()
    assert sim["produto_id"] == p_desod["id"]
    assert sim["detalhamento"]["pis"] == 0.0
    assert sim["detalhamento"]["cofins"] == 0.0


def test_v3_payroll_dre_accounting_close_lock_and_card_pix_reconciliation(test_env):
    client = test_env["client"]
    admin = login_headers(client, "admin", "admin123")
    hoje = date.today()

    # 1. Cadastra funcionário CLT + Sócio Pró-Labore e verifica encargos + provisões (13º 8,33%, férias+1/3 11,11%)
    emp1 = client.post(
        "/financeiro/funcionarios",
        headers=admin,
        json={"nome": "Ana Caixa", "cargo": "Operadora", "tipo": "CLT", "salario_bruto": 2000.0, "vale_transporte": 220.0},
    )
    assert emp1.status_code == 201
    emp2 = client.post(
        "/financeiro/funcionarios",
        headers=admin,
        json={"nome": "Pedro Sócio", "cargo": "Sócio Administrador", "tipo": "PRO_LABORE", "salario_bruto": 3000.0},
    )
    assert emp2.status_code == 201
    folha = emp2.json()
    assert folha["qtd_clt_ativos"] == 1
    assert folha["qtd_socios_ativos"] == 1
    assert folha["total_provisoes_ferias_13"] > 350.0  # ~388.80 sobre R$ 2000
    assert folha["custo_total_folha"] > 5000.0

    # 2. Venda paga em PIX sem NFC-e -> Cruzamento Cartão/PIX x Notas deve acusar 100% sem nota
    prod = client.post(
        "/produtos",
        headers=admin,
        json={"nome": "Refrigerante 2L", "ncm": "22021000", "custo_atual": 5.0, "preco_venda": 12.0, "estoque_atual": 20},
    ).json()
    client.post("/caixa/abrir", headers=admin, json={"valor_inicial": 50.0})
    v1 = client.post(
        "/venda",
        headers=admin,
        json={"itens": [{"produto_id": prod["id"], "quantidade": 5}], "pagamentos": [{"forma": "PIX", "valor": 60.0}]},
    ).json()

    cruz1 = client.get(f"/contador/cruzamento-fiscal?ano={hoje.year}&mes={hoje.month}", headers=admin).json()
    assert cruz1["total_pix"] == 60.0
    assert cruz1["eletronico_sem_nota"] == 60.0
    assert cruz1["status"] == "CRITICO"

    # Emite NFC-e (simulador) para a venda -> cobertura sobe para 100% OK
    emit = client.post("/fiscal/emitir", headers=admin, json={"sale_id": v1["id"], "modelo": "65"})
    assert emit.status_code == 201
    cruz2 = client.get(f"/contador/cruzamento-fiscal?ano={hoje.year}&mes={hoje.month}", headers=admin).json()
    assert cruz2["eletronico_sem_nota"] == 0.0
    assert cruz2["cobertura_pct"] == 100.0
    assert cruz2["status"] == "OK"

    # 3. ZIP do Contador deve incluir cruzamento e lancamentos contabeis
    zip_res = client.get(f"/contador/pacote-zip?ano={hoje.year}&mes={hoje.month}", headers=admin)
    assert zip_res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
        names = zf.namelist()
        assert any("cruzamento_cartao_pix" in n for n in names)
        assert any("exportacao_contabil_padrao" in n for n in names)

    # 4. Fechamento mensal com trava + ajuste/comentário na DRE -> bloqueia nova venda com HTTP 423
    # Fechamento do mês em andamento deve ser bloqueado (400); mês anterior encerra normalmente
    cur_block = client.post(
        "/contador/fechamento-mes",
        headers=admin,
        json={
            "ano": hoje.year,
            "mes": hoje.month,
            "fechado": True,
            "comentario_contador": "Tentativa mes aberto",
        },
    )
    assert cur_block.status_code == 400

    prev_ano = hoje.year - 1 if hoje.month == 1 else hoje.year
    prev_mes = 12 if hoje.month == 1 else hoje.month - 1
    close_res = client.post(
        "/contador/fechamento-mes",
        headers=admin,
        json={
            "ano": prev_ano,
            "mes": prev_mes,
            "fechado": True,
            "ajuste_dre_valor": -100.0,
            "ajuste_dre_descricao": "Depreciação equipamentos",
            "comentario_contador": "Mês conciliado",
        },
    )
    assert close_res.status_code == 200
    assert close_res.json()["fechado"] is True

    dre = client.get(f"/financeiro/dre?ano={prev_ano}&mes={prev_mes}", headers=admin).json()
    assert dre["ajuste_contador"] == -100.0
    assert dre["fechamento_contabil"]["fechado"] is True
    assert "distribuicao_lucros" in dre

    # Mês anterior fechado bloqueia lançamento retroativo (423)
    locked_exp = client.post(
        "/financeiro/despesas",
        headers=admin,
        json={
            "descricao": "Despesa retroativa bloqueada",
            "categoria": "Servicos",
            "valor": 50.0,
            "data_vencimento": date(prev_ano, prev_mes, 15).isoformat(),
        },
    )
    assert locked_exp.status_code == 423

    # Reabre o mês anterior -> volta a permitir lançamento normalmente
    reopen = client.post(
        "/contador/fechamento-mes",
        headers=admin,
        json={"ano": prev_ano, "mes": prev_mes, "fechado": False},
    )
    assert reopen.status_code == 200
    ok_exp = client.post(
        "/financeiro/despesas",
        headers=admin,
        json={
            "descricao": "Despesa retroativa liberada",
            "categoria": "Servicos",
            "valor": 50.0,
            "data_vencimento": date(prev_ano, prev_mes, 15).isoformat(),
        },
    )
    assert ok_exp.status_code == 201


def test_v3_scale_barcode_registers_panel_expiry_turnover_and_nfe_link_divergence(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    operador = login_headers(client, "operador", "operador123")
    hoje = date.today()

    # 1. Produto vendido por peso com código de balança (PLU 00123) -> leitura etiqueta EAN-13 (2 + 00123 + 00500g + 9)
    p_kg = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Queijo Mussarela Fatiado",
            "custo_atual": 28.0,
            "preco_venda": 44.0,
            "unidade": "KG",
            "vendido_por_peso": True,
            "codigo_balanca": "00123",
            "estoque_atual": 10.0,
            "data_validade_inicial": hoje.isoformat(),
            "codigo_lote_inicial": "LQ-01",
        },
    ).json()
    assert p_kg["vendido_por_peso"] is True

    # Etiqueta 13 dígitos com DV EAN-13 inválido deve retornar 400
    bad_dv = client.get("/caixa/ler-etiqueta?codigo=2001230005007", headers=operador)
    assert bad_dv.status_code == 400

    # Etiqueta 13 dígitos válida (DV EAN-13 mod 10 = 9): 2 + 00123 + 0 + 00500 (500g) + 9 => "2001230005009"
    scale_res = client.get("/caixa/ler-etiqueta?codigo=2001230005009", headers=operador)
    assert scale_res.status_code == 200
    sd = scale_res.json()
    assert sd["produto_id"] == p_kg["id"]
    assert sd["quantidade_kg"] == 0.5
    assert sd["valor_calculado"] == 22.0

    # 2. Operador abre caixa, vende, fecha com quebra -> Painel de Caixas mostra operador e quebra (e bloqueia operador de ver painel)
    client.post("/caixa/abrir", headers=operador, json={"valor_inicial": 100.0})
    client.post(
        "/venda",
        headers=operador,
        json={"itens": [{"produto_id": p_kg["id"], "quantidade": 0.5}], "pagamentos": [{"forma": "DINHEIRO", "valor": 22.0}]},
    )
    client.post("/caixa/fechar", headers=operador, json={"valor_contado": 120.0})  # esperado 122 -> quebra -2.00

    assert client.get("/caixa/painel-caixas", headers=operador).status_code == 403
    panel = client.get("/caixa/painel-caixas", headers=gerente).json()
    assert panel["resumo"]["quebra_liquida_dia"] == -2.0
    assert any(op["operador"] == "operador" and op["quebra_acumulada"] == -2.0 for op in panel["por_operador"])

    # 3. Validade retorna giro diário, sobra estimada e sinalização de último dia
    val = client.get("/validade/resumo?janela_dias=7", headers=gerente).json()
    assert len(val["lotes"]) >= 1
    lote_q = next(l for l in val["lotes"] if l["produto_id"] == p_kg["id"])
    assert "venda_media_diaria" in lote_q
    assert "qtd_sobra_estimada" in lote_q
    assert lote_q["ultimo_dia_abaixo_custo"] is True

    # 4. NF-e XML com divergência NCM 3307 (monofásico) vindo como PIS CST 01 + vínculo manual a produto existente
    xml_div = """<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe><infNFe Id="NFe35261299888777000166550010000077771000000001" versao="4.00">
    <ide><nNF>7777</nNF><serie>1</serie><dhEmi>2026-12-10T10:00:00-03:00</dhEmi></ide>
    <emit><CNPJ>99888777000166</CNPJ><xNome>ATACADO TESTE LTDA</xNome><enderEmit><UF>RJ</UF></enderEmit></emit>
    <det nItem="1">
      <prod>
        <cProd>FORN-999</cProd><cEAN>SEM GTIN</cEAN><xProd>DESODORANTE SPRAY 150ML</xProd>
        <NCM>33072010</NCM><CFOP>6102</CFOP><uCom>UN</uCom><qCom>10.00</qCom><vUnCom>8.00</vUnCom><vProd>80.00</vProd>
      </prod>
      <imposto><PIS><PISAliq><CST>01</CST></PISAliq></PIS></imposto>
    </det>
    <total><ICMSTot><vNF>80.00</vNF></ICMSTot></total>
  </infNFe></NFe>
</nfeProc>"""

    prev = client.post("/nfe/preview", headers=gerente, json={"xml_content": xml_div}).json()
    assert prev["alertas_divergencia_fiscal"] == 1
    assert prev["interestadual"] is True
    assert prev["itens"][0]["divergencia_fiscal"] is not None
    assert len(prev["produtos_para_vincular"]) >= 1

    # Confirma vinculando o item da NF-e ao produto existente p_kg (de/para)
    conf = client.post(
        "/nfe/confirmar",
        headers=gerente,
        json={"xml_content": xml_div, "overrides": {"FORN-999": {"vincular_produto_id": p_kg["id"], "preco_venda": 44.0}}},
    )
    assert conf.status_code == 201
    assert len(conf.json()["produtos_criados"]) == 0
    assert len(conf.json()["produtos_atualizados"]) == 1
    assert conf.json()["produtos_atualizados"][0]["produto_id"] == p_kg["id"]
