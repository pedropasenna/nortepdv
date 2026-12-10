"""Matriz de Rastreabilidade dos 25 Pontos do Pratech (Seção 11): 13 MVP + 12 v2."""

from __future__ import annotations

from typing import Any

MATRIZ_25_PONTOS: list[dict[str, Any]] = [
    {"numero": 1, "ponto": "Abertura e fechamento cego de caixa com apuração de diferença", "secao": "Seção 2 — Caixa", "status_mvp": "MVP"},
    {"numero": 2, "ponto": "Registro de vendas no balcão com desconto item/geral, pagamento dividido e parcelamento", "secao": "Seção 2 — Caixa", "status_mvp": "MVP"},
    {"numero": 3, "ponto": "Cancelamento de item e de venda integral com motivo obrigatório e estorno", "secao": "Seção 2 — Caixa", "status_mvp": "MVP"},
    {"numero": 4, "ponto": "Sangria, suprimento e relatório diário agrupado por forma de pagamento", "secao": "Seção 2 — Caixa", "status_mvp": "MVP"},
    {"numero": 5, "ponto": "Consulta rápida de preço no balcão sem iniciar venda", "secao": "Seção 2 — Caixa", "status_mvp": "MVP"},
    {"numero": 6, "ponto": "Cadastro de produtos, ajuste manual auditado, alertas de estoque mínimo e Kardex", "secao": "Seção 3 — Estoque", "status_mvp": "MVP"},
    {"numero": 7, "ponto": "Controle de validade por lote com baixa FEFO automática no checkout", "secao": "Seção 4 — Validade", "status_mvp": "MVP"},
    {"numero": 8, "ponto": "Regra diferenciada: promoção automática (Consumo Imediato <= 1d) vs descarte (Preparo <= 5d)", "secao": "Seção 4 — Validade", "status_mvp": "MVP"},
    {"numero": 9, "ponto": "Gestão financeira: fornecedores, despesas, contas a pagar, DRE mensal e Livro Caixa", "secao": "Seção 5 — Financeiro", "status_mvp": "MVP"},
    {"numero": 10, "ponto": "Importação de NF-e XML (fornecedor, de/para, custo médio ponderado, duplicatas e bloqueio 409)", "secao": "Seção 6 — NF-e XML", "status_mvp": "MVP"},
    {"numero": 11, "ponto": "Motor de impostos próprio (MEI, Simples Anexos I-V, Presumido, Real e Comparativo)", "secao": "Seção 7 — Impostos", "status_mvp": "MVP"},
    {"numero": 12, "ponto": "Emissão fiscal NFC-e/NF-e via Focus NFe com modo simulador local (XML + DANFE PDF)", "secao": "Seção 8 — Fiscal", "status_mvp": "MVP"},
    {"numero": 13, "ponto": "Segurança local (OPERADOR/GERENTE/ADMIN), elevação gerencial, AuditLog e backup SQLite", "secao": "Seção 9 — Segurança", "status_mvp": "MVP"},
    {"numero": 14, "ponto": "Emissão fiscal em contingência offline (SAT/MFE/EPEC) com transmissão posterior", "secao": "Seção 8 — Fiscal", "status_mvp": "v2"},
    {"numero": 15, "ponto": "Integração TEF dedicada com pinpad e conciliação automática de cartões", "secao": "Seção 2 — Caixa", "status_mvp": "v2"},
    {"numero": 16, "ponto": "Integração com balança de checkout (etiquetas EAN-13 peso/preço e porta serial)", "secao": "Seção 2 — Caixa", "status_mvp": "v2"},
    {"numero": 17, "ponto": "Impressão térmica direta ESC/POS 80mm (cupom não-fiscal e DANFE NFC-e)", "secao": "Seção 8 — Fiscal", "status_mvp": "v2"},
    {"numero": 18, "ponto": "Programa de fidelidade, cashback e cadastro de clientes (CRM)", "secao": "Seção 2 — Caixa", "status_mvp": "v2"},
    {"numero": 19, "ponto": "Gestão de vendas a prazo (crediário/fiado) e régua de cobrança", "secao": "Seção 5 — Financeiro", "status_mvp": "v2"},
    {"numero": 20, "ponto": "Conciliação bancária automática via OFX e Open Finance", "secao": "Seção 5 — Financeiro", "status_mvp": "v2"},
    {"numero": 21, "ponto": "Sincronização multi-loja em nuvem com resolução de conflitos offline-first", "secao": "Seção 1 — Arquitetura", "status_mvp": "v2"},
    {"numero": 22, "ponto": "Inventário mobile com câmera/leitor de código de barras (PWA)", "secao": "Seção 3 — Estoque", "status_mvp": "v2"},
    {"numero": 23, "ponto": "Sugestão automática de compras e cotação eletrônica com fornecedores", "secao": "Seção 3 — Estoque", "status_mvp": "v2"},
    {"numero": 24, "ponto": "Autorização gerencial por biometria, cartão RFID ou NFC no balcão", "secao": "Seção 9 — Segurança", "status_mvp": "v2"},
    {"numero": 25, "ponto": "Dashboards gerenciais avançados, curva ABC e previsão de demanda", "secao": "Seção 5 — Financeiro", "status_mvp": "v2"},
]


def get_traceability_matrix() -> dict[str, Any]:
    mvp_count = sum(1 for p in MATRIZ_25_PONTOS if p["status_mvp"] == "MVP")
    v2_count = sum(1 for p in MATRIZ_25_PONTOS if p["status_mvp"] == "v2")
    return {
        "versao_especificacao": "1.0",
        "total_secoes": 11,
        "total_pontos": len(MATRIZ_25_PONTOS),
        "total_mvp": mvp_count,
        "total_v2": v2_count,
        "pontos": MATRIZ_25_PONTOS,
    }
