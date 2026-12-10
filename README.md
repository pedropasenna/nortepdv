# NortePDV (Offline-First)

Sistema completo de **Frente de Caixa (PDV)**, **Estoque com Kardex e FEFO**, **Controle Diferenciado de Validade e Promoções**, **Financeiro/DRE**, **Importação de NF-e XML**, **Motor de Impostos Próprio**, **Fiscal NFC-e/NF-e (Focus NFe + Simulador Local)** e **Auditoria/Segurança**, 100% offline-first sobre SQLite.

## Temas Visuais Integrados

O **NortePDV** inclui seletor de tema no topo direito (e na tela de login) com persistência automática em `localStorage`:

1. **Esmeralda (Padrão · Opção 5 — Claro):** `#003B2F` · `#C8F2E4` · `#F21D24`
2. **Frost Lime (Opção 7 — Claro):** `#050606` · `#F5F3EF` · `#C8FF00`
3. **Cobalt Dark (Opção 1 — Escuro):** `#030407` · `#1558C9` · `#D4FF24`
4. **Turquesa Dark (Opção 4 — Escuro):** `#000000` · `#13C4C2` · `#D4A017`

## Stack

- **Backend**: Python 3.11+, FastAPI, Uvicorn, SQLAlchemy 2.x, SQLite (`data/pdv.db` em modo WAL)
- **Frontend**: HTML5, CSS3 e JavaScript puro (`static/`)
- **Documentos & Integrações**: `fpdf2` (DANFE PDF + `especificacao_pdv.pdf`), `requests` (Focus NFe API v2), `python-multipart`
- **Testes**: `pytest` + `httpx`

## Estrutura do Projeto

```text
app/
  main.py            # FastAPI app, lifespan, seed, /health e static/
  config.py          # Configurações locais e variáveis de ambiente
  database.py        # Engine SQLite WAL e sessão SQLAlchemy 2.x
  auth.py            # Autenticação local, RBAC e @require_permission com gerente
  models/            # ORM: User, AuditLog, Product, Batch, StockMovement, CashSession, Sale*, Supplier, Expense, Payable, ImportedNFe, FiscalDocument
  schemas/           # Schemas Pydantic de entrada/saída
  services/          # Regras de negócio (FEFO, check_expiry, DRE, NF-e XML, TaxCalculator, Focus NFe/Simulador, Backup)
  routes/            # Endpoints REST das 11 seções
static/              # Frontend operacional completo (HTML/CSS/JS puro)
data/                # pdv.db, xml/, danfe/, backups/
scripts/             # gerar_especificacao_pdf.py
tests/               # Suíte automatizada pytest cobrindo todas as 11 seções
```

## Como Executar (Windows 11 com `uv`)

```bat
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

Acesse:
- **Interface PDV**: `http://127.0.0.1:8000/`
- **Swagger / OpenAPI**: `http://127.0.0.1:8000/docs`
- **Health Check**: `http://127.0.0.1:8000/health`
- **Matriz de Rastreabilidade (25 Pontos)**: `http://127.0.0.1:8000/rastreabilidade`

## Usuários Padrão (Seed Inicial — Seção 9)

| Usuário | Senha | Perfil | Escopo |
|---|---|---|---|
| `admin` | `admin123` | `ADMIN` | Acesso total + gestão de usuários |
| `gerente` | `gerente123` | `GERENTE` | Caixa, estoque, financeiro, NF-e, fiscal, auditoria, backup e autorizações |
| `operador` | `operador123` | `OPERADOR` | Operação de caixa, consulta de preço e vendas (ações sensíveis exigem senha de gerente) |

## Gerar Especificação Técnica em PDF (Seção 10)

```bat
.venv\Scripts\python.exe scripts\gerar_especificacao_pdf.py
```

## Executar Testes Automatizados

```bat
.venv\Scripts\pytest.exe -v
```

## Variáveis de Ambiente Opcionais

- `FOCUS_NFE_TOKEN`: Token da API Focus NFe. Quando vazio (padrão), ativa automaticamente o **modo simulador local** gerando XML em `data/xml/` e DANFE PDF em `data/danfe/`.
- `FOCUS_NFE_ENV`: `homologacao` (padrão) ou `producao`.
- `PDV_MAX_OPERATOR_DISCOUNT_PCT`: Limite percentual de desconto do operador sem autorização de gerente (padrão `10.0`).
