<div align="center">

# 🏪 NortePDV — Sistema de PDV, Estoque, Financeiro & Fiscal (Offline-First)

**Frente de Caixa completa para varejo com operação 100% offline-first, controle de lotes FEFO/Kardex, gestão inteligente de validade, DRE contábil, importação de NF-e XML, motor tributário próprio e emissão fiscal NFC-e/NF-e.**

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.11%2B-F59E0B?style=for-the-badge&logo=python&logoColor=white&labelColor=090806" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/FastAPI-REST_API-D97706?style=for-the-badge&logo=fastapi&logoColor=white&labelColor=090806" alt="FastAPI" />
  <img src="https://img.shields.io/badge/SQLAlchemy_2-SQLite_WAL-B45309?style=for-the-badge&logo=sqlite&logoColor=white&labelColor=090806" alt="SQLite WAL" />
  <img src="https://img.shields.io/badge/Offline--First-Auto_Sync-10B981?style=for-the-badge&labelColor=090806" alt="Offline-First" />
  <img src="https://img.shields.io/badge/Red_Team-0_Cr%C3%ADticos_%7C_0_Altos-FBBF24?style=for-the-badge&labelColor=090806" alt="Red Team Hardened" />
  <img src="https://img.shields.io/badge/Tests-37_Passed-10B981?style=for-the-badge&logo=pytest&logoColor=white&labelColor=090806" alt="Tests" />
  <img src="https://img.shields.io/badge/License-MIT-78350F?style=for-the-badge&labelColor=090806" alt="MIT License" />
</p>

</div>

---

## ✨ Visão Geral

O **NortePDV** foi projetado para resolver dores reais do comércio varejista brasileiro: **nunca parar o caixa quando a internet cai**, evitar perdas por vencimento de mercadorias, dar visibilidade contábil real por meio de **DRE automática** e manter conformidade fiscal com **NFC-e / NF-e**.

Passou por ciclos completos de **auditoria contábil, fiscal, UX e endurecimento de segurança (Red Team)**, encerrando com **0 vulnerabilidades críticas e 0 altas**, proteção contra força bruta, RBAC granular com autorização de gerente e trilha de auditoria imutável.

---

## 🏛️ Arquitetura do Sistema

```mermaid
flowchart LR
    subgraph Client["🖥️ Frente de Caixa & Gestão (Vanilla JS · 4 Temas)"]
        POS["PDV Rápido + Modo Offline
(Fila local + Sync automático)"]
        UI["Dashboards: Estoque · DRE
NF-e · Fiscal · Auditoria"]
    end

    subgraph API["⚡ Backend FastAPI (Python 3.11+ · Uvicorn)"]
        AUTH["RBAC + Sessão Local
Lockout & Aprovação Gerente"]
        SVC["Camada de Serviços
FEFO · Validade · DRE
XML Parser · TaxCalculator"]
        FISC["Emissão Fiscal
Focus NFe API v2 + Simulador Local"]
    end

    subgraph Data["🗄️ Persistência Local-First"]
        DB[("SQLite WAL
(SQLAlchemy 2.x)")]
        FILES["XML · DANFE PDF (fpdf2)
Backups Automáticos"]
    end

    POS --> AUTH
    UI --> AUTH
    AUTH --> SVC
    SVC --> FISC
    SVC --> DB
    FISC --> FILES
    SVC --> FILES
```

---

## 🚀 Principais Módulos e Diferenciais

| Módulo | Capacidades |
|---|---|
| **🛒 Frente de Caixa (PDV)** | Operação fluida com atalhos de teclado, múltiplos meios de pagamento, abertura/fechamento cego de caixa com conferência e **modo offline com sincronização automática**. |
| **📦 Estoque, Kardex & FEFO** | Controle por lote com baixa automática **FEFO** (*First-Expire, First-Out*), histórico completo de movimentações (Kardex) e alertas de estoque mínimo. |
| **⏳ Controle de Validade & Promoções** | Classificação inteligente de perecíveis e produtos próximos ao vencimento com cálculo automático de preço promocional respeitando fator piso de margem. |
| **📊 Financeiro & DRE Contábil** | Gestão de despesas, contas a pagar, fornecedores e geração de **DRE** com visão clara de receita líquida, CMV, margem bruta, despesas operacionais e resultado. |
| **📄 Importação de NF-e XML** | Leitura automatizada de XML de entrada para cadastro/atualização de produtos, lotes, fornecedores e custo médio. |
| **🧾 Motor de Impostos & Fiscal** | `TaxCalculator` próprio + integração com **Focus NFe API v2** (NFC-e/NF-e) e **Simulador Local** com geração de DANFE em PDF via `fpdf2`. |
| **🛡️ Segurança, RBAC & Auditoria** | Perfis `ADMIN`, `GERENTE` e `OPERADOR`, aprovação gerencial para descontos/estornos, proteção contra brute-force, trilha `AuditLog` e endurecimento via ciclos Red Team. |
| **🎨 4 Temas Visuais Integrados** | Seletor instantâneo com persistência em `localStorage`: **Esmeralda (Claro)**, **Frost Lime (Claro)**, **Cobalt Dark (Escuro)** e **Turquesa Dark (Escuro)**. |
| **🪟 Deploy Windows & Docker** | Launcher nativo para Windows com auto-start (`windows/`), `Dockerfile` pronto para produção e guia de publicação em domínio próprio (`DEPLOY_COM_BR.md`). |

---

## 🗂️ Estrutura do Projeto

```text
├── app/
│   ├── main.py          # App FastAPI, lifespan, seed inicial, /health e static/
│   ├── config.py        # Configurações locais, segurança e variáveis de ambiente
│   ├── database.py      # Engine SQLite WAL e sessões SQLAlchemy 2.x
│   ├── auth.py          # Autenticação local, RBAC e @require_permission
│   ├── models/          # ORM: User, AuditLog, Product, Batch, StockMovement, CashSession, Sale, Supplier, Expense, Payable, ImportedNFe, FiscalDocument
│   ├── schemas/         # Validação Pydantic v2
│   ├── services/        # Regras de negócio: FEFO, Validade, DRE, NF-e XML, TaxCalculator, Focus NFe/Simulador, Backup
│   └── routes/          # Endpoints REST de todos os 11 domínios
├── static/              # Interface operacional completa (HTML5 / CSS3 / JS puro)
├── windows/             # Instalador e launcher Windows (auto-start)
├── scripts/             # Geração da especificação técnica em PDF
├── tests/               # Suíte automatizada pytest + httpx (37 testes)
├── Dockerfile           # Container pronto para produção
└── DEPLOY_COM_BR.md     # Guia de deploy em produção com domínio próprio
```

---

## ⚡ Como Executar Localmente

### Com `uv` (Windows / Linux / macOS)

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
.venv/Scripts/uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

> Em Linux/macOS, substitua `.venv/Scripts/` por `.venv/bin/`.

### Com Docker

```bash
docker build -t nortepdv .
docker run -p 8000:8000 -e PDV_ENV=production -e PDV_SECRET_KEY="$(openssl rand -hex 32)" nortepdv
```

### URLs Locais

- **Interface PDV:** `http://127.0.0.1:8000/`
- **Health Check:** `http://127.0.0.1:8000/health`
- **Matriz de Rastreabilidade:** `http://127.0.0.1:8000/rastreabilidade`
- **Swagger / OpenAPI** *(com `PDV_ENABLE_DOCS=true`)*: `http://127.0.0.1:8000/docs`

---

## 👤 Usuários de Demonstração (Ambiente Local)

> Em produção (`PDV_ENV=production`), o seed padrão é desativado automaticamente por segurança.

| Usuário | Senha | Perfil | Escopo |
|---|---|---|---|
| `admin` | `admin123` | `ADMIN` | Acesso total + gestão de usuários |
| `gerente` | `gerente123` | `GERENTE` | Caixa, estoque, financeiro, NF-e, fiscal, auditoria, backup e autorizações |
| `operador` | `operador123` | `OPERADOR` | Operação de caixa com limite configurável de desconto |

---

## 🧪 Testes Automatizados

```bash
.venv/Scripts/pytest.exe -v
```

Cobertura validada nas 11 seções do sistema (autenticação, RBAC, FEFO, validade, caixa offline, vendas, NF-e XML, motor tributário, emissão fiscal, DRE, backup e endurecimento de segurança).

---

## 📄 Licença

Distribuído sob a licença **MIT**. Veja [`LICENSE`](./LICENSE) para mais detalhes.
