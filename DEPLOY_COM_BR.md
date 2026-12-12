# Guia Comercial — Publicar o NortePDV em domínio `.com.br` e Instalar no Windows

Este guia reúne o passo a passo completo para:
1. Comprar e configurar seu domínio **`.com.br`** no **Registro.br**;
2. Publicar o **NortePDV** na nuvem com **HTTPS** + **Caixa Offline com sincronização automática**;
3. Instalar o **NortePDV** como programa local no Windows (início automático + atalho na Área de Trabalho) para uso offline total em lojas.

---

## 1. Comprar seu domínio `.com.br` (Registro.br)

Todo domínio `.com.br` é registrado no órgão oficial do Brasil (**R$ 40/ano**):

1. Acesse **[https://registro.br](https://registro.br)** e pesquise o nome desejado (ex.: `nortepdv.com.br` ou `app.nortepdv.com.br`).
2. Clique em **Registrar**, crie a conta com seu **CPF ou CNPJ** e finalize o pagamento (via PIX a liberação leva poucos minutos).
3. *(Recomendado)* Crie uma conta gratuita em **[https://cloudflare.com](https://cloudflare.com)**, adicione o seu domínio `.com.br` e cole os 2 servidores DNS da Cloudflare no painel do **Registro.br** (*DNS → Alterar servidores DNS*). Isso garante SSL/HTTPS automático e proteção contra ataques.

---

## 2. Publicar na Nuvem com `.com.br` (Ideal para vender o sistema)

O repositório já vem pronto com `Dockerfile` para rodar em qualquer plataforma (Railway, Render, Fly.io ou VPS com Docker).

### Exemplo rápido com Railway ou Render (via GitHub)
1. Suba o repositório (`C:\Users\User\Documents\GitHub\pdv-proprio`) para o seu GitHub pelo **GitHub Desktop**.
2. Na plataforma escolhida (**Railway** ou **Render**):
   - Clique em **New Project → Deploy from GitHub repo** e selecione `pdv-proprio`.
   - Ele detectará automaticamente o **`Dockerfile`**.
   - **Importante:** anexe um **Volume Persistente** montado em **`/app/data`** para que o banco `pdv.db`, backups, XMLs e DANFEs nunca se percam em atualizações.
   - **Variáveis de ambiente obrigatórias em produção:**
     - `PDV_ENV=production` *(já vem ativo no `Dockerfile` — desativa `/docs`, `/openapi.json` e contas padrão)*
     - `PDV_SECRET_KEY=<64-caracteres-aleatorios>` *(obrigatória em produção; o servidor recusa iniciar sem ela)*
     - `PDV_CORS_ORIGINS=https://app.seudominio.com.br` *(restringe CORS exclusivamente ao seu domínio)*
   - **Primeiro acesso em produção:** para criar o primeiro usuário administrador com segurança, habilite temporariamente `PDV_SEED_DEFAULT_USERS=true` no primeiro boot, faça login como `admin`, **altere imediatamente todas as senhas (mín. 8 caracteres) e regenere/remova os cartões padrão** em *A Loja → Equipe & Usuários*, e volte `PDV_SEED_DEFAULT_USERS=false`.
3. Em **Settings → Custom Domain**, informe seu domínio (ex.: `app.seudominio.com.br`) e copie o registro `CNAME` gerado para o painel DNS (Cloudflare ou Registro.br).
4. Em poucos minutos o NortePDV estará no ar em **`https://app.seudominio.com.br`** com cadeado HTTPS.

### Como funciona quando a internet da loja cair no modo `.com.br`?
- O **Caixa** já possui **cache local do catálogo + fila offline persistente (`localStorage`) + Service Worker PWA**.
- Se a internet cair durante o atendimento:
  - O indicador superior muda para **`● Offline (Contingência)`**;
  - O operador continua bipando produtos, calculando troco e fechando vendas normalmente;
  - Cada venda recebe um código único **`OFF-...`** (`client_sale_id`) e aparece no contador **`⏳ X pendente(s)`**;
  - Assim que a internet voltar, o NortePDV detecta automaticamente a reconexão e envia o lote para **`POST /caixa/sincronizar-offline`** com **idempotência total** (nunca duplica venda nem estoque), atualizando Painel, Estoque, DRE e emitindo as NFC-e marcadas.

---

## 3. Alternativa sem mensalidade de nuvem (PC da loja + `.com.br` via Cloudflare Tunnel)

Se quiser rodar o banco no PC da própria loja e ainda acessar de fora pelo seu `.com.br`:
1. Instale o NortePDV localmente no Windows (Seção 4 abaixo).
2. No painel da **Cloudflare Zero Trust → Networks → Tunnels**, crie um túnel gratuito (`cloudflared`) no PC da loja apontando **`https://sualoja.com.br`** para **`http://127.0.0.1:8000`**.

---

## 4. Programa Local no Windows (Início Automático + Sem Janela Preta)

A pasta **`windows/`** já vem pronta para instalar em qualquer PC Windows (seu ou dos seus clientes):

- **Instalar (1 clique):** dê duplo clique em **`windows\Instalar_NortePDV_Windows.bat`**
  - Cria o ambiente Python `.venv` automaticamente caso ainda não exista;
  - Cria atalho **`NortePDV`** (com ícone oficial da bússola) na **Área de Trabalho** e no **Menu Iniciar**;
  - Configura **Início Automático com o Windows** (sem pedir senha de administrador/UAC);
  - Abre o NortePDV em **janela limpa de aplicativo** (sem barra de abas do navegador) e sobe o servidor silenciosamente sem janela preta de terminal.
- **Desinstalar atalhos e início automático:** dê duplo clique em **`windows\Desinstalar_NortePDV_Windows.bat`** *(preserva seu banco em `data/pdv.db`)*.
