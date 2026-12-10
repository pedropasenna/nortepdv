/* NortePDV (Offline-First) — Frontend JavaScript Puro */

const THEME_STORAGE_KEY = "nortepdv_theme";
const THEMES = {
  emerald: {
    id: "emerald",
    label: "Esmeralda",
    fullLabel: "Esmeralda (Padrão · Opção 5)",
    dots: ["#003B2F", "#C8F2E4", "#F21D24"],
  },
  frost: {
    id: "frost",
    label: "Frost Lime",
    fullLabel: "Frost Lime (Opção 7)",
    dots: ["#050606", "#F5F3EF", "#C8FF00"],
  },
  cobalt: {
    id: "cobalt",
    label: "Cobalt Dark",
    fullLabel: "Cobalt Dark (Opção 1)",
    dots: ["#030407", "#1558C9", "#D4FF24"],
  },
  turquoise: {
    id: "turquoise",
    label: "Turquesa Dark",
    fullLabel: "Turquesa Dark (Opção 4)",
    dots: ["#000000", "#13C4C2", "#D4A017"],
  },
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function applyTheme(themeId, notify = false) {
  const theme = THEMES[themeId] || THEMES.emerald;
  document.documentElement.setAttribute("data-theme", theme.id);
  localStorage.setItem(THEME_STORAGE_KEY, theme.id);

  const labelEl = document.getElementById("activeThemeLabel");
  if (labelEl) labelEl.textContent = theme.label;

  const dotsEl = document.getElementById("activeThemeDots");
  if (dotsEl) {
    dotsEl.innerHTML = theme.dots
      .map((hex) => `<span class="swatch-dot" style="background:${hex}"></span>`)
      .join("");
  }

  document.querySelectorAll("[data-theme-select]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-theme-select") === theme.id);
  });

  if (notify) {
    toast(`Tema alterado para ${theme.fullLabel}`, "info");
  }
}

function initThemeSwitcher() {
  const saved = localStorage.getItem(THEME_STORAGE_KEY) || "emerald";
  applyTheme(THEMES[saved] ? saved : "emerald", false);

  const trigger = document.getElementById("themeTriggerBtn");
  const menu = document.getElementById("themeMenu");
  const switcher = document.getElementById("themeSwitcher");

  const closeMenu = () => {
    if (menu) menu.classList.remove("open");
    if (trigger) trigger.setAttribute("aria-expanded", "false");
  };

  if (trigger && menu) {
    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = !menu.classList.contains("open");
      menu.classList.toggle("open", willOpen);
      trigger.setAttribute("aria-expanded", String(willOpen));
    });
  }

  document.querySelectorAll("[data-theme-select]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const chosen = btn.getAttribute("data-theme-select");
      applyTheme(chosen, true);
      closeMenu();
    });
  });

  document.addEventListener("click", (e) => {
    if (switcher && !switcher.contains(e.target)) {
      closeMenu();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeMenu();
  });
}

const state = {
  token: localStorage.getItem("pdv_token") || null,
  user: JSON.parse(localStorage.getItem("pdv_user") || "null"),
  products: [],
  cart: [],
  payments: [{ forma: "DINHEIRO", valor: 0, parcelas: 1 }],
  cashSession: null,
  traceData: null,
};

const fmtBRL = (v) =>
  new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" }).format(Number(v || 0));

const fmtDate = (iso) => {
  if (!iso) return "-";
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString("pt-BR");
  } catch {
    return iso;
  }
};

function toast(msg, type = "info") {
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  document.getElementById("toastContainer").appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

function openModal(title, html) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = html;
  document.getElementById("modalBackdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modalBackdrop").classList.add("hidden");
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(path, { ...options, headers });
  if (resp.status === 401 && path !== "/auth/login") {
    logout();
    throw new Error("Sessão expirada. Faça login novamente.");
  }
  if (resp.status === 204) return null;
  const isJson = (resp.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const detail = typeof data === "object" && data?.detail ? data.detail : JSON.stringify(data);
    throw new Error(detail || `Erro HTTP ${resp.status}`);
  }
  return data;
}

/* ==================== AUTH ==================== */
window.quickFillLogin = function (u, p) {
  document.getElementById("loginUser").value = u;
  document.getElementById("loginPass").value = p;
};

function showLogin(show) {
  document.getElementById("loginOverlay").classList.toggle("hidden", !show);
}

function updateUserUI() {
  if (!state.user) return;
  document.getElementById("sidebarUserName").textContent = state.user.nome || state.user.username;
  document.getElementById("sidebarUserRole").textContent = `${state.user.role} (@${state.user.username})`;
}

function logout() {
  state.token = null;
  state.user = null;
  localStorage.removeItem("pdv_token");
  localStorage.removeItem("pdv_user");
  showLogin(true);
}

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errBox = document.getElementById("loginError");
  errBox.style.display = "none";
  try {
    const res = await api("/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: document.getElementById("loginUser").value.trim(),
        password: document.getElementById("loginPass").value,
      }),
    });
    state.token = res.access_token;
    state.user = res.user;
    localStorage.setItem("pdv_token", state.token);
    localStorage.setItem("pdv_user", JSON.stringify(state.user));
    updateUserUI();
    showLogin(false);
    toast(`Bem-vindo, ${state.user.nome}!`, "success");
    await bootstrapDashboard();
  } catch (err) {
    errBox.textContent = err.message;
    errBox.style.display = "block";
  }
});

document.getElementById("btnLogout").addEventListener("click", logout);

/* ==================== NAVIGATION ==================== */
const VIEW_TITLES = {
  caixa: "Frente de Caixa (Balcão)",
  produtos: "Produtos, Estoque & Kardex",
  validade: "Validade, Promoções & Descarte (FEFO)",
  financeiro: "Financeiro, DRE & Livro Caixa",
  nfe: "Importação de NF-e (XML)",
  impostos: "Motor de Impostos Próprio",
  fiscal: "Documentos Fiscais (NFC-e / NF-e)",
  auditoria: "Auditoria (AuditLog) & Backup SQLite",
  rastreabilidade: "Rastreabilidade dos 25 Pontos (v1.0)",
};

document.querySelectorAll(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const view = btn.dataset.view;
    document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    document.getElementById(`view-${view}`).classList.add("active");
    document.getElementById("pageTitle").textContent = VIEW_TITLES[view] || view;

    if (view === "caixa") { await Promise.all([loadCashSession(), loadProducts(), loadRecentSales()]); }
    if (view === "produtos") { await loadProducts(); }
    if (view === "validade") { await loadExpiryAlerts(); }
    if (view === "financeiro") { await loadFinanceActive(); }
    if (view === "nfe") { await loadImportedNfes(); }
    if (view === "fiscal") { await loadFiscalDocs(); }
    if (view === "auditoria") { await loadAuditLogs(); }
    if (view === "rastreabilidade") { await loadTraceability(); }
  });
});

document.querySelectorAll(".subtab-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const tab = btn.dataset.fin;
    document.querySelectorAll(".subtab-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    document.querySelectorAll(".subpanel").forEach((p) => p.classList.remove("active"));
    document.getElementById(`fin-${tab}`).classList.add("active");
    await loadFinanceActive();
  });
});

/* ==================== SEÇÃO 2: CAIXA & BALCÃO ==================== */
async function loadCashSession() {
  try {
    const res = await api("/caixa/sessao-atual");
    state.cashSession = res.aberta ? res.sessao : null;
    const el = document.getElementById("cashSessionSummary");
    const badge = document.getElementById("navCaixaStatus");
    if (state.cashSession) {
      el.innerHTML = `Sessão <strong>#${state.cashSession.id}</strong> ABERTA • Operador: <strong>${state.cashSession.operador}</strong> • Fundo inicial: <strong>${fmtBRL(state.cashSession.valor_inicial)}</strong> • Abertura: ${fmtDate(state.cashSession.abertura)}`;
      badge.textContent = "ABERTO";
    } else {
      el.innerHTML = `<span class="badge badge-red">CAIXA FECHADO</span> Abra o caixa para registrar vendas.`;
      badge.textContent = "FECHADO";
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

document.getElementById("btnAbrirCaixa").addEventListener("click", () => {
  openModal("Abrir Caixa", `
    <form id="modalOpenCashForm">
      <div class="field"><label>Valor Inicial / Fundo de Troco (R$)</label><input name="valor_inicial" type="number" step="0.01" min="0" value="100.00" required /></div>
      <button class="btn btn-success btn-block" type="submit">Confirmar Abertura</button>
    </form>
  `);
  document.getElementById("modalOpenCashForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/caixa/abrir", {
        method: "POST",
        body: JSON.stringify({ valor_inicial: Number(e.target.valor_inicial.value) }),
      });
      closeModal();
      toast("Caixa aberto com sucesso!", "success");
      await loadCashSession();
    } catch (err) {
      toast(err.message, "error");
    }
  };
});

document.getElementById("btnFecharCaixa").addEventListener("click", () => {
  openModal("Fechamento Cego de Caixa", `
    <div class="alert-box alert-info">Informe o valor total contado fisicamente em dinheiro na gaveta. O sistema calculará o valor esperado e a diferença automaticamente.</div>
    <form id="modalCloseCashForm">
      <div class="field"><label>Valor Contado em Dinheiro (R$)</label><input name="valor_contado" type="number" step="0.01" min="0" required /></div>
      <button class="btn btn-danger btn-block" type="submit">Fechar Caixa Agora</button>
    </form>
  `);
  document.getElementById("modalCloseCashForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const res = await api("/caixa/fechar", {
        method: "POST",
        body: JSON.stringify({ valor_contado: Number(e.target.valor_contado.value) }),
      });
      const diffClass = Math.abs(res.diferenca) < 0.01 ? "alert-success" : "alert-warn";
      openModal("Resumo do Fechamento Cego", `
        <div class="alert-box ${diffClass}">
          <strong>Diferença apurada: ${fmtBRL(res.diferenca)}</strong>
        </div>
        <table>
          <tr><th>Valor Inicial</th><td class="tabular">${fmtBRL(res.valor_inicial)}</td></tr>
          <tr><th>Vendas em Dinheiro (Líquido)</th><td class="tabular">${fmtBRL(res.vendas_dinheiro)}</td></tr>
          <tr><th>Suprimentos</th><td class="tabular">${fmtBRL(res.total_suprimentos)}</td></tr>
          <tr><th>Sangrias</th><td class="tabular">-${fmtBRL(res.total_sangrias)}</td></tr>
          <tr><th>Valor Esperado</th><td class="tabular"><strong>${fmtBRL(res.valor_esperado)}</strong></td></tr>
          <tr><th>Valor Contado</th><td class="tabular"><strong>${fmtBRL(res.valor_contado)}</strong></td></tr>
          <tr><th>Total de Vendas (${res.quantidade_vendas})</th><td class="tabular">${fmtBRL(res.total_vendas)}</td></tr>
        </table>
      `);
      toast("Caixa fechado e auditado!", "success");
      await loadCashSession();
    } catch (err) {
      toast(err.message, "error");
    }
  };
});

function openCashMovementModal(tipo) {
  const isSangria = tipo === "sangria";
  openModal(isSangria ? "Registrar Sangria" : "Registrar Suprimento", `
    <form id="cashMovForm">
      <div class="field"><label>Valor (R$)</label><input name="valor" type="number" step="0.01" min="0.01" required /></div>
      <div class="field"><label>Motivo (obrigatório)</label><input name="motivo" minlength="3" required placeholder="${isSangria ? 'Retirada para cofre' : 'Reforço de troco'}" /></div>
      ${isSangria ? `
      <div class="form-grid">
        <div class="field"><label>Gerente (se operador)</label><input name="manager_username" placeholder="gerente" /></div>
        <div class="field"><label>Senha Gerente</label><input name="manager_password" type="password" /></div>
      </div>` : ""}
      <button class="btn ${isSangria ? "btn-warning" : "btn-success"} btn-block" type="submit">Confirmar</button>
    </form>
  `);
  document.getElementById("cashMovForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const payload = {
        valor: Number(e.target.valor.value),
        motivo: e.target.motivo.value.trim(),
      };
      if (isSangria && e.target.manager_username?.value) {
        payload.manager_username = e.target.manager_username.value.trim();
        payload.manager_password = e.target.manager_password.value;
      }
      await api(`/${tipo}`, { method: "POST", body: JSON.stringify(payload) });
      closeModal();
      toast(`${isSangria ? "Sangria" : "Suprimento"} registrado!`, "success");
    } catch (err) {
      toast(err.message, "error");
    }
  };
}

document.getElementById("btnSangria").addEventListener("click", () => openCashMovementModal("sangria"));
document.getElementById("btnSuprimento").addEventListener("click", () => openCashMovementModal("suprimento"));

document.getElementById("btnRelatorioDia").addEventListener("click", async () => {
  try {
    const r = await api("/caixa/relatorio-dia");
    const formasRows = r.por_forma_pagamento.length
      ? r.por_forma_pagamento.map((f) => `<tr><td>${f.forma}</td><td>${f.quantidade}</td><td class="tabular">${fmtBRL(f.total)}</td></tr>`).join("")
      : `<tr><td colspan="3" class="muted">Sem vendas concluídas hoje.</td></tr>`;
    openModal(`Relatório do Dia (${r.data})`, `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Total Vendas (${r.quantidade_vendas})</div><div class="kpi-value success tabular">${fmtBRL(r.total_vendas)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Ticket Médio</div><div class="kpi-value primary tabular">${fmtBRL(r.ticket_medio)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Sangrias / Suprimentos</div><div class="kpi-value tabular">${fmtBRL(r.total_sangrias)} / ${fmtBRL(r.total_suprimentos)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Canceladas (${r.vendas_canceladas})</div><div class="kpi-value danger tabular">${fmtBRL(r.total_cancelado)}</div></div>
      </div>
      <h4 style="margin-bottom:8px;">Agrupado por Forma de Pagamento</h4>
      <table><thead><tr><th>Forma</th><th>Qtd</th><th>Total</th></tr></thead><tbody>${formasRows}</tbody></table>
    `);
  } catch (err) {
    toast(err.message, "error");
  }
});

// Consulta de preço sem iniciar venda
document.getElementById("btnPriceLookup").addEventListener("click", async () => {
  const q = document.getElementById("priceLookupInput").value.trim();
  if (!q) return;
  try {
    const items = await api(`/caixa/consulta-preco?q=${encodeURIComponent(q)}`);
    const box = document.getElementById("priceLookupResult");
    if (!items.length) {
      box.innerHTML = `<div class="muted">Nenhum produto encontrado para "${escapeHtml(q)}".</div>`;
      return;
    }
    box.innerHTML = `<table><thead><tr><th>Produto</th><th>EAN</th><th>Preço Normal</th><th>Preço Efetivo</th><th>Estoque</th></tr></thead><tbody>
      ${items.map((p) => `<tr>
        <td><strong>${escapeHtml(p.nome)}</strong> ${p.promocao_ativa ? '<span class="badge badge-amber">PROMOÇÃO</span>' : ""}</td>
        <td>${escapeHtml(p.ean || p.codigo_interno || "-")}</td>
        <td class="tabular">${fmtBRL(p.preco_venda)}</td>
        <td class="tabular"><strong>${fmtBRL(p.preco_efetivo)}</strong></td>
        <td class="tabular">${p.estoque_atual} ${escapeHtml(p.unidade)}</td>
      </tr>`).join("")}
    </tbody></table>`;
  } catch (err) {
    toast(err.message, "error");
  }
});

// Catálogo e Carrinho
function renderPosCatalog() {
  const filter = (document.getElementById("posSearch").value || "").toLowerCase();
  const container = document.getElementById("posCatalog");
  const list = state.products.filter(
    (p) =>
      p.nome.toLowerCase().includes(filter) ||
      (p.ean || "").toLowerCase().includes(filter) ||
      (p.codigo_interno || "").toLowerCase().includes(filter)
  );
  if (!list.length) {
    container.innerHTML = `<div class="muted">Nenhum produto cadastrado. Cadastre na aba "Produtos & Kardex" ou importe uma NF-e XML.</div>`;
    return;
  }
  container.innerHTML = list
    .map(
      (p) => `
    <div class="pos-item-card" onclick="addToCart(${p.id})">
      <div class="pos-item-name">${p.nome}</div>
      <div class="pos-item-price tabular">${fmtBRL(p.preco_efetivo || p.preco_venda)}</div>
      <div class="pos-item-meta">
        Est: ${p.estoque_atual} ${p.unidade}
        ${p.preco_promocional ? ' • <span class="badge badge-amber">PROMO</span>' : ""}
      </div>
    </div>`
    )
    .join("");
}

document.getElementById("posSearch").addEventListener("input", renderPosCatalog);

window.addToCart = function (productId) {
  const prod = state.products.find((p) => p.id === productId);
  if (!prod) return;
  const existing = state.cart.find((c) => c.produto_id === productId);
  if (existing) {
    existing.quantidade += 1;
  } else {
    state.cart.push({
      produto_id: prod.id,
      nome: prod.nome,
      quantidade: 1,
      preco_unitario: prod.preco_efetivo || prod.preco_venda,
      desconto_item: 0,
    });
  }
  renderCart();
};

function calcCartTotals() {
  const subtotal = state.cart.reduce(
    (acc, it) => acc + Math.max(0, it.preco_unitario * it.quantidade - (it.desconto_item || 0)),
    0
  );
  const discPct = Math.min(100, Math.max(0, Number(document.getElementById("cartDiscountPct").value || 0)));
  const total = Math.round(subtotal * (1 - discPct / 100) * 100) / 100;
  return { subtotal: Math.round(subtotal * 100) / 100, discPct, total };
}

function renderCart() {
  const body = document.getElementById("cartBody");
  if (!state.cart.length) {
    body.innerHTML = `<tr><td colspan="6" class="muted">Adicione produtos clicando no catálogo.</td></tr>`;
  } else {
    body.innerHTML = state.cart
      .map((it, idx) => {
        const sub = Math.max(0, it.preco_unitario * it.quantidade - it.desconto_item);
        return `<tr>
          <td><strong>${it.nome}</strong></td>
          <td><input type="number" step="0.5" min="0.1" value="${it.quantidade}" style="width:65px;" onchange="updateCartItem(${idx},'quantidade',this.value)" /></td>
          <td class="tabular">${fmtBRL(it.preco_unitario)}</td>
          <td><input type="number" step="0.5" min="0" value="${it.desconto_item}" style="width:68px;" onchange="updateCartItem(${idx},'desconto_item',this.value)" /></td>
          <td class="tabular"><strong>${fmtBRL(sub)}</strong></td>
          <td><button class="btn btn-danger btn-sm" onclick="removeCartItem(${idx})">x</button></td>
        </tr>`;
      })
      .join("");
  }
  const { subtotal, total } = calcCartTotals();
  document.getElementById("cartSubtotalLine").textContent = `Subtotal: ${fmtBRL(subtotal)}`;
  document.getElementById("cartTotalValue").textContent = fmtBRL(total);
  if (state.payments.length === 1) {
    state.payments[0].valor = total;
  }
  renderPaymentRows();
}

window.updateCartItem = function (idx, field, val) {
  state.cart[idx][field] = Math.max(0, Number(val || 0));
  renderCart();
};

window.removeCartItem = function (idx) {
  state.cart.splice(idx, 1);
  renderCart();
};

document.getElementById("cartDiscountPct").addEventListener("input", renderCart);
document.getElementById("btnLimparCarrinho").addEventListener("click", () => {
  state.cart = [];
  document.getElementById("cartDiscountPct").value = 0;
  state.payments = [{ forma: "DINHEIRO", valor: 0, parcelas: 1 }];
  renderCart();
});

function renderPaymentRows() {
  const container = document.getElementById("paymentRows");
  container.innerHTML = state.payments
    .map(
      (p, idx) => `
    <div class="payment-row">
      <select onchange="updatePayRow(${idx},'forma',this.value)">
        ${["DINHEIRO", "PIX", "DEBITO", "CREDITO", "VALE"].map((f) => `<option value="${f}" ${p.forma === f ? "selected" : ""}>${f}</option>`).join("")}
      </select>
      <input type="number" step="0.01" min="0" value="${Number(p.valor || 0).toFixed(2)}" onchange="updatePayRow(${idx},'valor',this.value)" />
      <input type="number" min="1" max="12" value="${p.parcelas || 1}" title="Parcelas" onchange="updatePayRow(${idx},'parcelas',this.value)" />
      <button class="btn btn-outline btn-sm" onclick="removePayRow(${idx})" ${state.payments.length === 1 ? "disabled" : ""}>-</button>
    </div>`
    )
    .join("");
  const { total } = calcCartTotals();
  const paid = state.payments.reduce((a, p) => a + Number(p.valor || 0), 0);
  const diff = Math.round((paid - total) * 100) / 100;
  document.getElementById("paymentStatusLine").textContent =
    diff >= 0
      ? `Recebido: ${fmtBRL(paid)} | Troco: ${fmtBRL(diff)}`
      : `Recebido: ${fmtBRL(paid)} | Falta: ${fmtBRL(Math.abs(diff))}`;
}

window.updatePayRow = function (idx, field, val) {
  state.payments[idx][field] = field === "forma" ? val : Number(val || 0);
  renderPaymentRows();
};

window.removePayRow = function (idx) {
  if (state.payments.length <= 1) return;
  state.payments.splice(idx, 1);
  renderPaymentRows();
};

document.getElementById("btnAddPaymentRow").addEventListener("click", () => {
  const { total } = calcCartTotals();
  const paid = state.payments.reduce((a, p) => a + Number(p.valor || 0), 0);
  state.payments.push({ forma: "PIX", valor: Math.max(0, Math.round((total - paid) * 100) / 100), parcelas: 1 });
  renderPaymentRows();
});

document.getElementById("btnFinalizarVenda").addEventListener("click", async () => {
  if (!state.cart.length) {
    toast("Adicione ao menos um item ao carrinho.", "warn");
    return;
  }
  const { discPct } = calcCartTotals();
  const payload = {
    itens: state.cart.map((c) => ({
      produto_id: c.produto_id,
      quantidade: c.quantidade,
      preco_unitario: c.preco_unitario,
      desconto_item: c.desconto_item,
    })),
    desconto_geral_pct: discPct,
    pagamentos: state.payments.filter((p) => Number(p.valor) > 0),
  };
  const mUser = document.getElementById("cartManagerUser").value.trim();
  const mPass = document.getElementById("cartManagerPass").value;
  if (mUser && mPass) {
    payload.manager_username = mUser;
    payload.manager_password = mPass;
  }
  try {
    const sale = await api("/venda", { method: "POST", body: JSON.stringify(payload) });
    toast(`Venda #${sale.id} concluída! Total: ${fmtBRL(sale.total)}${sale.troco > 0 ? ` | Troco: ${fmtBRL(sale.troco)}` : ""}`, "success");
    state.cart = [];
    document.getElementById("cartDiscountPct").value = 0;
    state.payments = [{ forma: "DINHEIRO", valor: 0, parcelas: 1 }];
    renderCart();
    await Promise.all([loadProducts(), loadRecentSales(), loadExpiryAlerts()]);
  } catch (err) {
    toast(err.message, "error");
  }
});

async function loadRecentSales() {
  try {
    const sales = await api("/vendas?limit=25");
    const body = document.getElementById("recentSalesBody");
    if (!sales.length) {
      body.innerHTML = `<tr><td colspan="7" class="muted">Nenhuma venda registrada ainda.</td></tr>`;
      return;
    }
    body.innerHTML = sales
      .map((s) => {
        const badge = s.status === "CONCLUIDA" ? "badge-green" : "badge-red";
        const formas = s.pagamentos.map((p) => `${p.forma}${p.parcelas > 1 ? ` ${p.parcelas}x` : ""} (${fmtBRL(p.valor)})`).join(", ");
        const itensTxt = s.itens.map((i) => `${i.quantidade}x ${i.produto_nome || "#" + i.produto_id}${i.cancelado ? " [CANC]" : ""}`).join("; ");
        return `<tr>
          <td>#${s.id}</td>
          <td>${fmtDate(s.data)}</td>
          <td>${itensTxt}</td>
          <td>${formas}</td>
          <td class="tabular"><strong>${fmtBRL(s.total)}</strong></td>
          <td><span class="badge ${badge}">${s.status}</span></td>
          <td class="btn-row">
            ${s.status === "CONCLUIDA" ? `
              <button class="btn btn-outline btn-sm" onclick="quickEmitNfce(${s.id})">NFC-e</button>
              <button class="btn btn-danger btn-sm" onclick="openCancelSaleModal(${s.id})">Cancelar</button>
            ` : `<span class="muted">${s.motivo_cancelamento || ""}</span>`}
          </td>
        </tr>`;
      })
      .join("");
  } catch (err) {
    toast(err.message, "error");
  }
}

window.openCancelSaleModal = function (saleId) {
  openModal(`Cancelar Venda #${saleId}`, `
    <form id="cancelSaleForm">
      <div class="field"><label>Motivo do Cancelamento (obrigatório)</label><input name="motivo" minlength="3" required /></div>
      <div class="form-grid">
        <div class="field"><label>Gerente (se operador)</label><input name="manager_username" placeholder="gerente" /></div>
        <div class="field"><label>Senha Gerente</label><input name="manager_password" type="password" /></div>
      </div>
      <button class="btn btn-danger btn-block" type="submit">Confirmar Cancelamento e Estorno</button>
    </form>
  `);
  document.getElementById("cancelSaleForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const payload = { motivo: e.target.motivo.value.trim() };
      if (e.target.manager_username.value) {
        payload.manager_username = e.target.manager_username.value.trim();
        payload.manager_password = e.target.manager_password.value;
      }
      await api(`/venda/${saleId}/cancelar`, { method: "POST", body: JSON.stringify(payload) });
      closeModal();
      toast(`Venda #${saleId} cancelada e estoque estornado.`, "success");
      await Promise.all([loadRecentSales(), loadProducts()]);
    } catch (err) {
      toast(err.message, "error");
    }
  };
};

window.quickEmitNfce = async function (saleId) {
  try {
    const doc = await api("/fiscal/emitir", {
      method: "POST",
      body: JSON.stringify({ sale_id: saleId, modelo: "65" }),
    });
    toast(`NFC-e #${doc.numero} autorizada (${doc.modo})! Veja na aba Fiscal.`, "success");
  } catch (err) {
    toast(err.message, "error");
  }
};

/* ==================== SEÇÃO 3: PRODUTOS & KARDEX ==================== */
async function loadProducts() {
  try {
    const q = (document.getElementById("prodSearch")?.value || "").trim();
    const [products, lowStock] = await Promise.all([
      api(`/produtos${q ? `?q=${encodeURIComponent(q)}` : ""}`),
      api("/produtos/estoque-baixo"),
    ]);
    state.products = products;
    document.getElementById("navLowStock").textContent = lowStock.length;

    const banner = document.getElementById("lowStockBanner");
    if (lowStock.length) {
      banner.style.display = "block";
      banner.innerHTML = `<strong>Alerta de Estoque Mínimo (${lowStock.length}):</strong> ` +
        lowStock.map((p) => `${p.nome} (${p.estoque_atual}/${p.estoque_minimo})`).join(" • ");
    } else {
      banner.style.display = "none";
    }

    const body = document.getElementById("productsBody");
    if (!products.length) {
      body.innerHTML = `<tr><td colspan="9" class="muted">Nenhum produto cadastrado.</td></tr>`;
    } else {
      body.innerHTML = products
        .map(
          (p) => `<tr>
          <td>#${p.id}</td>
          <td><strong>${p.nome}</strong><div class="muted">${p.categoria} • ${p.batches.length} lote(s)</div></td>
          <td>${p.ean || "-"}<div class="muted">${p.codigo_interno || ""}</div></td>
          <td><span class="badge ${p.tipo_produto === "PREPARO" ? "badge-amber" : "badge-blue"}">${p.tipo_produto}</span></td>
          <td><span class="badge ${p.status === "ATIVO" ? "badge-green" : "badge-amber"}">${p.status}</span></td>
          <td class="tabular">${p.custo_atual !== null ? fmtBRL(p.custo_atual) : '<span class="muted">Restrito</span>'}</td>
          <td class="tabular"><strong>${fmtBRL(p.preco_efetivo)}</strong>${p.preco_promocional ? `<div class="muted"><s>${fmtBRL(p.preco_venda)}</s></div>` : ""}</td>
          <td class="tabular"><strong>${p.estoque_atual}</strong> ${p.unidade}<div class="muted">Min: ${p.estoque_minimo}</div></td>
          <td class="btn-row">
            <button class="btn btn-outline btn-sm" onclick="openBatchModal(${p.id}, '${p.nome.replace(/'/g, "")}')">+ Lote</button>
            <button class="btn btn-outline btn-sm" onclick="openAdjustModal(${p.id}, '${p.nome.replace(/'/g, "")}')">Ajuste</button>
            <button class="btn btn-primary btn-sm" onclick="openKardexModal(${p.id})">Kardex</button>
          </td>
        </tr>`
        )
        .join("");
    }
    renderPosCatalog();
  } catch (err) {
    toast(err.message, "error");
  }
}

document.getElementById("prodSearch").addEventListener("input", () => loadProducts());

document.getElementById("btnNovoProduto").addEventListener("click", () => {
  openModal("Cadastrar Novo Produto", `
    <form id="newProdForm" class="form-grid">
      <div class="field" style="grid-column:1/-1;"><label>Nome</label><input name="nome" required /></div>
      <div class="field"><label>EAN</label><input name="ean" /></div>
      <div class="field"><label>Código Interno</label><input name="codigo_interno" /></div>
      <div class="field"><label>NCM</label><input name="ncm" placeholder="21069090" /></div>
      <div class="field"><label>Categoria</label><input name="categoria" value="Mercearia" /></div>
      <div class="field"><label>Custo Atual (R$)</label><input name="custo_atual" type="number" step="0.01" value="5.00" required /></div>
      <div class="field"><label>Preço de Venda (R$)</label><input name="preco_venda" type="number" step="0.01" value="10.00" required /></div>
      <div class="field"><label>Fator Piso Promo</label><input name="fator_piso" type="number" step="0.05" value="0.7" /></div>
      <div class="field"><label>Unidade</label><input name="unidade" value="UN" /></div>
      <div class="field"><label>Estoque Inicial</label><input name="estoque_atual" type="number" step="0.01" value="10" /></div>
      <div class="field"><label>Estoque Mínimo</label><input name="estoque_minimo" type="number" step="0.01" value="3" /></div>
      <div class="field">
        <label>Tipo Produto (Validade)</label>
        <select name="tipo_produto">
          <option value="CONSUMO_IMEDIATO">CONSUMO_IMEDIATO (Promo <= 1d)</option>
          <option value="PREPARO">PREPARO (Descarte <= 5d)</option>
        </select>
      </div>
      <div class="field"><label>Validade Lote Inicial (opc.)</label><input name="data_validade_inicial" type="date" /></div>
      <div class="field" style="grid-column:1/-1;"><button class="btn btn-primary btn-block" type="submit">Salvar Produto</button></div>
    </form>
  `);
  document.getElementById("newProdForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const payload = {
      nome: f.nome.value.trim(),
      ean: f.ean.value.trim() || null,
      codigo_interno: f.codigo_interno.value.trim() || null,
      ncm: f.ncm.value.trim() || null,
      categoria: f.categoria.value.trim() || "Geral",
      custo_atual: Number(f.custo_atual.value),
      preco_venda: Number(f.preco_venda.value),
      fator_piso: Number(f.fator_piso.value || 0.7),
      unidade: f.unidade.value.trim() || "UN",
      estoque_atual: Number(f.estoque_atual.value || 0),
      estoque_minimo: Number(f.estoque_minimo.value || 0),
      tipo_produto: f.tipo_produto.value,
      data_validade_inicial: f.data_validade_inicial.value || null,
    };
    try {
      await api("/produtos", { method: "POST", body: JSON.stringify(payload) });
      closeModal();
      toast("Produto cadastrado!", "success");
      await loadProducts();
    } catch (err) {
      toast(err.message, "error");
    }
  };
});

window.openBatchModal = function (prodId, nome) {
  openModal(`Novo Lote — ${nome}`, `
    <form id="newBatchForm">
      <div class="field"><label>Código do Lote</label><input name="codigo_lote" required placeholder="LOTE-2026-A" /></div>
      <div class="field"><label>Quantidade</label><input name="quantidade" type="number" step="0.01" min="0.01" required /></div>
      <div class="field"><label>Data de Validade</label><input name="data_validade" type="date" required /></div>
      <div class="field"><label>Custo Unitário (R$)</label><input name="custo_unitario" type="number" step="0.01" min="0" required /></div>
      <button class="btn btn-primary btn-block" type="submit">Adicionar Lote</button>
    </form>
  `);
  document.getElementById("newBatchForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      await api(`/produtos/${prodId}/lotes`, {
        method: "POST",
        body: JSON.stringify({
          codigo_lote: f.codigo_lote.value.trim(),
          quantidade: Number(f.quantidade.value),
          data_validade: f.data_validade.value,
          custo_unitario: Number(f.custo_unitario.value),
        }),
      });
      closeModal();
      toast("Lote adicionado e custo médio atualizado!", "success");
      await Promise.all([loadProducts(), loadExpiryAlerts()]);
    } catch (err) {
      toast(err.message, "error");
    }
  };
};

window.openAdjustModal = function (prodId, nome) {
  openModal(`Ajuste Manual de Estoque — ${nome}`, `
    <form id="adjustForm">
      <div class="field"><label>Quantidade (+ entrada ou - saída)</label><input name="quantidade" type="number" step="0.01" required /></div>
      <div class="field"><label>Motivo (obrigatório)</label><input name="motivo" minlength="3" required placeholder="Inventário rotativo / avaria" /></div>
      <div class="form-grid">
        <div class="field"><label>Gerente (se operador)</label><input name="manager_username" placeholder="gerente" /></div>
        <div class="field"><label>Senha Gerente</label><input name="manager_password" type="password" /></div>
      </div>
      <button class="btn btn-warning btn-block" type="submit">Aplicar Ajuste Auditado</button>
    </form>
  `);
  document.getElementById("adjustForm").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    const payload = { quantidade: Number(f.quantidade.value), motivo: f.motivo.value.trim() };
    if (f.manager_username.value) {
      payload.manager_username = f.manager_username.value.trim();
      payload.manager_password = f.manager_password.value;
    }
    try {
      await api(`/produtos/${prodId}/ajuste`, { method: "POST", body: JSON.stringify(payload) });
      closeModal();
      toast("Ajuste aplicado e registrado no AuditLog!", "success");
      await loadProducts();
    } catch (err) {
      toast(err.message, "error");
    }
  };
};

window.openKardexModal = async function (prodId) {
  try {
    const k = await api(`/produtos/${prodId}/kardex`);
    const rows = k.movimentacoes.length
      ? k.movimentacoes
          .map(
            (m) => `<tr>
          <td>${fmtDate(m.data)}</td>
          <td><span class="badge badge-blue">${m.tipo}</span></td>
          <td class="tabular">${m.delta > 0 ? "+" : ""}${m.delta}</td>
          <td class="tabular">${fmtBRL(m.custo_unitario)}</td>
          <td class="tabular"><strong>${m.saldo_acumulado}</strong></td>
          <td>${m.motivo || "-"}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">Sem movimentações registradas.</td></tr>`;
    openModal(`Kardex — ${k.produto_nome} (Saldo: ${k.estoque_atual})`, `
      <div class="table-wrap">
        <table><thead><tr><th>Data</th><th>Tipo</th><th>Delta</th><th>Custo</th><th>Saldo</th><th>Motivo</th></tr></thead><tbody>${rows}</tbody></table>
      </div>
    `);
  } catch (err) {
    toast(err.message, "error");
  }
};

/* ==================== SEÇÃO 4: VALIDADE & FEFO ==================== */
async function loadExpiryAlerts() {
  try {
    const alerts = await api("/validade/alertas");
    document.getElementById("navExpiryAlerts").textContent = alerts.length;
    const body = document.getElementById("expiryAlertsBody");
    if (!alerts.length) {
      body.innerHTML = `<tr><td colspan="9" class="muted">Nenhum lote em alerta de promoção ou descarte.</td></tr>`;
      return;
    }
    body.innerHTML = alerts
      .map((a) => {
        const isPromo = a.acao_sugerida === "PROMOCAO";
        return `<tr>
          <td><strong>${a.codigo_lote}</strong></td>
          <td>${a.produto_nome}</td>
          <td><span class="badge ${a.tipo_produto === "PREPARO" ? "badge-amber" : "badge-blue"}">${a.tipo_produto}</span></td>
          <td class="tabular">${a.quantidade}</td>
          <td>${a.data_validade}</td>
          <td class="tabular">${a.dias_restantes}d</td>
          <td><span class="badge ${isPromo ? "badge-amber" : "badge-red"}">${a.status}</span></td>
          <td class="tabular">${a.preco_promocional ? fmtBRL(a.preco_promocional) : "-"}</td>
          <td>
            ${
              isPromo
                ? `<span class="badge badge-amber">PROMOÇÃO ATIVA</span>`
                : `<button class="btn btn-danger btn-sm" onclick="discardBatch(${a.batch_id})">Confirmar Descarte</button>`
            }
          </td>
        </tr>`;
      })
      .join("");
  } catch (err) {
    toast(err.message, "error");
  }
}

document.getElementById("btnVerificarValidade").addEventListener("click", async () => {
  try {
    const res = await api("/validade/verificar", { method: "POST" });
    document.getElementById("expirySummaryBox").innerHTML = `
      <div class="alert-box alert-success">
        Verificação executada (${res.data_referencia}): <strong>${res.promocoes_ativadas}</strong> promoções ativadas,
        <strong>${res.promocoes_encerradas}</strong> encerradas, <strong>${res.marcados_descarte}</strong> marcados para descarte,
        <strong>${res.esgotados}</strong> esgotados.
      </div>`;
    await Promise.all([loadExpiryAlerts(), loadProducts()]);
  } catch (err) {
    toast(err.message, "error");
  }
});

window.discardBatch = async function (batchId) {
  try {
    const res = await api(`/validade/lotes/${batchId}/descartar`, {
      method: "POST",
      body: JSON.stringify({ motivo: "Descarte confirmado via painel de validade" }),
    });
    toast(`Lote ${res.codigo_lote} descartado (PERDA: ${fmtBRL(res.valor_perda)}).`, "warn");
    await Promise.all([loadExpiryAlerts(), loadProducts()]);
  } catch (err) {
    toast(err.message, "error");
  }
};

/* ==================== SEÇÃO 5: FINANCEIRO & DRE ==================== */
async function loadFinanceActive() {
  const active = document.querySelector(".subtab-btn.active")?.dataset.fin || "dre";
  if (active === "dre") await loadDre();
  if (active === "livro") await loadLivroCaixa();
  if (active === "fornecedores") await loadSuppliers();
  if (active === "despesas") await loadExpenses();
  if (active === "pagar") await loadPayables();
}

async function loadDre() {
  const ano = document.getElementById("dreAno").value;
  const mes = document.getElementById("dreMes").value;
  try {
    const d = await api(`/financeiro/dre?ano=${ano}&mes=${mes}`);
    document.getElementById("dreKpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Receita Total (${d.quantidade_vendas} vendas)</div><div class="kpi-value primary tabular">${fmtBRL(d.receita_total)}</div></div>
      <div class="kpi-card"><div class="kpi-label">CMV</div><div class="kpi-value tabular">${fmtBRL(d.cmv)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Lucro Bruto (${d.margem_bruta_pct}%)</div><div class="kpi-value success tabular">${fmtBRL(d.lucro_bruto)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Despesas Operacionais</div><div class="kpi-value warning tabular">${fmtBRL(d.despesas_total)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Impostos Estimados</div><div class="kpi-value tabular">${fmtBRL(d.impostos)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Lucro Líquido (${d.margem_liquida_pct}%)</div><div class="kpi-value ${d.lucro_liquido >= 0 ? "success" : "danger"} tabular">${fmtBRL(d.lucro_liquido)}</div></div>
    `;
    const cats = Object.entries(d.despesas_por_categoria || {});
    document.getElementById("dreCategories").innerHTML = cats.length
      ? `<table><thead><tr><th>Categoria de Despesa</th><th>Total</th></tr></thead><tbody>
          ${cats.map(([k, v]) => `<tr><td>${k}</td><td class="tabular">${fmtBRL(v)}</td></tr>`).join("")}
         </tbody></table>`
      : `<div class="muted">Sem despesas registradas no mês ${mes}/${ano}.</div>`;
  } catch (err) {
    toast(err.message, "error");
  }
}

document.getElementById("btnLoadDre").addEventListener("click", loadDre);

async function loadLivroCaixa() {
  const ini = document.getElementById("lcInicio").value;
  const fim = document.getElementById("lcFim").value;
  const qs = new URLSearchParams();
  if (ini) qs.set("data_inicio", ini);
  if (fim) qs.set("data_fim", fim);
  try {
    const r = await api(`/financeiro/livro-caixa?${qs.toString()}`);
    document.getElementById("livroKpis").innerHTML = `
      <div class="kpi-card"><div class="kpi-label">Entradas</div><div class="kpi-value success tabular">${fmtBRL(r.total_entradas)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Saídas</div><div class="kpi-value danger tabular">${fmtBRL(r.total_saidas)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Saldo do Período</div><div class="kpi-value primary tabular">${fmtBRL(r.saldo_final)}</div></div>
    `;
    document.getElementById("livroBody").innerHTML = r.lancamentos.length
      ? r.lancamentos.map((l) => `<tr>
          <td>${fmtDate(l.data)}</td>
          <td><span class="badge ${l.tipo === "ENTRADA" ? "badge-green" : "badge-red"}">${l.tipo}</span></td>
          <td>${l.origem}</td>
          <td>${l.descricao}</td>
          <td class="tabular">${fmtBRL(l.valor)}</td>
          <td class="tabular"><strong>${fmtBRL(l.saldo_acumulado)}</strong></td>
        </tr>`).join("")
      : `<tr><td colspan="6" class="muted">Sem lançamentos no período.</td></tr>`;
  } catch (err) {
    toast(err.message, "error");
  }
}

document.getElementById("btnLoadLivro").addEventListener("click", loadLivroCaixa);

async function loadSuppliers() {
  const rows = await api("/financeiro/fornecedores");
  document.getElementById("suppliersBody").innerHTML = rows.length
    ? rows.map((s) => `<tr><td>#${s.id}</td><td>${s.cnpj}</td><td><strong>${s.nome}</strong></td><td>${s.contato || "-"}</td><td>${s.prazo_pagamento}d</td></tr>`).join("")
    : `<tr><td colspan="5" class="muted">Nenhum fornecedor cadastrado.</td></tr>`;
}

document.getElementById("supplierForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/financeiro/fornecedores", {
      method: "POST",
      body: JSON.stringify({
        cnpj: f.cnpj.value.trim(),
        nome: f.nome.value.trim(),
        contato: f.contato.value.trim() || null,
        prazo_pagamento: Number(f.prazo_pagamento.value || 30),
      }),
    });
    f.reset();
    toast("Fornecedor cadastrado!", "success");
    await loadSuppliers();
  } catch (err) {
    toast(err.message, "error");
  }
});

async function loadExpenses() {
  const rows = await api("/financeiro/despesas");
  document.getElementById("expensesBody").innerHTML = rows.length
    ? rows.map((d) => `<tr><td>#${d.id}</td><td>${d.descricao}</td><td>${d.categoria}</td><td class="tabular">${fmtBRL(d.valor)}</td><td>${d.data_vencimento}</td><td>${d.data_pagamento || "-"}</td></tr>`).join("")
    : `<tr><td colspan="6" class="muted">Nenhuma despesa cadastrada.</td></tr>`;
}

document.getElementById("expenseForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/financeiro/despesas", {
      method: "POST",
      body: JSON.stringify({
        descricao: f.descricao.value.trim(),
        categoria: f.categoria.value.trim(),
        valor: Number(f.valor.value),
        data_vencimento: f.data_vencimento.value,
        recorrente: f.recorrente.value === "true",
      }),
    });
    f.reset();
    toast("Despesa lançada (e conta a pagar gerada)!", "success");
    await loadExpenses();
  } catch (err) {
    toast(err.message, "error");
  }
});

async function loadPayables() {
  const rows = await api("/financeiro/contas-pagar");
  document.getElementById("payablesBody").innerHTML = rows.length
    ? rows.map((p) => {
        const badge = p.status === "PAGO" ? "badge-green" : p.status === "VENCIDO" ? "badge-red" : "badge-amber";
        return `<tr>
          <td>#${p.id}</td>
          <td>${p.numero_documento}</td>
          <td class="tabular">${fmtBRL(p.valor_original)}</td>
          <td class="tabular">${fmtBRL(p.valor_pago)}</td>
          <td>${p.data_vencimento}</td>
          <td><span class="badge ${badge}">${p.status}</span></td>
          <td>${p.status !== "PAGO" ? `<button class="btn btn-success btn-sm" onclick="payPayable(${p.id})">Baixar</button>` : "-"}</td>
        </tr>`;
      }).join("")
    : `<tr><td colspan="7" class="muted">Nenhuma conta a pagar.</td></tr>`;
}

window.payPayable = async function (id) {
  try {
    await api(`/financeiro/contas-pagar/${id}/baixar`, { method: "POST", body: JSON.stringify({}) });
    toast(`Conta #${id} quitada!`, "success");
    await loadPayables();
  } catch (err) {
    toast(err.message, "error");
  }
};

/* ==================== SEÇÃO 6: NF-E XML ==================== */
document.getElementById("btnSampleNfe").addEventListener("click", () => {
  const randKey = "352612" + String(Date.now()).padEnd(38, "7").slice(0, 38);
  const nextMonth = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10);
  const valDate = new Date(Date.now() + 20 * 86400000).toISOString().slice(0, 10);
  document.getElementById("nfeXmlText").value = `<?xml version="1.0" encoding="UTF-8"?>
<nfeProc versao="4.00" xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe>
    <infNFe Id="NFe${randKey}" versao="4.00">
      <ide><nNF>1042</nNF><serie>1</serie><dhEmi>2026-12-10T10:00:00-03:00</dhEmi></ide>
      <emit><CNPJ>33445566000188</CNPJ><xNome>DISTRIBUIDORA ALIMENTOS MODELO LTDA</xNome><enderEmit><fone>1133334444</fone></enderEmit></emit>
      <det nItem="1">
        <prod>
          <cProd>FORN-CAFE-500</cProd><cEAN>7891000999001</cEAN><xProd>Cafe Torrado Especial 500g</xProd>
          <NCM>09012100</NCM><CFOP>5102</CFOP><uCom>UN</uCom><qCom>20.0000</qCom><vUnCom>14.50</vUnCom>
          <rastro><nLote>L26-CAFE</nLote><qLote>20</qLote><dVal>${valDate}</dVal></rastro>
        </prod>
      </det>
      <total><ICMSTot><vNF>290.00</vNF></ICMSTot></total>
      <cobr><dup><nDup>001</nDup><dVenc>${nextMonth}</dVenc><vDup>290.00</vDup></dup></cobr>
    </infNFe>
  </NFe>
</nfeProc>`;
});

document.getElementById("btnImportNfe").addEventListener("click", async () => {
  const file = document.getElementById("nfeFileInput").files[0];
  const xmlText = document.getElementById("nfeXmlText").value.trim();
  try {
    let res;
    if (file) {
      const fd = new FormData();
      fd.append("file", file);
      res = await api("/nfe/importar", { method: "POST", body: fd });
    } else if (xmlText) {
      res = await api("/nfe/importar", { method: "POST", body: JSON.stringify({ xml_content: xmlText }) });
    } else {
      toast("Selecione um arquivo XML ou cole o conteúdo XML.", "warn");
      return;
    }
    document.getElementById("nfeImportResult").innerHTML = `
      <div class="alert-box alert-success">
        <strong>NF-e #${res.numero} importada com sucesso!</strong> Fornecedor: ${res.fornecedor.nome} |
        Produtos criados (PENDENTE_REVISAO): ${res.produtos_criados.length} |
        Atualizados (custo médio ponderado): ${res.produtos_atualizados.length} |
        Contas a pagar geradas: ${res.contas_pagar_geradas.length}.
      </div>`;
    toast("NF-e importada para o estoque e financeiro!", "success");
    await Promise.all([loadImportedNfes(), loadProducts()]);
  } catch (err) {
    toast(err.message, "error");
  }
});

async function loadImportedNfes() {
  const rows = await api("/nfe/importadas");
  document.getElementById("importedNfesBody").innerHTML = rows.length
    ? rows.map((n) => `<tr><td>#${n.id}</td><td style="font-size:11px;">${n.chave_acesso}</td><td>${n.numero}/${n.serie}</td><td>${n.nome_emitente}</td><td class="tabular">${fmtBRL(n.valor_total)}</td><td>${fmtDate(n.data_importacao)}</td></tr>`).join("")
    : `<tr><td colspan="6" class="muted">Nenhuma NF-e importada ainda.</td></tr>`;
}

/* ==================== SEÇÃO 7: MOTOR DE IMPOSTOS ==================== */
function getTaxPayload() {
  const f = document.getElementById("taxForm");
  return {
    regime: f.regime.value,
    receita_mes: Number(f.receita_mes.value || 0),
    faturamento_12m: Number(f.faturamento_12m.value || 0),
    anexo: f.anexo.value,
    atividade: f.atividade.value,
    despesas_dedutiveis: Number(f.despesas_dedutiveis.value || 0),
    creditos_pis_cofins: Number(f.creditos_pis_cofins.value || 0),
  };
}

document.getElementById("btnCalcTax").addEventListener("click", async () => {
  try {
    const r = await api("/impostos/calcular", { method: "POST", body: JSON.stringify(getTaxPayload()) });
    document.getElementById("taxResultBox").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label">Regime</div><div class="kpi-value primary">${r.regime}</div></div>
        <div class="kpi-card"><div class="kpi-label">Imposto Estimado</div><div class="kpi-value danger tabular">${fmtBRL(r.imposto)}</div></div>
        <div class="kpi-card"><div class="kpi-label">Alíquota Efetiva</div><div class="kpi-value tabular">${r.aliquota}%</div></div>
        <div class="kpi-card"><div class="kpi-label">Base de Cálculo</div><div class="kpi-value tabular">${fmtBRL(r.base_calculo)}</div></div>
      </div>
      <div class="alert-box alert-info"><strong>Memória de Cálculo:</strong> ${r.memoria}</div>
      <div class="alert-box alert-warn">${r.aviso_contador}</div>`;
  } catch (err) {
    toast(err.message, "error");
  }
});

document.getElementById("btnCompareTax").addEventListener("click", async () => {
  try {
    const p = getTaxPayload();
    delete p.regime;
    const r = await api("/impostos/comparar", { method: "POST", body: JSON.stringify(p) });
    document.getElementById("taxResultBox").innerHTML = `
      <div class="alert-box alert-success">
        <strong>Menor carga tributária estimada:</strong> ${r.melhor_regime} (${fmtBRL(r.menor_imposto)}/mês) — Economia estimada de até <strong>${fmtBRL(r.economia_maxima_mensal)}/mês</strong> frente ao maior regime elegível.
      </div>
      <table>
        <thead><tr><th>Regime</th><th>Elegível</th><th>Alíquota</th><th>Imposto Mensal</th><th>Memória</th></tr></thead>
        <tbody>
          ${r.comparativo.map((c) => `<tr>
            <td><strong>${c.regime}</strong></td>
            <td><span class="badge ${c.elegivel ? "badge-green" : "badge-gray"}">${c.elegivel ? "SIM" : "NÃO"}</span></td>
            <td class="tabular">${c.aliquota}%</td>
            <td class="tabular"><strong>${fmtBRL(c.imposto)}</strong></td>
            <td style="font-size:12px;">${c.memoria}</td>
          </tr>`).join("")}
        </tbody>
      </table>
      <div class="alert-box alert-warn" style="margin-top:12px;">${r.aviso_contador}</div>`;
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ==================== SEÇÃO 8: FISCAL ==================== */
document.getElementById("fiscalEmitForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    const doc = await api("/fiscal/emitir", {
      method: "POST",
      body: JSON.stringify({
        sale_id: Number(f.sale_id.value),
        cpf_cnpj: f.cpf_cnpj.value.trim() || null,
        modelo: f.modelo.value,
      }),
    });
    toast(`Documento modelo ${doc.modelo} #${doc.numero} emitido (${doc.modo})!`, "success");
    await loadFiscalDocs();
  } catch (err) {
    toast(err.message, "error");
  }
});

document.getElementById("fiscalInutForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/fiscal/inutilizar", {
      method: "POST",
      body: JSON.stringify({
        modelo: f.modelo.value,
        serie: Number(f.serie.value),
        numero_inicial: Number(f.numero_inicial.value),
        numero_final: Number(f.numero_final.value),
        justificativa: f.justificativa.value.trim(),
      }),
    });
    f.reset();
    toast("Numeração inutilizada com sucesso!", "success");
    await loadFiscalDocs();
  } catch (err) {
    toast(err.message, "error");
  }
});

async function loadFiscalDocs() {
  const docs = await api("/fiscal/documentos");
  document.getElementById("fiscalDocsBody").innerHTML = docs.length
    ? docs.map((d) => {
        const badge = d.status === "AUTORIZADO" ? "badge-green" : d.status === "CANCELADO" ? "badge-red" : "badge-amber";
        return `<tr>
          <td>#${d.id}</td>
          <td>${d.sale_id ? "#" + d.sale_id : "-"}</td>
          <td>Mod ${d.modelo} / Nº ${d.numero}</td>
          <td><span class="badge badge-blue">${d.modo}</span></td>
          <td><span class="badge ${badge}">${d.status}</span></td>
          <td style="font-size:11px;">${d.chave_acesso || d.ref}</td>
          <td class="btn-row">
            ${d.xml_path ? `<button class="btn btn-outline btn-sm" onclick="downloadFiscalFile(${d.id},'xml')">XML</button>` : ""}
            ${d.danfe_path ? `<button class="btn btn-primary btn-sm" onclick="downloadFiscalFile(${d.id},'danfe')">DANFE PDF</button>` : ""}
            ${d.status === "AUTORIZADO" ? `<button class="btn btn-danger btn-sm" onclick="cancelFiscalDoc(${d.id})">Cancelar</button>` : ""}
          </td>
        </tr>`;
      }).join("")
    : `<tr><td colspan="7" class="muted">Nenhum documento fiscal emitido ainda.</td></tr>`;
}

window.downloadFiscalFile = async function (docId, kind) {
  try {
    const resp = await fetch(`/fiscal/documentos/${docId}/${kind}`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
    if (!resp.ok) throw new Error("Arquivo não disponível.");
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `documento_${docId}.${kind === "xml" ? "xml" : "pdf"}`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    toast(err.message, "error");
  }
};

window.cancelFiscalDoc = function (docId) {
  openModal(`Cancelar Documento Fiscal #${docId}`, `
    <form id="cancelFiscalForm">
      <div class="field"><label>Justificativa (mínimo 15 caracteres)</label><input name="justificativa" minlength="15" required placeholder="Cancelamento solicitado pelo cliente no balcao" /></div>
      <button class="btn btn-danger btn-block" type="submit">Confirmar Cancelamento Fiscal</button>
    </form>
  `);
  document.getElementById("cancelFiscalForm").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api("/fiscal/cancelar", {
        method: "POST",
        body: JSON.stringify({ fiscal_id: docId, justificativa: e.target.justificativa.value.trim() }),
      });
      closeModal();
      toast("Documento fiscal cancelado!", "success");
      await loadFiscalDocs();
    } catch (err) {
      toast(err.message, "error");
    }
  };
};

/* ==================== SEÇÃO 9: AUDITORIA & BACKUP ==================== */
async function loadAuditLogs() {
  const ini = document.getElementById("auditInicio").value;
  const fim = document.getElementById("auditFim").value;
  const qs = new URLSearchParams();
  if (ini) qs.set("data_inicio", ini);
  if (fim) qs.set("data_fim", fim);
  try {
    const rows = await api(`/auditoria?${qs.toString()}`);
    document.getElementById("auditBody").innerHTML = rows.length
      ? rows.map((r) => `<tr>
          <td>${fmtDate(r.data)}</td>
          <td>${r.username || "-"}</td>
          <td>${r.autorizado_por ? `<span class="badge badge-amber">${r.autorizado_por}</span>` : "-"}</td>
          <td><span class="badge badge-blue">${r.acao}</span></td>
          <td style="font-size:12px;max-width:420px;word-break:break-word;">${r.detalhes}</td>
        </tr>`).join("")
      : `<tr><td colspan="5" class="muted">Nenhum evento de auditoria encontrado.</td></tr>`;
  } catch (err) {
    document.getElementById("auditBody").innerHTML = `<tr><td colspan="5" class="muted">${err.message}</td></tr>`;
  }
}

document.getElementById("btnFilterAudit").addEventListener("click", loadAuditLogs);

document.getElementById("btnRunBackup").addEventListener("click", async () => {
  try {
    const res = await api("/backup", { method: "POST" });
    document.getElementById("backupResultBox").innerHTML = `
      <div class="alert-box alert-success">
        Backup criado: <strong>${res.arquivo}</strong> (${(res.tamanho_bytes / 1024).toFixed(1)} KB) em <code>${res.caminho}</code>
      </div>`;
    toast("Backup SQLite concluído!", "success");
    await loadAuditLogs();
  } catch (err) {
    toast(err.message, "error");
  }
});

/* ==================== SEÇÃO 11: RASTREABILIDADE ==================== */
async function loadTraceability() {
  const res = await api("/rastreabilidade");
  state.traceData = res;
  document.getElementById("traceKpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Versão Especificação</div><div class="kpi-value primary">v${res.versao_especificacao}</div></div>
    <div class="kpi-card"><div class="kpi-label">Total de Pontos</div><div class="kpi-value">${res.total_pontos}</div></div>
    <div class="kpi-card"><div class="kpi-label">Entregues no MVP</div><div class="kpi-value success">${res.total_mvp}</div></div>
    <div class="kpi-card"><div class="kpi-label">Planejados para v2</div><div class="kpi-value warning">${res.total_v2}</div></div>
  `;
  renderTraceTable();
}

function renderTraceTable() {
  if (!state.traceData) return;
  const filter = document.getElementById("traceFilter").value;
  const rows = state.traceData.pontos.filter((p) => filter === "ALL" || p.status_mvp === filter);
  document.getElementById("traceBody").innerHTML = rows
    .map(
      (p) => `<tr>
      <td><strong>${p.numero}</strong></td>
      <td>${p.ponto}</td>
      <td>${p.secao}</td>
      <td><span class="badge ${p.status_mvp === "MVP" ? "badge-green" : "badge-gray"}">${p.status_mvp}</span></td>
    </tr>`
    )
    .join("");
}

document.getElementById("traceFilter").addEventListener("change", renderTraceTable);

/* ==================== INIT ==================== */
async function bootstrapDashboard() {
  const now = new Date();
  document.getElementById("dreAno").value = now.getFullYear();
  document.getElementById("dreMes").value = now.getMonth() + 1;
  renderCart();
  await Promise.all([loadCashSession(), loadProducts(), loadRecentSales(), loadExpiryAlerts()]);
}

(async function init() {
  initThemeSwitcher();
  try {
    const h = await fetch("/health").then((r) => r.json());
    document.getElementById("healthPill").textContent = h.status === "ok" ? "API Online" : "Offline";
  } catch {
    document.getElementById("healthPill").textContent = "Offline";
  }
  if (state.token && state.user) {
    updateUserUI();
    showLogin(false);
    try {
      await api("/auth/me");
      await bootstrapDashboard();
    } catch {
      logout();
    }
  } else {
    showLogin(true);
  }
})();
