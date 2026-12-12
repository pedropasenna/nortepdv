/* NortePDV (Offline-First) — Módulo de Gestão (13 Telas + Gráficos SVG Puros) */

async function switchTab(tabId) {
  if (typeof canAccessGestao === "function" && !canAccessGestao()) {
    enterModule("balcao");
    return;
  }
  if (typeof canAccessTab === "function" && !canAccessTab(tabId)) {
    const fallback = typeof getDefaultTabForRole === "function" ? getDefaultTabForRole() : "painel";
    toast("Esta aba não está disponível para o seu perfil de acesso.", "warn");
    if (fallback !== tabId && canAccessTab(fallback)) {
      return switchTab(fallback);
    }
    return;
  }
  state.activeTab = tabId;
  document.querySelectorAll("#gestaoNav .nav-item").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-tab") === tabId);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabId}`);
  });
  const meta = TAB_META[tabId] || { title: "Gestão", sub: "" };
  document.getElementById("gestaoPageTitle").textContent = meta.title;
  document.getElementById("gestaoPageSubtitle").textContent = meta.sub;

  switch (tabId) {
    case "painel": return loadPainel();
    case "caixas": return loadPainelCaixas();
    case "clientes": return loadClientes();
    case "produtos": return loadProdutosTab();
    case "estoque": return loadEstoque();
    case "validade": return loadValidade();
    case "notas": return loadNotasFiscais();
    case "entrada": return loadEntradaNfeTab();
    case "financeiro": return loadFinanceiroTab();
    case "tributacao": return loadTributacaoTab();
    case "contador": return loadContadorTab();
    case "empresa": return loadEmpresaFiscal();
    case "loja": return loadLojaTab();
    case "auditoria": return loadAuditoria();
  }
}

/* ======================== 1. PAINEL GERENCIAL + GRÁFICOS SVG ======================== */
function renderSvgBarChart(items, colorVar = "--chart-bar") {
  if (!items || !items.length) {
    return `<div class="muted" style="padding:24px;text-align:center;">Sem movimentação no período selecionado.</div>`;
  }
  const maxVal = Math.max(1, ...items.map((i) => Number(i.valor || 0)));
  const W = 820;
  const H = 200;
  const padL = 58;
  const padR = 14;
  const padT = 16;
  const padB = 34;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const step = plotW / items.length;
  const barW = Math.max(6, Math.min(34, step * 0.65));

  const gridLines = [0, 0.5, 1]
    .map((f) => {
      const y = padT + plotH * (1 - f);
      const val = maxVal * f;
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--chart-grid)" stroke-width="1"/>
              <text x="${padL - 8}" y="${y + 4}" text-anchor="end" font-size="10.5" fill="var(--text-muted)">${fmtBRL(val).replace(",00", "")}</text>`;
    })
    .join("");

  const labelEvery = Math.max(1, Math.ceil(items.length / 10));
  const bars = items
    .map((it, i) => {
      const val = Number(it.valor || 0);
      const bh = Math.max(val > 0 ? 4 : 2, (val / maxVal) * plotH);
      const x = padL + i * step + (step - barW) / 2;
      const y = padT + plotH - bh;
      const showLbl = i % labelEvery === 0 || i === items.length - 1;
      const lbl = showLbl
        ? `<text x="${x + barW / 2}" y="${H - 10}" text-anchor="middle" font-size="10.5" fill="var(--text-muted)">${escapeHtml(it.label)}</text>`
        : "";
      return `<g>
        <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${bh.toFixed(1)}" rx="4" fill="var(${colorVar})" opacity="${val > 0 ? "0.92" : "0.18"}">
          <title>${escapeHtml(it.label)}: ${fmtBRL(val)} (${it.vendas || 0} vendas)</title>
        </rect>
        ${lbl}
      </g>`;
    })
    .join("");

  return `<svg class="chart-svg" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${gridLines}${bars}</svg>`;
}

async function loadPainel(period = null) {
  if (period) state.painelPeriod = period;
  document.querySelectorAll("#painelPeriodTabs .pill-tab").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-period") === state.painelPeriod);
  });

  try {
    const d = await api(`/painel?periodo=${encodeURIComponent(state.painelPeriod)}`);
    const k = d.kpis;
    const deltaHtml = (v) => {
      const cls = v >= 0 ? "up" : "down";
      const arrow = v >= 0 ? "▲" : "▼";
      return `<div class="kpi-delta ${cls}">${arrow} ${Math.abs(v)}% vs período anterior</div>`;
    };

    document.getElementById("painelKpis").innerHTML = `
      <div class="kpi">
        <div class="kpi-label">Faturado</div>
        <div class="kpi-val tabular">${fmtBRL(k.faturado)}</div>
        ${deltaHtml(k.variacao_faturado_pct)}
      </div>
      <div class="kpi">
        <div class="kpi-label">Vendas concluídas</div>
        <div class="kpi-val tabular">${k.vendas}</div>
        ${deltaHtml(k.variacao_vendas_pct)}
      </div>
      <div class="kpi">
        <div class="kpi-label">Ticket médio</div>
        <div class="kpi-val tabular">${fmtBRL(k.ticket_medio)}</div>
        ${deltaHtml(k.variacao_ticket_pct)}
      </div>
      <div class="kpi" style="cursor:pointer;" onclick="switchTab('estoque')">
        <div class="kpi-label">Estoque em prateleira</div>
        <div class="kpi-val tabular">${fmtBRL(k.valor_estoque_venda || 0)}</div>
        <div class="kpi-desc">${k.total_produtos_ativos || 0} produto(s) ativos · Custo <strong>${fmtBRL(k.valor_estoque_custo || 0)}</strong></div>
      </div>
    `;

    const projBox = document.getElementById("painelProjectionBox");
    if (projBox && d.projecao_mes) {
      const pr = d.projecao_mes;
      const rbt = d.rbt12 || {};
      const lim = rbt.teto_regime || 0;
      const pctLim = lim > 0 ? Math.min(100, Number(((rbt.rbt12 / lim) * 100).toFixed(1))) : 0;
      const fillCls = pctLim >= 90 ? "danger" : pctLim >= 75 ? "warn" : "";
      const canFin = typeof canAccessTab === "function" ? canAccessTab("financeiro") : true;
      const canTrib = typeof canAccessTab === "function" ? canAccessTab("tributacao") : true;
      const showDreCard = canFin && pr.lucro_liquido_dre_atual !== null && pr.lucro_liquido_dre_atual !== undefined;
      const showRbtCard = canTrib && lim > 0;
      projBox.innerHTML = `
        <div class="info-strip-grid">
          <div class="card" style="margin-bottom:0;padding:14px 16px;">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <span class="kpi-label">Projeção do mês atual</span>
              <span class="badge ${pr.usou_media_historica ? "badge-amber" : "badge-blue"}">${pr.usou_media_historica ? "Média 3 meses (< 7d)" : `Dia ${pr.dia_atual}/${pr.dias_no_mes}`}</span>
            </div>
            <div style="font-size:22px;font-weight:800;margin-top:4px;" class="tabular">${fmtBRL(pr.faturamento_projetado)}</div>
            <div class="muted" style="font-size:12px;margin-top:4px;">${escapeHtml(pr.nota || "")}</div>
          </div>
          ${showDreCard ? `
          <div class="card" style="margin-bottom:0;padding:14px 16px;cursor:pointer;" onclick="switchTab('financeiro');switchFinSub('dre');">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <span class="kpi-label">Lucro líquido real do mês (DRE único)</span>
              <span class="badge badge-gray">Ver DRE →</span>
            </div>
            <div style="font-size:22px;font-weight:800;margin-top:4px;color:${pr.lucro_liquido_dre_atual >= 0 ? "var(--success)" : "var(--danger)"};" class="tabular">${fmtBRL(pr.lucro_liquido_dre_atual)}</div>
            <div class="muted" style="font-size:12px;margin-top:4px;">Receita do mês: ${fmtBRL(pr.receita_mes_atual)} (já considera CMV, folha/provisões, perdas e impostos).</div>
          </div>` : ""}
          ${showRbtCard ? `
          <div class="card" style="margin-bottom:0;padding:14px 16px;cursor:pointer;" onclick="switchTab('tributacao');">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <span class="kpi-label">Faturamento 12m (RBT12) · ${escapeHtml(rbt.regime || "")}</span>
              <span class="badge ${pctLim >= 90 ? "badge-red" : pctLim >= 75 ? "badge-amber" : "badge-green"}">${pctLim}% do teto</span>
            </div>
            <div style="font-size:20px;font-weight:800;margin-top:4px;" class="tabular">${fmtBRL(rbt.rbt12 || 0)} <span class="muted" style="font-size:12px;font-weight:500;">/ ${fmtBRL(lim)}</span></div>
            <div class="progress-track"><div class="progress-fill ${fillCls}" style="width:${pctLim}%"></div></div>
          </div>` : ""}
        </div>
      `;
    }

    const al = d.alertas_rapidos;
    const alerts = [];
    if (al.lotes_validade > 0) alerts.push(`<button type="button" class="btn btn-warning btn-sm" onclick="switchTab('validade')">◷ ${al.lotes_validade} lote(s) perto de vencer</button>`);
    if (al.estoque_zerado > 0) alerts.push(`<button type="button" class="btn btn-danger btn-sm" onclick="setProdutosFilter('zerado');switchTab('produtos');">! ${al.estoque_zerado} produto(s) zerado(s)</button>`);
    if (al.estoque_baixo > 0) alerts.push(`<button type="button" class="btn btn-outline btn-sm" onclick="setProdutosFilter('baixo');switchTab('produtos');">${al.estoque_baixo} abaixo do mínimo</button>`);
    if (al.contas_vencidas > 0 && (typeof canAccessTab !== "function" || canAccessTab("financeiro"))) alerts.push(`<button type="button" class="btn btn-danger btn-sm" onclick="switchTab('financeiro');switchFinSub('contas');">${al.contas_vencidas} conta(s) a pagar vencida(s)</button>`);

    document.getElementById("painelAlertStrip").innerHTML = alerts.length
      ? `<div class="alert-box alert-warn" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;"><strong>Atenção hoje na loja:</strong><div class="btn-row">${alerts.join("")}</div></div>`
      : "";

    document.getElementById("painelDaySubtitle").textContent = `${d.periodo_label} (${fmtShortDate(d.data_inicio)} a ${fmtShortDate(d.data_fim)}). Passe o mouse nas barras para ver os valores.`;
    document.getElementById("painelDayChart").innerHTML = renderSvgBarChart(d.faturamento_por_dia, "--chart-bar");

    const payBox = document.getElementById("painelPayChart");
    if (!d.por_forma_pagamento.length) {
      payBox.innerHTML = `<div class="muted" style="padding:20px 0;text-align:center;">Sem vendas registradas neste período.</div>`;
    } else {
      payBox.innerHTML = `<div class="bar-list">${d.por_forma_pagamento
        .map(
          (p) => `
        <div>
          <div class="bar-item-top">
            <strong>${escapeHtml(p.forma)} <span class="muted">(${p.quantidade}x)</span></strong>
            <span class="tabular"><strong>${fmtBRL(p.valor)}</strong> · ${p.percentual}%</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${Math.max(3, p.percentual)}%;"></div></div>
        </div>`
        )
        .join("")}</div>`;
    }

    document.getElementById("painelHourChart").innerHTML = renderSvgBarChart(d.movimento_por_hora, "--chart-bar-2");
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ======================== 2. CLIENTES (CADASTRO E HISTÓRICO) ======================== */
function setClientesFilter(f) {
  state.clientesFilter = f;
  document.querySelectorAll("#clientesFilterTabs .pill-tab").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-cfilter") === f);
  });
  loadClientes();
}

async function loadClientes() {
  try {
    const q = document.getElementById("clientesSearch")?.value.trim() || "";
    const [resumo, rows] = await Promise.all([
      api("/clientes/resumo"),
      api(`/clientes?filtro=${encodeURIComponent(state.clientesFilter)}${q ? `&q=${encodeURIComponent(q)}` : ""}`),
    ]);
    state.customers = rows;

    document.getElementById("clientesKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Clientes ativos</div><div class="kpi-val tabular">${resumo.total_cadastrados}</div><div class="kpi-desc">Disponíveis para identificação no caixa.</div></div>
      <div class="kpi"><div class="kpi-label">Com CPF/CNPJ</div><div class="kpi-val tabular">${resumo.com_documento}</div><div class="kpi-desc">Prontos para emissão de nota identificada.</div></div>
      <div class="kpi"><div class="kpi-label">Com telefone</div><div class="kpi-val tabular">${resumo.com_telefone}</div><div class="kpi-desc">Contato / WhatsApp cadastrado.</div></div>
      <div class="kpi"><div class="kpi-label">Arquivados</div><div class="kpi-val tabular">${resumo.arquivados}</div><div class="kpi-desc">Podem ser reativados a qualquer momento.</div></div>
    `;

    const body = document.getElementById("clientesBody");
    if (!rows.length) {
      body.innerHTML = `<tr><td colspan="5" class="muted" style="text-align:center;padding:22px;">Nenhum cliente encontrado neste filtro.</td></tr>`;
      return;
    }
    body.innerHTML = rows
      .map(
        (c) => `<tr>
        <td><strong>${escapeHtml(c.nome)}</strong><div class="muted" style="font-size:11.5px;">${escapeHtml(c.cpf_cnpj || "Sem CPF/CNPJ")}</div></td>
        <td>${escapeHtml(c.telefone || "-")}</td>
        <td class="muted">${escapeHtml(c.endereco || c.observacoes || "-")}</td>
        <td><span class="badge ${c.ativo ? "badge-green" : "badge-gray"}">${c.ativo ? "Ativo" : "Arquivado"}</span></td>
        <td class="btn-row">
          <button type="button" class="btn btn-primary btn-sm" onclick="openCustomerHistoryModal(${c.id})">Histórico</button>
          <button type="button" class="btn btn-outline btn-sm" onclick="openEditCustomerModal(${c.id})">Editar</button>
          <button type="button" class="btn btn-outline btn-sm" onclick="toggleArchiveCustomer(${c.id})">${c.ativo ? "Arquivar" : "Reativar"}</button>
        </td>
      </tr>`
      )
      .join("");
  } catch (err) {
    toast(err.message, "error");
  }
}

function openNewCustomerModal() {
  openModal(
    "Cadastrar Novo Cliente",
    `<form id="newCustForm">
      <div class="form-row">
        <div class="field"><label>Nome completo</label><input id="ncNome" type="text" required /></div>
        <div class="field"><label>CPF ou CNPJ</label><input id="ncDoc" type="text" placeholder="Opcional" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Telefone / WhatsApp</label><input id="ncTel" type="text" placeholder="(00) 90000-0000" /></div>
        <div class="field"><label>E-mail</label><input id="ncEmail" type="email" placeholder="Opcional" /></div>
      </div>
      <div class="field" style="margin-bottom:10px;"><label>Endereço</label><input id="ncEnd" type="text" placeholder="Opcional" /></div>
      <div class="field" style="margin-bottom:12px;"><label>Observações</label><input id="ncObs" type="text" placeholder="Opcional" /></div>
      <button type="submit" class="btn btn-primary btn-block">Salvar Cliente</button>
    </form>`
  );
  document.getElementById("newCustForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/clientes", {
        method: "POST",
        body: JSON.stringify({
          nome: document.getElementById("ncNome").value.trim(),
          cpf_cnpj: document.getElementById("ncDoc").value.trim() || null,
          telefone: document.getElementById("ncTel").value.trim() || null,
          email: document.getElementById("ncEmail").value.trim() || null,
          endereco: document.getElementById("ncEnd").value.trim() || null,
          observacoes: document.getElementById("ncObs").value.trim() || null,
        }),
      });
      closeModal();
      await loadClientes();
      toast("Cliente cadastrado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openEditCustomerModal(customerId) {
  const c = (state.customers || []).find((x) => x.id === customerId);
  if (!c) return;
  openModal(
    `Editar Cliente — ${c.nome}`,
    `<form id="editCustForm">
      <div class="form-row">
        <div class="field"><label>Nome completo</label><input id="ecNome" type="text" value="${escapeHtml(c.nome)}" required /></div>
        <div class="field"><label>CPF ou CNPJ</label><input id="ecDoc" type="text" value="${escapeHtml(c.cpf_cnpj || "")}" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Telefone / WhatsApp</label><input id="ecTel" type="text" value="${escapeHtml(c.telefone || "")}" /></div>
        <div class="field"><label>E-mail</label><input id="ecEmail" type="email" value="${escapeHtml(c.email || "")}" /></div>
      </div>
      <div class="field" style="margin-bottom:10px;"><label>Endereço</label><input id="ecEnd" type="text" value="${escapeHtml(c.endereco || "")}" /></div>
      <div class="field" style="margin-bottom:12px;"><label>Observações</label><input id="ecObs" type="text" value="${escapeHtml(c.observacoes || "")}" /></div>
      <button type="submit" class="btn btn-primary btn-block">Atualizar Cliente</button>
    </form>`
  );
  document.getElementById("editCustForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/clientes/${customerId}`, {
        method: "PUT",
        body: JSON.stringify({
          nome: document.getElementById("ecNome").value.trim(),
          cpf_cnpj: document.getElementById("ecDoc").value.trim() || null,
          telefone: document.getElementById("ecTel").value.trim() || null,
          email: document.getElementById("ecEmail").value.trim() || null,
          endereco: document.getElementById("ecEnd").value.trim() || null,
          observacoes: document.getElementById("ecObs").value.trim() || null,
        }),
      });
      closeModal();
      await loadClientes();
      toast("Cliente atualizado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function toggleArchiveCustomer(id) {
  try {
    await api(`/clientes/${id}/arquivar`, { method: "POST" });
    await loadClientes();
    toast("Situação do cliente atualizada.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

async function openCustomerHistoryModal(customerId) {
  try {
    const h = await api(`/clientes/${customerId}/compras`);
    const c = h.cliente;
    const rows = h.vendas.length
      ? h.vendas
          .map(
            (v) => `<tr>
          <td>#${v.id}</td>
          <td>${fmtDate(v.data)}</td>
          <td>${escapeHtml(v.formas)}</td>
          <td class="tabular"><strong>${fmtBRL(v.total)}</strong></td>
          <td><span class="badge ${v.status === "CONCLUIDA" ? "badge-green" : "badge-red"}">${escapeHtml(v.status)}</span></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted" style="text-align:center;padding:16px;">Nenhuma compra identificada para este cliente ainda.</td></tr>`;

    openModal(
      `Histórico de Compras — ${c.nome}`,
      `<div class="grid-2" style="margin-bottom:12px;">
        <div class="kpi"><div class="kpi-label">Compras concluídas</div><div class="kpi-val tabular">${h.total_compras}</div></div>
        <div class="kpi"><div class="kpi-label">Total acumulado</div><div class="kpi-val tabular" style="color:var(--success);">${fmtBRL(h.total_gasto)}</div></div>
      </div>
      <div class="table-wrap">
        <table><thead><tr><th>Venda</th><th>Data</th><th>Pagamento</th><th>Total</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table>
      </div>`,
      true
    );
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 3. PRODUTOS (ABAS + PAGINAÇÃO + GRUPO FISCAL) ======================== */
function setProdutosFilter(f) {
  const prev = state.produtosFilter;
  state.produtosFilter = f;
  state.produtosPage = 1;
  document.querySelectorAll("#produtosFilterTabs .pill-tab").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-pfilter") === f);
  });
  if (f === "sem_cest" || prev === "sem_cest") {
    loadProdutosTab();
  } else {
    renderProdutosTable();
  }
}

function resetProdPageAndRender() {
  state.produtosPage = 1;
  renderProdutosTable();
}

function changeProdPage(delta) {
  state.produtosPage = Math.max(1, state.produtosPage + delta);
  renderProdutosTable();
}

let _produtosLoadSeq = 0;

async function loadProdutosTab() {
  const reqSeq = ++_produtosLoadSeq;
  try {
    const canTrib = typeof canAccessTab === "function" ? canAccessTab("tributacao") : true;
    const canCaixaGrupos = typeof canAccessBalcao === "function" ? canAccessBalcao() : false;
    const isContador = state.user?.role === "CONTADOR";
    const btnNovo = document.getElementById("btnNovoProduto");
    if (btnNovo) btnNovo.classList.toggle("hidden", isContador);
    const filterNow = state.produtosFilter;
    const prodUrl = filterNow === "sem_cest" ? "/produtos?sem_cest=true" : "/produtos";
    const grpPromise = canTrib
      ? api("/tributacao/grupos").catch(() => ({ grupos: [] }))
      : canCaixaGrupos
        ? api("/caixa/grupos-fiscais").catch(() => ({ grupos: [] }))
        : Promise.resolve({ grupos: state.fiscalGroups || [] });
    const [prods, grpData] = await Promise.all([api(prodUrl), grpPromise]);
    if (reqSeq !== _produtosLoadSeq) return;
    if (filterNow === "sem_cest") {
      state.produtosSemCestList = prods;
    } else {
      state.products = prods;
      state.produtosSemCestList = null;
    }
    state.fiscalGroups = grpData.grupos || [];
    renderProdutosTable();
  } catch (err) {
    if (reqSeq === _produtosLoadSeq) toast(err.message, "error");
  }
}

function renderProdutosTable() {
  const isContador = state.user?.role === "CONTADOR";
  const q = (document.getElementById("produtosSearch")?.value || "").trim().toLowerCase();
  const baseList = state.produtosFilter === "sem_cest" && Array.isArray(state.produtosSemCestList)
    ? state.produtosSemCestList
    : state.products;
  let list = baseList.filter((p) => {
    if (q && !(p.nome.toLowerCase().includes(q) || (p.ean || "").toLowerCase().includes(q) || (p.codigo_interno || "").toLowerCase().includes(q) || (p.ncm || "").toLowerCase().includes(q))) {
      return false;
    }
    if (state.produtosFilter === "baixo") return p.estoque_atual > 0 && p.estoque_atual <= p.estoque_minimo;
    if (state.produtosFilter === "zerado") return p.estoque_atual <= 0;
    return true;
  });

  const sub = document.getElementById("produtosCountSubtitle");
  if (sub) {
    sub.textContent = isContador
      ? `${list.length} item(ns) no filtro atual. Modo fiscal do Contador: clique em "Editar Fiscal" para ajustar NCM, CEST, Origem e Grupo Fiscal.`
      : `${list.length} item(ns) no filtro atual (${state.products.length || baseList.length} cadastrados). A margem bruta já vem calculada.`;
  }

  const pageSize = 15;
  const totalPages = Math.max(1, Math.ceil(list.length / pageSize));
  if (state.produtosPage > totalPages) state.produtosPage = totalPages;
  const start = (state.produtosPage - 1) * pageSize;
  const pageItems = list.slice(start, start + pageSize);

  document.getElementById("produtosPageInfo").textContent = `Página ${state.produtosPage} de ${totalPages}`;
  document.getElementById("btnProdPrev").disabled = state.produtosPage <= 1;
  document.getElementById("btnProdNext").disabled = state.produtosPage >= totalPages;

  const body = document.getElementById("produtosBody");
  if (!pageItems.length) {
    body.innerHTML = `<tr><td colspan="8" class="muted" style="text-align:center;padding:20px;">Nenhum produto encontrado.</td></tr>`;
    return;
  }

  body.innerHTML = pageItems
    .map((p) => {
      const sit = p.estoque_atual <= 0 ? '<span class="badge badge-red">Zerado</span>' : p.estoque_atual <= p.estoque_minimo ? '<span class="badge badge-amber">Abaixo do mínimo</span>' : '<span class="badge badge-green">Em dia</span>';
      const actionsHtml = isContador
        ? `<button type="button" class="btn btn-primary btn-sm" onclick="openEditProductFiscalModal(${p.id})">🏷️ Editar Fiscal</button>`
        : `<button type="button" class="btn btn-outline btn-sm" onclick="openEditProductModal(${p.id})">✏️ Editar</button>
           <button type="button" class="btn btn-outline btn-sm" onclick="openProductBatchModal(${p.id})">+ Lote</button>
           <button type="button" class="btn btn-outline btn-sm" onclick="openAdjustStockModal(${p.id})">Ajuste</button>
           <button type="button" class="btn btn-outline btn-sm" onclick="openKardexModal(${p.id})">Kardex</button>`;
      return `<tr>
        <td>
          <strong>${escapeHtml(p.nome)}</strong>
          ${p.status === "PENDENTE_REVISAO" ? ' <span class="badge badge-amber">Revisar</span>' : ""}
          <div class="muted" style="font-size:11.5px;">${escapeHtml(p.ean || p.codigo_interno || "Sem código")} · ${escapeHtml(p.categoria)} · NCM ${escapeHtml(p.ncm || "-")}${p.cest ? ` · CEST ${escapeHtml(p.cest)}` : ""}</div>
        </td>
        <td><span class="badge ${p.tipo_produto === "PREPARO" ? "badge-red" : "badge-blue"}">${p.tipo_produto === "PREPARO" ? "Preparo" : "Consumo"}</span></td>
        <td class="tabular">${p.custo_atual !== null ? fmtBRL(p.custo_atual) : '<span class="muted">Restrito</span>'}</td>
        <td class="tabular"><strong>${fmtBRL(p.preco_efetivo)}</strong>${p.preco_promocional ? ` <span class="badge badge-amber">PROMO</span>` : ""}</td>
        <td class="tabular">${p.margem !== null ? `${p.margem}%` : "-"}</td>
        <td class="tabular"><strong>${p.estoque_atual}</strong> ${escapeHtml(p.unidade)}</td>
        <td>${sit}</td>
        <td class="btn-row">${actionsHtml}</td>
      </tr>`;
    })
    .join("");
}

function calcMarginMarkupHint(custoVal, precoVal) {
  const c = Number(custoVal || 0);
  const p = Number(precoVal || 0);
  if (p <= 0) return "Informe o preço de venda para ver Margem e Markup.";
  const margem = ((p - c) / p) * 100;
  const markup = c > 0 ? ((p - c) / c) * 100 : 100;
  const warn = p < c ? " · ⚠ Preço abaixo do custo!" : "";
  return `Margem real sobre venda: <strong>${margem.toFixed(1)}%</strong> · Markup sobre custo: <strong>${markup.toFixed(1)}%</strong>${warn}`;
}

function openNewProductModal() {
  const grpOpts = state.fiscalGroups.map((g) => `<option value="${g.id}">${escapeHtml(g.nome)}</option>`).join("");
  openModal(
    "Cadastrar Novo Produto",
    `<form id="newProdForm">
      <div class="form-row">
        <div class="field"><label>Nome</label><input id="npNome" type="text" required /></div>
        <div class="field"><label>EAN / Código de barras</label><input id="npEan" type="text" /></div>
        <div class="field"><label>NCM (8 dígitos)</label><input id="npNcm" type="text" maxlength="10" placeholder="Ex.: 22021000" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Custo (R$)</label><input id="npCusto" type="number" step="0.01" min="0" value="0" required oninput="document.getElementById('npMarginHint').innerHTML=calcMarginMarkupHint(this.value, document.getElementById('npPreco').value)" /></div>
        <div class="field"><label>Preço de Venda (R$)</label><input id="npPreco" type="number" step="0.01" min="0.01" required oninput="document.getElementById('npMarginHint').innerHTML=calcMarginMarkupHint(document.getElementById('npCusto').value, this.value)" /></div>
        <div class="field"><label>Estoque Inicial</label><input id="npEst" type="number" step="0.01" min="0" value="0" /></div>
        <div class="field"><label>Estoque Mínimo</label><input id="npMin" type="number" step="0.01" min="0" value="5" /></div>
      </div>
      <div id="npMarginHint" class="muted" style="font-size:12px;margin:-4px 0 10px;">Informe o preço de venda para ver Margem e Markup.</div>
      <div id="npBelowCostBox" class="alert-box alert-danger hidden" style="margin-bottom:10px;">
        <strong>⚠ Preço de venda abaixo do custo!</strong> Confirme e informe o motivo para cadastrar com prejuízo intencional.
        <label style="display:flex;align-items:center;gap:6px;margin-top:6px;font-size:12px;cursor:pointer;">
          <input type="checkbox" id="npConfirmBelowCost" /> Confirmo o cadastro com preço abaixo do custo
        </label>
        <input id="npMotivoPreco" type="text" maxlength="255" placeholder="Motivo (mín. 5 caracteres)" style="margin-top:6px;width:100%;" />
      </div>
      <div class="form-row">
        <div class="field"><label>Tipo de Validade</label><select id="npTipo"><option value="CONSUMO_IMEDIATO">CONSUMO_IMEDIATO (promoção ≤ 1d)</option><option value="PREPARO">PREPARO (descarte ≤ 5d)</option></select></div>
        <div class="field"><label>Grupo Fiscal</label><select id="npGrupo"><option value="">Usar grupo padrão da loja</option>${grpOpts}</select></div>
        <div class="field"><label>Categoria</label><input id="npCat" type="text" value="Mercearia" /></div>
        <div class="field"><label>Unidade</label><input id="npUn" type="text" value="UN" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>CEST (7 dígitos · ST)</label><input id="npCest" type="text" maxlength="10" placeholder="Ex.: 0300700" /></div>
        <div class="field"><label>Origem Mercadoria</label><select id="npOrigem"><option value="0">0 — Nacional</option><option value="1">1 — Estrangeira (Importação direta)</option><option value="2">2 — Estrangeira (Mercado interno)</option><option value="5">5 — Nacional (Imp. ≤ 40%)</option></select></div>
        <div class="field"><label>cClassTrib (IBS/CBS)</label><input id="npCclass" type="text" maxlength="20" placeholder="Opcional" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Validade do lote inicial (opcional)</label><input id="npVal" type="date" /></div>
        <div class="field"><label>Código do lote inicial</label><input id="npLote" type="text" placeholder="Ex.: L-001" /></div>
        <div class="field"><label>Código PLU Balança (opcional)</label><input id="npPlu" type="text" placeholder="Ex.: 00123" /></div>
      </div>
      <label class="switch-row" style="margin-bottom:12px;">
        <div><strong>Vendido por peso (KG / Balança)</strong><span>Abre o peso rápido no Caixa e lê etiquetas EAN-13 começando com 2.</span></div>
        <input type="checkbox" id="npPeso" />
      </label>
      <button type="submit" class="btn btn-primary btn-block">Salvar Produto</button>
    </form>`,
    true
  );
  const updateNewProdHints = () => {
    const c = Number(document.getElementById("npCusto")?.value || 0);
    const p = Number(document.getElementById("npPreco")?.value || 0);
    const h = document.getElementById("npMarginHint");
    if (h) h.innerHTML = calcMarginMarkupHint(c, p);
    const belowBox = document.getElementById("npBelowCostBox");
    if (belowBox) belowBox.classList.toggle("hidden", !(c > 0 && p > 0 && p < c));
  };
  document.getElementById("npCusto")?.addEventListener("input", updateNewProdHints);
  document.getElementById("npPreco")?.addEventListener("input", updateNewProdHints);
  document.getElementById("newProdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const grp = document.getElementById("npGrupo").value;
      const peso = Boolean(document.getElementById("npPeso").checked);
      const un = document.getElementById("npUn").value.trim() || (peso ? "KG" : "UN");
      const npCustoVal = Number(document.getElementById("npCusto").value || 0);
      const npPrecoVal = Number(document.getElementById("npPreco").value);
      const npPayload = {
        nome: document.getElementById("npNome").value.trim(),
        ean: document.getElementById("npEan").value.trim() || null,
        ncm: document.getElementById("npNcm").value.trim() || null,
        cest: document.getElementById("npCest").value.trim() || null,
        origem: document.getElementById("npOrigem").value || "0",
        c_class_trib: document.getElementById("npCclass").value.trim() || null,
        custo_atual: npCustoVal,
        preco_venda: npPrecoVal,
        estoque_atual: Number(document.getElementById("npEst").value || 0),
        estoque_minimo: Number(document.getElementById("npMin").value || 0),
        tipo_produto: document.getElementById("npTipo").value,
        fiscal_group_id: grp ? Number(grp) : null,
        categoria: document.getElementById("npCat").value.trim() || "Geral",
        unidade: un,
        vendido_por_peso: peso,
        codigo_balanca: document.getElementById("npPlu").value.trim() || null,
        data_validade_inicial: document.getElementById("npVal").value || null,
        codigo_lote_inicial: document.getElementById("npLote").value.trim() || null,
      };
      if (npCustoVal > 0 && npPrecoVal < npCustoVal) {
        npPayload.confirmar_abaixo_custo = Boolean(document.getElementById("npConfirmBelowCost")?.checked);
        npPayload.motivo_preco = document.getElementById("npMotivoPreco")?.value.trim() || null;
      }
      await api("/produtos", {
        method: "POST",
        body: JSON.stringify(npPayload),
      });
      closeModal();
      await loadProdutosTab();
      toast("Produto cadastrado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openEditProductFiscalModal(prodId) {
  const pool = Array.isArray(state.produtosSemCestList) ? state.produtosSemCestList : state.products;
  const p = pool.find((x) => x.id === prodId) || state.products.find((x) => x.id === prodId);
  if (!p) { toast("Produto não encontrado.", "error"); return; }
  const grpOpts = (state.fiscalGroups || [])
    .map((g) => `<option value="${g.id}" ${p.fiscal_group_id === g.id ? "selected" : ""}>${escapeHtml(g.nome)}</option>`)
    .join("");
  openModal(
    `Classificação Fiscal — ${p.nome}`,
    `<div class="alert-box alert-info" style="margin-bottom:10px;">
       Edição fiscal exclusiva: altere NCM, CEST, Origem, Grupo Fiscal e cClassTrib sem alterar preço, custo ou estoque.
     </div>
     <form id="editProdFiscalForm">
      <div class="form-row">
        <div class="field"><label>NCM (8 dígitos)</label><input id="epfNcm" type="text" maxlength="10" value="${escapeHtml(p.ncm || "")}" placeholder="Ex.: 22021000" /></div>
        <div class="field"><label>CEST (7 dígitos · ST)</label><input id="epfCest" type="text" maxlength="10" value="${escapeHtml(p.cest || "")}" placeholder="Ex.: 0300700" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Grupo Fiscal</label><select id="epfGrupo"><option value="">Usar grupo padrão da loja</option>${grpOpts}</select></div>
        <div class="field"><label>Origem Mercadoria</label><select id="epfOrigem"><option value="0" ${String(p.origem || "0") === "0" ? "selected" : ""}>0 — Nacional</option><option value="1" ${String(p.origem) === "1" ? "selected" : ""}>1 — Estrangeira (Importação direta)</option><option value="2" ${String(p.origem) === "2" ? "selected" : ""}>2 — Estrangeira (Mercado interno)</option><option value="5" ${String(p.origem) === "5" ? "selected" : ""}>5 — Nacional (Imp. ≤ 40%)</option></select></div>
      </div>
      <div class="form-row">
        <div class="field"><label>cClassTrib (IBS/CBS)</label><input id="epfCclass" type="text" maxlength="20" value="${escapeHtml(p.c_class_trib || "")}" placeholder="Opcional" /></div>
        <div class="field"><label>CST IBS/CBS</label><input id="epfIbsCst" type="text" maxlength="10" value="${escapeHtml(p.ibs_cbs_cst || "")}" placeholder="Opcional" /></div>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:10px;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Cancelar</button>
        <button type="submit" class="btn btn-primary">Salvar classificação fiscal</button>
      </div>
    </form>`
  );
  document.getElementById("editProdFiscalForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const grpVal = document.getElementById("epfGrupo").value;
      await api(`/produtos/${prodId}/fiscal`, {
        method: "PUT",
        body: JSON.stringify({
          ncm: document.getElementById("epfNcm").value.trim() || null,
          cest: document.getElementById("epfCest").value.trim() || null,
          origem: document.getElementById("epfOrigem").value || "0",
          fiscal_group_id: grpVal ? Number(grpVal) : null,
          c_class_trib: document.getElementById("epfCclass").value.trim() || null,
          ibs_cbs_cst: document.getElementById("epfIbsCst").value.trim() || null,
        }),
      });
      closeModal();
      await loadProdutosTab();
      toast("Classificação fiscal atualizada!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openEditProductModal(prodId) {
  if (state.user?.role === "CONTADOR") {
    return openEditProductFiscalModal(prodId);
  }
  const pool = Array.isArray(state.produtosSemCestList) ? state.produtosSemCestList : state.products;
  const p = pool.find((x) => x.id === prodId) || state.products.find((x) => x.id === prodId);
  if (!p) { toast("Produto não encontrado.", "error"); return; }
  const isAdmin = state.user?.role === "ADMIN";
  const canEditFiscalGroup = Array.isArray(state.fiscalGroups) && state.fiscalGroups.length > 0;
  const grpOpts = state.fiscalGroups
    .map((g) => `<option value="${g.id}" ${p.fiscal_group_id === g.id ? "selected" : ""}>${escapeHtml(g.nome)}</option>`)
    .join("");
  const grpFieldHtml = canEditFiscalGroup
    ? `<select id="epGrupo"><option value="">Usar grupo padrão da loja</option>${grpOpts}</select>`
    : `<input type="text" value="${p.fiscal_group_id ? `Grupo #${p.fiscal_group_id} (mantido)` : "Grupo padrão (mantido)"}" disabled /><input type="hidden" id="epGrupoKeep" value="1" />`;
  const origCusto = Number(p.custo_atual || 0);
  const origPreco = Number(p.preco_venda || 0);

  openModal(
    `Editar Produto — ${p.nome}`,
    `<form id="editProdForm">
      <div class="form-row">
        <div class="field"><label>Nome</label><input id="epNome" type="text" value="${escapeHtml(p.nome)}" required /></div>
        <div class="field"><label>EAN / Código de barras</label><input id="epEan" type="text" value="${escapeHtml(p.ean || "")}" /></div>
        <div class="field"><label>NCM (8 dígitos)</label><input id="epNcm" type="text" maxlength="10" value="${escapeHtml(p.ncm || "")}" placeholder="Ex.: 22021000" /></div>
      </div>
      <div class="form-row">
        <div class="field">
          <label>Custo Médio (R$) · via NF-e/Lotes</label>
          <input id="epCusto" type="number" step="0.01" min="0" value="${origCusto.toFixed(2)}" readonly style="background:var(--surface-alt);" oninput="updateEditProductHints()" />
        </div>
        <div class="field"><label>Preço de Venda (R$)</label><input id="epPreco" type="number" step="0.01" min="0.01" value="${origPreco.toFixed(2)}" required oninput="updateEditProductHints()" /></div>
        <div class="field"><label>Estoque Mínimo</label><input id="epMin" type="number" step="0.01" min="0" value="${Number(p.estoque_minimo || 0)}" /></div>
      </div>
      <div id="epMarginHint" class="muted" style="font-size:12px;margin:-4px 0 8px;">${calcMarginMarkupHint(origCusto, origPreco)}</div>
      ${isAdmin ? `
      <label class="switch-row" style="margin-bottom:8px;padding:6px 10px;">
        <div><strong style="font-size:12px;">Ajuste excepcional de custo (Admin · auditado)</strong><span style="font-size:11px;">O custo normalmente é atualizado por NF-e e Lotes. Marque só para correção contábil.</span></div>
        <input type="checkbox" id="epUnlockCost" onchange="toggleEditCostUnlock()" />
      </label>
      <div id="epCostReasonWrap" class="field hidden" style="margin-bottom:8px;">
        <label>Motivo do ajuste manual de custo (mín. 5 caracteres)</label>
        <input id="epMotivoCusto" type="text" placeholder="Ex.: Correção de custo inicial de inventário" />
      </div>` : ""}
      <div id="epBelowCostBox" class="alert-box alert-danger ${origPreco < origCusto ? "" : "hidden"}" style="margin-bottom:10px;">
        <strong>⚠ Atenção: Preço de venda abaixo do custo!</strong>
        <label style="display:flex;align-items:center;gap:6px;margin-top:6px;font-weight:700;cursor:pointer;">
          <input type="checkbox" id="epConfirmBelowCost" /> Confirmo que desejo vender abaixo do custo
        </label>
        <div class="field" style="margin-top:6px;">
          <label>Motivo obrigatório (mín. 5 caracteres)</label>
          <input id="epMotivoPreco" type="text" placeholder="Ex.: Liquidação de estoque / campanha promocional" />
        </div>
      </div>
      <div class="form-row">
        <div class="field"><label>Tipo de Validade</label><select id="epTipo"><option value="CONSUMO_IMEDIATO" ${p.tipo_produto === "CONSUMO_IMEDIATO" ? "selected" : ""}>CONSUMO_IMEDIATO (promoção ≤ 1d)</option><option value="PREPARO" ${p.tipo_produto === "PREPARO" ? "selected" : ""}>PREPARO (descarte ≤ 5d)</option></select></div>
        <div class="field"><label>Grupo Fiscal</label>${grpFieldHtml}</div>
        <div class="field"><label>Categoria</label><input id="epCat" type="text" value="${escapeHtml(p.categoria || "Mercearia")}" /></div>
        <div class="field"><label>Unidade</label><input id="epUn" type="text" value="${escapeHtml(p.unidade || "UN")}" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>CEST (7 dígitos)</label><input id="epCest" type="text" maxlength="10" value="${escapeHtml(p.cest || "")}" placeholder="Opcional" /></div>
        <div class="field"><label>Origem Mercadoria</label><select id="epOrigem"><option value="0" ${String(p.origem || "0") === "0" ? "selected" : ""}>0 — Nacional</option><option value="1" ${String(p.origem) === "1" ? "selected" : ""}>1 — Estrangeira (Importação direta)</option><option value="2" ${String(p.origem) === "2" ? "selected" : ""}>2 — Estrangeira (Mercado interno)</option><option value="5" ${String(p.origem) === "5" ? "selected" : ""}>5 — Nacional (Imp. ≤ 40%)</option></select></div>
        <div class="field"><label>cClassTrib (IBS/CBS)</label><input id="epCclass" type="text" maxlength="20" value="${escapeHtml(p.c_class_trib || "")}" placeholder="Opcional" /></div>
        <div class="field"><label>Código Balança / PLU</label><input id="epPlu" type="text" value="${escapeHtml(p.codigo_balanca || "")}" placeholder="Ex.: 00123" /></div>
      </div>
      <label class="switch-row" style="margin-bottom:12px;">
        <div><strong>Vendido por peso (KG / Balança)</strong><span>Abre o peso rápido no Caixa e lê etiquetas EAN-13 começando com 2.</span></div>
        <input type="checkbox" id="epPeso" ${p.vendido_por_peso ? "checked" : ""} />
      </label>
      <div style="display:flex;gap:8px;justify-content:flex-end;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Cancelar</button>
        <button type="submit" class="btn btn-primary">Salvar alterações</button>
      </div>
    </form>`,
    true
  );

  window.updateEditProductHints = () => {
    const c = Number(document.getElementById("epCusto")?.value || 0);
    const pr = Number(document.getElementById("epPreco")?.value || 0);
    const hint = document.getElementById("epMarginHint");
    if (hint) hint.innerHTML = calcMarginMarkupHint(c, pr);
    const bc = document.getElementById("epBelowCostBox");
    if (bc) bc.classList.toggle("hidden", !(pr > 0 && pr < c));
  };

  window.toggleEditCostUnlock = () => {
    const unlocked = Boolean(document.getElementById("epUnlockCost")?.checked);
    const inp = document.getElementById("epCusto");
    const rw = document.getElementById("epCostReasonWrap");
    if (inp) {
      inp.readOnly = !unlocked;
      inp.style.background = unlocked ? "" : "var(--surface-alt)";
      if (!unlocked) inp.value = origCusto.toFixed(2);
    }
    if (rw) rw.classList.toggle("hidden", !unlocked);
    updateEditProductHints();
  };

  document.getElementById("editProdForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const keepGrp = Boolean(document.getElementById("epGrupoKeep"));
      const grpEl = document.getElementById("epGrupo");
      const unlockCost = Boolean(document.getElementById("epUnlockCost")?.checked);
      const newCusto = Number(document.getElementById("epCusto").value || 0);
      const newPreco = Number(document.getElementById("epPreco").value);
      const payload = {
        nome: document.getElementById("epNome").value.trim(),
        ean: document.getElementById("epEan").value.trim() || null,
        ncm: document.getElementById("epNcm").value.trim() || null,
        cest: document.getElementById("epCest").value.trim() || null,
        origem: document.getElementById("epOrigem").value || "0",
        c_class_trib: document.getElementById("epCclass").value.trim() || null,
        preco_venda: newPreco,
        estoque_minimo: Number(document.getElementById("epMin").value || 0),
        tipo_produto: document.getElementById("epTipo").value,
        categoria: document.getElementById("epCat").value.trim() || "Geral",
        unidade: document.getElementById("epUn").value.trim() || "UN",
        vendido_por_peso: Boolean(document.getElementById("epPeso").checked),
        codigo_balanca: document.getElementById("epPlu").value.trim() || null,
      };
      if (unlockCost && Math.abs(newCusto - origCusto) > 0.0001) {
        payload.custo_atual = newCusto;
        payload.forcar_ajuste_custo = true;
        payload.motivo_ajuste_custo = document.getElementById("epMotivoCusto")?.value.trim() || null;
      }
      if (newPreco < (unlockCost ? newCusto : origCusto)) {
        payload.confirmar_abaixo_custo = Boolean(document.getElementById("epConfirmBelowCost")?.checked);
        payload.motivo_preco = document.getElementById("epMotivoPreco")?.value.trim() || null;
      }
      if (!keepGrp && grpEl) {
        payload.fiscal_group_id = grpEl.value ? Number(grpEl.value) : null;
      }
      await api(`/produtos/${prodId}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      closeModal();
      await loadProdutosTab();
      toast("Produto atualizado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openProductBatchModal(prodId, prodNome = null) {
  const nome = prodNome || state.products.find((x) => x.id === prodId)?.nome || `Produto #${prodId}`;
  openModal(
    `Novo Lote — ${nome}`,
    `<form id="newBatchForm">
      <div class="form-row">
        <div class="field"><label>Código do Lote</label><input id="nbCod" type="text" required placeholder="Ex.: L-2026-12" /></div>
        <div class="field"><label>Quantidade</label><input id="nbQtd" type="number" step="0.01" min="0.01" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Data de Validade</label><input id="nbVal" type="date" required /></div>
        <div class="field"><label>Custo Unitário (R$)</label><input id="nbCusto" type="number" step="0.01" min="0" required /></div>
      </div>
      <button type="submit" class="btn btn-primary btn-block">Adicionar Lote</button>
    </form>`
  );
  document.getElementById("newBatchForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/produtos/${prodId}/lotes`, {
        method: "POST",
        body: JSON.stringify({
          codigo_lote: document.getElementById("nbCod").value.trim(),
          quantidade: Number(document.getElementById("nbQtd").value),
          data_validade: document.getElementById("nbVal").value,
          custo_unitario: Number(document.getElementById("nbCusto").value),
        }),
      });
      closeModal();
      await loadProdutosTab();
      toast("Lote adicionado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openAdjustStockModal(prodId, prodNome = null) {
  const nome = prodNome || state.products.find((x) => x.id === prodId)?.nome || `Produto #${prodId}`;
  openModal(
    `Ajuste Manual de Estoque — ${nome}`,
    `<form id="adjStockForm">
      <div class="field" style="margin-bottom:10px;"><label>Quantidade (+ entrada ou − saída)</label><input id="asQtd" type="number" step="0.01" required placeholder="Ex.: 5 ou -2" /></div>
      <div class="field" style="margin-bottom:12px;"><label>Motivo obrigatório</label><input id="asMotivo" type="text" minlength="3" required placeholder="Ex.: Inventário físico, quebra..." /></div>
      <button type="submit" class="btn btn-primary btn-block">Registrar Ajuste</button>
    </form>`
  );
  document.getElementById("adjStockForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/produtos/${prodId}/ajuste`, {
        method: "POST",
        body: JSON.stringify({ quantidade: Number(document.getElementById("asQtd").value), motivo: document.getElementById("asMotivo").value.trim() }),
      });
      closeModal();
      await loadProdutosTab();
      toast("Ajuste de estoque registrado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function openKardexModal(prodId) {
  try {
    const k = await api(`/produtos/${prodId}/kardex`);
    const rows = k.movimentacoes.length
      ? k.movimentacoes
          .map(
            (m) => `<tr>
          <td>${fmtDate(m.data)}</td>
          <td><span class="badge ${m.delta >= 0 ? "badge-green" : "badge-red"}">${escapeHtml(m.tipo)}</span></td>
          <td class="tabular">${m.delta >= 0 ? "+" : ""}${m.delta}</td>
          <td class="tabular">${m.saldo_anterior}</td>
          <td class="tabular"><strong>${m.saldo_acumulado}</strong></td>
          <td>${escapeHtml(m.motivo || "-")}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">Sem movimentações registradas.</td></tr>`;
    openModal(
      `Ficha Kardex — ${k.produto_nome} (Saldo: ${k.estoque_atual})`,
      `<div class="table-wrap"><table><thead><tr><th>Data</th><th>Tipo</th><th>Delta</th><th>Saldo Ant.</th><th>Saldo Acum.</th><th>Motivo</th></tr></thead><tbody>${rows}</tbody></table></div>`,
      true
    );
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 4. ESTOQUE (KPIs VENDA + CUSTO + MOVIMENTAÇÕES) ======================== */
async function loadEstoque() {
  try {
    const inc = Boolean(document.getElementById("chkEstoqueIncluirVendas")?.checked);
    const r = await api(`/produtos/resumo-estoque?incluir_vendas=${inc}`);
    const k = r.kpis;
    document.getElementById("estoqueKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Produtos ativos</div><div class="kpi-val tabular">${k.produtos_ativos}</div><div class="kpi-desc">No cadastro e disponíveis para venda.</div></div>
      <div class="kpi"><div class="kpi-label">Abaixo do mínimo</div><div class="kpi-val tabular" style="color:var(--warning);">${k.abaixo_minimo}</div><div class="kpi-desc">Ainda tem, mas é hora de repor sem correr.</div></div>
      <div class="kpi"><div class="kpi-label">Sem estoque</div><div class="kpi-val tabular" style="color:var(--danger);">${k.sem_estoque}</div><div class="kpi-desc">Não dá para vender o que está zerado.</div></div>
      <div class="kpi"><div class="kpi-label">Valor total em prateleira</div><div class="kpi-val tabular">${fmtBRL(k.valor_total_venda)}</div><div class="kpi-desc">A preço de venda.${k.valor_total_custo !== null ? ` A custo: <strong>${fmtBRL(k.valor_total_custo)}</strong> (usado pelo contador).` : ""}</div></div>
    `;
    const body = document.getElementById("estoqueMovsBody");
    body.innerHTML = r.movimentacoes.length
      ? r.movimentacoes
          .map(
            (m) => `<tr>
          <td>${fmtDate(m.data)}</td>
          <td><strong>${escapeHtml(m.produto_nome)}</strong><div class="muted" style="font-size:11px;">${escapeHtml(m.ean || "")}</div></td>
          <td><span class="badge ${m.tipo === "ENTRADA" || m.tipo === "DEVOLUCAO" ? "badge-green" : m.tipo === "PERDA" ? "badge-red" : "badge-blue"}">${escapeHtml(m.tipo)}</span></td>
          <td class="tabular"><strong>${m.quantidade} ${escapeHtml(m.unidade)}</strong></td>
          <td>${escapeHtml(m.motivo || "-")}</td>
          <td><button type="button" class="btn btn-outline btn-sm" onclick="openKardexModal(${m.produto_id})">Ver Kardex</button></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted" style="text-align:center;padding:20px;">Nenhuma movimentação registrada ainda.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 5. VALIDADE COM 4 KPIs FINANCEIROS + AJUSTE DE PREÇO ======================== */
async function loadValidade(win = undefined) {
  if (win !== undefined) state.validadeWindow = win;
  document.querySelectorAll("#validadeWindowTabs .pill-tab").forEach((b) => {
    const bw = Number(b.getAttribute("data-vwin"));
    const active = (state.validadeWindow === null && bw === 0) || (state.validadeWindow === bw);
    b.classList.toggle("active", active);
  });

  try {
    const qs = state.validadeWindow ? `?janela_dias=${state.validadeWindow}` : "";
    const r = await api(`/validade/resumo${qs}`);
    state.validadeLots = r.lotes || [];
    const k = r.kpis;
    document.getElementById("validadeKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Lotes a vencer</div><div class="kpi-val tabular">${k.lotes_a_vencer}</div><div class="kpi-desc">Nos próximos ${r.janela_dias} dias, contando já vencidos.</div></div>
      <div class="kpi"><div class="kpi-label">Já vencidos</div><div class="kpi-val tabular" style="color:${k.ja_vencidos > 0 ? "var(--danger)" : "var(--success)"};">${k.ja_vencidos}</div><div class="kpi-desc">Bloqueados no caixa: retire da prateleira e descarte.</div></div>
      <div class="kpi"><div class="kpi-label">Dinheiro em risco</div><div class="kpi-val tabular" style="color:var(--danger);">${fmtBRL(k.dinheiro_em_risco)}</div><div class="kpi-desc">Custo real dos vencidos e da sobra que tende a encalhar.</div></div>
      <div class="kpi"><div class="kpi-label">Volta com a promoção</div><div class="kpi-val tabular" style="color:var(--success);">${fmtBRL(k.volta_com_promocao)}</div><div class="kpi-desc">Estimativa vendendo no preço promocional sugerido.</div></div>
    `;

    const body = document.getElementById("validadeBody");
    if (!r.lotes.length) {
      body.innerHTML = `<tr><td colspan="7" class="muted" style="text-align:center;padding:24px;">Nenhum lote vencendo nos próximos ${r.janela_dias} dias. Tudo em dia!</td></tr>`;
      return;
    }

    body.innerHTML = r.lotes
      .map((l) => {
        const vencText = l.dias_restantes < 0
          ? `<span class="badge badge-red">Venceu há ${Math.abs(l.dias_restantes)}d</span>`
          : l.dias_restantes === 0
          ? `<span class="badge badge-amber">Vence HOJE</span>`
          : `<span class="badge badge-amber">Faltam ${l.dias_restantes}d</span>`;

        const giroCell = l.vencido
          ? `<span class="badge badge-red">Vencido (bloqueado)</span>`
          : `<div><strong>${Number(l.venda_media_diaria || 0).toFixed(1)}</strong> ${escapeHtml(l.unidade)}/dia</div>
             <div style="font-size:11px;color:${l.qtd_sobra_estimada > 0 ? "var(--danger)" : "var(--success)"};">
               ${l.qtd_sobra_estimada > 0 ? `Sobra est.: <strong>${l.qtd_sobra_estimada} ${escapeHtml(l.unidade)}</strong>` : "Tende a escoar"}
             </div>
             ${l.ultimo_dia_abaixo_custo ? '<span class="badge badge-red" style="margin-top:2px;">Último dia: queima</span>' : ""}`;

        const promoCell = l.pode_promocao
          ? `<div style="display:flex;gap:6px;align-items:center;">
               <input type="number" step="0.05" min="0.05" id="promoVal-${l.batch_id}" value="${(l.preco_sugerido || l.preco_venda).toFixed(2)}" style="width:82px;padding:5px;" />
               ${l.promocao_ativa ? '<span class="badge badge-green">Ativa</span>' : ""}
             </div>
             <div class="muted" style="font-size:10.5px;">Normal ${fmtBRL(l.preco_venda)}${l.promocao_ativa && l.preco_promocional != null ? ` · Atual ${fmtBRL(l.preco_promocional)}` : ""}</div>
             ${l.promocao_desnecessaria || (l.promocao_ativa && l.preco_promocional != null && l.preco_promocional < l.custo_unitario) ? `<div style="font-size:10.5px;color:var(--danger);font-weight:700;margin-top:2px;">⚠ Promoção abaixo do custo — avalie encerrar</div>` : ""}`
          : `<span class="badge badge-red">Não vende</span><div class="muted" style="font-size:10.5px;">Normal ${fmtBRL(l.preco_venda)}</div>`;

        const actionBtn = l.pode_promocao
          ? `<div class="btn-row">
               <button type="button" class="btn btn-warning btn-sm" onclick="applyCustomPromo(${l.batch_id})">Promover</button>
               ${l.promocao_ativa ? `<button type="button" class="btn btn-outline btn-sm" onclick="deactivatePromo(${l.batch_id})">Encerrar</button>` : ""}
               <button type="button" class="btn btn-outline btn-sm" onclick="discardBatchPrompt(${l.batch_id})">Descartar</button>
             </div>`
          : `<button type="button" class="btn btn-danger btn-sm" onclick="discardBatchPrompt(${l.batch_id})">Descartar</button>`;

        return `<tr title="${escapeHtml(l.alerta_giro || "")}">
          <td>
            <strong>${escapeHtml(l.produto_nome)}</strong>
            <div class="muted" style="font-size:11px;">Lote ${escapeHtml(l.codigo_lote)} · <span class="badge ${l.tipo_produto === "PREPARO" ? "badge-red" : "badge-blue"}" style="padding:1px 6px;font-size:10px;">${l.tipo_produto === "PREPARO" ? "Preparo" : "Consumo"}</span></div>
          </td>
          <td>${vencText}<div class="muted" style="font-size:11px;">${fmtShortDate(l.data_validade)}</div></td>
          <td class="tabular"><strong>${l.quantidade}</strong> ${escapeHtml(l.unidade)}</td>
          <td class="tabular" style="color:var(--danger);"><strong>${fmtBRL(l.valor_em_risco ?? l.dinheiro_em_risco ?? 0)}</strong></td>
          <td class="tabular">${giroCell}</td>
          <td class="tabular">${promoCell}</td>
          <td>${actionBtn}</td>
        </tr>`;
      })
      .join("");
  } catch (err) { toast(err.message, "error"); }
}

async function runCheckExpiryNow() {
  try {
    const r = await api("/validade/verificar", { method: "POST" });
    toast(`Validade atualizada: ${r.promocoes_ativadas} promoção(ões) ativa(s), ${r.marcados_descarte} para descarte.`, "ok");
    await loadValidade();
  } catch (err) { toast(err.message, "error"); }
}

async function applyCustomPromo(batchId) {
  const val = Number(document.getElementById(`promoVal-${batchId}`)?.value || 0);
  if (val <= 0) return toast("Informe um preço promocional válido.", "error");
  try {
    const r = await api(`/validade/lotes/${batchId}/promocao`, {
      method: "POST",
      body: JSON.stringify({ preco_promocional: val }),
    });
    toast(`Promoção aplicada (${fmtBRL(r.preco_promocional)})${r.abaixo_piso ? " — atenção: abaixo do piso configurado!" : ""}`, "ok");
    await loadValidade();
  } catch (err) { toast(err.message, "error"); }
}

async function deactivatePromo(batchId) {
  try {
    await api(`/validade/lotes/${batchId}/promocao`, { method: "DELETE" });
    toast("Promoção do lote encerrada! Preço voltou ao valor normal.", "ok");
    await loadValidade();
  } catch (err) { toast(err.message, "error"); }
}

function discardBatchPrompt(batchId, nomeArg = null, saldoArg = null) {
  const lot = (state.validadeLots || []).find((x) => x.batch_id === batchId);
  const nome = nomeArg || lot?.produto_nome || `Lote #${batchId}`;
  const saldoAtual = saldoArg !== null ? saldoArg : (lot?.quantidade ?? null);
  const maxAttr = saldoAtual ? `max="${saldoAtual}" value="${saldoAtual}"` : `placeholder="Deixe vazio para descartar todo o lote"`;
  openModal(
    `Confirmar Descarte Sanitário — ${nome}`,
    `<form id="discardForm">
      <div class="alert-box alert-danger">Baixa a quantidade informada do lote, registra <strong>PERDA</strong> no Kardex/DRE e emite automaticamente a nota fiscal de baixa por perda (<strong>CFOP 5927</strong>).</div>
      <div class="form-row">
        <div class="field"><label>Quantidade a descartar ${saldoAtual ? `(máx. ${saldoAtual})` : ""}</label><input id="discQtd" type="number" step="0.01" min="0.01" ${maxAttr} /></div>
        <div class="field"><label>Motivo do descarte</label><input id="discMotivo" type="text" value="Descarte por vencimento / regra sanitária" required minlength="3" /></div>
      </div>
      <button type="submit" class="btn btn-danger btn-block">Confirmar Descarte &amp; Emitir Baixa CFOP 5927</button>
    </form>`
  );
  document.getElementById("discardForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const qtdRaw = document.getElementById("discQtd")?.value;
      const body = { motivo: document.getElementById("discMotivo").value.trim() };
      if (qtdRaw && Number(qtdRaw) > 0) body.quantidade = Number(qtdRaw);
      const r = await api(`/validade/lotes/${batchId}/descartar`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      closeModal();
      await loadValidade();
      const cfopRef = r.nota_perda_numero || r.nota_baixa_cfop_5927_id;
      const cfopMsg = cfopRef ? ` Nota de perda CFOP 5927 #${cfopRef} emitida.` : "";
      toast(`Descarte registrado (${fmtBRL(r.valor_perda || 0)} em perda).${cfopMsg}`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

/* ======================== 6. NOTAS FISCAIS & INUTILIZAÇÃO ======================== */
function setNotasFilter(key, val) {
  state.notasFilter[key] = val;
  if (key === "status") {
    document.querySelectorAll("#notasStatusTabs .pill-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-nstatus") === val));
  } else {
    document.querySelectorAll("#notasModelTabs .pill-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-nmod") === val));
  }
  loadNotasFiscais();
}

async function loadNotasFiscais() {
  try {
    const qs = new URLSearchParams();
    if (state.notasFilter.status) qs.set("status", state.notasFilter.status);
    if (state.notasFilter.modelo) qs.set("modelo", state.notasFilter.modelo);
    const canEmpresa = typeof canAccessTab === "function" ? canAccessTab("empresa") : true;
    const [allDocs, filteredDocs, pend, health] = await Promise.all([
      api("/fiscal/documentos"),
      api(`/fiscal/documentos${qs.toString() ? `?${qs}` : ""}`),
      api("/fiscal/pendentes-inutilizacao"),
      canEmpresa ? api("/configuracoes/saude-fiscal").catch(() => null) : Promise.resolve(null),
    ]);

    const banner = document.getElementById("notasSimuladorBanner");
    if (health) {
      banner.innerHTML = health.modo_simulador
        ? `<strong>Simulador local SEFAZ ligado (${escapeHtml(health.ambiente)}).</strong> As notas geram XML e DANFE localmente sem valor fiscal. Envie o Certificado Digital A1 e configure o CSC em <strong>Empresa e fiscal</strong> para emitir em produção.`
        : `<strong>Focus NFe conectado (${escapeHtml(health.ambiente)}).</strong> Emissão real habilitada.`;
    } else {
      const amb = (state.storeSettings && state.storeSettings.focus_ambiente) || "homologacao";
      banner.innerHTML = `<strong>Emissão fiscal (${escapeHtml(amb)}).</strong> Acompanhe aqui as notas emitidas, canceladas e faixas pendentes de inutilização.`;
    }

    const aut = allDocs.filter((d) => d.status === "AUTORIZADO").length;
    const rec = allDocs.filter((d) => d.status === "ERRO").length;
    const canc = allDocs.filter((d) => d.status === "CANCELADO").length;
    const taxaRec = allDocs.length ? ((rec / allDocs.length) * 100).toFixed(1) : "0.0";

    document.getElementById("notasKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Autorizadas</div><div class="kpi-val tabular" style="color:var(--success);">${aut}</div><div class="kpi-desc">Notas emitidas com protocolo e XML salvos.</div></div>
      <div class="kpi"><div class="kpi-label">Recusadas / Canceladas</div><div class="kpi-val tabular" style="color:${rec > 0 ? "var(--danger)" : "var(--text)"};">${rec} / ${canc}</div><div class="kpi-desc">Recusadas podem ser reenviadas ou inutilizadas.</div></div>
      <div class="kpi"><div class="kpi-label">Taxa de recusa</div><div class="kpi-val tabular">${taxaRec}%</div><div class="kpi-desc">Sobre ${allDocs.length} documento(s) emitidos no total.</div></div>
    `;

    const pBody = document.getElementById("notasPendentesBody");
    if (!pend.length) {
      pBody.innerHTML = `<tr><td colspan="5" class="muted">Nenhuma faixa pulada ou nota recusada pendente de inutilização.</td></tr>`;
    } else {
      pBody.innerHTML = pend
        .map((p) => {
          const is539 = Boolean(p.rejeicao_539 || p.acao_recomendada === "CONSULTAR_SEFAZ");
          const btn = is539 && p.doc_id
            ? `<button type="button" class="btn btn-primary btn-sm" onclick="consultarSefazDoc(${p.doc_id})">🔍 Consultar na SEFAZ</button>`
            : `<button type="button" class="btn btn-danger btn-sm" onclick="inutilizarFaixaRapida('${p.modelo}', ${p.serie}, ${p.numero_inicial}, ${p.numero_final})">Inutilizar</button>`;
          return `<tr>
          <td><strong>${escapeHtml(p.modelo_label)}</strong></td>
          <td>${p.serie}</td>
          <td class="tabular">${p.numero_inicial === p.numero_final ? p.numero_inicial : `${p.numero_inicial} a ${p.numero_final}`}</td>
          <td><span class="badge ${is539 ? "badge-blue" : "badge-amber"}">${escapeHtml(p.situacao)}</span><div class="muted" style="font-size:11px;">${escapeHtml(p.motivo)}</div></td>
          <td>${btn}</td>
        </tr>`;
        })
        .join("");
    }

    const body = document.getElementById("notasBody");
    if (!filteredDocs.length) {
      body.innerHTML = `<tr><td colspan="6" class="muted" style="text-align:center;padding:20px;">Nenhum documento fiscal neste filtro.</td></tr>`;
      return;
    }
    body.innerHTML = filteredDocs
      .map((d) => {
        const stCls = d.status === "AUTORIZADO" ? "badge-green" : d.status === "CANCELADO" ? "badge-amber" : d.status === "ERRO" ? "badge-red" : "badge-gray";
        return `<tr>
          <td><strong>${d.modelo === "65" ? "NFC-e" : "NF-e"} #${d.numero}</strong><div class="muted" style="font-size:11px;">Série ${d.serie} · ${escapeHtml(d.modo)}</div></td>
          <td>${fmtDate(d.criado_em)}</td>
          <td>${d.sale_id ? `Venda #${d.sale_id}` : "-"}</td>
          <td style="font-size:11.5px;max-width:240px;word-break:break-all;">${escapeHtml(d.chave_acesso || d.ref)}</td>
          <td><span class="badge ${stCls}">${escapeHtml(d.status)}</span></td>
          <td class="btn-row">
            ${d.xml_path ? `<button type="button" class="btn btn-outline btn-sm" onclick="downloadAuthFile('/fiscal/documentos/${d.id}/xml', 'nota_${d.numero}.xml')">XML</button>` : ""}
            ${d.danfe_path ? `<button type="button" class="btn btn-outline btn-sm" onclick="downloadAuthFile('/fiscal/documentos/${d.id}/danfe', 'danfe_${d.numero}.pdf')">DANFE</button>` : ""}
            ${d.status === "AUTORIZADO" ? `<button type="button" class="btn btn-danger btn-sm" onclick="cancelFiscalModal(${d.id}, ${d.numero})">Cancelar</button>` : ""}
          </td>
        </tr>`;
      })
      .join("");
  } catch (err) { toast(err.message, "error"); }
}

async function consultarSefazDoc(docId) {
  try {
    const r = await api(`/fiscal/documentos/${docId}/consultar-sefaz`, { method: "POST" });
    toast(r.orientacao || r.mensagem || "Situação consultada na SEFAZ!", "ok");
    await loadNotasFiscais();
  } catch (err) { toast(err.message, "error"); }
}

async function inutilizarFaixaRapida(modelo, serie, ini, fim, confirmarSalto = false) {
  try {
    await api("/fiscal/inutilizar", {
      method: "POST",
      body: JSON.stringify({
        modelo,
        serie,
        numero_inicial: ini,
        numero_final: fim,
        justificativa: "Inutilizacao de numeracao recusada ou salto de sequencia",
        confirmar_salto: Boolean(confirmarSalto),
      }),
    });
    toast(`Faixa ${ini}–${fim} inutilizada!`, "ok");
    await loadNotasFiscais();
  } catch (err) {
    if (err.status === 409 && !confirmarSalto && String(err.message || "").toLowerCase().includes("salto")) {
      if (window.confirm(`${err.message}\n\nDeseja confirmar explicitamente o salto de sequência?`)) {
        return inutilizarFaixaRapida(modelo, serie, ini, fim, true);
      }
    }
    toast(err.message, "error");
  }
}

function openInutilizarManualModal() {
  let pendingSalto = false;
  openModal(
    "Inutilizar Faixa de Numeração",
    `<form id="inutForm">
      <div id="inutSaltoAlert" class="alert-box alert-warn hidden" style="margin-bottom:10px;"></div>
      <div class="form-row">
        <div class="field"><label>Modelo</label><select id="inMod"><option value="65">NFC-e (65)</option><option value="55">NF-e (55)</option></select></div>
        <div class="field"><label>Série</label><input id="inSer" type="number" value="1" min="1" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Número Inicial</label><input id="inIni" type="number" min="1" required /></div>
        <div class="field"><label>Número Final</label><input id="inFim" type="number" min="1" required /></div>
      </div>
      <div class="field" style="margin-bottom:12px;"><label>Justificativa (mín. 15 caracteres)</label><input id="inJust" type="text" minlength="15" value="Salto de numeracao na sequencia de emissao" required /></div>
      <label id="inutSaltoCheckWrap" class="switch-row hidden" style="margin-bottom:12px;">
        <div><strong>Confirmo explicitamente o salto de numeração</strong><span>A próxima numeração sequencial normal será preservada.</span></div>
        <input type="checkbox" id="inConfirmSalto" />
      </label>
      <button type="submit" id="inutSubmitBtn" class="btn btn-danger btn-block">Inutilizar Numeração</button>
    </form>`
  );
  document.getElementById("inutForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/fiscal/inutilizar", {
        method: "POST",
        body: JSON.stringify({
          modelo: document.getElementById("inMod").value,
          serie: Number(document.getElementById("inSer").value),
          numero_inicial: Number(document.getElementById("inIni").value),
          numero_final: Number(document.getElementById("inFim").value),
          justificativa: document.getElementById("inJust").value.trim(),
          confirmar_salto: Boolean(document.getElementById("inConfirmSalto")?.checked),
        }),
      });
      closeModal();
      await loadNotasFiscais();
      toast("Numeração inutilizada!", "ok");
    } catch (err) {
      if (err.status === 409 && !pendingSalto && String(err.message || "").toLowerCase().includes("salto")) {
        pendingSalto = true;
        const box = document.getElementById("inutSaltoAlert");
        const wrap = document.getElementById("inutSaltoCheckWrap");
        if (box) { box.textContent = err.message; box.classList.remove("hidden"); }
        if (wrap) wrap.classList.remove("hidden");
        return;
      }
      toast(err.message, "error");
    }
  });
}

function openEmitFiscalModal() {
  openModal(
    "Emitir NFC-e / NF-e de Venda",
    `<form id="emitFiscForm">
      <div class="form-row">
        <div class="field"><label>ID da Venda</label><input id="efSaleId" type="number" min="1" required /></div>
        <div class="field"><label>Modelo</label><select id="efMod"><option value="65">NFC-e (65)</option><option value="55">NF-e (55)</option></select></div>
      </div>
      <div class="field" style="margin-bottom:12px;"><label>CPF/CNPJ do consumidor (opcional)</label><input id="efDoc" type="text" /></div>
      <button type="submit" class="btn btn-primary btn-block">Emitir Documento Fiscal</button>
    </form>`
  );
  document.getElementById("emitFiscForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const doc = await api("/fiscal/emitir", {
        method: "POST",
        body: JSON.stringify({
          sale_id: Number(document.getElementById("efSaleId").value),
          modelo: document.getElementById("efMod").value,
          cpf_cnpj: document.getElementById("efDoc").value.trim() || null,
        }),
      });
      closeModal();
      await loadNotasFiscais();
      toast(`Nota #${doc.numero} emitida (${doc.modo})!`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function cancelFiscalModal(docId, num) {
  openModal(
    `Cancelar Nota #${num}`,
    `<form id="cancFiscForm">
      <div class="field" style="margin-bottom:10px;"><label>Justificativa (mín. 15 caracteres)</label><input id="cfJust" type="text" minlength="15" value="Cancelamento solicitado pelo cliente no caixa" required /></div>
      <label class="switch-row" style="margin-bottom:12px;">
        <div>
          <strong>Cancelar também a venda vinculada</strong>
          <span>Estorna o estoque automaticamente e remove a venda da DRE e da apuração de impostos (recomendado). Desmarque apenas se for reemitir outra nota para a mesma venda.</span>
        </div>
        <input type="checkbox" id="cfCancelarVenda" checked />
      </label>
      <button type="submit" class="btn btn-danger btn-block">Confirmar Cancelamento Fiscal</button>
    </form>`
  );
  document.getElementById("cancFiscForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const cancelarVenda = Boolean(document.getElementById("cfCancelarVenda")?.checked);
      await api("/fiscal/cancelar", {
        method: "POST",
        body: JSON.stringify({
          fiscal_id: docId,
          justificativa: document.getElementById("cfJust").value.trim(),
          cancelar_venda: cancelarVenda,
        }),
      });
      closeModal();
      await loadNotasFiscais();
      toast(cancelarVenda ? `Nota #${num} e venda vinculada canceladas com estorno.` : `Nota #${num} cancelada (venda mantida para reemissão).`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

/* ======================== 7. ENTRADA DE NF-e (DRAG-AND-DROP + CONFERÊNCIA + CSV) ======================== */
function setupNfeDropzoneOnce() {
  const dz = document.getElementById("nfeDropzone");
  const inp = document.getElementById("nfeFileInput");
  if (!dz || dz.dataset.bound) return;
  dz.dataset.bound = "1";

  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("dragover"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("dragover");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleEntradaFile(file);
  });
  inp.addEventListener("change", () => {
    const file = inp.files?.[0];
    if (file) handleEntradaFile(file);
    inp.value = "";
  });
}

async function loadEntradaNfeTab() {
  setupNfeDropzoneOnce();
  const isContador = state.user?.role === "CONTADOR";
  const csvBtn = document.getElementById("btnEntradaCsvTemplate");
  const fileInp = document.getElementById("nfeFileInput");
  const dzTitle = document.getElementById("nfeDropzoneTitle");
  const dzDesc = document.getElementById("nfeDropzoneDesc");
  if (csvBtn) csvBtn.classList.toggle("hidden", isContador);
  if (fileInp) fileInp.accept = isContador ? ".xml" : ".xml,.csv";
  if (dzTitle) dzTitle.textContent = isContador ? "Arraste o XML da NF-e para conferência fiscal" : "Arraste o XML da NF-e ou a planilha CSV para cá";
  if (dzDesc) dzDesc.textContent = isContador
    ? "Modo auditoria do Contador: confira NCM, CST e custos do XML. A gravação de estoque e planilhas CSV é restrita a Gerente/Admin."
    : "O XML carrega conferência prévia antes de gravar. Compra sem nota? Use a planilha CSV com o modelo acima.";
  await loadImportedNfes();
}

async function handleEntradaFile(file) {
  const name = (file.name || "").toLowerCase();
  const text = await file.text();
  if (name.endsWith(".csv")) {
    if (state.user?.role === "CONTADOR") {
      toast("Perfil Contador possui acesso somente leitura na Entrada de NF-e (apenas conferência de XML).", "warn");
      return;
    }
    try {
      const res = await api("/nfe/importar-planilha", {
        method: "POST",
        body: JSON.stringify({ csv_content: text }),
      });
      toast(`Planilha importada: ${res.criados} criados, ${res.atualizados} atualizados!`, "ok");
      await loadCatalogProducts();
    } catch (err) { toast(err.message, "error"); }
    return;
  }
  await runNfePreviewFromText(text);
}

async function runNfePreviewFromText(xmlText) {
  try {
    const prev = await api("/nfe/preview", {
      method: "POST",
      body: JSON.stringify({ xml_content: xmlText }),
    });
    state.pendingNfeXml = xmlText;
    state.pendingNfePreview = prev;
    renderNfePreviewCard(prev);
  } catch (err) { toast(err.message, "error"); }
}

function renderNfePreviewCard(prev) {
  const card = document.getElementById("nfePreviewCard");
  card.classList.remove("hidden");
  const isContador = state.user?.role === "CONTADOR";
  const linkOpts = (prev.produtos_para_vincular || [])
    .map((p) => `<option value="${p.id}">${escapeHtml(p.nome)} (${fmtBRL(p.preco_venda)})</option>`)
    .join("");
  card.innerHTML = `
    <div class="card-header">
      <div>
        <div class="card-title">Conferência prévia — NF-e nº ${escapeHtml(prev.numero)} (Série ${escapeHtml(prev.serie)})</div>
        <div class="card-subtitle">Fornecedor: <strong>${escapeHtml(prev.fornecedor.nome)}</strong> (${fmtCnpj(prev.fornecedor.cnpj)}) · UF: ${escapeHtml(prev.uf_emitente || "-")} → ${escapeHtml(prev.uf_loja || "-")} · Total: <strong>${fmtBRL(prev.valor_total)}</strong></div>
      </div>
      <div class="btn-row">
        <button type="button" class="btn btn-outline btn-sm" onclick="document.getElementById('nfePreviewCard').classList.add('hidden')">Fechar</button>
        <button type="button" class="btn btn-success btn-sm" ${prev.ja_importada || isContador ? "disabled" : ""} title="${isContador ? "Perfil Contador tem acesso somente leitura na entrada de estoque" : ""}" onclick="confirmReviewedNfe()">Confirmar e subir estoque</button>
      </div>
    </div>
    ${isContador ? `<div class="alert-box alert-info">Modo auditoria do <strong>Contador</strong>: você pode conferir NCM, CST e custos da nota, mas apenas <strong>Gerente</strong> ou <strong>Admin</strong> podem gravar entrada no estoque e contas a pagar.</div>` : ""}
    ${prev.ja_importada ? `<div class="alert-box alert-danger">Esta NF-e (chave ${escapeHtml(prev.chave_acesso)}) já foi importada antes e está bloqueada contra duplicidade.</div>` : ""}
    ${prev.aviso_regime ? `<div class="alert-box alert-info">${escapeHtml(prev.aviso_regime)}</div>` : ""}
    ${prev.alertas_divergencia_fiscal > 0 ? `<div class="alert-box alert-warn"><strong>Divergência NCM × CST do fornecedor (${prev.alertas_divergencia_fiscal}):</strong> confira os itens marcados abaixo para não pagar imposto indevido na revenda.</div>` : ""}
    ${prev.alertas_prejuizo > 0 ? `<div class="alert-box alert-warn"><strong>Atenção:</strong> ${prev.alertas_prejuizo} item(ns) estão com preço de venda abaixo do custo real! Ajuste o preço abaixo antes de confirmar.</div>` : ""}
    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>Item da Nota</th><th>Vínculo no Cadastro (De/Para)</th><th>Qtd</th><th>Custo Real</th><th>Preço Venda</th><th>Lote / Validade</th><th>Situação / Tributário</th></tr>
        </thead>
        <tbody>
          ${prev.itens
            .map((it) => {
              const alertsTxt = Array.isArray(it.alertas_fiscais) && it.alertas_fiscais.length
                ? it.alertas_fiscais.join(" · ")
                : (typeof it.divergencia_fiscal === "string" ? it.divergencia_fiscal : "Divergência entre NCM e CST do fornecedor — verifique o grupo fiscal sugerido.");
              const r0 = Array.isArray(it.rastros) && it.rastros.length ? it.rastros[0] : null;
              const defLote = r0?.codigo_lote || "";
              const defVal = r0?.data_validade || "";
              return `<tr style="${it.alerta_prejuizo ? "background:var(--danger-soft);" : it.divergencia_fiscal ? "background:var(--warning-soft);" : ""}">
              <td>
                <strong>${escapeHtml(it.xProd)}</strong>
                <div class="muted" style="font-size:11px;">Cód. ${escapeHtml(it.cProd)} · EAN ${escapeHtml(it.cEAN || "-")} · NCM ${escapeHtml(it.NCM || "-")}</div>
                ${it.divergencia_fiscal ? `<div style="font-size:11px;color:var(--danger);margin-top:3px;">⚠ ${escapeHtml(alertsTxt)}</div>` : ""}
              </td>
              <td>
                ${it.acao === "ATUALIZAR"
                  ? `<span class="badge badge-green">Vinculado: ${escapeHtml(it.produto_existente_nome || "Produto cadastrado")}</span>`
                  : `<select class="js-nfe-link" data-cprod="${escapeHtml(it.cProd)}" style="max-width:190px;font-size:12px;">
                       <option value="">+ Criar como produto novo</option>
                       ${linkOpts}
                     </select>`}
              </td>
              <td class="tabular">${it.qCom} ${escapeHtml(it.uCom)}</td>
              <td class="tabular"><strong>${fmtBRL(it.custo_real_unitario)}</strong><div class="muted" style="font-size:10.5px;">Nota ${fmtBRL(it.vUnCom)}</div></td>
              <td><input type="number" step="0.01" min="0.01" class="js-nfe-price" data-cprod="${escapeHtml(it.cProd)}" value="${Number(it.preco_sugerido).toFixed(2)}" style="width:92px;padding:6px;" /></td>
              <td>
                <input type="text" class="js-nfe-lote" data-cprod="${escapeHtml(it.cProd)}" value="${escapeHtml(defLote)}" placeholder="Lote (opc.)" style="width:95px;padding:4px 6px;font-size:11.5px;margin-bottom:4px;" />
                <input type="date" class="js-nfe-val" data-cprod="${escapeHtml(it.cProd)}" value="${escapeHtml(defVal)}" style="width:128px;padding:4px 6px;font-size:11.5px;" />
              </td>
              <td>
                ${it.alerta_prejuizo ? '<span class="badge badge-red">PREJUÍZO</span>' : `<span class="badge ${it.acao === "NOVO_PRODUTO" ? "badge-amber" : "badge-green"}">${it.acao === "NOVO_PRODUTO" ? "Novo" : "Atualiza"} (${it.margem_projetada_pct}%)</span>`}
                ${it.grupo_fiscal_sugerido_nome ? `<div class="muted" style="font-size:10.5px;margin-top:3px;">Grupo: ${escapeHtml(it.grupo_fiscal_sugerido_nome)}</div>` : ""}
              </td>
            </tr>`;
            })
            .join("")}
        </tbody>
      </table>
    </div>
  `;
}

async function confirmReviewedNfe() {
  if (!state.pendingNfeXml) return;
  const overrides = {};
  document.querySelectorAll(".js-nfe-price").forEach((inp) => {
    const cprod = inp.getAttribute("data-cprod");
    overrides[cprod] = { ...(overrides[cprod] || {}), preco_venda: Number(inp.value) };
  });
  document.querySelectorAll(".js-nfe-link").forEach((sel) => {
    const cprod = sel.getAttribute("data-cprod");
    if (sel.value) {
      overrides[cprod] = { ...(overrides[cprod] || {}), vincular_produto_id: Number(sel.value) };
    }
  });
  document.querySelectorAll(".js-nfe-lote").forEach((inp) => {
    const cprod = inp.getAttribute("data-cprod");
    const v = inp.value.trim();
    if (v) overrides[cprod] = { ...(overrides[cprod] || {}), codigo_lote: v };
  });
  document.querySelectorAll(".js-nfe-val").forEach((inp) => {
    const cprod = inp.getAttribute("data-cprod");
    const v = inp.value.trim();
    if (v) overrides[cprod] = { ...(overrides[cprod] || {}), data_validade: v };
  });
  try {
    const res = await api("/nfe/confirmar", {
      method: "POST",
      body: JSON.stringify({ xml_content: state.pendingNfeXml, overrides }),
    });
    document.getElementById("nfePreviewCard").classList.add("hidden");
    state.pendingNfeXml = null;
    await loadImportedNfes();
    toast(`NF-e #${res.numero} importada! ${res.produtos_criados.length} novo(s), ${res.produtos_atualizados.length} atualizado(s), ${res.contas_pagar_geradas.length} conta(s) gerada(s).`, "ok");
  } catch (err) { toast(err.message, "error"); }
}

function downloadCsvTemplate() {
  downloadAuthFile("/nfe/modelo-planilha", "modelo_entrada_nortepdv.csv");
}

function loadSampleNfePreview() {
  const num = String(Math.floor(1000 + Math.random() * 8999));
  const chave = `352612112223330001815500100000${num}1000000001`;
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
  <NFe><infNFe Id="NFe${chave}" versao="4.00">
    <ide><nNF>${num}</nNF><serie>1</serie><dhEmi>2026-12-10T10:00:00-03:00</dhEmi></ide>
    <emit><CNPJ>11222333000181</CNPJ><xNome>DISTRIBUIDORA NORTE ALIMENTOS LTDA</xNome></emit>
    <det nItem="1"><prod><cProd>REF-2L</cProd><cEAN>7894900011517</cEAN><xProd>Refrigerante Cola 2L</xProd><NCM>22021000</NCM><CFOP>5102</CFOP><uCom>UN</uCom><qCom>12</qCom><vUnCom>6.00</vUnCom><vProd>72.00</vProd><vFrete>6.00</vFrete></prod><imposto><IPI><IPITrib><vIPI>3.60</vIPI></IPITrib></IPI></imposto></det>
    <total><ICMSTot><vNF>81.60</vNF></ICMSTot></total>
    <cobr><dup><nDup>001</nDup><dVenc>2027-01-10</dVenc><vDup>81.60</vDup></dup></cobr>
  </infNFe></NFe>
</nfeProc>`;
  runNfePreviewFromText(xml);
}

async function loadImportedNfes() {
  try {
    const rows = await api("/nfe/importadas");
    const body = document.getElementById("nfeImportedBody");
    body.innerHTML = rows.length
      ? rows.map((n) => `<tr><td><strong>${escapeHtml(n.numero)} / ${escapeHtml(n.serie)}</strong></td><td>${escapeHtml(n.nome_emitente)}<div class="muted" style="font-size:11px;">${fmtCnpj(n.cnpj_emitente)}</div></td><td class="tabular"><strong>${fmtBRL(n.valor_total)}</strong></td><td style="font-size:11px;">${escapeHtml(n.chave_acesso)}</td><td>${fmtDate(n.data_importacao)}</td></tr>`).join("")
      : `<tr><td colspan="5" class="muted" style="text-align:center;padding:18px;">Nenhuma NF-e importada ainda.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 8. FINANCEIRO & DRE ======================== */
function switchFinSub(sub) {
  document.querySelectorAll("#finSubTabs .pill-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-fsub") === sub));
  ["dre", "livrocaixa", "folha", "contas", "despesas", "fornecedores"].forEach((k) => {
    const el = document.getElementById(`fin-${k}`);
    if (el) el.classList.toggle("hidden", k !== sub);
  });
  if (sub === "dre") loadDre();
  if (sub === "livrocaixa") loadLivroCaixa();
  if (sub === "folha") loadFolha();
  if (sub === "contas") loadPayables();
  if (sub === "despesas") loadExpenses();
  if (sub === "fornecedores") loadSuppliers();
}

function openLivroCaixaShortcut() {
  switchTab("financeiro").then(() => switchFinSub("livrocaixa"));
}

async function loadFinanceiroTab() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const todayIso = now.toISOString().slice(0, 10);
  const yEl = document.getElementById("dreYear");
  const mEl = document.getElementById("dreMonth");
  if (yEl && !yEl.value) yEl.value = String(y);
  if (mEl && !mEl.value) mEl.value = String(now.getMonth() + 1);
  if (document.getElementById("lcInicio") && !document.getElementById("lcInicio").value) document.getElementById("lcInicio").value = `${y}-${m}-01`;
  if (document.getElementById("lcFim") && !document.getElementById("lcFim").value) document.getElementById("lcFim").value = todayIso;
  await loadDre();
}

async function loadDre() {
  const ano = Number(document.getElementById("dreYear").value || new Date().getFullYear());
  const mes = Number(document.getElementById("dreMonth").value || (new Date().getMonth() + 1));
  try {
    const r = await api(`/financeiro/dre?ano=${ano}&mes=${mes}`);
    const fd = r.folha_detalhe || {};
    const dist = r.distribuicao_lucros || {};
    const fech = r.fechamento_contabil || {};

    const partialEl = document.getElementById("drePartialBanner");
    if (partialEl) {
      partialEl.innerHTML = r.mes_em_andamento
        ? `<div class="alert-box alert-warn" style="margin-bottom:0;">⏳ <strong>Mês parcial em andamento:</strong> as despesas fixas e a folha mensal já consideram o valor integral do mês enquanto as vendas ainda estão sendo registradas.</div>`
        : "";
    }

    const despOp = Number(r.despesas_operacionais_total ?? Math.max(0, (r.despesas_total || 0) - (r.custo_folha_total || 0) - (r.perdas_validade || 0)));
    const recBruta = Number(r.receita_bruta ?? r.receita_total ?? 0);
    const recLiq = Number(r.receita_liquida ?? (r.receita_total - (r.tributos_sobre_vendas ?? r.impostos ?? 0)));
    document.getElementById("dreKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Receita Realizada</div><div class="kpi-val tabular">${fmtBRL(r.receita_total)}</div><div class="kpi-desc">${r.quantidade_vendas} venda(s) · Bruta: ${fmtBRL(recBruta)} · Líquida: ${fmtBRL(recLiq)}</div></div>
      <div class="kpi"><div class="kpi-label">Lucro Bruto</div><div class="kpi-val tabular">${fmtBRL(r.lucro_bruto)}</div><div class="kpi-desc">CMV: ${fmtBRL(r.cmv)} · Margem bruta: ${r.margem_bruta_pct}%</div></div>
      <div class="kpi"><div class="kpi-label">Desp. + Folha + Perdas</div><div class="kpi-val tabular">${fmtBRL(r.despesas_total)}</div><div class="kpi-desc">Desp. Op.: ${fmtBRL(despOp)} · Folha: ${fmtBRL(r.custo_folha_total || 0)} · Perdas: ${fmtBRL(r.perdas_validade || 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Lucro Líquido ${fech.fechado ? "🔒" : ""}</div><div class="kpi-val tabular" style="color:${r.lucro_liquido >= 0 ? "var(--success)" : "var(--danger)"};">${fmtBRL(r.lucro_liquido)}</div><div class="kpi-desc">Margem líquida: ${r.margem_liquida_pct}% ${r.ajuste_contador ? `· Ajuste cont.: ${fmtBRL(r.ajuste_contador)}` : ""}</div></div>
    `;

    const cascataList = r.cascata_dre || r.cascata || [];
    const cascataRows = cascataList.length
      ? `<div class="table-wrap" style="margin-bottom:14px;">
          <table>
            <thead><tr><th>Linha da DRE (Cascata Contábil)</th><th class="text-right">Valor (R$)</th></tr></thead>
            <tbody>
              ${cascataList
                .map((row) => {
                  const isDest = row.destaque || row.tipo === "subtotal" || row.tipo === "resultado";
                  return `<tr style="${isDest ? "background:var(--surface-alt);font-weight:800;" : ""}">
                  <td>${escapeHtml(row.linha)}</td>
                  <td class="tabular text-right" style="color:${row.valor < 0 ? "var(--danger)" : isDest ? "var(--primary)" : "inherit"};">${fmtBRL(row.valor)}</td>
                </tr>`;
                })
                .join("")}
            </tbody>
          </table>
        </div>`
      : "";

    const comprasExcl = Number(r.compras_excluidas_dre_via_cmv ?? r.compras_mercadorias_excluidas ?? 0);
    const detBox = document.getElementById("dreDetailsBox");
    if (detBox) {
      detBox.innerHTML = `
        ${cascataRows}
        <div class="info-strip-grid">
          <div class="alert-box alert-info" style="margin-bottom:0;">
            <strong>Folha &amp; Provisões no mês:</strong> ${fmtBRL(r.custo_folha_total || 0)}<br/>
            <span class="muted">${fd.qtd_clt || 0} CLT (${fmtBRL(fd.salarios_clt || 0)}) · ${fd.qtd_socios || 0} sócio(s) (${fmtBRL(fd.pro_labore || 0)}) · Encargos ${fmtBRL(fd.encargos || 0)} · Provisão 13º/Férias ${fmtBRL(fd.provisoes_ferias_13 || 0)}</span>
          </div>
          <div class="alert-box ${dist.alerta_ir_dividendos_lei_15270 ? "alert-warn" : "alert-success"}" style="margin-bottom:0;">
            <strong>Distribuição de Lucros:</strong> ${fmtBRL(dist.pode_distribuir_isento_contabil || 0)} (contábil) · Presumido: ${fmtBRL(dist.limite_presumido_isento || 0)}<br/>
            <span class="muted">${escapeHtml(dist.criterio_explicacao || "")}${dist.alerta_ir_dividendos_lei_15270 ? " <strong>Atenção Lei 15.270/2025: acima de R$ 50 mil/mês por pessoa física há retenção de IR 10% sobre dividendos.</strong>" : ""}</span>
          </div>
        </div>
        ${comprasExcl > 0 ? `<div class="alert-box alert-info" style="margin-top:10px;margin-bottom:0;">ℹ️ <strong>Sem dupla contagem:</strong> ${fmtBRL(comprasExcl)} em compras de mercadorias/fornecedores foram excluídos das despesas operacionais porque já entram na DRE pelo CMV quando vendidas.</div>` : ""}
        ${fech.fechado ? `<div class="alert-box alert-warn" style="margin-top:10px;margin-bottom:0;">🔒 <strong>Competência ${String(mes).padStart(2,"0")}/${ano} FECHADA</strong> por ${escapeHtml(fech.fechado_por || "contador")}.${fech.comentario_contador ? ` Comentário: "${escapeHtml(fech.comentario_contador)}"` : ""}</div>` : ""}
      `;
    }

    const cats = Object.entries(r.despesas_por_categoria || {});
    document.getElementById("dreCategories").innerHTML = cats.length
      ? `<table><thead><tr><th>Categoria de Despesa Operacional</th><th class="text-right">Total no Mês</th></tr></thead><tbody>${cats.map(([c, v]) => `<tr><td>${escapeHtml(c)}</td><td class="tabular text-right">${fmtBRL(v)}</td></tr>`).join("")}</tbody></table>`
      : `<div class="muted">Sem despesas operacionais lançadas neste mês.</div>`;
  } catch (err) { toast(err.message, "error"); }
}

async function loadPayables() {
  try {
    const rows = await api("/financeiro/contas-pagar");
    const aberto = rows.filter((p) => p.status !== "PAGO").reduce((a, b) => a + Math.max(0, Number(b.valor_original || 0) - Number(b.valor_pago || 0)), 0);
    const venc = rows.filter((p) => p.status === "VENCIDO").reduce((a, b) => a + Math.max(0, Number(b.valor_original || 0) - Number(b.valor_pago || 0)), 0);
    const pagas = rows.reduce((a, b) => a + Number(b.valor_pago || 0), 0);
    document.getElementById("payablesKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Em aberto</div><div class="kpi-val tabular">${fmtBRL(aberto)}</div></div>
      <div class="kpi"><div class="kpi-label">Vencidas</div><div class="kpi-val tabular" style="color:var(--danger);">${fmtBRL(venc)}</div></div>
      <div class="kpi"><div class="kpi-label">Total Pago</div><div class="kpi-val tabular" style="color:var(--success);">${fmtBRL(pagas)}</div></div>
    `;
    document.getElementById("payablesBody").innerHTML = rows.length
      ? rows.map((p) => {
          const restante = Math.max(0, Number((Number(p.valor_original || 0) - Number(p.valor_pago || 0)).toFixed(2)));
          return `<tr><td><strong>${escapeHtml(p.numero_documento)}</strong></td><td>${fmtShortDate(p.data_vencimento)}</td><td class="tabular">${fmtBRL(p.valor_original)}</td><td class="tabular">${fmtBRL(p.valor_pago)}</td><td><span class="badge ${p.status === "PAGO" ? "badge-green" : p.status === "VENCIDO" ? "badge-red" : "badge-amber"}">${escapeHtml(p.status)}</span></td><td>${p.status !== "PAGO" && restante > 0 ? `<button type="button" class="btn btn-success btn-sm" data-doc="${escapeHtml(p.numero_documento)}" onclick="openPayPayableModal(${p.id}, this.dataset.doc, ${restante})">Baixar (${fmtBRL(restante)})</button>` : "-"}</td></tr>`;
        }).join("")
      : `<tr><td colspan="6" class="muted">Nenhuma conta a pagar cadastrada.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

function openPayPayableModal(id, doc, restante) {
  const hoje = new Date().toISOString().slice(0, 10);
  openModal(
    `Baixar Conta — ${doc}`,
    `<form id="payPayableForm">
      <div class="alert-box alert-info" style="margin-bottom:10px;">Saldo em aberto: <strong>${fmtBRL(restante)}</strong>. Informe o valor pago hoje (pode ser parcial ou quitação total).</div>
      <div class="form-row">
        <div class="field"><label>Valor pago (R$)</label><input id="ppVal" type="number" step="0.01" min="0.01" max="${restante.toFixed(2)}" value="${restante.toFixed(2)}" required /></div>
        <div class="field"><label>Data do pagamento</label><input id="ppDate" type="date" value="${hoje}" required /></div>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:10px;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Cancelar</button>
        <button type="submit" class="btn btn-success">Confirmar baixa</button>
      </div>
    </form>`
  );
  document.getElementById("payPayableForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = Number(document.getElementById("ppVal").value);
    const dt = document.getElementById("ppDate").value;
    await payPayable(id, val, dt);
  });
}

async function payPayable(id, valor, dataPagamento = null) {
  try {
    const body = { valor_pago: valor };
    if (dataPagamento) body.data_pagamento = dataPagamento;
    await api(`/financeiro/contas-pagar/${id}/baixar`, { method: "POST", body: JSON.stringify(body) });
    closeModal();
    toast("Baixa registrada com sucesso no Livro Caixa!", "ok");
    await loadPayables();
  } catch (err) { toast(err.message, "error"); }
}

function openNewPayableModal() {
  openModal(
    "Lançar Conta a Pagar",
    `<form id="npayForm">
      <div class="form-row">
        <div class="field"><label>Documento / Descrição</label><input id="pyDoc" type="text" required placeholder="Ex.: Boleto distribuidora" /></div>
        <div class="field"><label>Valor (R$)</label><input id="pyVal" type="number" step="0.01" min="0.01" required /></div>
        <div class="field"><label>Vencimento</label><input id="pyVenc" type="date" required /></div>
      </div>
      <button type="submit" class="btn btn-primary btn-block">Lançar Conta</button>
    </form>`
  );
  document.getElementById("npayForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/financeiro/contas-pagar", {
        method: "POST",
        body: JSON.stringify({
          numero_documento: document.getElementById("pyDoc").value.trim(),
          valor_original: Number(document.getElementById("pyVal").value),
          data_vencimento: document.getElementById("pyVenc").value,
        }),
      });
      closeModal();
      await loadPayables();
      toast("Conta a pagar lançada!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function loadExpenses() {
  try {
    const rows = await api("/financeiro/despesas");
    document.getElementById("expensesBody").innerHTML = rows.length
      ? rows.map((e) => `<tr><td><strong>${escapeHtml(e.descricao)}</strong></td><td>${escapeHtml(e.categoria)}</td><td>${fmtShortDate(e.data_vencimento)}</td><td class="tabular">${fmtBRL(e.valor)}</td><td>${e.recorrente ? escapeHtml(e.periodicidade || "Sim") : "Não"}</td><td>${e.data_pagamento ? fmtShortDate(e.data_pagamento) : '<span class="badge badge-amber">Aberto</span>'}</td></tr>`).join("")
      : `<tr><td colspan="6" class="muted">Nenhuma despesa cadastrada.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

function openNewExpenseModal() {
  openModal(
    "Nova Despesa Operacional",
    `<form id="nexpForm">
      <div class="form-row">
        <div class="field"><label>Descrição</label><input id="exDesc" type="text" required /></div>
        <div class="field"><label>Categoria</label><input id="exCat" type="text" value="Operacional" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Valor (R$)</label><input id="exVal" type="number" step="0.01" min="0.01" required /></div>
        <div class="field"><label>Vencimento</label><input id="exVenc" type="date" required /></div>
        <div class="field"><label>Data pagamento (se paga)</label><input id="exPag" type="date" /></div>
      </div>
      <button type="submit" class="btn btn-primary btn-block">Salvar Despesa</button>
    </form>`
  );
  document.getElementById("nexpForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/financeiro/despesas", {
        method: "POST",
        body: JSON.stringify({
          descricao: document.getElementById("exDesc").value.trim(),
          categoria: document.getElementById("exCat").value.trim(),
          valor: Number(document.getElementById("exVal").value),
          data_vencimento: document.getElementById("exVenc").value,
          data_pagamento: document.getElementById("exPag").value || null,
          gerar_conta_pagar: true,
        }),
      });
      closeModal();
      await loadExpenses();
      toast("Despesa registrada!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function loadSuppliers() {
  try {
    const rows = await api("/financeiro/fornecedores");
    document.getElementById("suppliersBody").innerHTML = rows.length
      ? rows.map((s) => `<tr><td><strong>${escapeHtml(s.nome)}</strong></td><td>${fmtCnpj(s.cnpj)}</td><td>${escapeHtml(s.contato || "-")}</td><td>${s.prazo_pagamento} dias</td></tr>`).join("")
      : `<tr><td colspan="4" class="muted">Nenhum fornecedor cadastrado.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

function openNewSupplierModal() {
  openModal(
    "Novo Fornecedor",
    `<form id="nsupForm">
      <div class="form-row">
        <div class="field"><label>Razão Social / Nome</label><input id="spNome" type="text" required /></div>
        <div class="field"><label>CNPJ</label><input id="spCnpj" type="text" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Contato</label><input id="spCont" type="text" /></div>
        <div class="field"><label>Prazo (dias)</label><input id="spPrazo" type="number" value="30" /></div>
      </div>
      <button type="submit" class="btn btn-primary btn-block">Cadastrar Fornecedor</button>
    </form>`
  );
  document.getElementById("nsupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/financeiro/fornecedores", {
        method: "POST",
        body: JSON.stringify({
          nome: document.getElementById("spNome").value.trim(),
          cnpj: document.getElementById("spCnpj").value.trim(),
          contato: document.getElementById("spCont").value.trim() || null,
          prazo_pagamento: Number(document.getElementById("spPrazo").value || 30),
        }),
      });
      closeModal();
      await loadSuppliers();
      toast("Fornecedor cadastrado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

/* ======================== 9. TRIBUTAÇÃO (GRUPOS FISCAIS + MOTOR DE IMPOSTOS) ======================== */
async function loadTributacaoTab() {
  try {
    const d = await api("/tributacao/grupos");
    state.fiscalGroups = d.grupos || [];
    document.getElementById("tribKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Grupos fiscais</div><div class="kpi-val tabular">${d.total_grupos}</div><div class="kpi-desc">${d.conferidos_contador} conferido(s) pelo contador.</div></div>
      <div class="kpi"><div class="kpi-label">Grupo padrão</div><div class="kpi-val" style="font-size:17px;">${escapeHtml(d.grupo_padrao_nome)}</div><div class="kpi-desc">Aplicado a produtos sem classificação específica.</div></div>
      <div class="kpi"><div class="kpi-label">Produtos sem grupo</div><div class="kpi-val tabular">${d.produtos_sem_grupo}</div><div class="kpi-desc">Saem automaticamente pelo grupo padrão.</div></div>
    `;
    document.getElementById("fiscalGroupsList").innerHTML = d.grupos
      .map(
        (g) => `
      <div class="health-row">
        <div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong>${escapeHtml(g.nome)}</strong>
            ${g.padrao ? '<span class="badge badge-blue">Padrão</span>' : ""}
            <span class="badge badge-gray">CSOSN/CST ${escapeHtml(g.csosn_cst)}</span>
            <span class="badge badge-gray">CFOP ${escapeHtml(g.cfop_padrao)}</span>
            <span class="badge badge-gray">PIS/COFINS ${escapeHtml(g.pis_cofins_cst)}</span>
            ${g.st_recolhida ? '<span class="badge badge-green">ST recolhida</span>' : ""}
            ${g.monofasico ? '<span class="badge badge-amber">Monofásico</span>' : ""}
            ${g.aliquota_zero_pis_cofins ? '<span class="badge badge-green">Alíq. Zero PIS/COFINS</span>' : ""}
            ${g.reducao_base_icms_pct > 0 ? `<span class="badge badge-blue">Red. BC ICMS ${g.reducao_base_icms_pct}%</span>` : ""}
            ${g.ibs_cbs_beneficio && g.ibs_cbs_beneficio !== "PADRAO" ? `<span class="badge badge-gray">IBS/CBS: ${escapeHtml(g.ibs_cbs_beneficio)}</span>` : ""}
          </div>
          <div class="muted" style="margin-top:4px;">${escapeHtml(g.descricao || "")}</div>
        </div>
        <div class="btn-row">
          <span class="badge badge-blue">${g.quantidade_produtos} prod.</span>
          <button type="button" class="btn btn-outline btn-sm" onclick="toggleGroupChecked(${g.id}, ${!g.conferido_contador})">${g.conferido_contador ? "✓ Conferido" : "Marcar conferido"}</button>
          ${d.produtos_sem_grupo > 0 ? `<button type="button" class="btn btn-primary btn-sm" onclick="assignGroupToUnassigned(${g.id})">Aplicar aos sem grupo</button>` : ""}
        </div>
      </div>`
      )
      .join("");

    const now = new Date();
    const ay = document.getElementById("apurYear");
    const am = document.getElementById("apurMonth");
    if (ay && !ay.value) ay.value = String(now.getFullYear());
    if (am && !am.value) am.value = String(now.getMonth() + 1);
    await Promise.all([loadApuracaoMensal(), populateSimProduto100Select()]);
  } catch (err) { toast(err.message, "error"); }
}

async function applyRamoPreset() {
  const ramo = document.getElementById("ramoPresetSelect").value;
  try {
    const r = await api("/tributacao/grupos/modelos-ramo", { method: "POST", body: JSON.stringify({ ramo }) });
    toast(`Modelos de ${r.ramo} carregados (${r.criados} novo(s)).`, "ok");
    await loadTributacaoTab();
  } catch (err) { toast(err.message, "error"); }
}

async function toggleGroupChecked(id, checked) {
  try {
    await api(`/tributacao/grupos/${id}`, { method: "PUT", body: JSON.stringify({ conferido_contador: checked }) });
    await loadTributacaoTab();
  } catch (err) { toast(err.message, "error"); }
}

async function assignGroupToUnassigned(id) {
  try {
    const r = await api("/tributacao/grupos/aplicar-em-massa", { method: "POST", body: JSON.stringify({ fiscal_group_id: id, somente_sem_grupo: true }) });
    toast(`${r.produtos_atualizados} produto(s) vinculado(s) a "${r.grupo_nome}"!`, "ok");
    await loadTributacaoTab();
  } catch (err) { toast(err.message, "error"); }
}

function openNewFiscalGroupModal() {
  openModal(
    "Novo Grupo Fiscal",
    `<form id="nfgForm">
      <div class="field" style="margin-bottom:10px;"><label>Nome do Grupo</label><input id="fgNome" type="text" required placeholder="Ex.: Bebidas geladas (ST)" /></div>
      <div class="field" style="margin-bottom:10px;"><label>Descrição</label><input id="fgDesc" type="text" /></div>
      <div class="form-row">
        <div class="field"><label>CSOSN / CST ICMS</label><input id="fgCsosn" type="text" value="102" required /></div>
        <div class="field"><label>CFOP Padrão</label><input id="fgCfop" type="text" value="5102" required /></div>
        <div class="field"><label>CST PIS/COFINS</label><input id="fgPis" type="text" value="49" required /></div>
      </div>
      <div class="btn-row" style="margin-bottom:12px;">
        <label style="display:flex;align-items:center;gap:6px;font-size:13px;"><input type="checkbox" id="fgSt" /> ICMS-ST recolhida</label>
        <label style="display:flex;align-items:center;gap:6px;font-size:13px;"><input type="checkbox" id="fgMono" /> PIS/COFINS Monofásico</label>
      </div>
      <button type="submit" class="btn btn-primary btn-block">Criar Grupo Fiscal</button>
    </form>`
  );
  document.getElementById("nfgForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/tributacao/grupos", {
        method: "POST",
        body: JSON.stringify({
          nome: document.getElementById("fgNome").value.trim(),
          descricao: document.getElementById("fgDesc").value.trim() || null,
          csosn_cst: document.getElementById("fgCsosn").value.trim(),
          cfop_padrao: document.getElementById("fgCfop").value.trim(),
          pis_cofins_cst: document.getElementById("fgPis").value.trim(),
          st_recolhida: Boolean(document.getElementById("fgSt").checked),
          monofasico: Boolean(document.getElementById("fgMono").checked),
        }),
      });
      closeModal();
      await loadTributacaoTab();
      toast("Grupo fiscal criado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function switchTribSub(sub) {
  document.querySelectorAll("#tribSubTabs .pill-tab").forEach((b) => b.classList.toggle("active", b.getAttribute("data-tsub") === sub));
  ["grupos", "apuracao", "simulador", "comparativo"].forEach((k) => {
    const el = document.getElementById(`trib-${k}`);
    if (el) el.classList.toggle("hidden", k !== sub);
  });
  if (sub === "apuracao") loadApuracaoMensal();
  if (sub === "simulador") populateSimProduto100Select();
}

async function openHistoricalRevenueModal() {
  try {
    const rows = await api("/configuracoes/receita-historica");
    const byKey = new Map(rows.map((r) => [`${r.ano}-${r.mes}`, r.valor]));
    const now = new Date();
    const months = [];
    for (let i = 12; i >= 1; i--) {
      const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
      const ano = d.getFullYear();
      const mes = d.getMonth() + 1;
      months.push({ ano, mes, valor: byKey.get(`${ano}-${mes}`) ?? 0 });
    }
    openModal(
      "Receita Bruta Histórica (12 meses anteriores — RBT12)",
      `<p class="muted" style="margin-bottom:10px;">Informe o faturamento bruto de meses anteriores à implantação do NortePDV. A janela móvel da LC 123 usa automaticamente estes valores nos meses sem vendas no sistema.</p>
      <form id="histRevForm">
        <div class="grid-3" style="margin-bottom:12px;">
          ${months
            .map(
              (m) => `<div class="field">
                <label>${String(m.mes).padStart(2, "0")}/${m.ano} (R$)</label>
                <input type="number" step="0.01" min="0" class="js-hrev" data-ano="${m.ano}" data-mes="${m.mes}" value="${Number(m.valor || 0).toFixed(2)}" />
              </div>`
            )
            .join("")}
        </div>
        <button type="submit" class="btn btn-primary btn-block">Salvar Histórico 12 Meses</button>
      </form>`,
      true
    );
    document.getElementById("histRevForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const meses = Array.from(document.querySelectorAll(".js-hrev")).map((inp) => ({
        ano: Number(inp.getAttribute("data-ano")),
        mes: Number(inp.getAttribute("data-mes")),
        valor: Number(inp.value || 0),
      }));
      try {
        await api("/configuracoes/receita-historica", { method: "PUT", body: JSON.stringify({ meses }) });
        closeModal();
        await loadApuracaoMensal();
        toast("Receita histórica 12 meses atualizada!", "ok");
      } catch (err) { toast(err.message, "error"); }
    });
  } catch (err) { toast(err.message, "error"); }
}

async function runTaxComparison() {
  try {
    const folhaRaw = document.getElementById("taxFolha")?.value;
    const payload = {
      receita_mes: Number(document.getElementById("taxReceita").value || 0),
      faturamento_12m: Number(document.getElementById("taxRbt12").value || 0),
      anexo: document.getElementById("taxAnexo").value,
      despesas_dedutiveis: Number(document.getElementById("taxDespesas").value || 0),
      base_compras_creditaveis: Number(document.getElementById("taxCreditos").value || 0),
      aliquota_icms_liquida_pct: Number(document.getElementById("taxIcmsPct")?.value || 6),
    };
    if (folhaRaw !== undefined && folhaRaw !== "") {
      payload.folha_mensal = Number(folhaRaw);
    }
    const r = await api("/impostos/comparar", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    document.getElementById("taxResultBox").innerHTML = `
      <div class="alert-box alert-success"><strong>Melhor regime estimado:</strong> ${escapeHtml(r.melhor_regime)} (${fmtBRL(r.menor_imposto)}/mês) · Economia máxima de <strong>${fmtBRL(r.economia_maxima_mensal)}/mês</strong>.</div>
      <table><thead><tr><th>Regime</th><th>Elegível</th><th>Alíquota Efetiva</th><th>Imposto Mensal</th><th>Memória de Cálculo</th></tr></thead><tbody>
        ${r.comparativo.map((c) => `<tr><td><strong>${escapeHtml(c.regime)}</strong></td><td><span class="badge ${c.elegivel ? "badge-green" : "badge-red"}">${c.elegivel ? "Sim" : "Excede teto"}</span></td><td class="tabular">${c.aliquota}%</td><td class="tabular"><strong>${fmtBRL(c.imposto)}</strong></td><td class="muted" style="font-size:11.5px;">${escapeHtml(c.memoria)}</td></tr>`).join("")}
      </tbody></table>
      <div class="muted" style="margin-top:8px;">${escapeHtml(r.aviso_contador)}</div>
    `;
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 10. CONTADOR (ZIP + INVENTÁRIO + CRUZAMENTO + FECHAMENTO) ======================== */
async function loadContadorTab() {
  const now = new Date();
  const y = now.getFullYear();
  const todayIso = now.toISOString().slice(0, 10);
  if (!document.getElementById("contZipYear").value) document.getElementById("contZipYear").value = String(y);
  if (!document.getElementById("contZipMonth").value) document.getElementById("contZipMonth").value = String(now.getMonth() + 1);
  if (!document.getElementById("contInvDate").value) document.getElementById("contInvDate").value = todayIso;
  await Promise.all([loadCruzamentoFiscal(), loadFechamentoMesCard()]);
}

function downloadAccountantZip() {
  const ano = Number(document.getElementById("contZipYear").value || new Date().getFullYear());
  const mes = Number(document.getElementById("contZipMonth").value || (new Date().getMonth() + 1));
  downloadAuthFile(`/contador/pacote-zip?ano=${ano}&mes=${mes}`, `pacote_contador_${ano}_${String(mes).padStart(2, "0")}.zip`);
}

async function loadInventoryBook() {
  const d = document.getElementById("contInvDate").value;
  try {
    const inv = await api(`/contador/inventario${d ? `?data_corte=${d}` : ""}`);
    const card = document.getElementById("contInvResultCard");
    card.classList.remove("hidden");
    const vencNote = (inv.itens_vencidos || []).length
      ? `<div class="alert-box alert-warn" style="margin-bottom:10px;"><strong>Lotes vencidos na data de corte (${inv.itens_vencidos.length}):</strong> ${fmtBRL(inv.valor_total_vencidos || 0)} separados em bloco próprio (não compõem o estoque comercializável).</div>`
      : "";
    card.innerHTML = `
      <div class="card-header">
        <div>
          <div class="card-title">Livro Registro de Inventário — Corte ${fmtShortDate(inv.data_corte)}</div>
          <div class="card-subtitle">${inv.produtos_com_estoque} produto(s) com saldo positivo (a custo médio histórico na data de corte) · Total: <strong>${fmtBRL(inv.valor_total_inventario)}</strong></div>
        </div>
      </div>
      ${vencNote}
      <div class="table-wrap">
        <table><thead><tr><th>Código</th><th>Produto</th><th>NCM</th><th>Qtd</th><th>Custo Histórico</th><th class="text-right">Total</th></tr></thead><tbody>
          ${inv.itens.length ? inv.itens.map((it) => `<tr><td>${escapeHtml(it.codigo)}</td><td><strong>${escapeHtml(it.nome)}</strong></td><td>${escapeHtml(it.ncm)}</td><td class="tabular">${it.quantidade} ${escapeHtml(it.unidade)}</td><td class="tabular">${fmtBRL(it.custo_unitario)}</td><td class="tabular text-right"><strong>${fmtBRL(it.valor_total)}</strong></td></tr>`).join("") : '<tr><td colspan="6" class="muted">Nenhum produto com estoque na data escolhida.</td></tr>'}
        </tbody></table>
      </div>`;
  } catch (err) { toast(err.message, "error"); }
}

function downloadInventory(fmt) {
  const d = document.getElementById("contInvDate").value;
  downloadAuthFile(`/contador/inventario/${fmt}${d ? `?data_corte=${d}` : ""}`, `inventario.${fmt}`);
}

async function loadLivroCaixa() {
  const ini = document.getElementById("lcInicio")?.value;
  const fim = document.getElementById("lcFim")?.value;
  if (!ini || !fim) return;
  try {
    const r = await api(`/financeiro/livro-caixa?data_inicio=${ini}&data_fim=${fim}`);
    document.getElementById("lcKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Saldo Anterior</div><div class="kpi-val tabular">${fmtBRL(r.saldo_anterior || 0)}</div><div class="kpi-desc">Caixa Físico: ${fmtBRL(r.saldo_anterior_caixa_fisico ?? r.saldo_anterior_caixa ?? 0)} · Bancos: ${fmtBRL(r.saldo_anterior_bancos ?? r.saldo_anterior_banco ?? 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Caixa Físico (Final)</div><div class="kpi-val tabular">${fmtBRL(r.saldo_final_caixa_fisico ?? r.saldo_final_caixa ?? r.saldo_final)}</div><div class="kpi-desc">Dinheiro em gaveta (− sangrias transferidas).</div></div>
      <div class="kpi"><div class="kpi-label">Bancos &amp; Recebíveis</div><div class="kpi-val tabular" style="color:var(--primary);">${fmtBRL(r.saldo_final_bancos ?? r.saldo_final_banco ?? 0)}</div><div class="kpi-desc">PIX, Cartões, Vale + sangrias depositadas.</div></div>
      <div class="kpi"><div class="kpi-label">Saldo Consolidado</div><div class="kpi-val tabular" style="color:var(--success);">${fmtBRL(r.saldo_final)}</div><div class="kpi-desc">Entradas ${fmtBRL(r.total_entradas)} · Saídas ${fmtBRL(r.total_saidas)}</div></div>
    `;
    const body = document.getElementById("lcBody");
    body.innerHTML = r.lancamentos.length
      ? r.lancamentos
          .map((l) => {
            const isTransf = l.tipo === "TRANSFERENCIA";
            const badgeCls = isTransf ? "badge-blue" : l.tipo === "ENTRADA" ? "badge-green" : "badge-red";
            const contaLbl = l.conta === "CAIXA_FISICO" ? "Caixa Físico" : l.conta === "BANCOS_RECEBIVEIS" ? "Bancos/PIX" : l.conta || l.origem;
            return `<tr>
              <td>${fmtDate(l.data)}</td>
              <td><span class="badge badge-gray">${escapeHtml(contaLbl)}</span></td>
              <td><span class="badge ${badgeCls}">${escapeHtml(l.tipo)}</span></td>
              <td>${escapeHtml(l.descricao)}</td>
              <td class="tabular">${fmtBRL(l.valor)}</td>
              <td class="tabular"><strong>${fmtBRL(l.saldo_acumulado)}</strong></td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px;">Nenhum lançamento no período. Saldo transportado: ${fmtBRL(r.saldo_anterior || 0)}.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

function downloadLivroCaixa(fmt) {
  const ini = document.getElementById("lcInicio").value;
  const fim = document.getElementById("lcFim").value;
  downloadAuthFile(`/contador/livro-caixa/${fmt}?data_inicio=${ini}&data_fim=${fim}`, `livro_caixa.${fmt}`);
}

/* ======================== 11. EMPRESA E FISCAL ======================== */
async function loadEmpresaFiscal() {
  try {
    const [st, health] = await Promise.all([api("/configuracoes/loja"), api("/configuracoes/saude-fiscal")]);
    state.storeSettings = st;
    applyStoreBranding(st);

    document.getElementById("fiscalHealthList").innerHTML = health.itens
      .map((i) => {
        const cls = i.status === "OK" ? "badge-green" : i.status === "CRITICO" ? "badge-red" : "badge-amber";
        const lbl = i.status === "OK" ? "Pronto" : i.status === "CRITICO" ? "Ação urgente" : "Atenção";
        let actionBtn = "";
        if (i.status !== "OK") {
          if (i.id === "ncm_produtos" && typeof canAccessTab === "function" && canAccessTab("produtos")) {
            const targetFilter = i.acao_filtro === "sem_cest" ? "sem_cest" : "todos";
            actionBtn = `<button type="button" class="btn btn-outline btn-sm" onclick="goToGestaoTab('produtos');setTimeout(()=>setProdutosFilter('${targetFilter}'),180);">Corrigir produtos →</button>`;
          } else if (i.id === "grupos_fiscais" && typeof canAccessTab === "function" && canAccessTab("tributacao")) {
            actionBtn = `<button type="button" class="btn btn-outline btn-sm" onclick="goToGestaoTab('tributacao')">Revisar grupos →</button>`;
          } else if (i.id === "inutilizacao" && typeof canAccessTab === "function" && canAccessTab("notas")) {
            actionBtn = `<button type="button" class="btn btn-outline btn-sm" onclick="goToGestaoTab('notas')">Ver pendências →</button>`;
          }
        }
        return `<div class="health-row"><div><strong>${escapeHtml(i.titulo)}</strong><div class="muted" style="margin-top:3px;">${escapeHtml(i.detalhe)}</div></div><div class="btn-row" style="align-items:center;">${actionBtn}<span class="badge ${cls}">${lbl}</span></div></div>`;
      })
      .join("");

    document.getElementById("cfgNomeFantasia").value = st.nome_fantasia || "";
    document.getElementById("cfgRazaoSocial").value = st.razao_social || "";
    document.getElementById("cfgCnpj").value = st.cnpj || "";
    document.getElementById("cfgIe").value = st.inscricao_estadual || "";
    document.getElementById("cfgEndereco").value = st.endereco || "";
    document.getElementById("cfgCidadeUf").value = st.cidade_uf || "";
    document.getElementById("cfgUf").value = st.uf || "SP";
    document.getElementById("cfgTelefone").value = st.telefone || "";
    document.getElementById("cfgRegime").value = st.regime_tributario || "SIMPLES";
    document.getElementById("cfgAnexo").value = st.anexo_padrao || "I";
    document.getElementById("cfgAmbiente").value = st.focus_ambiente || "homologacao";
    document.getElementById("cfgSerieNfce").value = st.serie_nfce || 1;
    document.getElementById("cfgFatAnt").value = st.faturamento_anterior_12m || 0;
    if (document.getElementById("cfgCscId")) document.getElementById("cfgCscId").value = st.csc_id || "";
    if (document.getElementById("cfgCscToken")) {
      document.getElementById("cfgCscToken").value = "";
      document.getElementById("cfgCscToken").placeholder = st.csc_token ? `Configurado (${st.csc_token}) — deixe vazio para manter` : "Código CSC da SEFAZ";
    }
    if (document.getElementById("cfgOpcao2027")) document.getElementById("cfgOpcao2027").value = st.opcao_ibs_cbs_2027 || "NAO_OPTANTE";
    const certBadge = document.getElementById("certStatusBadge");
    if (certBadge) {
      if (st.certificado_tipo === "A1" && st.certificado_arquivo) {
        certBadge.className = "badge badge-green";
        certBadge.textContent = `A1 carregado: ${st.certificado_arquivo}${st.certificado_validade ? ` (vál. ${fmtShortDate(st.certificado_validade)})` : ""}`;
      } else {
        certBadge.className = "badge badge-gray";
        certBadge.textContent = "Modo simulador";
      }
    }
  } catch (err) { toast(err.message, "error"); }
}

async function uploadCertificadoA1(e) {
  e.preventDefault();
  const fileInp = document.getElementById("certFileInput");
  const passInp = document.getElementById("certPassInput");
  const valInp = document.getElementById("certValInput");
  if (!fileInp?.files?.length) { toast("Selecione o arquivo .pfx ou .p12.", "error"); return; }
  const fd = new FormData();
  fd.append("file", fileInp.files[0]);
  fd.append("senha", passInp?.value || "");
  if (valInp?.value) fd.append("validade", valInp.value);
  try {
    const r = await api("/configuracoes/certificado", { method: "POST", body: fd });
    toast(`Certificado A1 "${r.certificado_arquivo}" enviado com sucesso!`, "ok");
    if (passInp) passInp.value = "";
    await loadEmpresaFiscal();
  } catch (err) { toast(err.message, "error"); }
}

async function testarSefaz() {
  try {
    const r = await api("/configuracoes/testar-sefaz", { method: "POST" });
    toast(r.mensagem, "ok");
  } catch (err) { toast(err.message, "error"); }
}

document.getElementById("empresaFiscalForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const payload = {
      nome_fantasia: document.getElementById("cfgNomeFantasia").value.trim(),
      razao_social: document.getElementById("cfgRazaoSocial").value.trim(),
      cnpj: document.getElementById("cfgCnpj").value.trim(),
      inscricao_estadual: document.getElementById("cfgIe").value.trim() || null,
      endereco: document.getElementById("cfgEndereco").value.trim(),
      cidade_uf: document.getElementById("cfgCidadeUf").value.trim(),
      uf: document.getElementById("cfgUf").value.trim().toUpperCase(),
      telefone: document.getElementById("cfgTelefone").value.trim(),
      regime_tributario: document.getElementById("cfgRegime").value,
      anexo_padrao: document.getElementById("cfgAnexo").value,
      focus_ambiente: document.getElementById("cfgAmbiente").value,
      serie_nfce: Number(document.getElementById("cfgSerieNfce").value || 1),
      faturamento_anterior_12m: Number(document.getElementById("cfgFatAnt").value || 0),
      csc_id: document.getElementById("cfgCscId")?.value.trim() || null,
      opcao_ibs_cbs_2027: document.getElementById("cfgOpcao2027")?.value || "NAO_OPTANTE",
    };
    const cscTok = document.getElementById("cfgCscToken")?.value.trim();
    if (cscTok) payload.csc_token = cscTok;

    const st = await api("/configuracoes/loja", {
      method: "PUT",
      body: JSON.stringify(payload),
    });
    state.storeSettings = st;
    applyStoreBranding(st);
    await loadEmpresaFiscal();
    toast("Dados da empresa e fiscal gravados!", "ok");
  } catch (err) { toast(err.message, "error"); }
});

/* ======================== 12. A LOJA (REGRAS, USUÁRIOS E BACKUP) ======================== */
async function loadLojaTab() {
  try {
    const st = await api("/configuracoes/loja");
    state.storeSettings = st;
    document.getElementById("ruleMargem").value = st.margem_padrao_pct;
    document.getElementById("ruleValidadeDias").value = st.dias_aviso_validade;
    document.getElementById("ruleEmitirNfce").checked = Boolean(st.emitir_nfce_ao_cobrar);
    document.getElementById("ruleImprimirAuto").checked = Boolean(st.imprimir_automatico);

    const usersCard = document.getElementById("lojaUsersCard");
    const isAdmin = state.user && state.user.role === "ADMIN";
    if (usersCard) usersCard.classList.toggle("hidden", !isAdmin);
    if (isAdmin) {
      try {
        const users = await api("/auth/usuarios");
        state.usersList = Array.isArray(users) ? users : [];
        document.getElementById("usersBody").innerHTML = state.usersList
          .map((u) => {
            const canCard = u.role === "GERENTE" || u.role === "ADMIN";
            const cardBadge = canCard
              ? (u.manager_card_hint
                  ? `<span class="badge badge-green">💳 ${escapeHtml(u.manager_card_hint)}</span>`
                  : `<span class="muted">Sem cartão</span>`)
              : `<span class="muted">—</span>`;
            const cardBtn = canCard
              ? `<button type="button" class="btn btn-outline btn-sm" onclick="openManagerCardModalById(${u.id})">💳 Cartão</button>`
              : "";
            const editBtn = `<button type="button" class="btn btn-outline btn-sm" onclick="openEditUserModal(${u.id})">✏️ Editar</button>`;
            return `<tr>
              <td><strong>${escapeHtml(u.username)}</strong></td>
              <td>${escapeHtml(u.nome)}</td>
              <td><span class="badge badge-blue">${escapeHtml(u.role)}</span></td>
              <td>${cardBadge}</td>
              <td><span class="badge ${u.ativo ? "badge-green" : "badge-red"}">${u.ativo ? "Ativo" : "Inativo"}</span></td>
              <td><div style="display:flex;gap:6px;flex-wrap:wrap;">${editBtn}${cardBtn}</div></td>
            </tr>`;
          })
          .join("");
      } catch {
        document.getElementById("usersBody").innerHTML = `<tr><td colspan="6" class="muted">Erro ao carregar usuários.</td></tr>`;
      }
    }
  } catch (err) { toast(err.message, "error"); }
}

document.getElementById("lojaRulesForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const st = await api("/configuracoes/loja", {
      method: "PUT",
      body: JSON.stringify({
        margem_padrao_pct: Number(document.getElementById("ruleMargem").value || 35),
        dias_aviso_validade: Number(document.getElementById("ruleValidadeDias").value || 15),
        emitir_nfce_ao_cobrar: Boolean(document.getElementById("ruleEmitirNfce").checked),
        imprimir_automatico: Boolean(document.getElementById("ruleImprimirAuto").checked),
      }),
    });
    state.storeSettings = st;
    toast("Regras operacionais da loja atualizadas!", "ok");
  } catch (err) { toast(err.message, "error"); }
});

const CODE39_TABLE = {
  "0": "nnnwwnwnn", "1": "wnnwnnnnw", "2": "nnwwnnnnw", "3": "wnwwnnnnn",
  "4": "nnnwwnnnw", "5": "wnnwwnnnn", "6": "nnwwwnnnn", "7": "nnnwnnwnw",
  "8": "wnnwnnwnn", "9": "nnwwnnwnn", A: "wnnnnwnnw", B: "nnwnnwnnw",
  C: "wnwnnwnnn", D: "nnnnwwnnw", E: "wnnnwwnnn", F: "nnwnwwnnn",
  G: "nnnnnwwnw", H: "wnnnnwwnn", I: "nnwnnwwnn", J: "nnnnwwwnn",
  K: "wnnnnnnww", L: "nnwnnnnww", M: "wnwnnnnwn", N: "nnnnwnnww",
  O: "wnnnwnnwn", P: "nnwnwnnwn", Q: "nnnnnnwww", R: "wnnnnnwwn",
  S: "nnwnnnwwn", T: "nnnnwnwwn", U: "wwnnnnnnw", V: "nwwnnnnnw",
  W: "wwwnnnnnn", X: "nwnnwnnnw", Y: "wwnnwnnnn", Z: "nwwnwnnnn",
  "-": "nwnnnnwnw", ".": "wwnnnnwnn", " ": "nwwnnnwnn", "*": "nwnnwnwnn",
};

function renderCode39Svg(text) {
  const clean = `*${String(text || "").toUpperCase().replace(/[^0-9A-Z\-. ]/g, "")}*`;
  const narrow = 2;
  const wide = 5;
  let x = 14;
  const rects = [];
  for (const ch of clean) {
    const pat = CODE39_TABLE[ch];
    if (!pat) continue;
    for (let i = 0; i < pat.length; i++) {
      const w = pat[i] === "w" ? wide : narrow;
      if (i % 2 === 0) {
        rects.push(`<rect x="${x}" y="6" width="${w}" height="56" fill="#111827" />`);
      }
      x += w;
    }
    x += narrow;
  }
  const totalW = x + 14;
  return `<svg viewBox="0 0 ${totalW} 68" style="width:100%;max-width:360px;height:68px;" aria-label="Código de barras ${escapeHtml(text)}">${rects.join("")}</svg>`;
}

function buildManagerBadgeCanvas({ code, nome, username, role, storeName }) {
  // CR80 padrão cartão PVC / crachá: 85,6 × 54 mm @ 300 DPI = 1011 × 638 px
  const W = 1011;
  const H = 638;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  ctx.imageSmoothingEnabled = true;

  // Fundo branco limpo
  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(0, 0, W, H);

  // Faixa superior esmeralda NortePDV
  const headerH = 152;
  ctx.fillStyle = "#003B2F";
  ctx.fillRect(0, 0, W, headerH);

  // Ícone bússola vetorial
  const cx = 78;
  const cy = headerH / 2;
  ctx.strokeStyle = "#C8F2E4";
  ctx.lineWidth = 6;
  ctx.beginPath();
  ctx.arc(cx, cy, 38, 0, Math.PI * 2);
  ctx.stroke();

  ctx.fillStyle = "#C8F2E4";
  ctx.beginPath();
  ctx.moveTo(cx, cy - 28);
  ctx.lineTo(cx + 13, cy);
  ctx.lineTo(cx, cy + 7);
  ctx.lineTo(cx - 13, cy);
  ctx.closePath();
  ctx.fill();

  ctx.fillStyle = "#6EE7B7";
  ctx.beginPath();
  ctx.moveTo(cx, cy + 28);
  ctx.lineTo(cx + 10, cy);
  ctx.lineTo(cx, cy + 7);
  ctx.lineTo(cx - 10, cy);
  ctx.closePath();
  ctx.fill();

  // Marca + Nome da loja
  ctx.fillStyle = "#FFFFFF";
  ctx.font = "800 42px 'Segoe UI', Arial, sans-serif";
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("NortePDV", 136, 58);

  ctx.fillStyle = "#C8F2E4";
  ctx.font = "600 24px 'Segoe UI', Arial, sans-serif";
  ctx.fillText(String(storeName || "NortePDV").slice(0, 32), 136, 106);

  // Pill de perfil à direita
  const roleLabel = role === "ADMIN" ? "CARTÃO ADMIN" : "CARTÃO GERENTE";
  const pillW = 290;
  const pillH = 60;
  const pillX = W - pillW - 38;
  const pillY = (headerH - pillH) / 2;
  ctx.fillStyle = "#10B981";
  ctx.beginPath();
  ctx.roundRect(pillX, pillY, pillW, pillH, 30);
  ctx.fill();
  ctx.fillStyle = "#002A21";
  ctx.font = "800 23px 'Segoe UI', Arial, sans-serif";
  ctx.textAlign = "center";
  ctx.fillText(roleLabel, pillX + pillW / 2, pillY + pillH / 2 + 1);

  // Nome do responsável + @usuario
  ctx.fillStyle = "#0F172A";
  ctx.font = "800 44px 'Segoe UI', Arial, sans-serif";
  ctx.textAlign = "center";
  ctx.fillText(String(nome || username).slice(0, 32), W / 2, 214);

  ctx.fillStyle = "#475569";
  ctx.font = "600 25px 'Segoe UI', Arial, sans-serif";
  ctx.fillText(`@${username}  •  Autorização de Desconto no Caixa`, W / 2, 260);

  // Código de barras Code 39 pixel-aligned (sem borrão para leitura óptica 100%)
  ctx.imageSmoothingEnabled = false;
  const clean = `*${String(code || "").toUpperCase().replace(/[^0-9A-Z\-. ]/g, "")}*`;
  let totalUnits = 0;
  for (const ch of clean) {
    const pat = CODE39_TABLE[ch];
    if (!pat) continue;
    for (let i = 0; i < pat.length; i++) totalUnits += pat[i] === "w" ? 2.5 : 1;
    totalUnits += 1;
  }
  totalUnits = Math.max(totalUnits - 1, 1);

  const quietPx = 76;
  const availW = W - quietPx * 2;
  const narrow = Math.max(2, Math.min(6, Math.floor(availW / totalUnits)));
  const wide = Math.max(narrow * 2 + 1, Math.round(narrow * 2.5));

  let exactBarcodeW = 0;
  for (const ch of clean) {
    const pat = CODE39_TABLE[ch];
    if (!pat) continue;
    for (let i = 0; i < pat.length; i++) exactBarcodeW += pat[i] === "w" ? wide : narrow;
    exactBarcodeW += narrow;
  }
  exactBarcodeW -= narrow;

  let bx = Math.round((W - exactBarcodeW) / 2);
  const by = 298;
  const bh = 178;
  ctx.fillStyle = "#111827";
  for (const ch of clean) {
    const pat = CODE39_TABLE[ch];
    if (!pat) continue;
    for (let i = 0; i < pat.length; i++) {
      const bw = pat[i] === "w" ? wide : narrow;
      if (i % 2 === 0) ctx.fillRect(bx, by, bw, bh);
      bx += bw;
    }
    bx += narrow;
  }
  ctx.imageSmoothingEnabled = true;

  // Código legível abaixo das barras
  ctx.fillStyle = "#0F172A";
  ctx.font = "800 36px Consolas, 'Courier New', monospace";
  ctx.textAlign = "center";
  ctx.fillText(String(code || "").toUpperCase(), W / 2, 518);

  // Linha divisória + rodapé
  ctx.strokeStyle = "#E2E8F0";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(48, 560);
  ctx.lineTo(W - 48, 560);
  ctx.stroke();

  ctx.fillStyle = "#64748B";
  ctx.font = "600 22px 'Segoe UI', Arial, sans-serif";
  ctx.fillText("Uso pessoal e intransferível  •  Libera 1 desconto por leitura no Caixa", W / 2, 598);

  // Borda sutil externa do crachá
  ctx.strokeStyle = "#CBD5E1";
  ctx.lineWidth = 4;
  ctx.strokeRect(2, 2, W - 4, H - 4);

  return canvas;
}

function downloadManagerCardPng(payload) {
  try {
    const canvas = buildManagerBadgeCanvas(payload);
    const dataUrl = canvas.toDataURL("image/png");
    const safeUser = String(payload.username || "gerente").replace(/[^a-zA-Z0-9_-]/g, "_");
    const a = document.createElement("a");
    a.href = dataUrl;
    a.download = `cracha_${safeUser}.png`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast("Imagem do crachá (PNG 300 DPI) baixada!", "ok");
  } catch (err) {
    toast(`Erro ao gerar imagem do crachá: ${err.message}`, "error");
  }
}

async function downloadManagerCardPdf(userId, username, cardCode) {
  try {
    const res = await fetch(`/auth/usuarios/${userId}/cartao-gerente/pdf`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(state.token ? { Authorization: `Bearer ${state.token}` } : {}),
      },
      body: JSON.stringify({ card_code: cardCode }),
    });
    if (res.status === 401) {
      if (typeof logout === "function") logout(true);
      throw new Error("Sessão expirada. Faça login novamente.");
    }
    if (!res.ok) {
      let msg = `Erro ${res.status}`;
      try {
        const j = await res.json();
        msg = typeof formatApiDetail === "function" ? formatApiDetail(j.detail, msg) : (j.detail || msg);
      } catch { /* ignore */ }
      throw new Error(msg);
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const safeUser = String(username || "gerente").replace(/[^a-zA-Z0-9_-]/g, "_");
    const a = document.createElement("a");
    a.href = url;
    a.download = `cracha_${safeUser}.pdf`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    toast("PDF do crachá (tamanho real 85,6 × 54 mm) baixado!", "ok");
  } catch (err) {
    toast(err.message || "Falha ao baixar PDF do crachá.", "error");
  }
}

function printManagerCard(payload) {
  try {
    const canvas = buildManagerBadgeCanvas(payload);
    const imgUrl = canvas.toDataURL("image/png");
    const win = window.open("", "_blank", "width=760,height=640");
    if (!win) {
      toast("Pop-up bloqueado pelo navegador. Use 'Baixar PDF' ou libere pop-ups para imprimir.", "warn");
      return;
    }
    win.document.write(`<!doctype html>
      <html lang="pt-BR"><head><meta charset="utf-8" /><title>Crachá NortePDV — ${escapeHtml(payload.nome)}</title>
      <style>
        @page { size: A4 portrait; margin: 15mm; }
        body { font-family: 'Segoe UI', Arial, sans-serif; color: #0f172a; margin: 0; padding: 18px; text-align: center; }
        .hint { font-size: 12px; color: #475569; margin-bottom: 18px; }
        .sheet { display: flex; flex-direction: column; align-items: center; gap: 18mm; }
        .cut-box { padding: 2mm; border: 0.4mm dashed #94a3b8; display: inline-block; }
        .cut-box img { width: 85.6mm; height: 54mm; display: block; }
        .cap { font-size: 10px; color: #64748b; margin-top: 3mm; }
        @media print { .no-print { display: none; } }
      </style></head><body>
      <div class="hint no-print">Imprima em escala <strong>100% (tamanho real)</strong> · Tamanho padrão CR80 (85,6 × 54 mm).</div>
      <div class="sheet">
        <div><div class="cut-box"><img src="${imgUrl}" alt="Crachá NortePDV" /></div><div class="cap">Via 1 — Crachá principal (85,6 × 54 mm)</div></div>
        <div><div class="cut-box"><img src="${imgUrl}" alt="Crachá NortePDV Reserva" /></div><div class="cap">Via 2 — Cópia reserva</div></div>
      </div>
      <script>window.onload = function(){ setTimeout(function(){ window.print(); }, 250); };<\/script>
      </body></html>`);
    win.document.close();
  } catch (err) {
    toast(`Erro ao preparar impressão: ${err.message}`, "error");
  }
}

function openManagerCardModal(userId, username, nome, currentHint, role = "GERENTE", hasPin = false) {
  const storeName = (state.storeSettings && state.storeSettings.nome_fantasia) ? state.storeSettings.nome_fantasia : "NortePDV";
  let activeBadgePayload = null;
  let pinConfigured = Boolean(hasPin);
  let hasCardBound = Boolean(currentHint);

  openModal(
    `Cartão de Autorização — ${nome}`,
    `<div class="alert-box alert-info" style="margin-bottom:12px;">
       <strong>${escapeHtml(nome)}</strong> (<code>@${escapeHtml(username)}</code>)
       <div id="mcStatusInfo" style="font-size:12px;margin-top:3px;">
         ${currentHint ? `Cartão atual: <strong>${escapeHtml(currentHint)}</strong>` : "Nenhum cartão vinculado no momento."}
         · ${pinConfigured ? '<span class="badge badge-green">PIN 2º fator ativo</span>' : '<span class="badge badge-gray">Sem PIN (opcional)</span>'}
         · O cartão libera <strong>1 único desconto por leitura</strong> no mesmo leitor dos produtos, sem trocar a conta do operador.
       </div>
     </div>
     <form id="mgrCardForm">
       <div class="form-row" style="margin-bottom:10px;">
         <div class="field" style="flex:2;">
           <label>Bipar ou digitar código de um cartão/crachá físico</label>
           <input id="mcCodeInput" type="text" minlength="8" maxlength="80" placeholder="Passe o leitor no cartão ou clique em Gerar automático..." autocomplete="off" />
         </div>
         <div class="field" style="max-width:170px;">
           <label>PIN numérico (4–6 dígitos · opcional)</label>
           <input id="mcPinInput" type="password" inputmode="numeric" maxlength="6" placeholder="${pinConfigured ? "Novo PIN (ou vazio)" : "Ex.: 4829"}" autocomplete="off" />
         </div>
       </div>
       <div class="btn-row" style="margin-bottom:12px;">
         <button type="submit" class="btn btn-primary">Salvar código / PIN</button>
         <button type="button" class="btn btn-success" onclick="generateAutoManagerCard(${userId})">⚡ Gerar cartão automático (aleatório)</button>
         <span id="mcPinRemoveWrap">${pinConfigured ? `<button type="button" class="btn btn-outline btn-sm" onclick="removeManagerPin(${userId})">Remover PIN</button>` : ""}</span>
         <span id="mcRemoveWrap">${currentHint ? `<button type="button" class="btn btn-danger btn-sm" onclick="removeManagerCard(${userId})">Remover cartão</button>` : ""}</span>
       </div>
     </form>
     <div id="mcGeneratedResult"></div>`
  );

  const updateModalStatus = (hint, hasPinNow = pinConfigured) => {
    pinConfigured = Boolean(hasPinNow);
    hasCardBound = Boolean(hint);
    const info = document.getElementById("mcStatusInfo");
    if (info) {
      info.innerHTML = `${hint ? `Cartão atual: <strong>${escapeHtml(hint)}</strong>` : "Nenhum cartão vinculado no momento."} · ${pinConfigured ? '<span class="badge badge-green">PIN 2º fator ativo</span>' : '<span class="badge badge-gray">Sem PIN (opcional)</span>'} · O cartão libera <strong>1 único desconto por leitura</strong> no mesmo leitor dos produtos, sem trocar a conta do operador.`;
    }
    const rmWrap = document.getElementById("mcRemoveWrap");
    if (rmWrap) {
      rmWrap.innerHTML = hint ? `<button type="button" class="btn btn-danger btn-sm" onclick="removeManagerCard(${userId})">Remover cartão</button>` : "";
    }
    const pinRmWrap = document.getElementById("mcPinRemoveWrap");
    if (pinRmWrap) {
      pinRmWrap.innerHTML = pinConfigured ? `<button type="button" class="btn btn-outline btn-sm" onclick="removeManagerPin(${userId})">Remover PIN</button>` : "";
    }
  };

  const showGeneratedCard = (code, labelNome, hint) => {
    const box = document.getElementById("mcGeneratedResult");
    if (!box || !code) return;
    if (hint) updateModalStatus(hint);
    const roleLabel = role === "ADMIN" ? "CARTÃO ADMIN" : "CARTÃO GERENTE";
    activeBadgePayload = { code, nome: labelNome, username, role, storeName };
    box.innerHTML = `
      <div class="mgr-barcode-card">
        <div class="mgr-badge-head">
          <div class="mgr-badge-brand">
            <svg width="26" height="26" viewBox="0 0 32 32" fill="none" aria-hidden="true">
              <circle cx="16" cy="16" r="13.5" stroke="#C8F2E4" stroke-width="2.2" />
              <path d="M16 5.5L20 16L16 18.2L12 16L16 5.5Z" fill="#C8F2E4" />
              <path d="M16 26.5L19.2 16L16 18.2L12.8 16L16 26.5Z" fill="#6EE7B7" />
            </svg>
            <div>
              <div class="mgr-badge-brand-name">NortePDV</div>
              <div class="mgr-badge-store">${escapeHtml(storeName)}</div>
            </div>
          </div>
          <span class="mgr-badge-pill">${roleLabel}</span>
        </div>
        <div class="mgr-badge-body">
          <div style="font-size:15px;font-weight:800;color:#0f172a;">${escapeHtml(labelNome)}</div>
          <div style="font-size:11.5px;color:#475569;margin-bottom:8px;">@${escapeHtml(username)} · Autorização de Desconto no Caixa</div>
          ${renderCode39Svg(code)}
          <div><code>${escapeHtml(code)}</code></div>
          <div class="mgr-badge-foot">Uso pessoal · Por segurança, o banco salva apenas o hash criptografado. Salve ou imprima agora.</div>
        </div>
      </div>
      <div class="mgr-badge-actions">
        <button type="button" class="btn btn-primary btn-sm" id="btnDownloadBadgePdf">📄 Baixar PDF (85×54 mm)</button>
        <button type="button" class="btn btn-outline btn-sm" id="btnDownloadBadgePng">🖼️ Baixar Imagem (PNG)</button>
        <button type="button" class="btn btn-outline btn-sm" id="btnPrintBadge">🖨️ Imprimir</button>
      </div>
      <div class="mgr-badge-hint">
        💡 <strong>Dica:</strong> use o <strong>PDF</strong> para imprimir em papel/plastificar no tamanho real de cartão (85,6 × 54 mm, código vetorial sem borrão) ou a <strong>Imagem PNG (300 DPI)</strong> para enviar à gráfica de crachá PVC / WhatsApp.
      </div>`;

    document.getElementById("btnDownloadBadgePdf")?.addEventListener("click", () => {
      if (activeBadgePayload) downloadManagerCardPdf(userId, username, activeBadgePayload.code);
    });
    document.getElementById("btnDownloadBadgePng")?.addEventListener("click", () => {
      if (activeBadgePayload) downloadManagerCardPng(activeBadgePayload);
    });
    document.getElementById("btnPrintBadge")?.addEventListener("click", () => {
      if (activeBadgePayload) printManagerCard(activeBadgePayload);
    });
  };

  window.generateAutoManagerCard = async (uid, labelNome = nome) => {
    try {
      const pinVal = document.getElementById("mcPinInput")?.value.trim() || "";
      const body = { gerar_automatico: true };
      if (pinVal) body.manager_pin = pinVal;
      const r = await api(`/auth/usuarios/${uid}/cartao-gerente`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      showGeneratedCard(r.codigo_gerado, labelNome, r.user?.manager_card_hint);
      updateModalStatus(r.user?.manager_card_hint, r.user?.tem_pin_gerente);
      if (document.getElementById("mcPinInput")) document.getElementById("mcPinInput").value = "";
      await loadLojaTab();
      toast("Cartão aleatório gerado! Baixe o PDF ou PNG para imprimir.", "ok");
    } catch (err) { toast(err.message, "error"); }
  };

  window.removeManagerPin = async (uid) => {
    try {
      const r = await api(`/auth/usuarios/${uid}/cartao-gerente`, {
        method: "PUT",
        body: JSON.stringify({ remover_pin: true, card_code: null, gerar_automatico: false }),
      });
      updateModalStatus(r.user?.manager_card_hint, r.user?.tem_pin_gerente);
      await loadLojaTab();
      toast("PIN do crachá removido.", "ok");
    } catch (err) { toast(err.message, "error"); }
  };

  window.removeManagerCard = async (uid) => {
    try {
      await api(`/auth/usuarios/${uid}/cartao-gerente`, {
        method: "PUT",
        body: JSON.stringify({ card_code: null, gerar_automatico: false, remover_cartao: true }),
      });
      closeModal();
      await loadLojaTab();
      toast("Cartão de autorização removido.", "ok");
    } catch (err) { toast(err.message, "error"); }
  };

  document.getElementById("mgrCardForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = document.getElementById("mcCodeInput").value.trim();
    const pinVal = document.getElementById("mcPinInput")?.value.trim() || "";
    if (!code && !pinVal) {
      toast("Informe um código de cartão (mín. 8 caracteres) ou um PIN (4–6 dígitos), ou clique em 'Gerar cartão automático'.", "error");
      return;
    }
    if (!code && pinVal && !hasCardBound) {
      toast("Cadastre ou gere um cartão antes de definir um PIN.", "error");
      return;
    }
    const body = { gerar_automatico: false };
    if (code) body.card_code = code;
    if (pinVal) body.manager_pin = pinVal;
    try {
      const r = await api(`/auth/usuarios/${userId}/cartao-gerente`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      if (r.codigo_gerado) {
        showGeneratedCard(r.codigo_gerado, nome, r.user?.manager_card_hint);
      }
      updateModalStatus(r.user?.manager_card_hint, r.user?.tem_pin_gerente);
      if (document.getElementById("mcPinInput")) document.getElementById("mcPinInput").value = "";
      await loadLojaTab();
      if (r.operacao === "REMOVIDO") {
        toast("Cartão de autorização removido.", "info");
      } else {
        toast(r.operacao === "PIN_ATUALIZADO" ? "PIN do crachá atualizado!" : "Cartão de autorização salvo!", "ok");
      }
    } catch (err) { toast(err.message, "error"); }
  });
}

function openManagerCardModalById(userId) {
  const u = (state.usersList || []).find((x) => x.id === userId);
  if (!u) return;
  openManagerCardModal(u.id, u.username, u.nome, u.manager_card_hint || "", u.role, Boolean(u.tem_pin_gerente));
}

function openEditUserModal(userId) {
  const u = (state.usersList || []).find((x) => x.id === userId);
  if (!u) {
    toast("Usuário não encontrado na lista.", "error");
    return;
  }
  const isSelf = Boolean(state.user && state.user.id === u.id);
  openModal(
    `Editar Usuário — ${u.nome}`,
    `<form id="editUsrForm">
      <div class="form-row">
        <div class="field">
          <label for="euUser">Usuário (login)</label>
          <input id="euUser" type="text" minlength="3" maxlength="80" value="${escapeHtml(u.username)}" required autocomplete="off" />
          <span class="field-help">Sem espaços. Usado na tela de login.</span>
        </div>
        <div class="field">
          <label for="euNome">Nome completo</label>
          <input id="euNome" type="text" maxlength="120" value="${escapeHtml(u.nome)}" required />
        </div>
      </div>
      <div class="form-row">
        <div class="field">
          <label for="euPass">Nova senha (opcional)</label>
          <div class="password-wrap">
            <input id="euPass" type="password" minlength="8" maxlength="120" placeholder="Manter senha atual" autocomplete="new-password" style="padding-right:70px;" />
            <button type="button" class="password-toggle" id="btnToggleEuPass">mostrar</button>
          </div>
          <span class="field-help">Preencha apenas se quiser redefinir a senha (mínimo 8 caracteres).</span>
        </div>
        <div class="field">
          <label for="euRole">Perfil de acesso</label>
          <select id="euRole" ${isSelf ? "disabled" : ""}>
            <option value="OPERADOR" ${u.role === "OPERADOR" ? "selected" : ""}>OPERADOR (Somente Caixa)</option>
            <option value="GERENTE" ${u.role === "GERENTE" ? "selected" : ""}>GERENTE (Operação + Compras/Notas)</option>
            <option value="CONTADOR" ${u.role === "CONTADOR" ? "selected" : ""}>CONTADOR (Fiscal, Compras e Empresa)</option>
            <option value="ADMIN" ${u.role === "ADMIN" ? "selected" : ""}>ADMIN (Acesso total)</option>
          </select>
          ${isSelf ? `<span class="field-help">Você não pode remover seu próprio perfil de Admin.</span>` : ""}
        </div>
      </div>
      <div style="margin:8px 0 14px;">
        <label class="switch-row" style="margin:0;">
          <div>
            <strong>Conta ativa</strong>
            <span>${isSelf ? "Sua própria conta conectada não pode ser desativada." : "Desmarque para bloquear o login deste usuário sem apagar o histórico."}</span>
          </div>
          <input type="checkbox" id="euAtivo" ${u.ativo ? "checked" : ""} ${isSelf ? "disabled" : ""} />
        </label>
      </div>
      <div style="display:flex;gap:8px;justify-content:flex-end;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Cancelar</button>
        <button type="submit" class="btn btn-primary">Salvar alterações</button>
      </div>
    </form>`
  );

  document.getElementById("btnToggleEuPass").addEventListener("click", () => {
    const inp = document.getElementById("euPass");
    const btn = document.getElementById("btnToggleEuPass");
    if (inp.type === "password") {
      inp.type = "text";
      btn.textContent = "ocultar";
    } else {
      inp.type = "password";
      btn.textContent = "mostrar";
    }
  });

  document.getElementById("editUsrForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const newPass = document.getElementById("euPass").value;
    if (newPass && newPass.length < 8) {
      toast("A nova senha deve ter ao menos 8 caracteres.", "error");
      return;
    }
    const payload = {
      username: document.getElementById("euUser").value.trim(),
      nome: document.getElementById("euNome").value.trim(),
      role: document.getElementById("euRole").value,
      ativo: Boolean(document.getElementById("euAtivo").checked),
    };
    if (newPass) {
      payload.password = newPass;
    }
    try {
      const updated = await api(`/auth/usuarios/${u.id}`, {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      const editingSelf = Boolean(state.user && state.user.id === updated.id);
      if (editingSelf) {
        state.user = updated;
        if (typeof refreshCurrentUserBadges === "function") {
          refreshCurrentUserBadges();
        }
      }
      closeModal();
      if (editingSelf && newPass) {
        toast("Sua senha foi atualizada! Faça login novamente com a nova senha.", "ok");
        if (typeof logout === "function") logout(true);
        return;
      }
      await loadLojaTab();
      toast(
        newPass
          ? `Cadastro e senha de ${updated.nome} atualizados!`
          : `Cadastro de ${updated.nome} atualizado!`,
        "ok"
      );
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

function openNewUserModal() {
  openModal(
    "Cadastrar Novo Usuário",
    `<form id="newUsrForm">
      <div class="form-row">
        <div class="field"><label>Usuário (login)</label><input id="nuUser" type="text" required /></div>
        <div class="field"><label>Nome</label><input id="nuNome" type="text" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Senha (mín. 8 caracteres)</label><input id="nuPass" type="password" minlength="8" autocomplete="new-password" required /></div>
        <div class="field"><label>Perfil</label><select id="nuRole" onchange="document.getElementById('nuCardWrap').classList.toggle('hidden', !['GERENTE','ADMIN'].includes(this.value))"><option value="OPERADOR">OPERADOR (Caixa)</option><option value="GERENTE">GERENTE (Operação + Compras/Notas)</option><option value="CONTADOR">CONTADOR (Fiscal, Compras e Empresa)</option><option value="ADMIN">ADMIN (Acesso total)</option></select></div>
      </div>
      <div id="nuCardWrap" class="field hidden" style="margin-bottom:10px;">
        <label>Cartão de autorização do gerente (opcional · bipe ou digite)</label>
        <input id="nuCardCode" type="text" minlength="8" maxlength="80" placeholder="Ex.: NP-LOJA-001 (pode configurar depois)" autocomplete="off" />
      </div>
      <button type="submit" class="btn btn-primary btn-block">Criar Usuário</button>
    </form>`
  );
  document.getElementById("newUsrForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const role = document.getElementById("nuRole").value;
    const cardCode = ["GERENTE", "ADMIN"].includes(role) ? (document.getElementById("nuCardCode")?.value.trim() || null) : null;
    try {
      await api("/auth/usuarios", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("nuUser").value.trim(),
          nome: document.getElementById("nuNome").value.trim(),
          password: document.getElementById("nuPass").value,
          role,
          manager_card_code: cardCode,
        }),
      });
      closeModal();
      await loadLojaTab();
      toast("Usuário criado!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function runSqliteBackup() {
  try {
    const r = await api("/backup", { method: "POST" });
    document.getElementById("backupResultBox").innerHTML = `<div class="alert-box alert-success"><strong>Backup concluído!</strong><br/>Arquivo: <code>${escapeHtml(r.arquivo)}</code> (${(r.tamanho_bytes / 1024).toFixed(1)} KB)</div>`;
    toast("Backup SQLite criado!", "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 13. AUDITORIA (EXCLUSIVO ADMIN) ======================== */
async function loadAuditoria() {
  try {
    const logs = await api("/auditoria");
    state.auditLogs = Array.isArray(logs) ? logs : [];
    renderAuditoriaTable();
  } catch (err) { toast(err.message, "error"); }
}

function auditActionBadgeClass(acao) {
  const code = String(acao || "").toUpperCase();
  if (code === "LOGIN") return "badge-login";
  if (code.includes("CANCELAR") || code.includes("DESCARTE") || code.includes("INUTILIZAR")) return "badge-red";
  if (code.includes("DESCONTO") || code === "SANGRIA" || code.includes("AJUSTE") || code.includes("PROMOCAO")) return "badge-amber";
  if (code.includes("ABERTURA") || code === "SUPRIMENTO" || code.includes("BACKUP")) return "badge-green";
  return "badge-indigo";
}

function formatAuditPersonCell(nome, username) {
  if (!nome && !username) return `<span class="muted">—</span>`;
  if (nome && username) {
    return `<div style="font-weight:600;line-height:1.25;">${escapeHtml(nome)}</div><div class="muted" style="font-size:11.5px;">@${escapeHtml(username)}</div>`;
  }
  return `<strong>${escapeHtml(nome || username)}</strong>`;
}

function renderAuditoriaTable() {
  const q = (document.getElementById("auditFilterInput")?.value || "").trim().toLowerCase();
  const logs = (state.auditLogs || []).filter((a) => {
    if (!q) return true;
    const hay = [
      fmtDate(a.data),
      a.acao,
      a.acao_legivel,
      a.usuario_nome,
      a.username,
      a.autorizado_por_nome,
      a.autorizado_por,
      a.detalhes_legiveis,
      a.detalhes,
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
  document.getElementById("auditBody").innerHTML = logs.length
    ? logs
        .slice(0, 150)
        .map(
          (a) => `<tr>
            <td class="tabular" style="white-space:nowrap;">${fmtDate(a.data)}</td>
            <td><span class="badge ${auditActionBadgeClass(a.acao)}">${escapeHtml(a.acao_legivel || a.acao)}</span></td>
            <td>${formatAuditPersonCell(a.usuario_nome, a.username)}</td>
            <td>${formatAuditPersonCell(a.autorizado_por_nome, a.autorizado_por)}</td>
            <td style="font-size:12.5px;max-width:460px;line-height:1.4;">${escapeHtml(a.detalhes_legiveis || a.detalhes)}</td>
          </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="muted">Nenhum registro de auditoria encontrado.</td></tr>`;
}


/* ======================== 1B. PAINEL DE CAIXAS POR OPERADOR (V3) ======================== */
async function loadPainelCaixas() {
  const dateEl = document.getElementById("caixasDateInput");
  if (dateEl && !dateEl.value) {
    dateEl.value = new Date().toISOString().slice(0, 10);
  }
  const dia = dateEl?.value || "";
  try {
    const r = await api(`/caixa/painel-caixas${dia ? `?data=${encodeURIComponent(dia)}` : ""}`);
    const res = r.resumo || {};
    document.getElementById("caixasKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Caixas abertos agora</div><div class="kpi-val tabular" style="color:var(--success);">${res.caixas_abertos || 0}</div><div class="kpi-desc">Sessões em andamento no caixa.</div></div>
      <div class="kpi"><div class="kpi-label">Caixas fechados no dia</div><div class="kpi-val tabular">${res.caixas_fechados || 0}</div><div class="kpi-desc">Turnos encerrados com fechamento cego.</div></div>
      <div class="kpi"><div class="kpi-label">Total vendido</div><div class="kpi-val tabular">${fmtBRL(res.total_vendido || 0)}</div><div class="kpi-desc">Cancelado: ${fmtBRL(res.total_cancelado || 0)}</div></div>
      <div class="kpi"><div class="kpi-label">Quebra líquida do dia</div><div class="kpi-val tabular" style="color:${(res.quebra_liquida_dia || 0) < 0 ? "var(--danger)" : (res.quebra_liquida_dia || 0) > 0 ? "var(--warning)" : "var(--success)"};">${fmtBRL(res.quebra_liquida_dia || 0)}</div><div class="kpi-desc">Negativo = falta no caixa; zero = caixa batido.</div></div>
    `;

    const opBody = document.getElementById("caixasOperadorBody");
    const quebraStyle = (v) => (v < 0 ? "var(--danger)" : v > 0 ? "var(--warning)" : "var(--success)");
    const quebraBadge = (v) => {
      if (Math.abs(v) > 50) return ` <span class="badge badge-red">⚠ Acima de R$ 50</span>`;
      if (v < 0) return ` <span class="badge badge-red">Falta</span>`;
      if (v > 0) return ` <span class="badge badge-amber">Sobra</span>`;
      return "";
    };
    opBody.innerHTML = (r.por_operador || []).length
      ? r.por_operador.map((op) => `<tr>
          <td><strong>${escapeHtml(op.operador)}</strong></td>
          <td class="tabular">${op.sessoes}</td>
          <td class="tabular">${op.vendas_qtd}</td>
          <td class="tabular"><strong>${fmtBRL(op.vendas_total)}</strong></td>
          <td class="tabular">${op.cancelamentos_qtd > 0 ? `<span class="badge badge-red">${op.cancelamentos_qtd}</span>` : "0"}</td>
          <td class="tabular" style="color:${quebraStyle(op.quebra_acumulada)};"><strong>${fmtBRL(op.quebra_acumulada)}</strong>${quebraBadge(op.quebra_acumulada)}</td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px;">Nenhuma movimentação de caixa nesta data.</td></tr>`;

    const sesBody = document.getElementById("caixasSessoesBody");
    sesBody.innerHTML = (r.caixas || []).length
      ? r.caixas.map((c) => `<tr>
          <td><strong>#${c.sessao_id}</strong></td>
          <td>${escapeHtml(c.operador)}<div class="muted" style="font-size:11px;">${fmtDateTime(c.abertura)}</div></td>
          <td><span class="badge ${c.status === "ABERTO" ? "badge-green" : "badge-gray"}">${escapeHtml(c.status)}</span></td>
          <td class="tabular"><strong>${fmtBRL(c.vendas_total)}</strong><div class="muted" style="font-size:11px;">${c.vendas_qtd} venda(s) · Sangria ${fmtBRL(c.sangrias)}</div></td>
          <td class="tabular">${c.valor_esperado !== null ? `${fmtBRL(c.valor_esperado)} / ${fmtBRL(c.valor_contado)}` : `<span class="muted">Aberto (fundo ${fmtBRL(c.valor_inicial)})</span>`}</td>
          <td class="tabular">${c.quebra_caixa !== null ? `<strong style="color:${quebraStyle(c.quebra_caixa)};">${fmtBRL(c.quebra_caixa)}</strong>${quebraBadge(c.quebra_caixa)}` : "-"}</td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted" style="text-align:center;padding:18px;">Nenhuma sessão de caixa aberta ou fechada nesta data.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 8B. FOLHA DE PAGAMENTO INDIVIDUAL (V3) ======================== */
async function loadFolha() {
  const incInativos = Boolean(document.getElementById("chkFolhaInativos")?.checked);
  try {
    const r = await api(`/financeiro/funcionarios?incluir_inativos=${incInativos}`);
    const alBox = document.getElementById("folhaAlertsBox");
    if (alBox) {
      alBox.innerHTML = (r.alertas || [])
        .map((a) => `<div class="alert-box ${a.nivel === "CRITICO" ? "alert-danger" : "alert-warn"}" style="margin-bottom:8px;"><strong>${escapeHtml(a.titulo)}:</strong> ${escapeHtml(a.mensagem)}</div>`)
        .join("");
    }
    document.getElementById("folhaKpis").innerHTML = `
      <div class="kpi"><div class="kpi-label">Equipe ativa</div><div class="kpi-val tabular">${r.qtd_clt_ativos} CLT · ${r.qtd_socios_ativos} Sócio(s)</div><div class="kpi-desc">Regime ${escapeHtml(r.regime)} (Anexo ${escapeHtml(r.anexo)})</div></div>
      <div class="kpi"><div class="kpi-label">Salários + Pró-Labore</div><div class="kpi-val tabular">${fmtBRL(r.total_salarios_clt + r.total_pro_labore)}</div><div class="kpi-desc">CLT: ${fmtBRL(r.total_salarios_clt)} · Pró-Labore: ${fmtBRL(r.total_pro_labore)}</div></div>
      <div class="kpi"><div class="kpi-label">Encargos + Provisões</div><div class="kpi-val tabular">${fmtBRL(r.total_encargos + r.total_provisoes_ferias_13)}</div><div class="kpi-desc">Encargos: ${fmtBRL(r.total_encargos)} · 13º/Férias: ${fmtBRL(r.total_provisoes_ferias_13)}</div></div>
      <div class="kpi"><div class="kpi-label">Custo Real Mensal (entra no DRE)</div><div class="kpi-val tabular" style="color:var(--danger);">${fmtBRL(r.custo_total_folha)}</div><div class="kpi-desc">Inclui VT empresa: ${fmtBRL(r.total_vale_transporte)}</div></div>
    `;
    const body = document.getElementById("folhaBody");
    body.innerHTML = (r.funcionarios || []).length
      ? r.funcionarios.map((f) => `<tr style="${!f.ativo ? "opacity:0.55;" : ""}">
          <td><strong>${escapeHtml(f.nome)}</strong><div class="muted" style="font-size:11px;">${escapeHtml(f.cargo)} · Admissão ${fmtShortDate(f.data_admissao)}</div></td>
          <td><span class="badge ${f.tipo === "PRO_LABORE" ? "badge-blue" : "badge-green"}">${f.tipo === "PRO_LABORE" ? "Pró-Labore" : "CLT"}</span> ${!f.ativo ? '<span class="badge badge-gray">Inativo</span>' : ""}</td>
          <td class="tabular">${fmtBRL(f.salario_bruto)}</td>
          <td class="tabular">${fmtBRL(f.total_encargos)}<div class="muted" style="font-size:10.5px;">FGTS ${fmtBRL(f.fgts)} · INSS pat. ${fmtBRL(f.inss_patronal)}</div></td>
          <td class="tabular">${fmtBRL(f.total_provisoes)}<div class="muted" style="font-size:10.5px;">13º ${fmtBRL(f.provisao_13)} · Fér. ${fmtBRL(f.provisao_ferias_terco)}</div></td>
          <td class="tabular">${fmtBRL(f.vale_transporte_empresa)}</td>
          <td class="tabular"><strong>${fmtBRL(f.custo_real_mensal)}</strong></td>
          <td><button type="button" class="btn btn-outline btn-sm" onclick="toggleEmployeeActive(${f.id}, ${!f.ativo})">${f.ativo ? "Desativar" : "Reativar"}</button></td>
        </tr>`).join("")
      : `<tr><td colspan="8" class="muted" style="text-align:center;padding:18px;">Nenhum funcionário ou sócio cadastrado ainda. Cadastre para que o DRE calcule o custo real da folha e provisões.</td></tr>`;
  } catch (err) { toast(err.message, "error"); }
}

function openNewEmployeeModal() {
  openModal(
    "Cadastrar Funcionário CLT ou Sócio (Pró-Labore)",
    `<form id="newEmpForm">
      <div class="form-row">
        <div class="field"><label>Nome completo</label><input id="empNome" type="text" required placeholder="Ex.: Maria Oliveira" /></div>
        <div class="field"><label>Cargo / Função</label><input id="empCargo" type="text" value="Operador de Caixa" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Tipo de Vínculo</label><select id="empTipo"><option value="CLT">Empregado CLT (FGTS + 13º + Férias+1/3)</option><option value="PRO_LABORE">Sócio Administrador (Pró-Labore)</option></select></div>
        <div class="field"><label>Salário Bruto / Pró-Labore (R$)</label><input id="empSal" type="number" step="0.01" min="0" value="1800" required /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>Vale-Transporte total/mês (R$)</label><input id="empVt" type="number" step="0.01" min="0" value="0" /></div>
        <div class="field"><label>Data de admissão</label><input id="empAdm" type="date" value="${new Date().toISOString().slice(0, 10)}" /></div>
      </div>
      <p class="muted" style="margin-bottom:12px;">O desconto legal de 6% do VT e os encargos patronais (INSS 20%, RAT, Terceiros no Regime Normal ou isenção no Simples Anexo I) são calculados automaticamente.</p>
      <button type="submit" class="btn btn-primary btn-block">Salvar na Folha</button>
    </form>`
  );
  document.getElementById("newEmpForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/financeiro/funcionarios", {
        method: "POST",
        body: JSON.stringify({
          nome: document.getElementById("empNome").value.trim(),
          cargo: document.getElementById("empCargo").value.trim(),
          tipo: document.getElementById("empTipo").value,
          salario_bruto: Number(document.getElementById("empSal").value || 0),
          vale_transporte: Number(document.getElementById("empVt").value || 0),
          data_admissao: document.getElementById("empAdm").value || null,
        }),
      });
      closeModal();
      await loadFolha();
      toast("Cadastro incluído na folha de pagamento!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

async function toggleEmployeeActive(empId, ativo) {
  try {
    await api(`/financeiro/funcionarios/${empId}`, { method: "PUT", body: JSON.stringify({ ativo }) });
    await loadFolha();
    toast(ativo ? "Cadastro reativado na folha." : "Cadastro desativado.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 9B. TRIBUTAÇÃO V3: SYNC REGIME, NCM, APURAÇÃO & SIMULAÇÃO R$ 100 ======================== */
async function syncGroupsToRegime() {
  try {
    const r = await api("/tributacao/sincronizar-regime?reclassificar_produtos_ncm=true", { method: "POST" });
    toast(`Grupos sincronizados para ${r.regime} (${r.grupos_atualizados} grupo(s), ${r.produtos_reclassificados_ncm} produto(s) reclassificado(s) por NCM).`, "ok");
    await loadTributacaoTab();
  } catch (err) { toast(err.message, "error"); }
}

function openNcmClassifierModal() {
  openModal(
    "Classificador Automático por NCM (Cesta Básica / Monofásico / IBS-CBS 2026)",
    `<div class="btn-row" style="margin-bottom:12px;">
      <input id="ncmLookupInp" type="text" placeholder="Digite o NCM (ex.: 10063021 arroz, 22021000 refrigerante, 33072010 desodorante)..." style="flex:1;" />
      <button type="button" class="btn btn-primary" onclick="runNcmLookup()">Classificar</button>
    </div>
    <div id="ncmLookupResult" class="muted">Informe um NCM válido de 8 dígitos para ver CSOSN/CST, PIS/COFINS e Reforma 2026 conforme o regime atual da loja.</div>`
  );
  const inp = document.getElementById("ncmLookupInp");
  inp.focus();
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); runNcmLookup(); } });
}

async function runNcmLookup() {
  const ncm = document.getElementById("ncmLookupInp").value.trim();
  if (!ncm) return;
  try {
    const r = await api(`/tributacao/classificar-ncm?ncm=${encodeURIComponent(ncm)}`);
    document.getElementById("ncmLookupResult").innerHTML = `
      <div class="alert-box ${r.requer_confirmacao_manual ? "alert-warn" : "alert-info"}">
        <strong>${escapeHtml(r.label || r.classificacao_nome || r.categoria_fiscal)}</strong> (NCM ${escapeHtml(r.ncm_limpo || ncm)})<br/>
        <span>CSOSN/CST ICMS: <strong>${escapeHtml(r.csosn_cst)}</strong> · CFOP: <strong>${escapeHtml(r.cfop_padrao)}</strong> · PIS/COFINS CST: <strong>${escapeHtml(r.pis_cofins_cst)}</strong></span><br/>
        <span>ST: <strong>${r.st_recolhida ? "Sim" : "Não"}</strong> · Monofásico: <strong>${r.monofasico ? "Sim" : "Não"}</strong> · Alíquota Zero PIS/COFINS: <strong>${r.aliquota_zero_pis_cofins ? "Sim (Lei 10.925)" : "Não"}</strong> · IBS/CBS 2026: <strong>${escapeHtml(r.ibs_cbs_beneficio)}</strong></span>
        ${r.aviso_ex_tarifario ? `<div style="margin-top:6px;"><strong>⚠ Atenção Ex tarifário:</strong> ${escapeHtml(r.aviso_ex_tarifario)}</div>` : ""}
        <div class="muted" style="margin-top:6px;">${escapeHtml(r.base_legal || "")}</div>
      </div>
    `;
  } catch (err) { toast(err.message, "error"); }
}

async function loadApuracaoMensal() {
  const ano = Number(document.getElementById("apurYear")?.value || new Date().getFullYear());
  const mes = Number(document.getElementById("apurMonth")?.value || (new Date().getMonth() + 1));
  const box = document.getElementById("apuracaoBox");
  if (!box) return;
  try {
    const r = await api(`/tributacao/apuracao-mensal?ano=${ano}&mes=${mes}`);
    const seg = r.segregacao_cst || {};
    const ref26 = r.reforma_tributaria_2026 || {};
    const tri = r.trimestre_irpj_csll;
    const rbt = r.rbt12 || {};
    const guias = r.guias || [];

    const alertasHtml = (rbt.alertas || [])
      .map((a) => `<div class="alert-box ${a.nivel === "CRITICO" ? "alert-danger" : "alert-warn"}" style="margin-bottom:8px;"><strong>${escapeHtml(a.titulo)}:</strong> ${escapeHtml(a.mensagem)}</div>`)
      .join("");

    box.innerHTML = `
      ${alertasHtml}
      ${r.sem_notas_entrada ? `<div class="alert-box alert-warn" style="margin-bottom:10px;">Sem NF-e de entrada importada no mês: no Lucro Real/Presumido os créditos de ICMS/PIS/COFINS sobre compras ficam subestimados até importar os XMLs dos fornecedores.</div>` : ""}
      <div class="grid-4" style="margin-bottom:12px;">
        <div class="kpi"><div class="kpi-label">Receita apurada (${String(mes).padStart(2,"0")}/${ano})</div><div class="kpi-val tabular">${fmtBRL(r.receita_bruta)}</div><div class="kpi-desc">Regime ${escapeHtml(r.regime)} · UF ${escapeHtml(r.uf)}</div></div>
        <div class="kpi"><div class="kpi-label">Tributado normal (CST 01)</div><div class="kpi-val tabular">${fmtBRL(seg.vendas_tributadas_cst01 || 0)}</div><div class="kpi-desc">ICMS-ST segregado: ${fmtBRL(seg.vendas_icms_st || 0)}</div></div>
        <div class="kpi"><div class="kpi-label">Monofásico + Cesta Básica</div><div class="kpi-val tabular" style="color:var(--success);">${fmtBRL((seg.vendas_monofasicas_cst04 || 0) + (seg.vendas_aliquota_zero_cst06 || 0))}</div><div class="kpi-desc">CST 04: ${fmtBRL(seg.vendas_monofasicas_cst04 || 0)} · CST 06: ${fmtBRL(seg.vendas_aliquota_zero_cst06 || 0)}</div></div>
        <div class="kpi"><div class="kpi-label">Total imposto estimado</div><div class="kpi-val tabular" style="color:var(--danger);">${fmtBRL(r.total_imposto_mes_estimado || 0)}</div><div class="kpi-desc">CBS 0,9%: ${fmtBRL(ref26.cbs_0_9_pct_informativo || 0)} · IBS 0,1%: ${fmtBRL(ref26.ibs_0_1_pct_informativo || 0)}</div></div>
      </div>
      ${tri ? `<div class="alert-box alert-info" style="margin-bottom:12px;"><strong>Apuração Trimestral IRPJ/CSLL (${escapeHtml(tri.trimestre)} — ${escapeHtml(tri.meses)}):</strong> Receita acumulada ${fmtBRL(tri.receita_acumulada_trimestre)} · Base IRPJ 8% = ${fmtBRL(tri.base_irpj_8pct)} (excedente > R$ 60k: ${fmtBRL(tri.excedente_60k_trimestre)}) → IRPJ ${fmtBRL(tri.irpj_trimestre)} + CSLL ${fmtBRL(tri.csll_trimestre)} · Venc.: <strong>${fmtShortDate(tri.vencimento_trimestral)}</strong> ${tri.permite_quotas_3x ? "(permite 3 quotas)" : "(quota única)"}.</div>` : ""}
      <div class="table-wrap">
        <table>
          <thead><tr><th>Guia / Tributo</th><th>Vencimento (Dia Útil)</th><th class="text-right">Valor Estimado</th><th>Memória de Cálculo</th></tr></thead>
          <tbody>
            ${guias.length ? guias.map((g) => `<tr><td><strong>${escapeHtml(g.guia)}</strong></td><td class="tabular">${fmtShortDate(g.vencimento)}</td><td class="tabular text-right"><strong>${fmtBRL(g.valor)}</strong></td><td class="muted" style="font-size:11.5px;">${escapeHtml(g.como_calculado)}</td></tr>`).join("") : '<tr><td colspan="4" class="muted">Sem guias calculadas para o período.</td></tr>'}
          </tbody>
        </table>
      </div>
      <div class="muted" style="margin-top:8px;">${escapeHtml(ref26.observacao || "")}</div>
    `;
  } catch (err) {
    box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
  }
}

async function populateSimProduto100Select() {
  const sel = document.getElementById("simProd100Select");
  if (!sel) return;
  try {
    const prods = state.products && state.products.length ? state.products : await api("/produtos");
    if (!state.products || !state.products.length) state.products = prods;
    sel.innerHTML = prods.length
      ? prods.slice(0, 150).map((p) => `<option value="${p.id}">${escapeHtml(p.nome)} (NCM ${escapeHtml(p.ncm || "s/ NCM")})</option>`).join("")
      : `<option value="">Cadastre um produto primeiro</option>`;
  } catch { /* ignore */ }
}

async function runSimularProduto100() {
  const pid = Number(document.getElementById("simProd100Select")?.value || 0);
  if (!pid) return toast("Selecione um produto para simular.", "error");
  try {
    const r = await api(`/tributacao/simular-produto/${pid}`);
    document.getElementById("simProd100Result").innerHTML = `
      <div class="alert-box alert-info" style="margin-top:10px;margin-bottom:0;">
        <strong>${escapeHtml(r.produto_nome)}</strong> (NCM ${escapeHtml(r.ncm || "-")} · Grupo: ${escapeHtml(r.grupo_fiscal)} · Regime: ${escapeHtml(r.regime)})<br/>
        Em uma venda de <strong>R$ 100,00</strong>: imposto estimado = <strong>${fmtBRL(r.total_imposto_em_100)} (${r.carga_efetiva_pct}%)</strong> ·
        ICMS ${fmtBRL(r.detalhamento.icms || 0)} · PIS/COFINS ${fmtBRL((r.detalhamento.pis || 0) + (r.detalhamento.cofins || 0))} ·
        DAS/Federais ${fmtBRL(r.detalhamento.das_ou_irpj_csll || 0)} · Informativo 2026 (CBS+IBS): ${fmtBRL((r.detalhamento.cbs_2026_info || 0) + (r.detalhamento.ibs_2026_info || 0))}.
        <div class="muted" style="margin-top:4px;">${escapeHtml(r.explicacao || "")}</div>
      </div>
    `;
  } catch (err) { toast(err.message, "error"); }
}

/* ======================== 10B. CONTADOR V3: CRUZAMENTO CARTÃO/PIX × NOTAS & FECHAMENTO MENSAL ======================== */
async function loadCruzamentoFiscal() {
  const ano = Number(document.getElementById("contZipYear")?.value || new Date().getFullYear());
  const mes = Number(document.getElementById("contZipMonth")?.value || (new Date().getMonth() + 1));
  const box = document.getElementById("cruzamentoFiscalBox");
  const extBox = document.getElementById("cruzamentoExtratoExternoBox");
  if (extBox) extBox.innerHTML = "";
  if (!box) return;
  try {
    const r = await api(`/contador/cruzamento-fiscal?ano=${ano}&mes=${mes}`);
    const cls = r.status === "OK" ? "alert-success" : r.status === "CRITICO" ? "alert-danger" : "alert-warn";
    box.innerHTML = `
      <div class="alert-box ${cls}" style="margin-bottom:10px;">
        <strong>Status ${escapeHtml(r.status)} (${String(mes).padStart(2,"0")}/${ano}):</strong> Cobertura fiscal de <strong>${r.cobertura_pct}%</strong>.<br/>
        Eletrônico total (PIX ${fmtBRL(r.total_pix)} + Déb. ${fmtBRL(r.total_debito)} + Créd. ${fmtBRL(r.total_credito)}): <strong>${fmtBRL(r.total_eletronico)}</strong> ·
        Sem nota: <strong>${fmtBRL(r.eletronico_sem_nota)}</strong> (${r.qtd_vendas_sem_nota} venda(s)).
      </div>
      ${r.vendas_sem_nota.length ? `
        <div class="table-wrap" style="max-height:190px;overflow-y:auto;">
          <table>
            <thead><tr><th>Venda</th><th>Data</th><th>Formas</th><th class="text-right">Eletrônico s/ Nota</th></tr></thead>
            <tbody>
              ${r.vendas_sem_nota.map((v) => `<tr><td>#${v.sale_id}</td><td>${fmtDateTime(v.data)}</td><td>${escapeHtml(v.formas)}</td><td class="tabular text-right"><strong>${fmtBRL(v.valor_eletronico)}</strong></td></tr>`).join("")}
            </tbody>
          </table>
        </div>` : `<div class="muted">Todas as vendas em Cartão e PIX deste mês possuem NFC-e/NF-e autorizada!</div>`}
    `;
  } catch (err) {
    box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
  }
}

async function uploadExtratoCartaoPix(inputEl) {
  const file = inputEl?.files?.[0];
  if (!file) return;
  const ano = Number(document.getElementById("contZipYear")?.value || new Date().getFullYear());
  const mes = Number(document.getElementById("contZipMonth")?.value || (new Date().getMonth() + 1));
  const box = document.getElementById("cruzamentoExtratoExternoBox");
  const fd = new FormData();
  fd.append("file", file);
  try {
    const r = await api(`/contador/cruzamento-fiscal/extrato?ano=${ano}&mes=${mes}`, {
      method: "POST",
      body: fd,
    });
    const cls = r.status_conciliacao === "CONCILIADO" ? "alert-success" : "alert-danger";
    if (box) {
      box.innerHTML = `
        <div class="alert-box ${cls}">
          <strong>Conciliação Externa (${escapeHtml(r.status_conciliacao)}) — ${r.qtd_lancamentos_extrato} lançamento(s) no CSV</strong><br/>
          Extrato externo: <strong>${fmtBRL(r.total_extrato_geral)}</strong> (PIX ${fmtBRL(r.total_extrato_pix)} + Cartão ${fmtBRL(r.total_extrato_cartao)}) ·
          PDV: <strong>${fmtBRL(r.total_pdv_eletronico)}</strong> (dif. ${fmtBRL(r.diferenca_extrato_vs_pdv)}) ·
          NFC-e: <strong>${fmtBRL(r.total_nfce_autorizadas)}</strong> (dif. ${fmtBRL(r.diferenca_extrato_vs_nfce)})
          ${(r.alertas || []).map((a) => `<div style="margin-top:4px;font-size:12px;">• ${escapeHtml(a)}</div>`).join("")}
          ${(r.erros_linhas || []).length ? `<div style="margin-top:6px;font-size:11.5px;color:var(--danger);"><strong>Linhas ignoradas/inválidas:</strong> ${(r.erros_linhas || []).map((e) => escapeHtml(e)).join(" · ")}</div>` : ""}
        </div>`;
    }
    toast("Extrato externo conciliado!", "ok");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    if (inputEl) inputEl.value = "";
  }
}

async function loadFechamentoMesCard() {
  const box = document.getElementById("fechamentoMesBox");
  if (!box) return;
  const ano = Number(document.getElementById("contZipYear")?.value || new Date().getFullYear());
  const mes = Number(document.getElementById("contZipMonth")?.value || (new Date().getMonth() + 1));
  const now = new Date();
  const isCurrentOrFuture = ano > now.getFullYear() || (ano === now.getFullYear() && mes >= now.getMonth() + 1);
  try {
    const list = await api("/contador/fechamentos");
    const current = list.find((f) => f.ano === ano && f.mes === mes);
    const isClosed = Boolean(current && current.fechado);
    box.innerHTML = `
      <div class="alert-box ${isClosed ? "alert-warn" : "alert-info"}" style="margin-bottom:10px;">
        Competência <strong>${String(mes).padStart(2,"0")}/${ano}</strong>:
        <strong>${isClosed ? `🔒 FECHADA por ${escapeHtml(current.fechado_por || "contador")}` : "🔓 ABERTA para lançamentos"}</strong>
        ${isCurrentOrFuture && !isClosed ? `<div style="font-size:11.5px;margin-top:4px;">Competência ainda em andamento — o fechamento contábil só é permitido para meses já encerrados.</div>` : ""}
      </div>
      <div class="form-row">
        <div class="field"><label>Ajuste DRE do contador (R$, + ou −)</label><input id="fechAjusteVal" type="number" step="0.01" value="${current ? Number(current.ajuste_dre_valor || 0) : 0}" /></div>
        <div class="field"><label>Descrição do ajuste</label><input id="fechAjusteDesc" type="text" value="${escapeHtml(current?.ajuste_dre_descricao || "")}" placeholder="Ex.: Rateio depreciação / estorno" /></div>
      </div>
      <div class="field" style="margin-bottom:10px;">
        <label>Comentário do contador na DRE</label>
        <input id="fechComentario" type="text" value="${escapeHtml(current?.comentario_contador || "")}" placeholder="Ex.: Conferido com extratos bancários e PGDAS-D." />
      </div>
      <div class="btn-row" style="margin-bottom:10px;">
        <button type="button" class="btn btn-primary btn-sm" ${isCurrentOrFuture ? "disabled title='Só é possível fechar competências já encerradas'" : ""} onclick="submitFechamentoMes(true)">🔒 Fechar e travar mês</button>
        ${isClosed ? `<button type="button" class="btn btn-outline btn-sm" onclick="submitFechamentoMes(false)">🔓 Reabrir mês</button>` : ""}
      </div>
      ${(current?.historico || []).length ? `<div class="muted" style="font-size:11px;margin-top:6px;"><strong>Trilha desta competência:</strong> ${current.historico.slice(0, 4).map((h) => `${escapeHtml(h.acao)} por ${escapeHtml(h.usuario)} (${fmtDateTime(h.ocorrido_em)})`).join(" · ")}</div>` : ""}
      ${list.length ? `<div class="muted" style="font-size:11.5px;margin-top:4px;">Competências: ${list.slice(0, 6).map((f) => `${String(f.mes).padStart(2,"0")}/${f.ano} (${f.fechado ? "🔒" : "🔓"})`).join(" · ")}</div>` : ""}
    `;
  } catch (err) {
    box.innerHTML = `<div class="muted">${escapeHtml(err.message)}</div>`;
  }
}

async function submitFechamentoMes(fechado) {
  const ano = Number(document.getElementById("contZipYear")?.value || new Date().getFullYear());
  const mes = Number(document.getElementById("contZipMonth")?.value || (new Date().getMonth() + 1));
  try {
    await api("/contador/fechamento-mes", {
      method: "POST",
      body: JSON.stringify({
        ano,
        mes,
        fechado,
        ajuste_dre_valor: Number(document.getElementById("fechAjusteVal")?.value || 0),
        ajuste_dre_descricao: document.getElementById("fechAjusteDesc")?.value.trim() || null,
        comentario_contador: document.getElementById("fechComentario")?.value.trim() || null,
      }),
    });
    toast(fechado ? `Competência ${String(mes).padStart(2,"0")}/${ano} fechada e travada!` : `Competência ${String(mes).padStart(2,"0")}/${ano} reaberta.`, "ok");
    await loadFechamentoMesCard();
  } catch (err) { toast(err.message, "error"); }
}
