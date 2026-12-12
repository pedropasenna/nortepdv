/* NortePDV (Offline-First) — Core, Temas (4 Paletas), PWA, Login, Hub, Balcão Scanner-First & Ctrl+K */

const THEME_STORAGE_KEY = "nortepdv_theme";
const THEMES = {
  emerald: { id: "emerald", label: "Esmeralda", fullLabel: "Esmeralda (Padrão)", dots: ["#003B2F", "#C8F2E4", "#F21D24"], meta: "#003B2F" },
  frost: { id: "frost", label: "Frost Lime", fullLabel: "Frost Lime (Claro)", dots: ["#050606", "#F5F3EF", "#C8FF00"], meta: "#050606" },
  cobalt: { id: "cobalt", label: "Cobalt Dark", fullLabel: "Cobalt Dark (Escuro)", dots: ["#030407", "#1558C9", "#D4FF24"], meta: "#030407" },
  turquoise: { id: "turquoise", label: "Turquesa Dark", fullLabel: "Turquesa Dark (Escuro)", dots: ["#000000", "#13C4C2", "#D4A017"], meta: "#000000" },
};

const TAB_META = {
  painel: { title: "Painel", sub: "O movimento, projeção e lucro do período" },
  caixas: { title: "Caixas", sub: "Operadores, turnos abertos e quebra de caixa" },
  clientes: { title: "Clientes", sub: "Cadastro e histórico" },
  produtos: { title: "Produtos", sub: "Preço, custo, balança e cadastro" },
  estoque: { title: "Estoque", sub: "O que entrou e o que saiu" },
  validade: { title: "Validade", sub: "Lotes perto de vencer e giro de vendas" },
  notas: { title: "Notas fiscais", sub: "Emitidas, canceladas e recusadas" },
  entrada: { title: "Entrada de NF-e", sub: "Importar XML com vínculo de produto ou planilha CSV" },
  financeiro: { title: "Financeiro, Folha & DRE", sub: "DRE único, funcionários CLT/pró-labore, contas e despesas" },
  tributacao: { title: "Tributação & Apuração", sub: "Grupos fiscais por regime, CST real, NCM e guias" },
  contador: { title: "Contador", sub: "ZIP mensal, cruzamento Cartão/PIX × notas, fechamento e inventário" },
  empresa: { title: "Empresa e fiscal", sub: "CNPJ, regime, saúde fiscal e SEFAZ" },
  loja: { title: "A loja", sub: "Regras operacionais, usuários e backup SQLite" },
  auditoria: { title: "Auditoria", sub: "Trilha imutável de ações sensíveis" },
};

const state = {
  token: localStorage.getItem("pdv_token") || null,
  user: null,
  module: "login", // login | hub | balcao | gestao
  activeTab: "painel",
  storeSettings: null,
  cashSession: null,
  products: [],
  bestsellers: [],
  customers: [],
  fiscalGroups: [],
  cart: [], // { key, produto_id, descricao_avulsa, nome, ean, preco_unitario, preco_venda, promocao_ativa, quantidade, desconto_item, discount_auth_token, discount_authorized_by, discount_auth_method, estoque_atual, unidade, ncm, is_diverso }
  selectedCartKey: null,
  checkoutPayments: [],
  checkoutGeneralDiscountPct: 0,
  checkoutGeneralDiscountAuth: null, // { auth_token, manager_nome, manager_username, metodo }
  deferredPwaPrompt: null,
  painelPeriod: "30d",
  clientesFilter: "ativos",
  produtosFilter: "todos",
  produtosPage: 1,
  notasFilter: { status: "", modelo: "" },
  validadeWindow: null,
  pendingNfeXml: null,
  pendingNfePreview: null,
};

/* ======================== UTILITÁRIOS ======================== */
function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtBRL(v) {
  const num = Number(v || 0);
  return num.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
}

function fmtDate(iso) {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return escapeHtml(String(iso));
  return d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}

function fmtDateTime(iso) {
  return fmtDate(iso);
}

function fmtShortDate(iso) {
  if (!iso) return "-";
  const parts = String(iso).slice(0, 10).split("-");
  if (parts.length === 3 && /^\d{4}$/.test(parts[0]) && /^\d{2}$/.test(parts[1]) && /^\d{2}$/.test(parts[2])) {
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
  }
  return escapeHtml(String(iso));
}

function fmtCnpj(raw) {
  const d = String(raw || "").replace(/\D/g, "");
  if (d.length === 14) return d.replace(/^(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})$/, "$1.$2.$3/$4-$5");
  return escapeHtml(raw || "-");
}

function greetingText() {
  const h = new Date().getHours();
  if (h < 12) return "Bom dia";
  if (h < 18) return "Boa tarde";
  return "Boa noite";
}

function toast(msg, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const el = document.createElement("div");
  el.className = `toast toast-${type}`;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function openModal(title, html, large = false) {
  document.getElementById("modalTitle").textContent = title;
  document.getElementById("modalBody").innerHTML = html;
  const box = document.getElementById("modalBox");
  box.classList.toggle("modal-lg", Boolean(large));
  document.getElementById("modalBackdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modalBackdrop").classList.add("hidden");
}

const OFFLINE_KEYS = {
  queue: "nortepdv_offline_queue_v1",
  products: "nortepdv_cache_products_v1",
  bestsellers: "nortepdv_cache_bestsellers_v1",
  store: "nortepdv_cache_store_v1",
  user: "nortepdv_cache_user_v1",
};

function isNetworkFailure(err) {
  if (!navigator.onLine) return true;
  if (!err) return false;
  if (err.isNetworkError) return true;
  const msg = String(err.message || err || "");
  return /Failed to fetch|NetworkError|Load failed|ERR_INTERNET_DISCONNECTED|Network request failed/i.test(msg);
}

/* Espelho IndexedDB para fila offline e catálogo (suporta catálogos grandes além dos 5 MB do localStorage) */
const IDB_NAME = "nortepdv_offline_db";
const IDB_STORE = "kv";
let _idbPromise = null;

function openOfflineDb() {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  if (_idbPromise) return _idbPromise;
  _idbPromise = new Promise((resolve) => {
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(IDB_STORE)) db.createObjectStore(IDB_STORE);
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
  return _idbPromise;
}

async function idbWrite(key, val) {
  const db = await openOfflineDb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).put(val, key);
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => resolve(false);
    } catch {
      resolve(false);
    }
  });
}

async function idbRead(key) {
  const db = await openOfflineDb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readonly");
      const req = tx.objectStore(IDB_STORE).get(key);
      req.onsuccess = () => resolve(req.result ?? null);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

const _memCache = {};

async function idbDelete(key) {
  const db = await openOfflineDb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(IDB_STORE, "readwrite");
      tx.objectStore(IDB_STORE).delete(key);
      tx.oncomplete = () => resolve(true);
      tx.onerror = () => resolve(false);
    } catch {
      resolve(false);
    }
  });
}

function removeLocalJson(key) {
  delete _memCache[key];
  idbDelete(key).catch(() => null);
  try {
    localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

async function hydrateOfflineStorage() {
  // Purga imediatamente eventual cache legado de clientes/CPFs (LGPD) em qualquer perfil
  removeLocalJson("nortepdv_cache_customers_v1");
  const keys = [
    OFFLINE_KEYS.queue,
    OFFLINE_KEYS.products,
    OFFLINE_KEYS.bestsellers,
    OFFLINE_KEYS.user,
    OFFLINE_KEYS.store,
    "nortepdv_cache_cash_session_v1",
  ];
  for (const k of keys) {
    try {
      const idbVal = await idbRead(k);
      if (idbVal !== null && idbVal !== undefined) {
        _memCache[k] = idbVal;
        try {
          localStorage.setItem(k, JSON.stringify(idbVal));
        } catch {
          // localStorage cheio: _memCache + IndexedDB continuam íntegros
        }
      } else {
        const lsVal = readLocalJson(k, null);
        if (lsVal !== null) {
          _memCache[k] = lsVal;
          idbWrite(k, lsVal).catch(() => null);
        }
      }
    } catch {
      // ignore
    }
  }
}

function readLocalJson(key, fallback) {
  if (Object.prototype.hasOwnProperty.call(_memCache, key) && _memCache[key] !== undefined) {
    return _memCache[key];
  }
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeLocalJson(key, val) {
  _memCache[key] = val;
  idbWrite(key, val).catch(() => null);
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // fallback seguro: dados preservados em _memCache e IndexedDB
  }
}

function getOfflineQueue() {
  const q = readLocalJson(OFFLINE_KEYS.queue, []);
  return Array.isArray(q) ? q : [];
}

function getUserOfflineQueue() {
  const uname = state.user?.username || null;
  return getOfflineQueue().filter((q) => !q.owner_username || !uname || q.owner_username === uname);
}

function saveOfflineQueue(queue) {
  writeLocalJson(OFFLINE_KEYS.queue, Array.isArray(queue) ? queue : []);
  updateConnectivityUI(state.isOnline !== false);
}

function applyOfflineStockToProducts(products) {
  const queue = getOfflineQueue();
  if (!queue.length) return products;
  const deducted = {};
  for (const entry of queue) {
    for (const it of entry?.payload?.itens || []) {
      if (it.produto_id) {
        deducted[it.produto_id] = (deducted[it.produto_id] || 0) + Number(it.quantidade || 0);
      }
    }
  }
  return products.map((p) => {
    const d = deducted[p.id];
    if (!d) return p;
    return { ...p, estoque_atual: Math.max(0, Number((Number(p.estoque_atual || 0) - d).toFixed(3))) };
  });
}

function updateConnectivityUI(online) {
  const isOnline = Boolean(online && navigator.onLine);
  state.isOnline = isOnline;
  const dot = document.getElementById("balcaoOnlineDot");
  const txt = document.getElementById("balcaoOnlineStatus");
  if (dot) {
    dot.classList.toggle("ok", isOnline);
    dot.classList.toggle("warn", !isOnline);
  }
  if (txt) {
    const isLocalHost = ["127.0.0.1", "localhost"].includes(window.location.hostname);
    txt.textContent = isOnline ? (isLocalHost ? "Online (Local)" : "Online") : "Offline (Contingência)";
  }

  const queue = canAccessBalcao() ? getUserOfflineQueue() : [];
  const qPill = document.getElementById("balcaoOfflineQueuePill");
  const qText = document.getElementById("balcaoOfflineQueueText");
  const dBadge = document.getElementById("drawerOfflineCountBadge");
  const dBanner = document.getElementById("drawerOfflineBanner");
  if (qPill && qText) {
    qPill.classList.toggle("hidden", queue.length === 0);
    qText.textContent = `${queue.length} pendente${queue.length === 1 ? "" : "s"}`;
  }
  if (dBadge) {
    dBadge.textContent = queue.length > 0 ? `(${queue.length})` : "";
  }
  if (dBanner) {
    if (queue.length > 0) {
      dBanner.classList.remove("hidden");
      dBanner.innerHTML = `<div class="alert-box alert-warn" style="margin-bottom:0;display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <span><strong>${queue.length} venda(s) na fila offline</strong> aguardando sincronização.</span>
        <button type="button" class="btn btn-primary btn-sm" onclick="syncOfflineSalesQueue(true)">Sincronizar</button>
      </div>`;
    } else {
      dBanner.classList.add("hidden");
      dBanner.innerHTML = "";
    }
  }
}

function formatApiDetail(detail, fallback) {
  if (!detail) return fallback;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const msgs = detail
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const loc = Array.isArray(item.loc) ? item.loc.slice(1).join(".") : "";
          const msg = item.msg || JSON.stringify(item);
          return loc ? `${loc}: ${msg}` : msg;
        }
        return String(item);
      })
      .filter(Boolean);
    return msgs.join("; ") || fallback;
  }
  if (typeof detail === "object") return detail.message || JSON.stringify(detail);
  return String(detail);
}

async function api(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  if (options.body && !(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  let resp;
  try {
    resp = await fetch(path, { ...options, headers });
  } catch (netErr) {
    updateConnectivityUI(false);
    const wrapped = new Error("Sem conexão com o servidor no momento.");
    wrapped.isNetworkError = true;
    wrapped.cause = netErr;
    throw wrapped;
  }
  if (state.isOnline === false) {
    updateConnectivityUI(true);
  }
  if (resp.status === 204) return null;
  if (resp.status === 401 && path !== "/auth/login") {
    logout(true);
    throw new Error("Sessão expirada. Faça login novamente.");
  }
  const ct = resp.headers.get("content-type") || "";
  if (!resp.ok) {
    let detail = `Erro HTTP ${resp.status}`;
    try {
      const errData = await resp.json();
      detail = formatApiDetail(errData.detail, detail);
    } catch {
      detail = (await resp.text()) || detail;
    }
    const err = new Error(detail);
    err.status = resp.status;
    throw err;
  }
  if (ct.includes("application/json")) return await resp.json();
  return resp;
}

async function downloadAuthFile(url, fallbackName) {
  try {
    const resp = await api(url);
    const blob = await resp.blob();
    const disp = resp.headers.get("content-disposition") || "";
    const match = disp.match(/filename="?([^"]+)"?/i);
    const fname = match ? match[1] : fallbackName;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ======================== SISTEMA DE 4 TEMAS ======================== */
function applyTheme(themeId, announce = false) {
  const t = THEMES[themeId] || THEMES.emerald;
  document.documentElement.setAttribute("data-theme", t.id);
  localStorage.setItem(THEME_STORAGE_KEY, t.id);

  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", t.meta);

  const dotsHtml = t.dots.map((c) => `<span style="background:${c}"></span>`).join("");
  document.querySelectorAll("#themeTriggerDots, .js-theme-dots").forEach((el) => {
    el.innerHTML = dotsHtml;
  });
  document.querySelectorAll("#themeTriggerLabel, .js-theme-label").forEach((el) => {
    el.textContent = t.label;
  });
  document.querySelectorAll("[data-theme-select]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-theme-select") === t.id);
  });
  if (announce) toast(`Tema alterado: ${t.fullLabel}`, "info");
}

function buildCompactThemeClone(hostId) {
  const host = document.getElementById(hostId);
  if (!host) return;
  host.innerHTML = `
    <button type="button" class="theme-trigger" data-clone-trigger="1" aria-label="Mudar tema">
      <span class="theme-dots js-theme-dots"></span>
      <span class="js-theme-label">Esmeralda</span>
      <span style="font-size:10px;opacity:0.7;">▾</span>
    </button>
    <div class="theme-menu hidden" data-clone-menu="1">
      <div class="theme-menu-header">Tema do NortePDV</div>
      ${Object.values(THEMES)
        .map(
          (t) => `
        <button type="button" class="theme-option" data-theme-select="${t.id}">
          <span class="theme-opt-left">
            <span class="theme-opt-name">${escapeHtml(t.label)}</span>
            <span class="theme-opt-desc">${escapeHtml(t.fullLabel)}</span>
          </span>
          <span class="theme-dots">${t.dots.map((c) => `<span style="background:${c}"></span>`).join("")}</span>
        </button>`
        )
        .join("")}
    </div>
  `;
}

function initThemeSwitchers() {
  buildCompactThemeClone("hubThemeHost");
  buildCompactThemeClone("balcaoThemeHost");

  const closeAllMenus = () => {
    document.querySelectorAll(".theme-menu").forEach((m) => m.classList.add("hidden"));
    const trig = document.getElementById("themeTriggerBtn");
    if (trig) trig.setAttribute("aria-expanded", "false");
  };

  // Main Gestão trigger
  const mainTrigger = document.getElementById("themeTriggerBtn");
  const mainMenu = document.getElementById("themeMenu");
  if (mainTrigger && mainMenu) {
    mainTrigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = mainMenu.classList.contains("hidden");
      closeAllMenus();
      if (willOpen) {
        mainMenu.classList.remove("hidden");
        mainTrigger.setAttribute("aria-expanded", "true");
      }
    });
  }

  // Cloned triggers (Hub, Balcão)
  document.querySelectorAll("[data-clone-trigger]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = btn.parentElement.querySelector("[data-clone-menu]");
      const willOpen = menu.classList.contains("hidden");
      closeAllMenus();
      if (willOpen) menu.classList.remove("hidden");
    });
  });

  // Login theme cycle trigger
  const loginTrig = document.getElementById("loginThemeTrigger");
  if (loginTrig) {
    loginTrig.addEventListener("click", () => {
      const order = ["emerald", "frost", "cobalt", "turquoise"];
      const curr = document.documentElement.getAttribute("data-theme") || "emerald";
      const next = order[(order.indexOf(curr) + 1) % order.length];
      applyTheme(next, true);
    });
  }

  document.addEventListener("click", (e) => {
    const opt = e.target.closest("[data-theme-select]");
    if (opt) {
      applyTheme(opt.getAttribute("data-theme-select"), true);
      closeAllMenus();
      return;
    }
    if (!e.target.closest(".theme-switcher")) closeAllMenus();
  });

  applyTheme(localStorage.getItem(THEME_STORAGE_KEY) || "emerald", false);
}

/* ======================== PWA INSTALL ======================== */
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  state.deferredPwaPrompt = e;
});

function registerPwaSw() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
      navigator.serviceWorker.register("/static/sw.js").catch(() => null);
    });
  }
}

async function installPwaApp() {
  if (state.deferredPwaPrompt) {
    state.deferredPwaPrompt.prompt();
    const res = await state.deferredPwaPrompt.userChoice;
    state.deferredPwaPrompt = null;
    if (res && res.outcome === "accepted") {
      toast("NortePDV instalado como aplicativo!", "ok");
    }
    return;
  }
  openModal(
    "Instalar o NortePDV neste computador",
    `<p style="margin-bottom:10px;">Você pode instalar o <strong>NortePDV</strong> como aplicativo desktop independente (sem barra de endereço do navegador):</p>
     <ol style="padding-left:20px;line-height:1.8;font-size:13.5px;">
       <li>No <strong>Microsoft Edge</strong> ou <strong>Google Chrome</strong>, clique no ícone de <strong>Instalar aplicativo (⊕)</strong> na barra de endereço (ou no menu <strong>⋮ → Aplicativos → Instalar NortePDV</strong>).</li>
       <li>Confirme em <strong>Instalar</strong> para criar o atalho na Área de Trabalho e Menu Iniciar.</li>
     </ol>
     <div class="alert-box alert-info" style="margin-top:12px;">Manifesto PWA e Service Worker já estão ativos em <code>/static/manifest.json</code>.</div>`
  );
}

/* ======================== STORE SETTINGS & AUTH ======================== */
async function loadPublicStoreSettings() {
  try {
    const endpoint = state.token ? "/configuracoes/loja" : "/configuracoes/publico";
    const headers = state.token ? { Authorization: `Bearer ${state.token}` } : {};
    const resp = await fetch(endpoint, { headers });
    if (!resp.ok) {
      if (state.token) {
        const pub = await fetch("/configuracoes/publico");
        if (pub.ok) applyStoreBranding(await pub.json());
      }
      return;
    }
    const st = await resp.json();
    state.storeSettings = state.token ? st : { ...(state.storeSettings || {}), ...st };
    if (state.token) writeLocalJson(OFFLINE_KEYS.store, st);
    applyStoreBranding(st);
  } catch {
    const cached = readLocalJson(OFFLINE_KEYS.store, null);
    if (cached) {
      state.storeSettings = cached;
      applyStoreBranding(cached);
    }
  }
}

function applyStoreBranding(st) {
  if (!st) return;
  const setText = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
  };
  setText("loginStoreName", st.nome_fantasia || "NortePDV");
  setText("loginStorePill", `● ${st.nome_fantasia || "NortePDV"}`);
  setText("loginStoreFooter", st.razao_social || "NORTEPDV COMERCIO LTDA");
  setText("hubStoreName", st.nome_fantasia || "NortePDV");
  setText("hubStoreTag", st.nome_fantasia || "NortePDV");
  setText("sidebarStoreName", st.nome_fantasia || "NortePDV");
}

let _loginMascotApi = null;

function initLoginPhotoGallery() {
  const frame = document.getElementById("loginPhotoFrame");
  if (!frame) return;
  const photos = Array.from(frame.querySelectorAll(".login-photo"));
  const dots = Array.from(frame.querySelectorAll(".photo-dot"));
  if (!photos.length) return;

  let current = Number(localStorage.getItem("nortepdv_login_photo") || 0);
  if (Number.isNaN(current) || current < 0 || current >= photos.length) current = 0;

  let timer = null;
  const showPhoto = (idx, persist = false) => {
    current = ((idx % photos.length) + photos.length) % photos.length;
    photos.forEach((img, i) => img.classList.toggle("active", i === current));
    dots.forEach((btn, i) => btn.classList.toggle("active", i === current));
    if (persist) localStorage.setItem("nortepdv_login_photo", String(current));
  };

  const resetTimer = () => {
    if (timer) clearInterval(timer);
    timer = setInterval(() => {
      const loginEl = document.getElementById("loginView");
      if (loginEl && !loginEl.classList.contains("hidden")) {
        showPhoto(current + 1, false);
      }
    }, 9000);
  };

  dots.forEach((dot) => {
    dot.addEventListener("click", () => {
      showPhoto(Number(dot.getAttribute("data-photo-dot") || 0), true);
      resetTimer();
    });
  });

  showPhoto(current, false);
  resetTimer();
}

function initLoginMascot() {
  const mascot = document.getElementById("loginMascot");
  const head = document.getElementById("mascotHead");
  const pupilL = document.getElementById("mascotPupilL");
  const pupilR = document.getElementById("mascotPupilR");
  const userInp = document.getElementById("loginUsername");
  const passInp = document.getElementById("loginPassword");
  if (!mascot || !head || !pupilL || !pupilR) return;

  let isPasswordFocused = false;
  let isUserTyping = false;

  const setLook = (dx, dy) => {
    const maxEye = 3.8;
    const dist = Math.hypot(dx, dy) || 1;
    const clamped = Math.min(dist, maxEye);
    const ex = (dx / dist) * clamped;
    const ey = (dy / dist) * clamped;
    pupilL.style.transform = `translate(${ex.toFixed(2)}px, ${ey.toFixed(2)}px)`;
    pupilR.style.transform = `translate(${ex.toFixed(2)}px, ${ey.toFixed(2)}px)`;
    const hx = (ex * 0.45).toFixed(2);
    const hy = (ey * 0.35).toFixed(2);
    const rot = (ex * 0.7).toFixed(2);
    head.style.transform = `translate(${hx}px, ${hy}px) rotate(${rot}deg)`;
  };

  const syncPasswordPose = () => {
    if (!isPasswordFocused) {
      mascot.classList.remove("is-covering", "is-peeking");
      return;
    }
    const showing = passInp && passInp.type === "text";
    mascot.classList.toggle("is-covering", !showing);
    mascot.classList.toggle("is-peeking", showing);
    if (showing) {
      setLook(0.6, 2.8);
    }
  };

  window.addEventListener("mousemove", (e) => {
    const loginView = document.getElementById("loginView");
    if (!loginView || loginView.classList.contains("hidden")) return;
    if (isPasswordFocused && passInp && passInp.type === "password") return;
    const rect = mascot.getBoundingClientRect();
    if (!rect.width) return;
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const dx = (e.clientX - cx) / 55;
    const dy = (e.clientY - cy) / 55;
    isUserTyping = false;
    setLook(dx, dy);
  });

  if (userInp) {
    const trackUsername = () => {
      isUserTyping = true;
      const len = Math.min(userInp.value.length, 24);
      const x = -2.4 + (len / 24) * 4.8;
      setLook(x, 2.9);
    };
    userInp.addEventListener("focus", trackUsername);
    userInp.addEventListener("input", trackUsername);
    userInp.addEventListener("blur", () => {
      isUserTyping = false;
      setLook(0, 0);
    });
  }

  if (passInp) {
    passInp.addEventListener("focus", () => {
      isPasswordFocused = true;
      syncPasswordPose();
    });
    passInp.addEventListener("blur", () => {
      setTimeout(() => {
        const active = document.activeElement;
        if (active && active.id === "btnTogglePassword") return;
        isPasswordFocused = false;
        syncPasswordPose();
      }, 60);
    });
  }

  // Clique amigável no mascote: dá um sorrisinho rápido
  mascot.addEventListener("click", () => {
    mascot.classList.add("is-happy");
    setTimeout(() => mascot.classList.remove("is-happy"), 900);
  });

  // Piscar natural suave
  const scheduleBlink = () => {
    const wait = 3200 + Math.random() * 2800;
    setTimeout(() => {
      const loginView = document.getElementById("loginView");
      if (loginView && !loginView.classList.contains("hidden") && !isPasswordFocused && !mascot.classList.contains("is-happy")) {
        mascot.classList.add("is-blinking");
        setTimeout(() => mascot.classList.remove("is-blinking"), 150);
      }
      scheduleBlink();
    }, wait);
  };
  scheduleBlink();

  _loginMascotApi = {
    syncPasswordPose,
    happy: () => {
      mascot.classList.remove("is-covering", "is-peeking", "is-error");
      mascot.classList.add("is-happy");
      setTimeout(() => mascot.classList.remove("is-happy"), 1200);
    },
    error: () => {
      mascot.classList.remove("is-covering", "is-peeking", "is-happy");
      mascot.classList.add("is-error");
      setTimeout(() => mascot.classList.remove("is-error"), 520);
    },
    reset: () => {
      isPasswordFocused = false;
      mascot.classList.remove("is-covering", "is-peeking", "is-happy", "is-error");
      setLook(0, 0);
    },
  };
}

document.getElementById("btnTogglePassword").addEventListener("click", () => {
  const inp = document.getElementById("loginPassword");
  const btn = document.getElementById("btnTogglePassword");
  if (inp.type === "password") {
    inp.type = "text";
    btn.textContent = "ocultar";
  } else {
    inp.type = "password";
    btn.textContent = "mostrar";
  }
  if (_loginMascotApi) _loginMascotApi.syncPasswordPose();
});

document.getElementById("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const username = document.getElementById("loginUsername").value.trim();
  const password = document.getElementById("loginPassword").value;
  try {
    const data = await api("/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    if (_loginMascotApi) _loginMascotApi.happy();
    state.token = data.access_token;
    state.user = data.user;
    localStorage.setItem("pdv_token", state.token);
    writeLocalJson(OFFLINE_KEYS.user, state.user);
    await bootstrapAfterLogin();
    toast(`Bem-vindo(a), ${state.user.nome}!`, "ok");
  } catch (err) {
    if (_loginMascotApi) _loginMascotApi.error();
    toast(err.message, "error");
  }
});

function logout(silent = false) {
  const pendingOwn = state.user ? getUserOfflineQueue().length : 0;
  state.token = null;
  state.user = null;
  state.module = "login";
  state.cart = [];
  state.selectedCartKey = null;
  state.checkoutGeneralDiscountPct = 0;
  state.checkoutGeneralDiscountAuth = null;
  state.checkoutPayments = [];
  state.cashSession = null;
  state.customers = [];
  state.products = [];
  state.produtosSemCestList = null;
  state.bestsellers = [];
  state.fiscalGroups = [];
  state.storeSettings = null;
  state.pendingNfeXml = null;
  state.pendingNfePreview = null;
  state.lastSaleReceipt = null;
  localStorage.removeItem("pdv_token");
  removeLocalJson(OFFLINE_KEYS.user);
  removeLocalJson("nortepdv_cache_customers_v1");
  removeLocalJson(OFFLINE_KEYS.store);
  removeLocalJson(OFFLINE_KEYS.products);
  removeLocalJson(OFFLINE_KEYS.bestsellers);
  removeLocalJson("nortepdv_cache_cash_session_v1");
  try {
    closeModal();
    closeCmdK();
    closeCaixaDrawer();
    const modalBody = document.getElementById("modalBody");
    if (modalBody) modalBody.innerHTML = "";
    const recentBody = document.getElementById("drawerRecentSalesBody");
    if (recentBody) recentBody.innerHTML = "";
    document.getElementById("nfePreviewCard")?.classList.add("hidden");
    renderBalcaoCart();
    updateConnectivityUI(state.isOnline !== false);
  } catch { /* ignore */ }
  showOnlyView("loginView");
  if (!silent) {
    if (pendingOwn > 0) {
      toast(`Sessão encerrada. Atenção: há ${pendingOwn} venda(s) offline sua(s) aguardando sincronização no próximo login.`, "warn");
    } else {
      toast("Sessão encerrada.", "info");
    }
  }
}

const ROLE_ALLOWED_TABS = {
  ADMIN: [
    "painel", "caixas", "clientes", "produtos", "estoque", "validade",
    "notas", "entrada", "financeiro", "tributacao", "contador",
    "empresa", "loja", "auditoria",
  ],
  GERENTE: [
    "painel", "caixas", "clientes", "produtos", "estoque", "validade",
    "notas", "entrada", "loja",
  ],
  CONTADOR: [
    "produtos", "notas", "entrada", "financeiro", "tributacao", "contador", "empresa",
  ],
  OPERADOR: [],
};

const ROLE_DEFAULT_TAB = {
  ADMIN: "painel",
  GERENTE: "painel",
  CONTADOR: "contador",
};

function canAccessGestao() {
  return Boolean(state.user && (ROLE_ALLOWED_TABS[state.user.role] || []).length > 0);
}

function canAccessBalcao() {
  return Boolean(state.user && ["OPERADOR", "GERENTE", "ADMIN"].includes(state.user.role));
}

function canAccessTab(tabId) {
  return Boolean(state.user && (ROLE_ALLOWED_TABS[state.user.role] || []).includes(tabId));
}

function getDefaultTabForRole() {
  return (state.user && ROLE_DEFAULT_TAB[state.user.role]) || "painel";
}

function applyRoleNavigation() {
  const role = state.user ? state.user.role : null;
  const allowed = new Set(ROLE_ALLOWED_TABS[role] || []);

  document.querySelectorAll("#gestaoNav .nav-item").forEach((btn) => {
    const tab = btn.getAttribute("data-tab");
    btn.classList.toggle("hidden", !allowed.has(tab));
  });

  document.querySelectorAll("#gestaoNav .nav-section-label[data-nav-section]").forEach((lbl) => {
    const sec = lbl.getAttribute("data-nav-section");
    const hasVisible = Array.from(document.querySelectorAll(`#gestaoNav .nav-item[data-nav-group="${sec}"]`)).some(
      (b) => !b.classList.contains("hidden")
    );
    lbl.classList.toggle("hidden", !hasVisible);
  });

  const hasBalcao = canAccessBalcao();
  const hasGestao = canAccessGestao();
  const btnBalcao = document.getElementById("btnSidebarGoBalcao");
  const btnHub = document.getElementById("btnSidebarSwitchMod");
  const btnLogout = document.getElementById("btnSidebarLogout");
  if (btnBalcao) btnBalcao.classList.toggle("hidden", !hasBalcao);
  if (btnHub) btnHub.classList.toggle("hidden", !(hasBalcao && hasGestao));
  if (btnLogout) btnLogout.classList.toggle("hidden", hasBalcao);

  const usersCard = document.getElementById("lojaUsersCard");
  if (usersCard) {
    usersCard.classList.toggle("hidden", role !== "ADMIN");
  }
  const btnDailyRep = document.getElementById("btnDrawerRelatorioDia");
  if (btnDailyRep) {
    btnDailyRep.classList.toggle("hidden", !["ADMIN", "GERENTE"].includes(role || ""));
  }
}

function showOnlyView(viewId) {
  ["loginView", "hubView", "balcaoView", "gestaoView"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden", id !== viewId);
  });
}

function refreshCurrentUserBadges() {
  if (!state.user) return;
  const initial = (state.user.nome || state.user.username || "U")[0].toUpperCase();
  ["hubUserAvatar", "gestaoUserAvatar"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = initial;
  });
  ["hubUserName", "gestaoUserName"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.textContent = state.user.nome;
  });
  const roleEl = document.getElementById("gestaoUserRole");
  if (roleEl) roleEl.textContent = state.user.role;
  const bBadge = document.getElementById("balcaoUserBadge");
  if (bBadge) bBadge.textContent = `${state.user.nome} (${state.user.role})`;
  const greet = document.getElementById("hubGreetingTitle");
  if (greet) greet.textContent = `${greetingText()}, ${state.user.nome}. Onde você vai trabalhar agora?`;
}

async function bootstrapAfterLogin() {
  if (!state.user) {
    state.user = await api("/auth/me");
  }
  await loadPublicStoreSettings();
  refreshCurrentUserBadges();

  const hasGestao = canAccessGestao();
  const hasBalcao = canAccessBalcao();
  const btnSwitchMod = document.getElementById("btnBalcaoSwitchModule");
  if (btnSwitchMod) btnSwitchMod.classList.toggle("hidden", !(hasGestao && hasBalcao));
  const btnOpenGestao = document.getElementById("btnOpenGestao");
  if (btnOpenGestao) btnOpenGestao.classList.toggle("hidden", !hasGestao);

  applyRoleNavigation();
  if (!canAccessTab(state.activeTab)) {
    state.activeTab = getDefaultTabForRole();
  }

  if (!hasGestao) {
    await enterModule("balcao");
  } else if (!hasBalcao) {
    await enterModule("gestao");
  } else {
    enterModule("hub");
  }
}

async function enterModule(mod) {
  if ((mod === "gestao" || mod === "hub") && !canAccessGestao()) {
    if (mod === "gestao") {
      toast("Acesso à Gestão não permitido para este perfil.", "warn");
    }
    mod = "balcao";
  }
  if ((mod === "balcao" || mod === "hub") && !canAccessBalcao()) {
    if (mod === "balcao") {
      toast("O perfil Contador tem acesso exclusivo aos módulos fiscais e contábeis na Gestão.", "warn");
    }
    mod = "gestao";
  }
  state.module = mod;
  if (mod === "hub") {
    showOnlyView("hubView");
    return;
  }
  if (mod === "balcao") {
    showOnlyView("balcaoView");
    await Promise.all([
      refreshCashSession(),
      loadCatalogProducts(),
      loadBestsellers(),
      loadCustomersCache(),
      loadBalcaoFiscalGroups(),
    ]);
    renderBalcaoCart();
    setTimeout(() => {
      const inp = document.getElementById("balcaoScannerInput");
      if (inp) inp.focus();
    }, 60);
    return;
  }
  if (mod === "gestao") {
    showOnlyView("gestaoView");
    applyRoleNavigation();
    const targetTab = canAccessTab(state.activeTab) ? state.activeTab : getDefaultTabForRole();
    await switchTab(targetTab);
  }
}

/* ======================== RELÓGIO E ATALHOS GLOBAIS ======================== */
function startBalcaoClock() {
  const tick = () => {
    const el = document.getElementById("balcaoClock");
    if (el) {
      const now = new Date();
      el.textContent = now.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    }
    updateConnectivityUI(state.isOnline !== false);
  };
  tick();
  setInterval(tick, 10000);
}

document.addEventListener("keydown", (e) => {
  // Ctrl+K apenas para Gerente e Admin
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
    if (canAccessGestao() && (state.module === "gestao" || state.module === "balcao")) {
      e.preventDefault();
      openCmdK();
      return;
    }
  }

  // Esc fecha modais / cmdk / limpa busca
  if (e.key === "Escape") {
    if (!document.getElementById("cmdkBackdrop").classList.contains("hidden")) {
      closeCmdK();
      return;
    }
    if (!document.getElementById("modalBackdrop").classList.contains("hidden")) {
      closeModal();
      return;
    }
    if (!document.getElementById("caixaDrawerBackdrop").classList.contains("hidden")) {
      closeCaixaDrawer();
      return;
    }
    if (state.module === "balcao") {
      const inp = document.getElementById("balcaoScannerInput");
      if (inp) {
        inp.value = "";
        hideScannerDropdown();
        inp.focus();
      }
    }
    return;
  }

  // Atalhos do Hub: tecla 1 (Balcão) e tecla 2 (Gestão)
  if (state.module === "hub" && !e.ctrlKey && !e.altKey && !e.metaKey) {
    const tag = (e.target && e.target.tagName) || "";
    if (!["INPUT", "TEXTAREA", "SELECT"].includes(tag)) {
      if (e.key === "1") { e.preventDefault(); enterModule("balcao"); }
      if (e.key === "2" && canAccessGestao()) { e.preventDefault(); enterModule("gestao"); }
    }
    return;
  }

  // Atalhos do Balcão: F2 buscar, F4 finalizar venda
  if (state.module === "balcao") {
    if (e.key === "F2") {
      e.preventDefault();
      const inp = document.getElementById("balcaoScannerInput");
      if (inp) { inp.focus(); inp.select(); }
    } else if (e.key === "F4") {
      e.preventDefault();
      if (document.getElementById("modalBackdrop").classList.contains("hidden")) {
        openCheckoutModal();
      }
    }
  }
});

/* ======================== BALCÃO SCANNER-FIRST ======================== */
async function loadCatalogProducts() {
  try {
    const prods = await api("/produtos");
    const safeOfflineProds = (prods || []).map((p) => {
      const { custo_atual, margem, markup, batches, ...publicFields } = p;
      return publicFields;
    });
    writeLocalJson(OFFLINE_KEYS.products, safeOfflineProds);
    state.products = applyOfflineStockToProducts(prods);
  } catch (err) {
    const cached = readLocalJson(OFFLINE_KEYS.products, []);
    if (cached.length) {
      state.products = applyOfflineStockToProducts(cached);
    } else if (!isNetworkFailure(err)) {
      toast(err.message, "error");
    }
  }
}

async function loadCustomersCache() {
  // Segurança/LGPD: nunca persistir CPFs/base de clientes no localStorage
  removeLocalJson("nortepdv_cache_customers_v1");
  if (!canAccessTab("clientes")) {
    state.customers = [];
    return;
  }
  try {
    state.customers = await api("/clientes?filtro=ativos");
  } catch {
    state.customers = [];
  }
}

function renderBestsellersGrid() {
  const grid = document.getElementById("bestsellersGrid");
  if (!grid) return;
  if (!state.bestsellers.length) {
    grid.innerHTML = `<div class="muted">${canAccessGestao() ? "Cadastre produtos na Gestão ou importe uma NF-e para aparecerem aqui." : "Nenhum produto cadastrado ainda. Solicite ao gerente o cadastro na Gestão."}</div>`;
    return;
  }
  grid.innerHTML = state.bestsellers
    .map(
      (p) => `
    <button type="button" class="bestseller-btn" onclick="addProductIdToCart(${p.id})">
      <strong>${escapeHtml(p.nome)}</strong>
      <span class="bestseller-price tabular">${fmtBRL(p.preco_efetivo)}</span>
      <span class="muted" style="font-size:11px;">
        ${p.promocao_ativa ? '<span class="badge badge-amber">PROMO</span> ' : ""}Est.: ${p.estoque_atual} ${escapeHtml(p.unidade)}
      </span>
    </button>`
    )
    .join("");
}

async function loadBestsellers() {
  try {
    const list = await api("/caixa/mais-vendidos?limit=8");
    writeLocalJson(OFFLINE_KEYS.bestsellers, list);
    state.bestsellers = applyOfflineStockToProducts(list);
    renderBestsellersGrid();
  } catch (err) {
    const cached = readLocalJson(OFFLINE_KEYS.bestsellers, []);
    if (cached.length) {
      state.bestsellers = applyOfflineStockToProducts(cached);
      renderBestsellersGrid();
    } else if (!isNetworkFailure(err)) {
      toast(err.message, "error");
    }
  }
}

function toggleBestsellersPanel() {
  const el = document.getElementById("bestsellersSection");
  if (el) el.classList.toggle("hidden");
}

async function refreshCashSession() {
  try {
    const res = await api("/caixa/sessao-atual");
    state.cashSession = res.aberta ? res.sessao : null;
    writeLocalJson("nortepdv_cache_cash_session_v1", state.cashSession);
    const dot = document.getElementById("balcaoCashDot");
    const txt = document.getElementById("balcaoCashStatusText");
    const drawerSum = document.getElementById("drawerCashSummary");
    const btnOpen = document.getElementById("btnDrawerAbrirCaixa");
    const btnSup = document.getElementById("btnDrawerSuprimento");
    const btnSan = document.getElementById("btnDrawerSangria");
    const btnClose = document.getElementById("btnDrawerFecharCaixa");
    if (state.cashSession) {
      if (dot) { dot.classList.remove("closed"); dot.classList.add("ok"); }
      if (txt) txt.textContent = `Caixa #${state.cashSession.id} aberto`;
      if (drawerSum) drawerSum.textContent = `Sessão #${state.cashSession.id} ABERTA · Operador: ${state.cashSession.operador} · Fundo: ${fmtBRL(state.cashSession.valor_inicial)}`;
      if (btnOpen) btnOpen.classList.add("hidden");
      if (btnSup) btnSup.classList.remove("hidden");
      if (btnSan) btnSan.classList.remove("hidden");
      if (btnClose) btnClose.classList.remove("hidden");
    } else {
      if (dot) { dot.classList.remove("ok"); dot.classList.add("closed"); }
      if (txt) txt.textContent = "Caixa fechado";
      if (drawerSum) drawerSum.textContent = "CAIXA FECHADO — abra o caixa para iniciar as vendas.";
      if (btnOpen) btnOpen.classList.remove("hidden");
      if (btnSup) btnSup.classList.add("hidden");
      if (btnSan) btnSan.classList.add("hidden");
      if (btnClose) btnClose.classList.add("hidden");
    }
  } catch {
    const cachedSess = readLocalJson("nortepdv_cache_cash_session_v1", null);
    if (cachedSess) {
      state.cashSession = cachedSess;
      const dot = document.getElementById("balcaoCashDot");
      const txt = document.getElementById("balcaoCashStatusText");
      if (dot) { dot.classList.remove("closed"); dot.classList.add("ok"); }
      if (txt) txt.textContent = `Caixa #${cachedSess.id} (offline)`;
    }
  }
}

let _scannerMatches = [];
let _scannerHighlightIdx = -1;

function hideScannerDropdown() {
  const dd = document.getElementById("scannerDropdown");
  if (dd) dd.classList.add("hidden");
  _scannerMatches = [];
  _scannerHighlightIdx = -1;
}

function updateScannerHighlight() {
  const dd = document.getElementById("scannerDropdown");
  if (!dd) return;
  dd.querySelectorAll(".scanner-item[data-idx]").forEach((el) => {
    const idx = Number(el.getAttribute("data-idx"));
    const active = idx === _scannerHighlightIdx;
    el.style.background = active ? "var(--primary-soft)" : "";
    if (active) el.scrollIntoView({ block: "nearest" });
  });
}

function setupScannerInput() {
  const inp = document.getElementById("balcaoScannerInput");
  const dd = document.getElementById("scannerDropdown");
  if (!inp || !dd) return;

  const getSortedScannerMatches = (ql) =>
    state.products
      .filter(
        (p) =>
          p.nome.toLowerCase().includes(ql) ||
          (p.ean || "").toLowerCase().includes(ql) ||
          (p.codigo_interno || "").toLowerCase().includes(ql) ||
          (p.codigo_balanca || "").toLowerCase().includes(ql)
      )
      .sort((a, b) => {
        const an = a.nome.toLowerCase();
        const bn = b.nome.toLowerCase();
        const aExact = (a.ean || "").toLowerCase() === ql || (a.codigo_interno || "").toLowerCase() === ql ? 0 : 1;
        const bExact = (b.ean || "").toLowerCase() === ql || (b.codigo_interno || "").toLowerCase() === ql ? 0 : 1;
        if (aExact !== bExact) return aExact - bExact;
        const aStart = an.startsWith(ql) ? 0 : 1;
        const bStart = bn.startsWith(ql) ? 0 : 1;
        if (aStart !== bStart) return aStart - bStart;
        return an.localeCompare(bn, "pt-BR");
      });

  const renderScannerDropdown = (matches, rawQuery) => {
    _scannerMatches = matches.slice(0, 10);
    if (!_scannerMatches.length) {
      dd.innerHTML = `<div class="scanner-item"><span class="muted">Nenhum produto encontrado para "${escapeHtml(rawQuery)}".</span><button type="button" class="btn btn-outline btn-sm" onclick="openDiverseItemModal(document.getElementById('balcaoScannerInput')?.value || '')">Vender como diverso</button></div>`;
      dd.classList.remove("hidden");
      return;
    }
    dd.innerHTML = _scannerMatches
      .map(
        (p, idx) => `
      <div class="scanner-item" data-idx="${idx}" onclick="selectFromScanner(${p.id})" onmouseenter="_scannerHighlightIdx=${idx};updateScannerHighlight();">
        <div>
          <strong>${escapeHtml(p.nome)}</strong>
          ${p.preco_promocional ? '<span class="badge badge-amber">PROMOÇÃO</span>' : ""}
          <div class="muted" style="font-size:11.5px;">${escapeHtml(p.ean || p.codigo_interno || "Sem código")} · Estoque: ${p.estoque_atual} ${escapeHtml(p.unidade)}</div>
        </div>
        <strong class="tabular" style="font-size:14px;">${fmtBRL(p.preco_efetivo)}</strong>
      </div>`
      )
      .join("");
    dd.classList.remove("hidden");
    updateScannerHighlight();
  };

  inp.addEventListener("input", () => {
    const q = inp.value.trim().toLowerCase();
    if (!q) {
      hideScannerDropdown();
      return;
    }
    const matches = getSortedScannerMatches(q);
    _scannerHighlightIdx = matches.length === 1 ? 0 : -1;
    renderScannerDropdown(matches, inp.value);
  });

  inp.addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" && _scannerMatches.length) {
      e.preventDefault();
      _scannerHighlightIdx = (_scannerHighlightIdx + 1) % _scannerMatches.length;
      updateScannerHighlight();
      return;
    }
    if (e.key === "ArrowUp" && _scannerMatches.length) {
      e.preventDefault();
      _scannerHighlightIdx = (_scannerHighlightIdx <= 0 ? _scannerMatches.length - 1 : _scannerHighlightIdx - 1);
      updateScannerHighlight();
      return;
    }
    if (e.key !== "Enter") return;
    e.preventDefault();
    const q = inp.value.trim();
    if (!q) return;

    // Se o operador navegou com as setas no dropdown, seleciona o item destacado
    if (_scannerHighlightIdx >= 0 && _scannerMatches[_scannerHighlightIdx] && _scannerMatches.length > 1) {
      selectFromScanner(_scannerMatches[_scannerHighlightIdx].id);
      return;
    }

    const digitsOnly = q.replace(/\D/g, "");
    // 0. Etiqueta de balança EAN-13 começando com '2'
    if (digitsOnly.length === 13 && digitsOnly.startsWith("2")) {
      try {
        const parsed = await api(`/caixa/ler-etiqueta?codigo=${encodeURIComponent(digitsOnly)}`);
        addProductIdToCart(parsed.produto_id, parsed.quantidade_kg);
        toast(`Etiqueta balança: ${parsed.nome} (${parsed.quantidade_kg.toFixed(3)} kg · ${fmtBRL(parsed.valor_calculado)})`, "ok");
        inp.value = "";
        hideScannerDropdown();
        inp.focus();
        return;
      } catch (scaleErr) {
        if (scaleErr && scaleErr.status === 400) {
          toast(scaleErr.message, "error");
          inp.select();
          return;
        }
        // 404: segue busca normal se não for etiqueta cadastrada
      }
    }
    const ql = q.toLowerCase();
    // 1. Match exato por EAN, código interno ou código de balança (leitor de código de barras!)
    let exact = state.products.find(
      (p) =>
        (p.ean && p.ean.toLowerCase() === ql) ||
        (p.codigo_interno && p.codigo_interno.toLowerCase() === ql) ||
        (p.codigo_balanca && p.codigo_balanca.toLowerCase() === ql)
    );
    if (exact) {
      selectFromScanner(exact.id);
      return;
    }

    // 2. Cartão do gerente escaneado diretamente no mesmo leitor dos produtos
    const nameMatches = getSortedScannerMatches(ql);
    if (q.length >= 4 && (!nameMatches.length || q.toUpperCase().startsWith("MGR-") || q.toUpperCase().startsWith("NP-"))) {
      try {
        const grant = await api("/auth/autorizar-gerente", {
          method: "POST",
          body: JSON.stringify({
            permission: "DESCONTO_ACIMA_LIMITE",
            manager_card_code: q,
          }),
        });
        inp.value = "";
        hideScannerDropdown();
        if (!state.cart.length) {
          toast(`Cartão de ${grant.manager_nome} reconhecido! Adicione um produto ao carrinho antes de aplicar desconto.`, "warn");
          inp.focus();
          return;
        }
        openManagerCardQuickDiscountModal(grant);
        return;
      } catch (cardErr) {
        if (cardErr && /PIN do crachá obrigatório/i.test(cardErr.message || "")) {
          inp.value = "";
          hideScannerDropdown();
          openManagerCardPinPromptModal(q);
          return;
        }
        // Não é um cartão de gerente válido; segue fluxo normal de produto
      }
    }

    if (nameMatches.length === 1) {
      selectFromScanner(nameMatches[0].id);
    } else if (nameMatches.length > 1) {
      _scannerHighlightIdx = 0;
      renderScannerDropdown(nameMatches, q);
      toast(`${nameMatches.length} produtos encontrados. Use as setas ↑↓ e Enter ou clique no item desejado.`, "info");
    } else {
      toast(`Produto ou cartão "${q}" não encontrado.`, "error");
    }
  });
}

function openManagerCardPinPromptModal(cardCode) {
  openModal(
    "Confirmar PIN do Crachá do Gerente",
    `<form id="mgrPinPromptForm">
      <div class="alert-box alert-info" style="margin-bottom:10px;">
        Este crachá possui <strong>PIN de segurança (2º fator)</strong>. Informe o PIN numérico do gerente para liberar o desconto pontual.
      </div>
      <div class="field" style="margin-bottom:12px;">
        <label>PIN numérico do gerente (4–6 dígitos)</label>
        <input id="mppPinInput" type="password" inputmode="numeric" minlength="4" maxlength="6" autocomplete="off" required placeholder="••••" />
      </div>
      <button type="submit" class="btn btn-primary btn-block">Validar Crachá + PIN</button>
    </form>`
  );
  setTimeout(() => document.getElementById("mppPinInput")?.focus(), 40);
  document.getElementById("mgrPinPromptForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pin = document.getElementById("mppPinInput")?.value.trim() || "";
    try {
      const grant = await api("/auth/autorizar-gerente", {
        method: "POST",
        body: JSON.stringify({
          permission: "DESCONTO_ACIMA_LIMITE",
          manager_card_code: cardCode,
          manager_pin: pin,
        }),
      });
      closeModal();
      if (!state.cart.length) {
        toast(`Cartão de ${grant.manager_nome} validado! Adicione um produto ao carrinho antes de aplicar desconto.`, "warn");
        document.getElementById("balcaoScannerInput")?.focus();
        return;
      }
      openManagerCardQuickDiscountModal(grant);
    } catch (err) {
      toast(err.message, "error");
      document.getElementById("mppPinInput")?.select();
    }
  });
}

async function loadBalcaoFiscalGroups() {
  try {
    const r = await api("/caixa/grupos-fiscais");
    if (Array.isArray(r?.grupos)) state.fiscalGroups = r.grupos;
  } catch {
    // offline ou indisponível: mantém o que já existe em state.fiscalGroups
  }
}

function selectFromScanner(prodId) {
  addProductIdToCart(prodId);
  const inp = document.getElementById("balcaoScannerInput");
  if (inp) { inp.value = ""; inp.focus(); }
  hideScannerDropdown();
}

function openWeightPromptModal(prod) {
  openModal(
    `Informar Peso — ${prod.nome}`,
    `<form id="weightPromptForm">
      <div class="alert-box alert-info" style="margin-bottom:12px;">
        Preço por ${escapeHtml(prod.unidade || "KG")}: <strong>${fmtBRL(prod.preco_efetivo)}</strong>
        ${prod.codigo_balanca ? ` · PLU Balança: <code>${escapeHtml(prod.codigo_balanca)}</code>` : ""}
      </div>
      <div class="field" style="margin-bottom:10px;">
        <label>Peso na balança (${escapeHtml(prod.unidade || "KG")})</label>
        <input id="wpWeightInput" type="number" step="0.001" min="0.001" value="0.500" required />
      </div>
      <div class="quick-bills-row" style="margin-bottom:12px;">
        <span class="muted" style="font-size:11.5px;">Atalhos:</span>
        <button type="button" class="quick-bill-btn" onclick="setQuickWeight(0.250)">250 g</button>
        <button type="button" class="quick-bill-btn" onclick="setQuickWeight(0.500)">500 g</button>
        <button type="button" class="quick-bill-btn" onclick="setQuickWeight(0.750)">750 g</button>
        <button type="button" class="quick-bill-btn" onclick="setQuickWeight(1.000)">1,000 kg</button>
        <button type="button" class="quick-bill-btn" onclick="setQuickWeight(2.000)">2,000 kg</button>
      </div>
      <div id="wpCalcPreview" class="muted tabular" style="margin-bottom:12px;font-size:14px;">Total estimado: <strong>${fmtBRL(prod.preco_efetivo * 0.5)}</strong></div>
      <button type="submit" class="btn btn-primary btn-block">Adicionar ao carrinho (Enter)</button>
    </form>`
  );
  const inp = document.getElementById("wpWeightInput");
  const updatePrev = () => {
    const kg = Number(inp.value || 0);
    const el = document.getElementById("wpCalcPreview");
    if (el) el.innerHTML = `Total estimado (${kg.toFixed(3)} ${escapeHtml(prod.unidade || "KG")}): <strong>${fmtBRL(kg * prod.preco_efetivo)}</strong>`;
  };
  window.setQuickWeight = (val) => {
    inp.value = val.toFixed(3);
    updatePrev();
    inp.focus();
  };
  inp.addEventListener("input", updatePrev);
  setTimeout(() => { inp.focus(); inp.select(); }, 40);
  document.getElementById("weightPromptForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const kg = Number(inp.value || 0);
    if (kg <= 0) {
      toast("Informe um peso válido maior que zero.", "error");
      return;
    }
    closeModal();
    addProductIdToCart(prod.id, kg);
    document.getElementById("balcaoScannerInput")?.focus();
  });
}

function addProductIdToCart(prodId, customQty = null) {
  hideScannerDropdown();
  const prod = state.products.find((p) => p.id === prodId);
  if (!prod) return;
  const isWeighted = Boolean(prod.vendido_por_peso || ["KG", "G"].includes(String(prod.unidade || "").toUpperCase()));
  if (isWeighted && customQty === null) {
    openWeightPromptModal(prod);
    return;
  }
  const addQty = customQty !== null ? Number(Number(customQty).toFixed(3)) : 1;
  const key = `prod-${prod.id}`;
  const existing = state.cart.find((c) => c.key === key);
  if (existing) {
    existing.quantidade = Number((existing.quantidade + addQty).toFixed(3));
  } else {
    state.cart.push({
      key,
      produto_id: prod.id,
      descricao_avulsa: null,
      nome: prod.nome,
      ean: prod.ean || prod.codigo_interno || "-",
      preco_unitario: prod.preco_efetivo,
      preco_venda: prod.preco_venda,
      promocao_ativa: Boolean(prod.preco_promocional && prod.preco_efetivo < prod.preco_venda),
      quantidade: addQty,
      desconto_item: 0,
      discount_auth_token: null,
      discount_authorized_by: null,
      discount_auth_method: null,
      estoque_atual: prod.estoque_atual,
      unidade: prod.unidade,
      ncm: prod.ncm || "Sem NCM",
      tipo_produto: prod.tipo_produto,
      is_diverso: false,
      vendido_por_peso: isWeighted,
    });
  }
  state.selectedCartKey = key;
  renderBalcaoCart();
}

function openDiverseItemModal(prefillName = "") {
  hideScannerDropdown();
  const fgOpts = (state.fiscalGroups || [])
    .map((g) => `<option value="${g.id}">${escapeHtml(g.nome)} (${escapeHtml(g.csosn_cst)} · CFOP ${escapeHtml(g.cfop_padrao)})</option>`)
    .join("");
  openModal(
    "Adicionar Produto Diverso (Avulso)",
    `<form id="diverseItemForm">
      <div class="field" style="margin-bottom:10px;">
        <label>Descrição do item</label>
        <input id="divNome" type="text" required placeholder="Ex.: Saco de gelo 5kg, Sacola, Serviço..." value="${escapeHtml(prefillName)}" />
      </div>
      <div class="form-row">
        <div class="field"><label>Quantidade</label><input id="divQtd" type="number" step="0.01" min="0.01" value="1" required /></div>
        <div class="field"><label>Preço Unitário (R$)</label><input id="divPreco" type="number" step="0.01" min="0.01" required /></div>
      </div>
      <div class="form-row">
        <div class="field">
          <label>NCM (8 dígitos — opcional para NFC-e)</label>
          <input id="divNcm" type="text" maxlength="10" placeholder="Ex.: 22019000 (padrão 21069090)" />
        </div>
        ${fgOpts ? `<div class="field"><label>Grupo Fiscal (opcional)</label><select id="divFiscalGroup"><option value="">Padrão (Revenda Tributada)</option>${fgOpts}</select></div>` : `<input id="divFiscalGroup" type="hidden" value="" />`}
      </div>
      <p class="muted" style="margin-bottom:12px;">Venda rápida sem cadastro prévio e sem baixar estoque. Informar o NCM garante tributação correta na NFC-e.</p>
      <button type="submit" class="btn btn-primary btn-block">Adicionar ao carrinho</button>
    </form>`
  );
  setTimeout(() => document.getElementById("divNome")?.focus(), 40);
  document.getElementById("diverseItemForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const nome = document.getElementById("divNome").value.trim();
    const qtd = Number(document.getElementById("divQtd").value);
    const preco = Number(document.getElementById("divPreco").value);
    const rawNcm = (document.getElementById("divNcm")?.value || "").replace(/\D/g, "");
    if (rawNcm && rawNcm.length !== 8) {
      toast("NCM do produto diverso deve ter exatamente 8 dígitos (ou fique em branco).", "error");
      return;
    }
    const fgRaw = document.getElementById("divFiscalGroup")?.value || "";
    const key = `div-${Date.now()}`;
    state.cart.push({
      key,
      produto_id: null,
      descricao_avulsa: nome,
      ncm_avulso: rawNcm || null,
      fiscal_group_id_avulso: fgRaw ? Number(fgRaw) : null,
      nome,
      ean: "DIVERSO",
      preco_unitario: preco,
      preco_venda: preco,
      promocao_ativa: false,
      quantidade: qtd,
      desconto_item: 0,
      discount_auth_token: null,
      discount_authorized_by: null,
      discount_auth_method: null,
      estoque_atual: null,
      unidade: "UN",
      ncm: rawNcm || "Avulso",
      tipo_produto: "CONSUMO_IMEDIATO",
      is_diverso: true,
    });
    state.selectedCartKey = key;
    closeModal();
    renderBalcaoCart();
    const inp = document.getElementById("balcaoScannerInput");
    if (inp) { inp.value = ""; inp.focus(); }
  });
}

function userCanDiscountWithoutManager() {
  return Boolean(state.user && ["GERENTE", "ADMIN"].includes(state.user.role));
}

function updateCartItemQty(idx, deltaOrVal, isAbsolute = false) {
  const it = state.cart[idx];
  if (!it) return;
  const next = isAbsolute ? Number(deltaOrVal) : Number((it.quantidade + deltaOrVal).toFixed(3));
  if (next <= 0) {
    requestRemoveCartItem(idx);
    return;
  }
  it.quantidade = next;
  // Se a quantidade mudou e o desconto superou o valor bruto, ajusta com segurança
  const maxBruto = Number((it.preco_unitario * it.quantidade).toFixed(2));
  if (it.desconto_item > maxBruto) {
    it.desconto_item = 0;
    it.discount_auth_token = null;
    it.discount_authorized_by = null;
    it.discount_auth_method = null;
  }
  renderBalcaoCart();
}

function clearBalcaoCart() {
  state.cart = [];
  state.selectedCartKey = null;
  state.checkoutGeneralDiscountPct = 0;
  state.checkoutGeneralDiscountAuth = null;
  hideScannerDropdown();
  const inp = document.getElementById("balcaoScannerInput");
  if (inp) {
    inp.value = "";
    inp.focus();
  }
  renderBalcaoCart();
}

const CANCEL_REASON_PRESETS = [
  "Desistência do cliente",
  "Bipado em duplicidade",
  "Produto errado",
  "Embalagem avariada",
  "Preço divergente",
];

function requestRemoveCartItem(idx) {
  const it = state.cart[idx];
  if (!it) return;
  const lineTotal = Math.max(0, it.preco_unitario * it.quantidade - it.desconto_item);
  openModal(
    `Cancelar item — ${it.nome}`,
    `<form id="cancelCartItemForm">
      <div class="alert-box alert-warn" style="margin-bottom:10px;">
        <strong>${escapeHtml(it.nome)}</strong> · ${it.quantidade} ${escapeHtml(it.unidade || "UN")} · <strong>${fmtBRL(lineTotal)}</strong>
        <div style="font-size:12px;margin-top:3px;">Não precisa de autorização do gerente — informe apenas o motivo para registro na Auditoria.</div>
      </div>
      <div class="field">
        <label>Motivo do cancelamento (obrigatório)</label>
        <input id="cciMotivo" type="text" minlength="3" maxlength="255" required placeholder="Ex.: Cliente desistiu do item" />
      </div>
      <div class="reason-chips">
        ${CANCEL_REASON_PRESETS.map(
          (r) => `<button type="button" class="reason-chip" onclick="document.getElementById('cciMotivo').value='${escapeHtml(r)}';document.getElementById('cciMotivo').focus();">${escapeHtml(r)}</button>`
        ).join("")}
      </div>
      <div class="btn-row" style="justify-content:flex-end;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Voltar</button>
        <button type="submit" class="btn btn-danger">Confirmar cancelamento do item</button>
      </div>
    </form>`
  );
  setTimeout(() => document.getElementById("cciMotivo")?.focus(), 40);
  document.getElementById("cancelCartItemForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const motivo = document.getElementById("cciMotivo").value.trim();
    if (motivo.length < 3) {
      toast("Informe um motivo com ao menos 3 caracteres.", "error");
      return;
    }
    try {
      await api("/caixa/auditar-cancelamento-carrinho", {
        method: "POST",
        body: JSON.stringify({
          tipo: "ITEM",
          motivo,
          produto_id: it.produto_id,
          produto_nome: it.nome,
          quantidade: it.quantidade,
          valor: Number(lineTotal.toFixed(2)),
        }),
      });
    } catch {
      // Mesmo se offline temporariamente, não trava a operação do caixa
    }
    state.cart.splice(idx, 1);
    closeModal();
    renderBalcaoCart();
    toast(`Item "${it.nome}" cancelado (${motivo}).`, "ok");
    document.getElementById("balcaoScannerInput")?.focus();
  });
}

function requestClearBalcaoCart() {
  if (!state.cart.length) {
    toast("O carrinho já está vazio.", "warn");
    return;
  }
  const subtotal = getCartSubtotal();
  const qtd = state.cart.length;
  openModal(
    "Cancelar venda em andamento",
    `<form id="cancelCartAllForm">
      <div class="alert-box alert-warn" style="margin-bottom:10px;">
        <strong>${qtd} ${qtd === 1 ? "item" : "itens"}</strong> no carrinho · Total: <strong>${fmtBRL(subtotal)}</strong>
        <div style="font-size:12px;margin-top:3px;">Não precisa de autorização do gerente — o motivo fica salvo na Auditoria.</div>
      </div>
      <div class="field">
        <label>Motivo do cancelamento da venda (obrigatório)</label>
        <input id="ccaMotivo" type="text" minlength="3" maxlength="255" required placeholder="Ex.: Cliente esqueceu a carteira / desistiu da compra" />
      </div>
      <div class="reason-chips">
        ${CANCEL_REASON_PRESETS.map(
          (r) => `<button type="button" class="reason-chip" onclick="document.getElementById('ccaMotivo').value='${escapeHtml(r)}';document.getElementById('ccaMotivo').focus();">${escapeHtml(r)}</button>`
        ).join("")}
      </div>
      <div class="btn-row" style="justify-content:flex-end;">
        <button type="button" class="btn btn-outline" onclick="closeModal()">Voltar</button>
        <button type="submit" class="btn btn-danger">Confirmar cancelamento da venda</button>
      </div>
    </form>`
  );
  setTimeout(() => document.getElementById("ccaMotivo")?.focus(), 40);
  document.getElementById("cancelCartAllForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const motivo = document.getElementById("ccaMotivo").value.trim();
    if (motivo.length < 3) {
      toast("Informe um motivo com ao menos 3 caracteres.", "error");
      return;
    }
    const itensPayload = state.cart.map((it) => ({
      produto_id: it.produto_id,
      produto_nome: it.nome,
      quantidade: it.quantidade,
      valor: Number(Math.max(0, it.preco_unitario * it.quantidade - it.desconto_item).toFixed(2)),
    }));
    try {
      await api("/caixa/auditar-cancelamento-carrinho", {
        method: "POST",
        body: JSON.stringify({
          tipo: "CARRINHO",
          motivo,
          valor: subtotal,
          itens: itensPayload,
        }),
      });
    } catch {
      // Não trava o caixa
    }
    closeModal();
    clearBalcaoCart();
    toast(`Venda cancelada no caixa (${motivo}).`, "ok");
  });
}

function openItemDiscountModal(idx) {
  const it = state.cart[idx];
  if (!it) return;
  const bruto = Number((it.preco_unitario * it.quantidade).toFixed(2));
  const needsMgr = !userCanDiscountWithoutManager();

  openModal(
    `Desconto no item — ${it.nome}`,
    `<form id="itemDiscountForm">
      <div class="alert-box alert-info" style="margin-bottom:10px;">
        <strong>${escapeHtml(it.nome)}</strong> · ${it.quantidade} ${escapeHtml(it.unidade || "UN")} × ${fmtBRL(it.preco_unitario)} = <strong>${fmtBRL(bruto)}</strong>
        ${it.desconto_item > 0 ? `<div style="margin-top:3px;">Desconto atual: <strong>${fmtBRL(it.desconto_item)}</strong>${it.discount_authorized_by ? ` (autorizado por ${escapeHtml(it.discount_authorized_by)})` : ""}</div>` : ""}
      </div>

      <div class="form-row">
        <div class="field">
          <label>Tipo do desconto</label>
          <select id="dmType" onchange="updateItemDiscountPreview()">
            <option value="BRL">Valor em Reais (R$)</option>
            <option value="PCT">Percentual (%)</option>
          </select>
        </div>
        <div class="field">
          <label>Valor do desconto</label>
          <input id="dmValue" type="number" step="0.01" min="0" value="${it.desconto_item > 0 ? it.desconto_item.toFixed(2) : ""}" placeholder="Ex.: 2.00" oninput="updateItemDiscountPreview()" required />
        </div>
      </div>

      <div id="dmPreview" class="muted tabular" style="margin-bottom:10px;font-size:13.5px;">Informe o valor do desconto acima.</div>

      ${needsMgr ? `
      <div class="mgr-auth-box">
        <div style="font-weight:800;font-size:13px;margin-bottom:4px;">Autorização pontual do Gerente (uso único)</div>
        <div class="muted" style="font-size:12px;margin-bottom:10px;">
          A conta do operador <strong>${escapeHtml(state.user?.nome || state.user?.username || "")}</strong> permanece conectada. Para outro desconto será pedida nova autorização.
        </div>
        <div class="mgr-auth-tabs">
          <button type="button" class="mgr-auth-tab active" id="dmTabCard" onclick="switchDiscountAuthMode('card')">💳 Cartão do Gerente (Leitor)</button>
          <button type="button" class="mgr-auth-tab" id="dmTabPass" onclick="switchDiscountAuthMode('pass')">🔑 Login e Senha</button>
        </div>
        <div id="dmPaneCard" class="mgr-card-scan-zone">
          <div class="form-row" style="margin:0;">
            <div class="field" style="margin:0;flex:2;">
              <label>Passe o cartão do gerente no mesmo leitor de produtos</label>
              <input id="dmCardCode" type="password" autocomplete="off" placeholder="Bipe o código do cartão do gerente e pressione Enter..." />
            </div>
            <div class="field" style="margin:0;max-width:140px;">
              <label>PIN (se configurado)</label>
              <input id="dmCardPin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="4–6 dígitos" />
            </div>
          </div>
        </div>
        <div id="dmPanePass" class="form-row hidden" style="margin:0;">
          <div class="field"><label>Login do Gerente</label><input id="dmMgrUser" type="text" autocomplete="off" placeholder="gerente" /></div>
          <div class="field"><label>Senha do Gerente</label><input id="dmMgrPass" type="password" autocomplete="off" placeholder="••••••" /></div>
        </div>
      </div>` : ""}

      <div class="btn-row" style="justify-content:space-between;margin-top:12px;">
        ${it.desconto_item > 0 ? `<button type="button" class="btn btn-outline btn-sm" onclick="removeItemDiscount(${idx})">Remover desconto</button>` : `<span></span>`}
        <div class="btn-row">
          <button type="button" class="btn btn-outline" onclick="closeModal()">Cancelar</button>
          <button type="submit" class="btn btn-primary">${needsMgr ? "Autorizar e aplicar desconto" : "Aplicar desconto"}</button>
        </div>
      </div>
    </form>`
  );

  let authMode = "card";
  window.switchDiscountAuthMode = (mode) => {
    authMode = mode;
    document.getElementById("dmTabCard")?.classList.toggle("active", mode === "card");
    document.getElementById("dmTabPass")?.classList.toggle("active", mode === "pass");
    document.getElementById("dmPaneCard")?.classList.toggle("hidden", mode !== "card");
    document.getElementById("dmPanePass")?.classList.toggle("hidden", mode !== "pass");
    if (mode === "card") document.getElementById("dmCardCode")?.focus();
    else document.getElementById("dmMgrUser")?.focus();
  };

  window.updateItemDiscountPreview = () => {
    const t = document.getElementById("dmType")?.value || "BRL";
    const raw = Math.max(0, Number(document.getElementById("dmValue")?.value || 0));
    const descBrl = t === "PCT" ? Number(((bruto * Math.min(100, raw)) / 100).toFixed(2)) : Number(Math.min(bruto, raw).toFixed(2));
    const pct = bruto > 0 ? Number(((descBrl / bruto) * 100).toFixed(1)) : 0;
    const novo = Number(Math.max(0, bruto - descBrl).toFixed(2));
    const el = document.getElementById("dmPreview");
    if (el) {
      el.innerHTML = `Desconto de <strong>${fmtBRL(descBrl)} (${pct}%)</strong> · De ${fmtBRL(bruto)} para <strong style="color:var(--success);">${fmtBRL(novo)}</strong>`;
    }
  };

  window.removeItemDiscount = (i) => {
    const item = state.cart[i];
    if (!item) return;
    item.desconto_item = 0;
    item.discount_auth_token = null;
    item.discount_authorized_by = null;
    item.discount_auth_method = null;
    closeModal();
    renderBalcaoCart();
    toast("Desconto do item removido.", "ok");
    document.getElementById("balcaoScannerInput")?.focus();
  };

  updateItemDiscountPreview();
  setTimeout(() => document.getElementById("dmValue")?.focus(), 40);

  document.getElementById("itemDiscountForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const t = document.getElementById("dmType").value;
    const raw = Math.max(0, Number(document.getElementById("dmValue").value || 0));
    const descBrl = t === "PCT" ? Number(((bruto * Math.min(100, raw)) / 100).toFixed(2)) : Number(raw.toFixed(2));
    if (descBrl > bruto + 0.001) {
      toast(`O desconto não pode ultrapassar o valor do item (${fmtBRL(bruto)}).`, "error");
      return;
    }
    if (descBrl <= 0) {
      window.removeItemDiscount(idx);
      return;
    }

    if (needsMgr) {
      const cardCode = document.getElementById("dmCardCode")?.value.trim() || "";
      const cardPin = document.getElementById("dmCardPin")?.value.trim() || "";
      const mgrUser = document.getElementById("dmMgrUser")?.value.trim() || "";
      const mgrPass = document.getElementById("dmMgrPass")?.value || "";
      const payload = { permission: "DESCONTO_ACIMA_LIMITE" };
      if (authMode === "card" && cardCode) {
        payload.manager_card_code = cardCode;
        if (cardPin) payload.manager_pin = cardPin;
      } else if (mgrUser && mgrPass) {
        payload.manager_username = mgrUser;
        payload.manager_password = mgrPass;
      } else if (cardCode) {
        payload.manager_card_code = cardCode;
        if (cardPin) payload.manager_pin = cardPin;
      } else {
        toast("Passe o cartão do gerente ou informe login e senha do gerente.", "error");
        return;
      }
      try {
        const res = await api("/auth/autorizar-gerente", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        it.desconto_item = descBrl;
        it.discount_auth_token = res.auth_token;
        it.discount_authorized_by = res.manager_nome;
        it.discount_auth_method = res.metodo;
        closeModal();
        renderBalcaoCart();
        toast(`Desconto de ${fmtBRL(descBrl)} autorizado por ${res.manager_nome} (${res.metodo === "CARTAO" ? "cartão" : "senha"} · uso único).`, "ok");
        document.getElementById("balcaoScannerInput")?.focus();
      } catch (err) {
        toast(err.message, "error");
        if (authMode === "card") {
          const c = document.getElementById("dmCardCode");
          if (c) { c.value = ""; c.focus(); }
        }
      }
      return;
    }

    it.desconto_item = descBrl;
    it.discount_auth_token = null;
    it.discount_authorized_by = state.user?.nome || state.user?.username || null;
    it.discount_auth_method = "DIRETO";
    closeModal();
    renderBalcaoCart();
    toast(`Desconto de ${fmtBRL(descBrl)} aplicado em ${it.nome}.`, "ok");
    document.getElementById("balcaoScannerInput")?.focus();
  });
}

function openManagerCardQuickDiscountModal(grant) {
  const itemOptions = state.cart
    .map((it, idx) => {
      const bruto = Number((it.preco_unitario * it.quantidade).toFixed(2));
      const sel = it.key === state.selectedCartKey ? "selected" : "";
      return `<option value="item:${idx}" ${sel}>Item: ${escapeHtml(it.nome)} (${fmtBRL(bruto)})</option>`;
    })
    .join("");

  openModal(
    "Cartão do Gerente Reconhecido — Aplicar 1 Desconto",
    `<form id="cardQuickDiscountForm">
      <div class="alert-box alert-success" style="margin-bottom:12px;">
        <strong>💳 Cartão autorizado: ${escapeHtml(grant.manager_nome)}</strong> (uso único)
        <div style="font-size:12px;margin-top:3px;">Sessão mantida no operador <strong>${escapeHtml(state.user?.nome || state.user?.username || "")}</strong>. Após aplicar este desconto, outro desconto exigirá nova leitura.</div>
      </div>
      <div class="field" style="margin-bottom:10px;">
        <label>Onde aplicar este desconto?</label>
        <select id="cqdTarget" onchange="updateCardQuickDiscountMode()">
          ${itemOptions}
          <option value="geral">Desconto geral da venda (%)</option>
        </select>
      </div>
      <div class="form-row">
        <div class="field" id="cqdTypeWrap">
          <label>Tipo</label>
          <select id="cqdType">
            <option value="BRL">Valor em R$</option>
            <option value="PCT">Percentual (%)</option>
          </select>
        </div>
        <div class="field">
          <label id="cqdValueLabel">Valor do desconto</label>
          <input id="cqdValue" type="number" step="0.01" min="0.01" required placeholder="Ex.: 5.00" />
        </div>
      </div>
      <div class="btn-row" style="justify-content:flex-end;margin-top:12px;">
        <button type="button" class="btn btn-outline" onclick="closeModal();document.getElementById('balcaoScannerInput')?.focus();">Cancelar</button>
        <button type="submit" class="btn btn-success">Aplicar desconto autorizado</button>
      </div>
    </form>`
  );

  window.updateCardQuickDiscountMode = () => {
    const target = document.getElementById("cqdTarget")?.value || "";
    const isGeral = target === "geral";
    const typeWrap = document.getElementById("cqdTypeWrap");
    const lbl = document.getElementById("cqdValueLabel");
    if (typeWrap) typeWrap.classList.toggle("hidden", isGeral);
    if (lbl) lbl.textContent = isGeral ? "Desconto geral (%)" : "Valor do desconto";
  };
  updateCardQuickDiscountMode();
  setTimeout(() => document.getElementById("cqdValue")?.focus(), 40);

  document.getElementById("cardQuickDiscountForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const target = document.getElementById("cqdTarget").value;
    const raw = Number(document.getElementById("cqdValue").value || 0);
    if (raw <= 0) {
      toast("Informe um desconto maior que zero.", "error");
      return;
    }
    if (target === "geral") {
      const pct = Math.min(99.9, raw);
      state.checkoutGeneralDiscountPct = pct;
      state.checkoutGeneralDiscountAuth = {
        auth_token: grant.auth_token,
        manager_nome: grant.manager_nome,
        manager_username: grant.manager_username,
        metodo: grant.metodo,
      };
      closeModal();
      renderBalcaoCart();
      toast(`Desconto geral de ${pct}% pré-autorizado por ${grant.manager_nome} (via cartão · uso único).`, "ok");
      document.getElementById("balcaoScannerInput")?.focus();
      return;
    }
    const idx = Number(target.split(":")[1]);
    const it = state.cart[idx];
    if (!it) return;
    const bruto = Number((it.preco_unitario * it.quantidade).toFixed(2));
    const t = document.getElementById("cqdType").value;
    const descBrl = t === "PCT" ? Number(((bruto * Math.min(100, raw)) / 100).toFixed(2)) : Number(raw.toFixed(2));
    if (descBrl > bruto + 0.001) {
      toast(`O desconto não pode ultrapassar ${fmtBRL(bruto)}.`, "error");
      return;
    }
    it.desconto_item = descBrl;
    it.discount_auth_token = grant.auth_token;
    it.discount_authorized_by = grant.manager_nome;
    it.discount_auth_method = grant.metodo;
    closeModal();
    renderBalcaoCart();
    toast(`Desconto de ${fmtBRL(descBrl)} em ${it.nome} autorizado por ${grant.manager_nome} (cartão · uso único).`, "ok");
    document.getElementById("balcaoScannerInput")?.focus();
  });
}

function getCartSubtotal() {
  return Number(
    state.cart.reduce((acc, it) => acc + Math.max(0, it.preco_unitario * it.quantidade - it.desconto_item), 0).toFixed(2)
  );
}

function renderBalcaoItemDetail() {
  const box = document.getElementById("balcaoItemDetail");
  if (!box) return;
  const item = state.cart.find((c) => c.key === state.selectedCartKey) || state.cart[state.cart.length - 1];
  if (!item) {
    box.innerHTML = `<div class="muted" style="padding:18px 0;text-align:center;">O produto que você passar aparece aqui com preço, promoção FEFO, estoque disponível e situação fiscal.</div>`;
    return;
  }
  const lineTotal = Math.max(0, item.preco_unitario * item.quantidade - item.desconto_item);
  box.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:10px;">
      <div>
        <div style="font-size:17px;font-weight:800;">${escapeHtml(item.nome)}</div>
        <div class="muted">${escapeHtml(item.ean)} · NCM: ${escapeHtml(item.ncm)}</div>
      </div>
      ${item.is_diverso ? '<span class="badge badge-blue">DIVERSO</span>' : item.promocao_ativa ? '<span class="badge badge-amber">PROMO FEFO</span>' : '<span class="badge badge-green">ATIVO</span>'}
    </div>
    <div class="grid-2" style="gap:10px;">
      <div class="kpi" style="padding:11px 13px;">
        <div class="kpi-label">Preço Unitário</div>
        <div class="kpi-val tabular" style="font-size:19px;">${fmtBRL(item.preco_unitario)}</div>
        ${item.promocao_ativa ? `<div class="kpi-desc">Normal: <s>${fmtBRL(item.preco_venda)}</s></div>` : ""}
      </div>
      <div class="kpi" style="padding:11px 13px;">
        <div class="kpi-label">Total da Linha</div>
        <div class="kpi-val tabular" style="font-size:19px;">${fmtBRL(lineTotal)}</div>
        <div class="kpi-desc">${item.quantidade} ${escapeHtml(item.unidade)} ${item.desconto_item > 0 ? `· Desc ${fmtBRL(item.desconto_item)}` : ""}</div>
      </div>
    </div>
    <div class="muted" style="margin-top:10px;">
      ${item.is_diverso ? "Item avulso (sem controle de estoque)." : `Estoque disponível: <strong>${item.estoque_atual} ${escapeHtml(item.unidade)}</strong> · Regra de validade: <strong>${escapeHtml(item.tipo_produto)}</strong>`}
    </div>
  `;
}

function renderBalcaoCart() {
  const body = document.getElementById("balcaoCartBody");
  const badge = document.getElementById("balcaoCartCountBadge");
  const mItens = document.getElementById("balcaoMetricItens");
  const mUn = document.getElementById("balcaoMetricUnidades");
  const tVal = document.getElementById("balcaoTotalVal");
  const tSub = document.getElementById("balcaoSubtotalHint");
  const btnCheckout = document.getElementById("btnOpenCheckoutModal");

  const subtotal = getCartSubtotal();
  const geralPct = Number(state.checkoutGeneralDiscountPct || 0);
  const totalWithGeral = Number((subtotal * (1 - geralPct / 100)).toFixed(2));
  const totalUnidades = state.cart.reduce((a, b) => a + b.quantidade, 0);

  if (badge) badge.textContent = `${state.cart.length} ${state.cart.length === 1 ? "item" : "itens"}`;
  if (mItens) mItens.textContent = String(state.cart.length);
  if (mUn) mUn.textContent = Number(totalUnidades.toFixed(2)).toString();
  if (tVal) tVal.textContent = fmtBRL(totalWithGeral);
  if (tSub) {
    if (!state.cart.length) tSub.textContent = "Nenhum item adicionado";
    else if (geralPct > 0) tSub.textContent = `Subtotal ${fmtBRL(subtotal)} · Desc. geral ${geralPct}% autorizado`;
    else tSub.textContent = `Subtotal pronto para cobrança (F4)`;
  }
  if (btnCheckout) btnCheckout.disabled = state.cart.length === 0;

  if (!body) return;
  if (!state.cart.length) {
    body.innerHTML = `<tr><td colspan="6" style="text-align:center;padding:28px 12px;" class="muted">Nada no carrinho ainda. Passe o leitor de código de barras ou toque em um item em <strong>Mais vendidos</strong> abaixo.</td></tr>`;
  } else {
    body.innerHTML = state.cart
      .map((it, idx) => {
        const tot = Math.max(0, it.preco_unitario * it.quantidade - it.desconto_item);
        const sel = it.key === state.selectedCartKey ? 'style="background:var(--primary-soft);"' : "";
        const discCell = it.desconto_item > 0
          ? `<div style="display:flex;flex-direction:column;gap:2px;align-items:flex-start;">
               <span class="badge badge-amber">−${fmtBRL(it.desconto_item)}</span>
               <button type="button" class="btn btn-outline btn-sm" style="padding:2px 7px;font-size:11px;" onclick="event.stopPropagation();openItemDiscountModal(${idx})">Alterar</button>
             </div>`
          : `<button type="button" class="btn btn-outline btn-sm" onclick="event.stopPropagation();openItemDiscountModal(${idx})">% Desconto</button>`;
        return `<tr ${sel} onclick="state.selectedCartKey='${escapeHtml(it.key)}';renderBalcaoItemDetail();">
          <td>
            <strong>${escapeHtml(it.nome)}</strong>
            ${it.promocao_ativa ? '<span class="badge badge-amber">PROMO</span>' : ""}
            ${it.is_diverso ? '<span class="badge badge-blue">DIVERSO</span>' : ""}
            <div class="muted" style="font-size:11px;">${escapeHtml(it.ean)}${it.discount_authorized_by ? ` · Desc. aut. ${escapeHtml(it.discount_authorized_by)}` : ""}</div>
          </td>
          <td>
            <div style="display:flex;align-items:center;gap:4px;">
              <button type="button" class="btn btn-outline btn-sm" onclick="event.stopPropagation();updateCartItemQty(${idx},-1)">−</button>
              <input type="number" step="0.01" min="0.01" value="${it.quantidade}" style="width:58px;text-align:center;padding:5px;" onclick="event.stopPropagation()" onchange="updateCartItemQty(${idx},this.value,true)" />
              <button type="button" class="btn btn-outline btn-sm" onclick="event.stopPropagation();updateCartItemQty(${idx},1)">+</button>
            </div>
          </td>
          <td class="tabular">${fmtBRL(it.preco_unitario)}</td>
          <td>${discCell}</td>
          <td class="tabular text-right"><strong>${fmtBRL(tot)}</strong></td>
          <td><button type="button" class="btn btn-danger btn-sm" title="Cancelar item (pede motivo)" onclick="event.stopPropagation();requestRemoveCartItem(${idx})">✕</button></td>
        </tr>`;
      })
      .join("");
  }
  renderBalcaoItemDetail();
}

/* ======================== MODAL DE CHECKOUT (F4) ======================== */
function openCheckoutModal() {
  if (!state.cart.length) {
    toast("Adicione ao menos um item no carrinho antes de finalizar.", "error");
    return;
  }
  if (!state.cashSession && state.isOnline !== false && navigator.onLine) {
    toast("O caixa está fechado. Abra o caixa no menu ≡ Operações primeiro.", "error");
    openCashModal();
    return;
  }
  const subtotal = getCartSubtotal();
  const initialPct = Number(state.checkoutGeneralDiscountPct || 0);
  const initialTotal = Number((subtotal * (1 - initialPct / 100)).toFixed(2));
  const needsMgr = !userCanDiscountWithoutManager();
  state.checkoutPayments = [{ forma: "PIX", valor: initialTotal, parcelas: 1 }];
  const emitirPadrao = Boolean(state.storeSettings && state.storeSettings.emitir_nfce_ao_cobrar);

  const custOpts = state.customers
    .map((c) => `<option value="${c.id}">${escapeHtml(c.nome)} ${c.cpf_cnpj ? `(${escapeHtml(c.cpf_cnpj)})` : ""}</option>`)
    .join("");

  const discountControlHtml = needsMgr
    ? `<div class="field">
         <label>Desconto Geral (%) · requer gerente</label>
         <div style="display:flex;gap:6px;align-items:center;">
           <input id="ckDiscountPct" type="number" step="0.5" min="0" max="99.9" value="${initialPct}" readonly style="width:90px;background:var(--surface-alt);" />
           <button type="button" class="btn btn-outline btn-sm" id="btnToggleCkMgrDiscount" onclick="toggleCkGeneralDiscountAuthBox()">${initialPct > 0 ? "Novo desconto" : "Autorizar desconto"}</button>
           ${initialPct > 0 ? `<button type="button" class="btn btn-outline btn-sm" onclick="clearCheckoutGeneralDiscount()">✕</button>` : ""}
         </div>
         <div id="ckGeneralDiscountStatus" class="muted" style="font-size:11.5px;margin-top:4px;">
           ${state.checkoutGeneralDiscountAuth ? `<span class="badge badge-green">Aut. ${escapeHtml(state.checkoutGeneralDiscountAuth.manager_nome)} (${state.checkoutGeneralDiscountAuth.metodo === "CARTAO" ? "cartão" : "senha"} · uso único)</span>` : "Qualquer desconto exige autorização pontual do gerente."}
         </div>
       </div>`
    : `<div class="field">
         <label>Desconto Geral (%)</label>
         <input id="ckDiscountPct" type="number" step="0.5" min="0" max="99.9" value="${initialPct}" oninput="state.checkoutGeneralDiscountPct=Math.min(99.9, Math.max(0, Number(this.value||0)));recalcCheckoutModal()" />
       </div>`;

  const customerFieldHtml = canAccessTab("clientes")
    ? `<div class="field">
         <label>Cliente (opcional · CPF/CNPJ na nota)</label>
         <select id="ckCustomerId">
           <option value="">Consumidor não identificado</option>
           ${custOpts}
         </select>
       </div>`
    : `<div class="field">
         <label>CPF / CNPJ na nota (opcional)</label>
         <input id="ckCpfNota" type="text" placeholder="Somente números ou deixe vazio" />
         <input id="ckCustomerId" type="hidden" value="" />
       </div>`;

  openModal(
    "Finalizar Venda & Pagamento (F4)",
    `<form id="checkoutForm">
      <div class="ck-scroll-body">
        <div class="form-row">
          ${discountControlHtml}
          ${customerFieldHtml}
        </div>

        ${needsMgr ? `
        <div id="ckManagerBox" class="mgr-auth-box hidden">
          <div style="font-weight:800;font-size:13px;margin-bottom:4px;">Autorizar Desconto Geral (uso único · sem trocar conta)</div>
          <div class="form-row" style="margin-bottom:8px;">
            <div class="field"><label>Percentual de desconto (%)</label><input id="ckAuthPct" type="number" step="0.5" min="0.1" max="99.9" placeholder="Ex.: 5" /></div>
            <div class="field">
              <label>Forma de autorização</label>
              <div class="mgr-auth-tabs" style="margin:0;">
                <button type="button" class="mgr-auth-tab active" id="ckAuthTabCard" onclick="switchCkAuthMode('card')">💳 Cartão</button>
                <button type="button" class="mgr-auth-tab" id="ckAuthTabPass" onclick="switchCkAuthMode('pass')">🔑 Senha</button>
              </div>
            </div>
          </div>
          <div id="ckAuthPaneCard" class="mgr-card-scan-zone" style="margin-bottom:8px;">
            <div class="form-row" style="margin:0;">
              <div class="field" style="margin:0;flex:2;">
                <label>Passe o cartão do gerente no leitor de produtos</label>
                <input id="ckMgrCard" type="password" autocomplete="off" placeholder="Bipe o cartão do gerente aqui..." onkeydown="if(event.key==='Enter'){event.preventDefault();authorizeCheckoutGeneralDiscount();}" />
              </div>
              <div class="field" style="margin:0;max-width:140px;">
                <label>PIN (se configurado)</label>
                <input id="ckMgrPin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="4–6 dígitos" onkeydown="if(event.key==='Enter'){event.preventDefault();authorizeCheckoutGeneralDiscount();}" />
              </div>
            </div>
          </div>
          <div id="ckAuthPanePass" class="form-row hidden" style="margin-bottom:8px;">
            <div class="field"><label>Login do Gerente</label><input id="ckMgrUser" type="text" autocomplete="off" placeholder="gerente" /></div>
            <div class="field"><label>Senha do Gerente</label><input id="ckMgrPass" type="password" autocomplete="off" placeholder="••••••" /></div>
          </div>
          <div class="btn-row" style="justify-content:flex-end;">
            <button type="button" class="btn btn-outline btn-sm" onclick="toggleCkGeneralDiscountAuthBox(false)">Cancelar</button>
            <button type="button" class="btn btn-primary btn-sm" onclick="authorizeCheckoutGeneralDiscount()">Confirmar autorização deste desconto</button>
          </div>
        </div>` : ""}

        <div class="balcao-total-card" style="padding:14px 16px;margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div>
              <div style="font-size:11.5px;color:var(--banner-muted);">TOTAL A COBRAR</div>
              <div class="muted" id="ckSubtotalLabel" style="color:var(--banner-muted);">Subtotal: ${fmtBRL(subtotal)}</div>
            </div>
            <div class="tabular" id="ckTotalLabel" style="font-size:28px;font-weight:800;color:var(--banner-val);">${fmtBRL(initialTotal)}</div>
          </div>
        </div>

        <div style="margin-bottom:12px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
            <strong style="font-size:13.5px;">Formas de Pagamento (aceita pagamento dividido)</strong>
            <button type="button" class="btn btn-outline btn-sm" onclick="addCheckoutPaymentRow()">+ Dividir pagamento</button>
          </div>
          <div id="ckPaymentsList"></div>
          <div id="ckQuickBillsRow" class="quick-bills-row"></div>
          <div class="muted tabular" id="ckPayStatusLine" style="margin-top:8px;"></div>
          <div id="ckChangeBreakdown" class="change-breakdown hidden"></div>
        </div>

        <label class="switch-row" style="margin-bottom:6px;">
          <div>
            <strong>Emitir NFC-e automaticamente após cobrar</strong>
            <span>Gera XML e DANFE PDF no modo configurado (Simulador ou Focus NFe).</span>
          </div>
          <input type="checkbox" id="ckEmitNfce" ${emitirPadrao ? "checked" : ""} />
        </label>
      </div>

      <div class="ck-sticky-footer">
        <button type="submit" class="btn btn-success btn-lg btn-block">Confirmar Venda</button>
      </div>
    </form>`,
    true
  );

  renderCheckoutPayments();
  document.getElementById("checkoutForm").addEventListener("submit", submitCheckoutSale);
}

function getCheckoutTotal() {
  const sub = getCartSubtotal();
  const pct = Math.min(100, Math.max(0, Number(document.getElementById("ckDiscountPct")?.value || 0)));
  return Number((sub * (1 - pct / 100)).toFixed(2));
}

let ckAuthMode = "card";

function toggleCkGeneralDiscountAuthBox(forceShow = null) {
  const box = document.getElementById("ckManagerBox");
  if (!box) return;
  const show = forceShow !== null ? forceShow : box.classList.contains("hidden");
  box.classList.toggle("hidden", !show);
  if (show) {
    const pctInp = document.getElementById("ckAuthPct");
    if (pctInp) { pctInp.value = state.checkoutGeneralDiscountPct > 0 ? state.checkoutGeneralDiscountPct : ""; pctInp.focus(); }
  }
}

function switchCkAuthMode(mode) {
  ckAuthMode = mode;
  document.getElementById("ckAuthTabCard")?.classList.toggle("active", mode === "card");
  document.getElementById("ckAuthTabPass")?.classList.toggle("active", mode === "pass");
  document.getElementById("ckAuthPaneCard")?.classList.toggle("hidden", mode !== "card");
  document.getElementById("ckAuthPanePass")?.classList.toggle("hidden", mode !== "pass");
  if (mode === "card") document.getElementById("ckMgrCard")?.focus();
  else document.getElementById("ckMgrUser")?.focus();
}

function clearCheckoutGeneralDiscount() {
  state.checkoutGeneralDiscountPct = 0;
  state.checkoutGeneralDiscountAuth = null;
  const inp = document.getElementById("ckDiscountPct");
  if (inp) inp.value = 0;
  const st = document.getElementById("ckGeneralDiscountStatus");
  if (st) st.textContent = "Qualquer desconto exige autorização pontual do gerente.";
  recalcCheckoutModal();
  renderBalcaoCart();
}

async function authorizeCheckoutGeneralDiscount() {
  const pct = Number(document.getElementById("ckAuthPct")?.value || 0);
  if (pct <= 0 || pct > 99.9) {
    toast("Informe um percentual de desconto válido (entre 0,1% e 99,9%).", "error");
    return;
  }
  const cardCode = document.getElementById("ckMgrCard")?.value.trim() || "";
  const cardPin = document.getElementById("ckMgrPin")?.value.trim() || "";
  const mgrUser = document.getElementById("ckMgrUser")?.value.trim() || "";
  const mgrPass = document.getElementById("ckMgrPass")?.value || "";
  const payload = { permission: "DESCONTO_ACIMA_LIMITE" };
  if (ckAuthMode === "card" && cardCode) {
    payload.manager_card_code = cardCode;
    if (cardPin) payload.manager_pin = cardPin;
  } else if (mgrUser && mgrPass) {
    payload.manager_username = mgrUser;
    payload.manager_password = mgrPass;
  } else if (cardCode) {
    payload.manager_card_code = cardCode;
    if (cardPin) payload.manager_pin = cardPin;
  } else {
    toast("Passe o cartão do gerente ou informe login e senha do gerente.", "error");
    return;
  }

  try {
    const res = await api("/auth/autorizar-gerente", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.checkoutGeneralDiscountPct = pct;
    state.checkoutGeneralDiscountAuth = {
      auth_token: res.auth_token,
      manager_nome: res.manager_nome,
      manager_username: res.manager_username,
      metodo: res.metodo,
    };
    const inp = document.getElementById("ckDiscountPct");
    if (inp) inp.value = pct;
    const st = document.getElementById("ckGeneralDiscountStatus");
    if (st) {
      st.innerHTML = `<span class="badge badge-green">Aut. ${escapeHtml(res.manager_nome)} (${res.metodo === "CARTAO" ? "cartão" : "senha"} · uso único)</span>`;
    }
    const cInp = document.getElementById("ckMgrCard");
    if (cInp) cInp.value = "";
    const pInp = document.getElementById("ckMgrPass");
    if (pInp) pInp.value = "";
    toggleCkGeneralDiscountAuthBox(false);
    recalcCheckoutModal();
    renderBalcaoCart();
    toast(`Desconto geral de ${pct}% autorizado por ${res.manager_nome} (uso único).`, "ok");
  } catch (err) {
    toast(err.message, "error");
    if (ckAuthMode === "card") {
      const cInp = document.getElementById("ckMgrCard");
      if (cInp) { cInp.value = ""; cInp.focus(); }
    }
  }
}

function recalcCheckoutModal() {
  const total = getCheckoutTotal();
  const tEl = document.getElementById("ckTotalLabel");
  if (tEl) tEl.textContent = fmtBRL(total);
  if (state.checkoutPayments.length === 1) {
    state.checkoutPayments[0].valor = total;
  }
  renderCheckoutPayments();
}

function addCheckoutPaymentRow() {
  const total = getCheckoutTotal();
  if (state.checkoutPayments.length === 1 && Number(state.checkoutPayments[0].valor) >= total) {
    // Divide ao meio automaticamente para facilitar o pagamento dividido em 1 clique
    const half = Number((total / 2).toFixed(2));
    const rest = Number((total - half).toFixed(2));
    state.checkoutPayments[0].valor = half;
    const secondForma = state.checkoutPayments[0].forma === "DINHEIRO" ? "PIX" : "DINHEIRO";
    state.checkoutPayments.push({ forma: secondForma, valor: rest, parcelas: 1 });
  } else {
    const paid = state.checkoutPayments.reduce((a, p) => a + Number(p.valor || 0), 0);
    const rest = Math.max(0.01, Number((total - paid).toFixed(2)));
    state.checkoutPayments.push({ forma: "DINHEIRO", valor: rest, parcelas: 1 });
  }
  renderCheckoutPayments();
}

function computeChangeBreakdown(changeAmount) {
  let cents = Math.round(Number(changeAmount || 0) * 100);
  if (cents <= 0) return [];
  const denoms = [
    { label: "R$ 200", c: 20000 },
    { label: "R$ 100", c: 10000 },
    { label: "R$ 50", c: 5000 },
    { label: "R$ 20", c: 2000 },
    { label: "R$ 10", c: 1000 },
    { label: "R$ 5", c: 500 },
    { label: "R$ 2", c: 200 },
    { label: "R$ 1", c: 100 },
    { label: "R$ 0,50", c: 50 },
    { label: "R$ 0,25", c: 25 },
    { label: "R$ 0,10", c: 10 },
    { label: "R$ 0,05", c: 5 },
    { label: "R$ 0,01", c: 1 },
  ];
  const out = [];
  for (const d of denoms) {
    const qty = Math.floor(cents / d.c);
    if (qty > 0) {
      out.push({ label: d.label, qty });
      cents -= qty * d.c;
    }
  }
  return out;
}

function applyQuickCashBill(mode, amount) {
  const total = getCheckoutTotal();
  let cashIdx = state.checkoutPayments.findIndex((p) => p.forma === "DINHEIRO");
  if (cashIdx === -1) {
    if (state.checkoutPayments.length === 1) {
      state.checkoutPayments[0].forma = "DINHEIRO";
      cashIdx = 0;
    } else {
      state.checkoutPayments.push({ forma: "DINHEIRO", valor: 0, parcelas: 1 });
      cashIdx = state.checkoutPayments.length - 1;
    }
  }
  const otherPaid = state.checkoutPayments.reduce((acc, p, idx) => (idx === cashIdx ? acc : acc + Number(p.valor || 0)), 0);
  const rest = Math.max(0, Number((total - otherPaid).toFixed(2)));
  if (mode === "exact") {
    state.checkoutPayments[cashIdx].valor = rest;
  } else if (mode === "set") {
    state.checkoutPayments[cashIdx].valor = Number(amount);
  } else if (mode === "add") {
    state.checkoutPayments[cashIdx].valor = Number(((Number(state.checkoutPayments[cashIdx].valor) || 0) + Number(amount)).toFixed(2));
  }
  renderCheckoutPayments();
}

function onCheckoutPaymentAmountInput(idx, rawVal) {
  const val = Number(rawVal) || 0;
  if (!state.checkoutPayments[idx]) return;
  state.checkoutPayments[idx].valor = val;
  const lastIdx = state.checkoutPayments.length - 1;
  if (state.checkoutPayments.length >= 2 && idx < lastIdx) {
    const total = getCheckoutTotal();
    const sumOthers = state.checkoutPayments.reduce(
      (acc, p, i) => (i === lastIdx ? acc : acc + (Number(p.valor) || 0)),
      0
    );
    const remaining = Math.max(0, Number((total - sumOthers).toFixed(2)));
    state.checkoutPayments[lastIdx].valor = remaining;
    const lastInput = document.getElementById(`ckPayAmt-${lastIdx}`);
    if (lastInput && document.activeElement !== lastInput) {
      lastInput.value = remaining.toFixed(2);
    }
  }
  updateCheckoutPayStatus();
}

function renderCheckoutPayments() {
  const box = document.getElementById("ckPaymentsList");
  const billsEl = document.getElementById("ckQuickBillsRow");
  if (!box) return;
  box.innerHTML = state.checkoutPayments
    .map(
      (p, i) => `
    <div style="display:grid;grid-template-columns:1.3fr 1fr 0.7fr auto;gap:8px;margin-bottom:8px;align-items:center;">
      <select onchange="state.checkoutPayments[${i}].forma=this.value;renderCheckoutPayments();">
        ${["PIX", "DINHEIRO", "DEBITO", "CREDITO", "VALE"]
          .map((f) => `<option value="${f}" ${p.forma === f ? "selected" : ""}>${f}</option>`)
          .join("")}
      </select>
      <input id="ckPayAmt-${i}" type="number" step="0.01" min="${state.checkoutPayments.length > 1 && i > 0 ? "0" : "0.01"}" value="${Number(p.valor || 0).toFixed(2)}" oninput="onCheckoutPaymentAmountInput(${i}, this.value)" />
      <input type="number" min="1" max="12" value="${p.parcelas}" ${p.forma !== "CREDITO" ? "disabled" : ""} onchange="state.checkoutPayments[${i}].parcelas=Math.max(1,Number(this.value)||1);" title="Parcelas" />
      <button type="button" class="btn btn-outline btn-sm" ${state.checkoutPayments.length === 1 ? "disabled" : ""} onclick="state.checkoutPayments.splice(${i},1);recalcCheckoutModal();">✕</button>
    </div>`
    )
    .join("");

  if (billsEl) {
    billsEl.innerHTML = `
      <span class="muted" style="font-size:11.5px;font-weight:700;">Dinheiro rápido:</span>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('exact', 0)">Valor exato</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('set', 10)">R$ 10</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('set', 20)">R$ 20</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('set', 50)">R$ 50</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('set', 100)">R$ 100</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('set', 200)">R$ 200</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('add', 5)">+R$ 5</button>
      <button type="button" class="quick-bill-btn" onclick="applyQuickCashBill('add', 10)">+R$ 10</button>
    `;
  }
  updateCheckoutPayStatus();
}

function updateCheckoutPayStatus() {
  const statusEl = document.getElementById("ckPayStatusLine");
  const breakdownEl = document.getElementById("ckChangeBreakdown");
  if (!statusEl) return;
  const total = getCheckoutTotal();
  const paid = Number(state.checkoutPayments.reduce((a, p) => a + Number(p.valor || 0), 0).toFixed(2));
  const paidCash = Number(
    state.checkoutPayments
      .filter((p) => (p.forma || "").toUpperCase() === "DINHEIRO")
      .reduce((a, p) => a + Number(p.valor || 0), 0)
      .toFixed(2)
  );
  const diff = Number((paid - total).toFixed(2));
  if (diff > 0 && diff > paidCash + 0.01) {
    statusEl.innerHTML = `Recebido: <strong>${fmtBRL(paid)}</strong> · <strong style="color:var(--danger);">Troco (${fmtBRL(diff)}) excede o valor em DINHEIRO (${fmtBRL(paidCash)})!</strong>`;
    if (breakdownEl) breakdownEl.classList.add("hidden");
  } else if (diff >= 0) {
    statusEl.innerHTML = `Recebido: <strong>${fmtBRL(paid)}</strong> · Troco: <strong style="color:var(--success);font-size:15px;">${fmtBRL(diff)}</strong>`;
    if (breakdownEl) {
      if (diff > 0) {
        const parts = computeChangeBreakdown(diff);
        breakdownEl.classList.remove("hidden");
        breakdownEl.innerHTML = `
          <strong>Sugestão de troco (${fmtBRL(diff)}):</strong>
          <div class="change-chips">
            ${parts.map((pt) => `<span class="change-chip">${pt.qty}× ${pt.label}</span>`).join("")}
          </div>
        `;
      } else {
        breakdownEl.classList.add("hidden");
      }
    }
  } else {
    statusEl.innerHTML = `Recebido: <strong>${fmtBRL(paid)}</strong> · Falta: <strong style="color:var(--danger);">${fmtBRL(Math.abs(diff))}</strong>`;
    if (breakdownEl) breakdownEl.classList.add("hidden");
  }
}

function generateClientSaleId() {
  const ts = Date.now().toString(36).toUpperCase();
  const rnd = Math.random().toString(36).slice(2, 7).toUpperCase();
  return `OFF-${ts}-${rnd}`;
}

function enqueueOfflineSale(salePayload, meta, emitNfce, cpfNota = null) {
  const queue = getOfflineQueue();
  const entry = {
    client_sale_id: salePayload.client_sale_id,
    data_offline: salePayload.data_offline,
    owner_username: state.user?.username || meta?.operador || null,
    payload: salePayload,
    emit_nfce: Boolean(emitNfce),
    cpf_cnpj: cpfNota || null,
    resumo: meta,
    status: "PENDENTE",
    erro: null,
  };
  queue.push(entry);
  saveOfflineQueue(queue);
  // Atualiza estoque local em memória para o caixa refletir imediatamente
  const cachedProds = readLocalJson(OFFLINE_KEYS.products, state.products);
  state.products = applyOfflineStockToProducts(cachedProds);
  const cachedBest = readLocalJson(OFFLINE_KEYS.bestsellers, state.bestsellers);
  state.bestsellers = applyOfflineStockToProducts(cachedBest);
  renderBestsellersGrid();
  return entry;
}

async function syncOfflineSalesQueue(manual = false) {
  if (!state.token || !canAccessBalcao()) return { synced: 0, errors: 0 };
  const allQueue = getOfflineQueue();
  const myQueue = getUserOfflineQueue();
  if (!myQueue.length) {
    if (manual) {
      const otherCount = allQueue.length - myQueue.length;
      toast(
        otherCount > 0
          ? `Nenhuma venda offline sua pendente (${otherCount} pertence(m) a outro operador).`
          : "Nenhuma venda pendente na fila offline.",
        "info"
      );
    }
    return { synced: 0, errors: 0 };
  }
  if (state.isSyncingOffline) return { synced: 0, errors: 0 };

  state.isSyncingOffline = true;
  try {
    // Testa conectividade rápida antes de enviar lote
    const ping = await fetch("/health", { cache: "no-store" });
    if (!ping.ok) throw new Error("Servidor indisponível");
    updateConnectivityUI(true);

    const res = await api("/caixa/sincronizar-offline", {
      method: "POST",
      body: JSON.stringify({
        abrir_caixa_se_fechado: true,
        vendas: myQueue.map((q) => q.payload),
      }),
    });

    const resultById = new Map();
    for (const r of res.resultados || []) {
      if (r.client_sale_id) resultById.set(r.client_sale_id, r);
    }

    const myIds = new Set(myQueue.map((q) => q.client_sale_id));
    const remaining = allQueue.filter((q) => !myIds.has(q.client_sale_id));
    let nfceOk = 0;
    for (const entry of myQueue) {
      const r = resultById.get(entry.client_sale_id);
      if (!r || r.status === "ERRO") {
        remaining.push({
          ...entry,
          status: "ERRO",
          erro: r?.erro || "Erro desconhecido na sincronização.",
        });
      } else if (r.status === "SINCRONIZADA" && entry.emit_nfce && r.sale_id) {
        try {
          await api("/fiscal/emitir", {
            method: "POST",
            body: JSON.stringify({
              sale_id: r.sale_id,
              modelo: "65",
              cpf_cnpj: entry.cpf_cnpj || null,
            }),
          });
          nfceOk += 1;
        } catch {
          // Venda já está segura no servidor; NFC-e pode ser emitida depois na aba Notas Fiscais
        }
      }
    }

    saveOfflineQueue(remaining);
    const totalSynced = (res.sincronizadas || 0) + (res.ja_sincronizadas || 0);
    if (totalSynced > 0) {
      const nfceTxt = nfceOk > 0 ? ` (${nfceOk} NFC-e emitida${nfceOk > 1 ? "s" : ""})` : "";
      toast(`Sincronização concluída: ${totalSynced} venda(s) offline enviada(s) ao sistema${nfceTxt}!`, "ok");
      await Promise.all([loadCatalogProducts(), loadBestsellers(), refreshCashSession()]);
      if (!document.getElementById("caixaDrawerBackdrop")?.classList.contains("hidden")) {
        await loadRecentSalesDrawer();
      }
    } else if (manual && res.com_erro > 0) {
      toast(`${res.com_erro} venda(s) com pendência na sincronização. Abra a Fila Offline para revisar.`, "warn");
    }
    return { synced: totalSynced, errors: res.com_erro || 0 };
  } catch (err) {
    if (isNetworkFailure(err)) {
      updateConnectivityUI(false);
      if (manual) toast("Ainda sem conexão com o servidor. As vendas continuam protegidas na fila offline.", "warn");
    } else if (manual) {
      toast(`Falha ao sincronizar fila offline: ${err.message}`, "error");
    }
    return { synced: 0, errors: myQueue.length };
  } finally {
    state.isSyncingOffline = false;
  }
}

function removeOfflineQueueItemById(clientSaleId) {
  const queue = getOfflineQueue();
  const uname = state.user?.username || "";
  const isMgr = ["ADMIN", "GERENTE"].includes(state.user?.role || "");
  const next = queue.filter((q) => {
    if (q.client_sale_id !== clientSaleId) return true;
    if (!isMgr && q.owner_username && uname && q.owner_username !== uname) return true;
    return false;
  });
  if (next.length === queue.length) return;
  saveOfflineQueue(next);
  openOfflineQueueModal();
  toast("Registro removido da fila local.", "info");
}

function openOfflineQueueModal() {
  const isMgr = ["ADMIN", "GERENTE"].includes(state.user?.role || "");
  const queue = isMgr ? getOfflineQueue() : getUserOfflineQueue();
  const rows = queue
    .map(
      (q) => `<tr>
      <td><code>${escapeHtml(q.client_sale_id)}</code><div class="muted" style="font-size:10.5px;">@${escapeHtml(q.owner_username || q.resumo?.operador || "-")}</div></td>
      <td>${fmtDate(q.data_offline)}</td>
      <td class="tabular"><strong>${fmtBRL(q.resumo?.total || 0)}</strong></td>
      <td>${escapeHtml(q.resumo?.formas || "-")}</td>
      <td>
        ${q.status === "ERRO"
          ? `<span class="badge badge-red">Pendência</span><div class="muted" style="font-size:11px;margin-top:2px;">${escapeHtml(q.erro || "")}</div>`
          : `<span class="badge badge-amber">Aguardando rede</span>`}
      </td>
      <td>
        <button type="button" class="btn btn-outline btn-sm" data-sale-id="${escapeHtml(q.client_sale_id)}" onclick="removeOfflineQueueItemById(this.dataset.saleId)" title="Descartar da fila local">Remover</button>
      </td>
    </tr>`
    )
    .join("");

  openModal(
    `Fila Offline do Caixa (${queue.length})`,
    `<div class="alert-box ${queue.length ? "alert-warn" : "alert-info"}" style="margin-bottom:12px;">
      ${queue.length
        ? "Quando a internet cair, o Caixa continua vendendo normalmente usando o catálogo em cache e salva as vendas aqui. Assim que a conexão voltar, tudo é enviado automaticamente ao servidor sem duplicar vendas."
        : "Nenhuma venda pendente na fila offline. Tudo já está sincronizado com o sistema geral."}
    </div>
    <div class="btn-row" style="margin-bottom:12px;">
      <button type="button" class="btn btn-primary btn-sm" onclick="syncOfflineSalesQueue(true).then(() => openOfflineQueueModal())" ${queue.length ? "" : "disabled"}>↻ Sincronizar agora</button>
      <button type="button" class="btn btn-outline btn-sm" onclick="closeModal()">Fechar</button>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Código Offline</th><th>Data/Hora</th><th>Total</th><th>Pagamento</th><th>Status</th><th>Ação</th></tr></thead>
        <tbody>${rows || '<tr><td colspan="6" class="muted">Fila vazia.</td></tr>'}</tbody>
      </table>
    </div>`,
    true
  );
}

function startConnectivityMonitor() {
  updateConnectivityUI(navigator.onLine);
  window.addEventListener("online", () => {
    updateConnectivityUI(true);
    toast("Conexão restabelecida! Verificando vendas offline...", "info");
    syncOfflineSalesQueue(false);
  });
  window.addEventListener("offline", () => {
    updateConnectivityUI(false);
    toast("Sem internet: Caixa entrou em modo contingência offline.", "warn");
  });
  setInterval(async () => {
    if (!state.token || !canAccessBalcao()) return;
    const hasPending = getUserOfflineQueue().length > 0;
    if (!hasPending && state.isOnline !== false) return;
    try {
      const r = await fetch("/health", { cache: "no-store" });
      if (r.ok) {
        updateConnectivityUI(true);
        if (hasPending) await syncOfflineSalesQueue(false);
      }
    } catch {
      updateConnectivityUI(false);
    }
  }, 15000);
}

async function submitCheckoutSale(e) {
  e.preventDefault();
  const desconto_geral_pct = Number(document.getElementById("ckDiscountPct").value || 0);
  const custVal = document.getElementById("ckCustomerId").value;
  const customer_id = custVal ? Number(custVal) : null;
  const emitirNfce = Boolean(document.getElementById("ckEmitNfce").checked);

  const manager_auth_tokens = [];
  for (const it of state.cart) {
    if (it.desconto_item > 0 && it.discount_auth_token) {
      manager_auth_tokens.push(it.discount_auth_token);
    }
  }
  if (desconto_geral_pct > 0 && state.checkoutGeneralDiscountAuth?.auth_token) {
    manager_auth_tokens.push(state.checkoutGeneralDiscountAuth.auth_token);
  }

  const totalVenda = getCheckoutTotal();
  if (totalVenda <= 0) {
    toast("O total da venda deve ser maior que R$ 0,00 (desconto de 100% não é permitido no caixa).", "error");
    return;
  }
  const activePayments = state.checkoutPayments
    .filter((p) => Number(p.valor || 0) > 0)
    .map((p) => ({
      forma: p.forma,
      valor: Number(p.valor),
      parcelas: p.forma === "CREDITO" ? Number(p.parcelas || 1) : 1,
    }));
  if (!activePayments.length) {
    toast("Informe pelo menos uma forma de pagamento com valor maior que R$ 0,00.", "error");
    return;
  }
  const totalPago = Number(activePayments.reduce((a, p) => a + Number(p.valor || 0), 0).toFixed(2));
  const totalDinheiro = Number(
    activePayments
      .filter((p) => (p.forma || "").toUpperCase() === "DINHEIRO")
      .reduce((a, p) => a + Number(p.valor || 0), 0)
      .toFixed(2)
  );
  const trocoCalc = Math.max(0, Number((totalPago - totalVenda).toFixed(2)));
  if (totalPago + 0.01 < totalVenda) {
    toast(`Pagamento insuficiente. Falta ${fmtBRL(totalVenda - totalPago)}.`, "error");
    return;
  }
  if (trocoCalc > totalDinheiro + 0.01) {
    toast(`Troco (${fmtBRL(trocoCalc)}) excede o valor pago em DINHEIRO (${fmtBRL(totalDinheiro)}). Ajuste o valor do PIX/Cartão.`, "error");
    return;
  }

  const clientSaleId = generateClientSaleId();
  const nowIso = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  const basePayload = {
    client_sale_id: clientSaleId,
    customer_id,
    desconto_geral_pct,
    manager_auth_tokens,
    itens: state.cart.map((it) => ({
      produto_id: it.produto_id,
      descricao_avulsa: it.descricao_avulsa,
      ...(it.produto_id === null
        ? {
            preco_unitario: it.preco_unitario,
            ...(it.ncm_avulso ? { ncm_avulso: it.ncm_avulso } : {}),
            ...(it.fiscal_group_id_avulso ? { fiscal_group_id_avulso: it.fiscal_group_id_avulso } : {}),
          }
        : {}),
      quantidade: it.quantidade,
      desconto_item: it.desconto_item,
    })),
    pagamentos: activePayments,
  };

  const cpfNota = document.getElementById("ckCpfNota")?.value?.trim() || null;

  try {
    const sale = await api("/venda", {
      method: "POST",
      body: JSON.stringify(basePayload),
    });

    let doc = null;
    let msg = `Venda #${sale.id} concluída (${fmtBRL(sale.total)})${sale.troco > 0 ? ` · Troco: ${fmtBRL(sale.troco)}` : ""}!`;
    if (emitirNfce) {
      try {
        doc = await api("/fiscal/emitir", {
          method: "POST",
          body: JSON.stringify({ sale_id: sale.id, modelo: "65", cpf_cnpj: cpfNota }),
        });
        msg += ` NFC-e #${doc.numero} (${doc.modo}).`;
      } catch (ferr) {
        toast(`Venda gravada, mas erro na NFC-e: ${ferr.message}`, "error");
      }
    }
    const cartSnapshot = state.cart.map((it) => ({ ...it }));
    const paySnapshot = activePayments.map((p) => ({ ...p }));
    toast(msg, "ok");
    clearBalcaoCart();
    openPostSaleReceiptModal(sale, doc, cartSnapshot, paySnapshot);
    await Promise.all([loadCatalogProducts(), loadBestsellers(), loadCustomersCache()]);
  } catch (err) {
    if (isNetworkFailure(err)) {
      const hasDiscount = desconto_geral_pct > 0 || state.cart.some((it) => Number(it.desconto_item || 0) > 0);
      const isOperator = state.user?.role === "OPERADOR";
      if (isOperator && hasDiscount && manager_auth_tokens.length === 0) {
        toast("Em modo offline, descontos de operador exigem autorização prévia do gerente. Remova o desconto ou reconecte.", "error");
        return;
      }
      const formasTxt = activePayments.map((p) => p.forma).join(" + ");
      enqueueOfflineSale(
        { ...basePayload, data_offline: nowIso },
        {
          total: totalVenda,
          troco: trocoCalc,
          itens_count: state.cart.length,
          formas: formasTxt,
          operador: state.user?.username || "operador",
        },
        emitirNfce,
        cpfNota
      );
      toast(
        `Sem internet: venda ${clientSaleId} (${fmtBRL(totalVenda)}) salva offline${trocoCalc > 0 ? ` · Troco: ${fmtBRL(trocoCalc)}` : ""}! Será sincronizada ao reconectar.`,
        "warn"
      );
      closeModal();
      clearBalcaoCart();
      return;
    }
    toast(err.message, "error");
  }
}

/* ======================== CONSULTA PREÇO & DRAWER CAIXA ======================== */
function openPriceLookupModal() {
  openModal(
    "Consulta Rápida de Preço (sem vender)",
    `<div class="btn-row" style="margin-bottom:12px;">
      <input id="plInput" type="text" placeholder="Bipe o EAN ou digite o nome..." style="flex:1;" />
      <button type="button" class="btn btn-primary" onclick="runPriceLookup()">Consultar</button>
    </div>
    <div id="plResult" class="muted">Digite ou passe o leitor e clique em Consultar.</div>`
  );
  const inp = document.getElementById("plInput");
  inp.focus();
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); runPriceLookup(); } });
}

async function runPriceLookup() {
  const q = document.getElementById("plInput").value.trim();
  if (!q) return;
  const box = document.getElementById("plResult");
  try {
    const items = await api(`/caixa/consulta-preco?q=${encodeURIComponent(q)}`);
    renderPriceLookupItems(box, q, items);
  } catch (err) {
    if (isNetworkFailure(err) && state.products.length) {
      const ql = q.toLowerCase();
      const localItems = state.products
        .filter((p) => p.nome.toLowerCase().includes(ql) || (p.ean || "").toLowerCase().includes(ql) || (p.codigo_interno || "").toLowerCase().includes(ql))
        .slice(0, 15)
        .map((p) => ({ ...p, promocao_ativa: Boolean(p.preco_promocional && p.preco_efetivo < p.preco_venda) }));
      renderPriceLookupItems(box, q, localItems, true);
      return;
    }
    toast(err.message, "error");
  }
}

function renderPriceLookupItems(box, q, items, fromCache = false) {
  if (!items.length) {
    box.innerHTML = `<div class="muted">Nenhum produto encontrado para "${escapeHtml(q)}".</div>`;
    return;
  }
  box.innerHTML = `${fromCache ? '<div class="alert-box alert-warn" style="margin-bottom:8px;">Consulta via catálogo em cache (modo offline).</div>' : ""}<table><thead><tr><th>Produto</th><th>EAN</th><th>Normal</th><th>Efetivo</th><th>Estoque</th></tr></thead><tbody>
    ${items.map((p) => `<tr>
      <td><strong>${escapeHtml(p.nome)}</strong> ${p.promocao_ativa ? '<span class="badge badge-amber">PROMO</span>' : ""}</td>
      <td>${escapeHtml(p.ean || p.codigo_interno || "-")}</td>
      <td class="tabular">${fmtBRL(p.preco_venda)}</td>
      <td class="tabular"><strong>${fmtBRL(p.preco_efetivo)}</strong></td>
      <td class="tabular">${p.estoque_atual} ${escapeHtml(p.unidade)}</td>
    </tr>`).join("")}
  </tbody></table>`;
}

async function openCaixaDrawer() {
  document.getElementById("caixaDrawerBackdrop").classList.remove("hidden");
  await refreshCashSession();
  await loadRecentSalesDrawer();
}

function closeCaixaDrawer() {
  document.getElementById("caixaDrawerBackdrop").classList.add("hidden");
}

async function loadRecentSalesDrawer() {
  const body = document.getElementById("drawerRecentSalesBody");
  if (!body) return;
  try {
    const sales = await api("/vendas?limit=15");
    if (!sales.length) {
      body.innerHTML = `<tr><td colspan="5" class="muted">Nenhuma venda registrada ainda.</td></tr>`;
      return;
    }
    body.innerHTML = sales
      .map(
        (s) => `<tr>
        <td>#${s.id}</td>
        <td style="font-size:12px;">${fmtDate(s.data)}</td>
        <td class="tabular"><strong>${fmtBRL(s.total)}</strong></td>
        <td><span class="badge ${s.status === "CONCLUIDA" ? "badge-green" : "badge-red"}">${escapeHtml(s.status)}</span></td>
        <td>
          ${s.status === "CONCLUIDA" ? `<button type="button" class="btn btn-danger btn-sm" onclick="openCancelSaleModal(${s.id})">Cancelar</button>` : "-"}
        </td>
      </tr>`
      )
      .join("");
  } catch (err) {
    body.innerHTML = `<tr><td colspan="5" class="muted">${escapeHtml(err.message)}</td></tr>`;
  }
}

function openCashModal() {
  openModal(
    "Abrir Caixa",
    `<form id="openCashForm">
      <div class="field" style="margin-bottom:12px;"><label>Fundo de troco inicial (R$)</label><input id="ocValor" type="number" step="0.01" min="0" value="100.00" required /></div>
      <button type="submit" class="btn btn-primary btn-block">Confirmar Abertura</button>
    </form>`
  );
  document.getElementById("openCashForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/caixa/abrir", { method: "POST", body: JSON.stringify({ valor_inicial: Number(document.getElementById("ocValor").value) }) });
      closeModal();
      await refreshCashSession();
      toast("Caixa aberto com sucesso!", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openPostSaleReceiptModal(sale, fiscalDoc, items, payments) {
  const storeName = state.storeSettings?.nome_fantasia || "NortePDV";
  const razao = state.storeSettings?.razao_social || "NORTEPDV COMERCIO LTDA";
  const lines = (items || [])
    .map((it) => {
      const sub = Number((it.preco_unitario * it.quantidade - (it.desconto_item || 0)).toFixed(2));
      return `<div class="receipt-line"><span>${escapeHtml(it.nome)} (${it.quantidade}× ${fmtBRL(it.preco_unitario)})</span><strong>${fmtBRL(sub)}</strong></div>`;
    })
    .join("");
  const payLines = (payments || [])
    .map((p) => `<div class="receipt-line"><span>${escapeHtml(p.forma)}${p.parcelas > 1 ? ` (${p.parcelas}x)` : ""}</span><span>${fmtBRL(p.valor)}</span></div>`)
    .join("");

  const receiptHtml = `
    <div class="receipt-paper" id="postSaleReceiptPaper">
      <div style="text-align:center;margin-bottom:8px;">
        <strong>${escapeHtml(storeName)}</strong><br/>
        <span style="font-size:11px;">${escapeHtml(razao)}</span><br/>
        <span style="font-size:11px;">COMPROVANTE NÃO FISCAL · VENDA #${sale.id}</span><br/>
        <span style="font-size:11px;">${fmtDate(sale.data || new Date().toISOString())}</span>
      </div>
      <div style="border-top:1px dashed #999;border-bottom:1px dashed #999;padding:6px 0;margin:6px 0;">
        ${lines}
      </div>
      ${sale.desconto_total > 0 ? `<div class="receipt-line"><span>Descontos</span><span>− ${fmtBRL(sale.desconto_total)}</span></div>` : ""}
      <div class="receipt-line" style="font-size:14px;margin-top:4px;"><strong>TOTAL</strong><strong>${fmtBRL(sale.total)}</strong></div>
      <div style="border-top:1px dashed #999;padding-top:6px;margin-top:6px;">
        ${payLines}
        ${sale.troco > 0 ? `<div class="receipt-line"><strong>TROCO</strong><strong>${fmtBRL(sale.troco)}</strong></div>` : ""}
      </div>
      ${fiscalDoc ? `<div style="margin-top:8px;text-align:center;font-size:11px;">NFC-e #${fiscalDoc.numero} · Série ${fiscalDoc.serie} (${escapeHtml(fiscalDoc.modo)})</div>` : ""}
      <div style="margin-top:8px;text-align:center;font-size:11px;">Obrigado pela preferência!</div>
    </div>
    <div class="btn-row" style="margin-top:14px;justify-content:center;">
      <button type="button" class="btn btn-outline btn-sm" onclick="printPostSaleReceipt()">🖨️ Imprimir recibo</button>
      ${fiscalDoc ? `<button type="button" class="btn btn-outline btn-sm" onclick="downloadAuthFile('/fiscal/documentos/${fiscalDoc.id}/danfe', 'danfe_${fiscalDoc.numero}.pdf')">📄 Baixar DANFE</button>` : ""}
      <button type="button" id="btnNextSaleFocus" class="btn btn-primary" onclick="closeModal();document.getElementById('balcaoScannerInput')?.focus();">✓ Nova venda (Enter)</button>
    </div>`;

  openModal(`Venda #${sale.id} concluída!`, receiptHtml, false);
  if (state.storeSettings?.imprimir_automatico) {
    setTimeout(() => printPostSaleReceipt(), 120);
  }
  setTimeout(() => document.getElementById("btnNextSaleFocus")?.focus(), 60);
}

function printPostSaleReceipt() {
  const paper = document.getElementById("postSaleReceiptPaper");
  if (!paper) return;
  const w = window.open("", "_blank", "width=360,height=560");
  if (!w) { toast("Permita pop-ups para imprimir o recibo.", "warn"); return; }
  w.document.write(`<!doctype html><html><head><title>Recibo NortePDV</title><style>body{font-family:monospace;font-size:12px;margin:10px;width:72mm;} .receipt-line{display:flex;justify-content:space-between;gap:8px;margin:2px 0;}</style></head><body>${paper.innerHTML}</body></html>`);
  w.document.close();
  w.focus();
  w.print();
}

function openMovementModal(tipo) {
  const isSangria = tipo === "sangria";
  const needsMgr = isSangria && state.user?.role === "OPERADOR";
  openModal(
    isSangria ? "Registrar Sangria (−)" : "Registrar Suprimento (+)",
    `<form id="cashMovForm">
      <div class="field" style="margin-bottom:10px;"><label>Valor (R$)</label><input id="cmValor" type="number" step="0.01" min="0.01" required /></div>
      <div class="field" style="margin-bottom:10px;"><label>Motivo obrigatório</label><input id="cmMotivo" type="text" minlength="3" required placeholder="${isSangria ? "Ex.: Envio ao cofre" : "Ex.: Troco adicional"}" /></div>
      ${needsMgr ? `
      <div class="mgr-auth-box" style="margin-bottom:12px;">
        <div style="font-weight:800;font-size:12.5px;margin-bottom:6px;">Autorização do Gerente para Sangria</div>
        <div class="form-row" style="margin-bottom:8px;">
          <div class="field" style="flex:2;">
            <label>💳 Cartão do Gerente (bipe no leitor)</label>
            <input id="cmMgrCard" type="password" autocomplete="off" placeholder="Passe o cartão do gerente ou use login/senha abaixo" />
          </div>
          <div class="field" style="max-width:130px;">
            <label>PIN (opcional)</label>
            <input id="cmMgrPin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="4–6 dígitos" />
          </div>
        </div>
        <div class="form-row">
          <div class="field"><label>🔑 Login Gerente</label><input id="cmMgrU" type="text" autocomplete="off" placeholder="opcional se usar cartão" /></div>
          <div class="field"><label>Senha Gerente</label><input id="cmMgrP" type="password" autocomplete="off" /></div>
        </div>
      </div>` : ""}
      <button type="submit" class="btn ${isSangria ? "btn-danger" : "btn-warning"} btn-block">Confirmar</button>
    </form>`
  );
  document.getElementById("cashMovForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/${tipo}`, {
        method: "POST",
        body: JSON.stringify({
          valor: Number(document.getElementById("cmValor").value),
          motivo: document.getElementById("cmMotivo").value.trim(),
          manager_card_code: document.getElementById("cmMgrCard")?.value.trim() || null,
          manager_pin: document.getElementById("cmMgrPin")?.value.trim() || null,
          manager_username: document.getElementById("cmMgrU")?.value.trim() || null,
          manager_password: document.getElementById("cmMgrP")?.value || null,
        }),
      });
      closeModal();
      toast(`${isSangria ? "Sangria" : "Suprimento"} registrado!`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

function openCloseCashModal() {
  let pendingRecount = false;
  let needsManagerClose = false;
  openModal(
    "Fechamento Cego de Caixa",
    `<div class="alert-box alert-warn">Conte o dinheiro físico na gaveta e informe o valor exato. Para operadores, a conferência da diferença fica restrita ao gerente/administrador.</div>
     <div id="ccRecountAlert" class="alert-box alert-danger hidden" style="margin-bottom:10px;"></div>
     <form id="closeCashForm">
      <div class="field" style="margin-bottom:12px;"><label>Valor contado na gaveta (R$)</label><input id="ccValor" type="number" step="0.01" min="0" required /></div>
      <div id="ccManagerAuthBox" class="mgr-auth-box hidden" style="margin-bottom:12px;">
        <div style="font-weight:800;font-size:12.5px;margin-bottom:6px;">Autorização do Gerente (divergência acima de R$ 50,00)</div>
        <div class="muted" style="font-size:11.5px;margin-bottom:8px;">Sem revelar o saldo esperado. Bipe o crachá do gerente (com PIN se configurado) ou informe login e senha do gerente.</div>
        <div class="form-row" style="margin-bottom:8px;">
          <div class="field" style="flex:2;"><label>💳 Cartão do Gerente</label><input id="ccMgrCard" type="password" autocomplete="off" placeholder="Passe o crachá do gerente" /></div>
          <div class="field" style="max-width:130px;"><label>PIN (se configurado)</label><input id="ccMgrPin" type="password" inputmode="numeric" maxlength="6" autocomplete="off" placeholder="4–6 dígitos" /></div>
        </div>
        <div class="form-row">
          <div class="field"><label>🔑 Login Gerente</label><input id="ccMgrUser" type="text" autocomplete="off" placeholder="gerente" /></div>
          <div class="field"><label>Senha Gerente</label><input id="ccMgrPass" type="password" autocomplete="off" /></div>
        </div>
      </div>
      <button type="submit" id="ccSubmitBtn" class="btn btn-primary btn-block">Encerrar Sessão &amp; Conferir</button>
    </form>`
  );
  document.getElementById("closeCashForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = Number(document.getElementById("ccValor").value);
    const payload = { valor_contado: val, confirmar_diferenca: pendingRecount };
    if (needsManagerClose) {
      const c = document.getElementById("ccMgrCard")?.value.trim() || "";
      const pin = document.getElementById("ccMgrPin")?.value.trim() || "";
      const u = document.getElementById("ccMgrUser")?.value.trim() || "";
      const p = document.getElementById("ccMgrPass")?.value || "";
      if (c) {
        payload.manager_card_code = c;
        if (pin) payload.manager_pin = pin;
      } else if (u && p) {
        payload.manager_username = u;
        payload.manager_password = p;
      }
    }
    try {
      const res = await api("/caixa/fechar", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await refreshCashSession();
      if (res.fechamento_cego || res.valor_esperado === null) {
        const payRows = Object.entries(res.por_forma_pagamento || {})
          .map(([k, v]) => `<tr><td><strong>${escapeHtml(k)}</strong></td><td class="tabular text-right">${fmtBRL(v)}</td></tr>`)
          .join("");
        openModal(
          `Caixa #${res.id} Encerrado (Fechamento Cego)`,
          `<div class="alert-box alert-info" style="margin-bottom:12px;">
            Fechamento registrado com sucesso! O valor contado foi gravado e a conferência de dinheiro/quebra de caixa fica disponível exclusivamente para o <strong>Gerente</strong> e o <strong>Administrador</strong> em <em>Gestão → Caixas</em>.
          </div>
          <div class="grid-2" style="margin-bottom:12px;">
            <div class="kpi"><div class="kpi-label">Valor Contado Informado</div><div class="kpi-val tabular">${fmtBRL(res.valor_contado)}</div></div>
            <div class="kpi"><div class="kpi-label">Vendas na Sessão</div><div class="kpi-val tabular">${res.quantidade_vendas} venda(s)</div><div class="kpi-desc">Total geral e dinheiro ocultos no fechamento cego</div></div>
          </div>
          <table><thead><tr><th>Formas Eletrônicas (Conferência)</th><th class="text-right">Total</th></tr></thead><tbody>${payRows || '<tr><td colspan="2" class="muted">Sem vendas eletrônicas nesta sessão.</td></tr>'}</tbody></table>`
        );
      } else {
        openModal(
          `Resumo do Fechamento — Sessão #${res.id}`,
          `<div class="grid-3" style="margin-bottom:12px;">
            <div class="kpi"><div class="kpi-label">Esperado</div><div class="kpi-val tabular">${fmtBRL(res.valor_esperado)}</div></div>
            <div class="kpi"><div class="kpi-label">Contado</div><div class="kpi-val tabular">${fmtBRL(res.valor_contado)}</div></div>
            <div class="kpi"><div class="kpi-label">Diferença</div><div class="kpi-val tabular" style="color:${res.diferenca === 0 ? "var(--success)" : res.diferenca < 0 ? "var(--danger)" : "var(--warning)"};">${fmtBRL(res.diferenca)}</div></div>
          </div>
          <p class="muted">Total vendas: <strong>${fmtBRL(res.total_vendas)}</strong> (${res.quantidade_vendas} vendas) · Suprimentos: ${fmtBRL(res.total_suprimentos)} · Sangrias: ${fmtBRL(res.total_sangrias)}</p>`
        );
      }
      toast("Caixa fechado com sucesso!", "ok");
    } catch (err) {
      if (err.status === 409 && !pendingRecount) {
        pendingRecount = true;
        const box = document.getElementById("ccRecountAlert");
        const btn = document.getElementById("ccSubmitBtn");
        if (box) {
          box.textContent = err.message + " Confira as cédulas novamente e clique abaixo para prosseguir.";
          box.classList.remove("hidden");
        }
        if (btn) btn.textContent = "Confirmar fechamento após recontagem";
        document.getElementById("ccValor")?.select();
      } else if (err.status === 403 && (pendingRecount || /gerente|autoriza|fechamento cego|diverg/i.test(err.message || ""))) {
        pendingRecount = true;
        needsManagerClose = true;
        const box = document.getElementById("ccRecountAlert");
        const mgrBox = document.getElementById("ccManagerAuthBox");
        const btn = document.getElementById("ccSubmitBtn");
        if (box) {
          box.textContent = err.message;
          box.classList.remove("hidden");
        }
        if (mgrBox) mgrBox.classList.remove("hidden");
        if (btn) btn.textContent = "Autorizar com Gerente e Fechar Caixa";
        document.getElementById("ccMgrCard")?.focus();
      } else {
        toast(err.message, "error");
      }
    }
  });
}

async function showDailyReportModal() {
  try {
    const r = await api("/caixa/relatorio-dia");
    const rows = Object.entries(r.por_forma_mapa || {})
      .map(([k, v]) => `<tr><td><strong>${escapeHtml(k)}</strong></td><td class="tabular text-right">${fmtBRL(v)}</td></tr>`)
      .join("");
    openModal(
      `Relatório do Dia (${fmtShortDate(r.data)})`,
      `<div class="grid-3" style="margin-bottom:12px;">
        <div class="kpi"><div class="kpi-label">Vendas</div><div class="kpi-val tabular">${fmtBRL(r.total_vendas)}</div></div>
        <div class="kpi"><div class="kpi-label">Suprimentos</div><div class="kpi-val tabular">${fmtBRL(r.total_suprimentos)}</div></div>
        <div class="kpi"><div class="kpi-label">Sangrias</div><div class="kpi-val tabular">${fmtBRL(r.total_sangrias)}</div></div>
      </div>
      <table><thead><tr><th>Forma de Pagamento</th><th class="text-right">Valor</th></tr></thead><tbody>${rows || '<tr><td colspan="2" class="muted">Sem vendas hoje.</td></tr>'}</tbody></table>`
    );
  } catch (err) { toast(err.message, "error"); }
}

async function openCancelSaleModal(saleId) {
  let sale = null;
  try {
    sale = await api(`/venda/${saleId}`);
  } catch (err) {
    toast(err.message, "error");
    return;
  }
  const activeItems = (sale.itens || []).filter((it) => !it.cancelado);
  const itemsRows = activeItems
    .map((it) => {
      const val = Number((it.preco_unitario * it.quantidade - (it.desconto_item || 0)).toFixed(2));
      return `<tr>
        <td><strong>${escapeHtml(it.produto_nome || `Produto #${it.produto_id}`)}</strong></td>
        <td class="tabular">${it.quantidade}</td>
        <td class="tabular">${fmtBRL(val)}</td>
        <td class="text-right"><button type="button" class="btn btn-outline btn-sm" onclick="submitCancelSingleSaleItem(${saleId}, ${it.id})">Cancelar item</button></td>
      </tr>`;
    })
    .join("");

  openModal(
    `Cancelar Venda #${saleId} (${fmtBRL(sale.total)})`,
    `<form id="cancelSaleForm">
      <div class="alert-box alert-info" style="margin-bottom:10px;">
        Não precisa de autorização do gerente — informe apenas o motivo obrigatório. O estoque FEFO é estornado automaticamente e tudo fica registrado na Auditoria.
      </div>
      <div class="field">
        <label>Motivo obrigatório (mín. 5 caracteres)</label>
        <input id="csMotivo" type="text" minlength="5" required placeholder="Ex.: Cliente desistiu / produto com defeito" />
      </div>
      <div class="reason-chips">
        ${CANCEL_REASON_PRESETS.map(
          (r) => `<button type="button" class="reason-chip" onclick="document.getElementById('csMotivo').value='${escapeHtml(r)}';document.getElementById('csMotivo').focus();">${escapeHtml(r)}</button>`
        ).join("")}
      </div>
      ${activeItems.length > 1 ? `
      <div style="margin:12px 0;">
        <strong style="font-size:13px;display:block;margin-bottom:6px;">Ou cancelar apenas um item da venda:</strong>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Produto</th><th>Qtd</th><th>Valor</th><th></th></tr></thead>
            <tbody>${itemsRows}</tbody>
          </table>
        </div>
      </div>` : ""}
      <button type="submit" class="btn btn-danger btn-block">Cancelar Venda Inteira + Estorno FEFO</button>
    </form>`,
    true
  );
  setTimeout(() => document.getElementById("csMotivo")?.focus(), 40);

  window.submitCancelSingleSaleItem = async (sId, itemId) => {
    const motivo = document.getElementById("csMotivo")?.value.trim() || "";
    if (motivo.length < 5) {
      toast("Informe o motivo do cancelamento (mín. 5 caracteres) antes de cancelar o item.", "error");
      document.getElementById("csMotivo")?.focus();
      return;
    }
    try {
      await api(`/venda/${sId}/itens/${itemId}/cancelar`, {
        method: "POST",
        body: JSON.stringify({ motivo }),
      });
      closeModal();
      await Promise.all([loadRecentSalesDrawer(), loadCatalogProducts()]);
      toast(`Item da venda #${sId} cancelado e estornado.`, "ok");
    } catch (err) { toast(err.message, "error"); }
  };

  document.getElementById("cancelSaleForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api(`/venda/${saleId}/cancelar`, {
        method: "POST",
        body: JSON.stringify({
          motivo: document.getElementById("csMotivo").value.trim(),
        }),
      });
      closeModal();
      await Promise.all([loadRecentSalesDrawer(), loadCatalogProducts()]);
      toast(`Venda #${saleId} cancelada e estoque estornado.`, "ok");
    } catch (err) { toast(err.message, "error"); }
  });
}

/* ======================== PALETA CTRL+K ======================== */
let cmdkTimer = null;

function openCmdK() {
  if (!canAccessGestao()) {
    toast("Acesso à Gestão é exclusivo para Gerente e Administrador.", "warn");
    return;
  }
  document.getElementById("cmdkBackdrop").classList.remove("hidden");
  const inp = document.getElementById("cmdkInput");
  inp.value = "";
  inp.focus();
  renderCmdKResults("");
}

function closeCmdK() {
  document.getElementById("cmdkBackdrop").classList.add("hidden");
}

function renderCmdKResults(q, remote = null) {
  const box = document.getElementById("cmdkResults");
  const ql = (q || "").trim().toLowerCase();

  const navItems = [
    ...(canAccessBalcao()
      ? [{ type: "mod", label: "Ir para o Caixa (Frente de Caixa)", sub: "Tecla 1 · Vendas rápidas", action: "enterModule('balcao');closeCmdK();" }]
      : []),
    ...Object.entries(TAB_META)
      .filter(([id]) => canAccessTab(id))
      .map(([id, meta]) => ({
        type: "tab",
        label: meta.title,
        sub: meta.sub,
        action: `goToGestaoTab('${id}')`,
      })),
  ].filter((item) => !ql || item.label.toLowerCase().includes(ql) || item.sub.toLowerCase().includes(ql));

  const quickActions = [
    ...(canAccessBalcao()
      ? [
          { label: "⚡ Abrir Caixa (nova sessão)", sub: "Ação rápida no Caixa", action: "closeCmdK();enterModule('balcao').then(()=>openCashModal());" },
          { label: "⚡ Registrar Sangria / Suprimento", sub: "Ação rápida no Caixa", action: "closeCmdK();enterModule('balcao').then(()=>openMovementModal('sangria'));" },
        ]
      : []),
    ...(canAccessTab("produtos") && state.user?.role !== "CONTADOR" ? [{ label: "⚡ Cadastrar Novo Produto", sub: "Produtos", action: "goToGestaoTab('produtos');setTimeout(()=>openNewProductModal(),120);" }] : []),
    ...(canAccessTab("produtos") ? [{ label: "⚡ Corrigir Produtos ST sem CEST", sub: "Produtos · Fiscal", action: "goToGestaoTab('produtos');setTimeout(()=>setProdutosFilter('sem_cest'),180);" }] : []),
    ...(canAccessTab("tributacao") ? [{ label: "⚡ Consultar NCM (Cesta Básica / Monofásico / IBS-CBS)", sub: "Tributação", action: "goToGestaoTab('tributacao');setTimeout(()=>openNcmClassifierModal(),180);" }] : []),
    ...(canAccessTab("tributacao") ? [{ label: "⚡ Apuração Mensal & Calendário de Guias", sub: "Tributação", action: "goToGestaoTab('tributacao');setTimeout(()=>switchTribSub('apuracao'),180);" }] : []),
    ...(canAccessTab("clientes") ? [{ label: "⚡ Cadastrar Novo Cliente", sub: "Clientes", action: "goToGestaoTab('clientes');setTimeout(()=>openNewCustomerModal(),120);" }] : []),
    ...(canAccessTab("entrada") ? [{ label: "⚡ Importar NF-e XML ou Planilha CSV", sub: "Entrada de NF-e", action: "goToGestaoTab('entrada');" }] : []),
    ...(canAccessTab("contador") ? [{ label: "⚡ Baixar Pacote ZIP do Contador", sub: "Contador", action: "goToGestaoTab('contador');setTimeout(()=>downloadAccountantZip(),200);" }] : []),
    ...(canAccessTab("loja") ? [{ label: "⚡ Gerar Backup Agora", sub: "A Loja", action: "goToGestaoTab('loja');setTimeout(()=>runSqliteBackup(),200);" }] : []),
  ].filter((a) => !ql || a.label.toLowerCase().includes(ql) || a.sub.toLowerCase().includes(ql));

  let html = "";
  if (quickActions.length) {
    html += `<div class="cmdk-group-title">Ações Rápidas</div>`;
    html += quickActions
      .slice(0, 5)
      .map(
        (a) => `<button type="button" class="cmdk-item" onclick="${a.action}"><span><strong>${escapeHtml(a.label)}</strong> · <span class="muted">${escapeHtml(a.sub)}</span></span><span class="kbd">↵</span></button>`
      )
      .join("");
  }
  if (navItems.length) {
    html += `<div class="cmdk-group-title">Telas &amp; Módulos</div>`;
    html += navItems
      .slice(0, 8)
      .map(
        (n) => `<button type="button" class="cmdk-item" onclick="${n.action}"><span><strong>${escapeHtml(n.label)}</strong> · <span class="muted">${escapeHtml(n.sub)}</span></span><span class="kbd">↵</span></button>`
      )
      .join("");
  }

  if (remote) {
    if (remote.produtos?.length && canAccessTab("produtos")) {
      window._cmdkProducts = remote.produtos;
      html += `<div class="cmdk-group-title">Produtos</div>`;
      html += remote.produtos
        .map(
          (p, idx) => `<button type="button" class="cmdk-item" onclick="selectCmdkProduct(${idx})"><span><strong>${escapeHtml(p.nome)}</strong> <span class="muted">${escapeHtml(p.ean || "")}</span></span><span class="tabular">${fmtBRL(p.preco_venda)}</span></button>`
        )
        .join("");
    }
    if (remote.clientes?.length && canAccessTab("clientes")) {
      html += `<div class="cmdk-group-title">Clientes</div>`;
      html += remote.clientes
        .map(
          (c) => `<button type="button" class="cmdk-item" onclick="goToGestaoTab('clientes');openCustomerHistoryModal(${c.id});"><span><strong>${escapeHtml(c.nome)}</strong> <span class="muted">${escapeHtml(c.telefone || c.cpf_cnpj || "")}</span></span><span class="badge badge-blue">Ver histórico</span></button>`
        )
        .join("");
    }
    if (remote.fornecedores?.length && canAccessTab("financeiro")) {
      html += `<div class="cmdk-group-title">Fornecedores</div>`;
      html += remote.fornecedores
        .map(
          (f) => `<button type="button" class="cmdk-item" onclick="goToGestaoTab('financeiro');switchFinSub('fornecedores');"><span><strong>${escapeHtml(f.nome)}</strong></span><span class="muted">${fmtCnpj(f.cnpj)}</span></button>`
        )
        .join("");
    }
  }

  if (!html) html = `<div class="muted" style="padding:16px;text-align:center;">Nenhum resultado para "${escapeHtml(q)}".</div>`;
  box.innerHTML = html;
}

function selectCmdkProduct(idx) {
  const list = window._cmdkProducts || [];
  const p = list[idx];
  state.produtosFilter = "todos";
  document.querySelectorAll("#produtosFilterTabs .pill-tab").forEach((b) => {
    b.classList.toggle("active", b.getAttribute("data-pfilter") === "todos");
  });
  goToGestaoTab("produtos");
  const inp = document.getElementById("produtosSearch");
  if (inp && p) inp.value = p.nome || "";
  if (typeof resetProdPageAndRender === "function") resetProdPageAndRender();
}

function goToGestaoTab(tabId) {
  closeCmdK();
  if (!canAccessGestao()) {
    toast("Acesso à Gestão não permitido para este perfil.", "warn");
    return;
  }
  if (!canAccessTab(tabId)) {
    toast("Esta tela não está liberada para o seu perfil de acesso.", "warn");
    return;
  }
  state.activeTab = tabId;
  if (state.module !== "gestao") {
    enterModule("gestao");
  } else {
    switchTab(tabId);
  }
}

document.getElementById("cmdkInput").addEventListener("input", (e) => {
  const val = e.target.value;
  renderCmdKResults(val);
  clearTimeout(cmdkTimer);
  if (val.trim().length >= 2) {
    cmdkTimer = setTimeout(async () => {
      try {
        const res = await api(`/busca-global?q=${encodeURIComponent(val.trim())}`);
        renderCmdKResults(val, res);
      } catch { /* ignore */ }
    }, 180);
  }
});

/* ======================== SIDEBAR & BOOT ======================== */
function setSidebarCollapsed(collapsed) {
  const sb = document.getElementById("gestaoSidebar");
  const logoBtn = document.getElementById("btnSidebarLogoToggle");
  if (!sb) return;
  sb.classList.toggle("collapsed", collapsed);
  if (logoBtn) {
    logoBtn.setAttribute("aria-expanded", String(!collapsed));
    logoBtn.title = collapsed ? "Expandir menu" : "NortePDV";
  }
}

document.getElementById("btnToggleSidebar").addEventListener("click", () => {
  setSidebarCollapsed(true);
});

document.getElementById("btnSidebarLogoToggle").addEventListener("click", () => {
  const sb = document.getElementById("gestaoSidebar");
  if (sb && sb.classList.contains("collapsed")) {
    setSidebarCollapsed(false);
  }
});

document.querySelectorAll("#gestaoNav .nav-item").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
});

async function initApp() {
  await hydrateOfflineStorage();
  document.getElementById("loginGreeting").textContent = `${greetingText()}. Vamos abrir o caixa?`;
  initThemeSwitchers();
  initLoginPhotoGallery();
  initLoginMascot();
  registerPwaSw();
  startBalcaoClock();
  setupScannerInput();
  startConnectivityMonitor();
  await loadPublicStoreSettings();

  if (state.token) {
    try {
      state.user = await api("/auth/me");
      writeLocalJson(OFFLINE_KEYS.user, state.user);
      await bootstrapAfterLogin();
      if (canAccessBalcao() && getUserOfflineQueue().length > 0) {
        syncOfflineSalesQueue(false);
      }
    } catch (err) {
      const cachedUser = readLocalJson(OFFLINE_KEYS.user, null);
      if (isNetworkFailure(err) && cachedUser) {
        state.user = cachedUser;
        updateConnectivityUI(false);
        await bootstrapAfterLogin();
        toast("Iniciado em modo contingência offline (usando dados em cache).", "warn");
      } else {
        logout(true);
      }
    }
  } else {
    showOnlyView("loginView");
  }
}

window.addEventListener("DOMContentLoaded", initApp);
