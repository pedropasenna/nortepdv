"""Testes da Seção 5 (Financeiro, DRE, Livro Caixa) e Seção 6 (Importação NF-e XML)."""

from __future__ import annotations

from datetime import date

from tests.conftest import login_headers

SAMPLE_NFE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe>
    <infNFe Id="NFe35261211222333000144550010000001231000001234" versao="4.00">
      <ide>
        <nNF>123</nNF>
        <serie>1</serie>
        <dhEmi>2026-12-10T09:00:00-03:00</dhEmi>
      </ide>
      <emit>
        <CNPJ>11222333000144</CNPJ>
        <xNome>ATACADO BRASIL LTDA</xNome>
        <enderEmit><fone>11999998888</fone></enderEmit>
      </emit>
      <det nItem="1">
        <prod>
          <cProd>FORN-01</cProd>
          <cEAN>7895550001112</cEAN>
          <xProd>Arroz Tipo 1 5kg</xProd>
          <NCM>10063021</NCM>
          <CFOP>5102</CFOP>
          <uCom>PC</uCom>
          <qCom>10.0000</qCom>
          <vUnCom>26.00</vUnCom>
        </prod>
      </det>
      <det nItem="2">
        <prod>
          <cProd>FORN-02</cProd>
          <cEAN>SEM GTIN</cEAN>
          <xProd>Feijao Carioca 1kg Novo</xProd>
          <NCM>07133399</NCM>
          <CFOP>5102</CFOP>
          <uCom>PC</uCom>
          <qCom>5.0000</qCom>
          <vUnCom>8.00</vUnCom>
          <rastro><nLote>FEIJ-26</nLote><qLote>5</qLote><dVal>2027-06-30</dVal></rastro>
        </prod>
      </det>
      <total><ICMSTot><vNF>300.00</vNF></ICMSTot></total>
      <cobr>
        <dup><nDup>001</nDup><dVenc>2026-12-25</dVenc><vDup>150.00</vDup></dup>
        <dup><nDup>002</nDup><dVenc>2027-01-25</dVenc><vDup>150.00</vDup></dup>
      </cobr>
    </infNFe>
  </NFe>
</nfeProc>
"""


def test_nfe_import_weighted_average_cost_payables_and_duplicate_block(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")

    # Pré-cadastra Arroz com estoque 10 e custo 20.00 -> ao importar +10 a 26.00, custo médio = (10*20 + 10*26)/20 = 23.00
    arroz = client.post(
        "/produtos",
        headers=gerente,
        json={
            "nome": "Arroz Tipo 1 5kg",
            "ean": "7895550001112",
            "custo_atual": 20.0,
            "preco_venda": 35.0,
            "estoque_atual": 10.0,
        },
    ).json()

    resp = client.post(
        "/nfe/importar",
        headers=gerente,
        files={"file": ("nfe_123.xml", SAMPLE_NFE_XML.encode("utf-8"), "application/xml")},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()

    # Fornecedor cadastrado automaticamente
    assert data["fornecedor"]["cnpj"] == "11222333000144"
    assert data["fornecedor"]["criado_agora"] is True

    # Arroz atualizado com custo médio ponderado exato (23.00) e estoque 20
    assert len(data["produtos_atualizados"]) == 1
    upd = data["produtos_atualizados"][0]
    assert upd["produto_id"] == arroz["id"]
    assert upd["custo_medio_ponderado"] == 23.0
    assert upd["estoque_atual"] == 20.0

    # Feijão criado automaticamente como PENDENTE_REVISAO
    assert len(data["produtos_criados"]) == 1
    created = data["produtos_criados"][0]
    assert created["status"] == "PENDENTE_REVISAO"
    assert created["estoque_atual"] == 5.0

    # Duplicatas viraram 2 contas a pagar (visualizadas pelo Contador/Admin; Gerente não acessa Financeiro)
    assert len(data["contas_pagar_geradas"]) == 2
    assert client.get("/financeiro/contas-pagar", headers=gerente).status_code == 403
    contador = login_headers(client, "contador", "contador123")
    payables = client.get("/financeiro/contas-pagar", headers=contador).json()
    assert len(payables) == 2

    # Reimportar a mesma NF-e deve retornar HTTP 409 Conflict
    dup = client.post(
        "/nfe/importar",
        headers=gerente,
        json={"xml_content": SAMPLE_NFE_XML},
    )
    assert dup.status_code == 409


def test_finance_dre_and_livro_caixa(test_env):
    client = test_env["client"]
    gerente = login_headers(client, "gerente", "gerente123")
    contador = login_headers(client, "contador", "contador123")
    hoje = date.today()

    # Produto custo 10, venda 25 -> vende 4 un (receita 100, CMV 40, lucro bruto 60)
    prod = client.post(
        "/produtos",
        headers=gerente,
        json={"nome": "Cafe Gourmet", "custo_atual": 10.0, "preco_venda": 25.0, "estoque_atual": 10},
    ).json()

    client.post("/caixa/abrir", headers=gerente, json={"valor_inicial": 0.0})
    client.post(
        "/venda",
        headers=gerente,
        json={
            "itens": [{"produto_id": prod["id"], "quantidade": 4}],
            "pagamentos": [{"forma": "PIX", "valor": 100.0}],
        },
    )

    # Lança despesa de R$ 20 no mês corrente e baixa a conta a pagar (Contador / Admin)
    exp = client.post(
        "/financeiro/despesas",
        headers=contador,
        json={
            "descricao": "Conta de Energia",
            "categoria": "Utilidades",
            "valor": 20.0,
            "data_vencimento": hoje.isoformat(),
        },
    )
    assert exp.status_code == 201
    payables = client.get("/financeiro/contas-pagar", headers=contador).json()
    assert len(payables) == 1
    baixar = client.post(
        f"/financeiro/contas-pagar/{payables[0]['id']}/baixar",
        headers=contador,
        json={"valor_pago": 20.0, "data_pagamento": hoje.isoformat()},
    )
    assert baixar.status_code == 200
    assert baixar.json()["status"] == "PAGO"

    # DRE em cascata legal (Receita Bruta 100 - Impostos 4 = Receita Líquida 96 - CMV 40 = Lucro Bruto 56 - Despesas 20 = Lucro Líquido 36)
    dre = client.get(f"/financeiro/dre?ano={hoje.year}&mes={hoje.month}", headers=contador).json()
    assert dre["receita_total"] == 100.0
    assert dre["impostos"] == 4.0  # Simples Anexo I Faixa 1 = 4% de 100
    assert dre["receita_liquida"] == 96.0
    assert dre["cmv"] == 40.0
    assert dre["lucro_bruto"] == 56.0  # 96 - 40 (cascata contábil CPC 26)
    assert dre["despesas_total"] == 20.0
    assert dre["despesas_por_categoria"]["Utilidades"] == 20.0
    assert dre["lucro_liquido"] == 36.0  # 56 - 20

    # Livro Caixa
    lc = client.get(
        f"/financeiro/livro-caixa?data_inicio={hoje.isoformat()}&data_fim={hoje.isoformat()}",
        headers=contador,
    ).json()
    assert lc["total_entradas"] == 100.0
    assert lc["total_saidas"] == 20.0
    assert lc["saldo_final"] == 80.0
