import { api, can, clearAuth, escapeHtml, moveOldSession, setAuth, state, toast } from "./api.js";
import { openFinder } from "./finder.js";
import { renderExternalModule } from "./module_loader.js";
import { STATES } from "./india.js";
import { html, icon, openForm, startUi } from "./ui.js";
import { renderAdmin } from "./views_admin.js";
import { renderDashboard } from "./views_dashboard.js";
import { renderFinance } from "./views_finance.js";
import { renderInventory } from "./views_inventory.js";
import { renderCounter, showQueue } from "./views_pos.js";
import { renderProcurement } from "./views_procurement.js";
import { renderSales } from "./views_sales.js";

const $ = (id) => document.getElementById(id);

const BUILTIN = {
  "#/dashboard": renderDashboard,
  "#/finance": renderFinance,
  "#/inventory": renderInventory,
  "#/procurement": renderProcurement,
  "#/sales": renderSales,
  "#/pos": renderCounter,
  "#/admin": renderAdmin,
};

// Plain names for the core areas. Modules keep the label from their manifest.
const NAMES = {
  dashboard: ["Home", "home"], finance: ["Accounts", "wallet"], inventory: ["Stock", "boxes"],
  procurement: ["Purchases", "truck"], sales: ["Sales", "sales"], manufacturing_kiosk: ["Shop floor", "tablet"], qms: ["Quality", "shield"],
};
const GROUPS = { Overview: "", "Core ERP": "Business", Operations: "Operations" };

const CREATE = [
  ["Quote", "sales", "#/sales/quotes?do=create", "sales.write"],
  ["Customer's PO", "tasks", "#/module/po_automation/incoming?do=create", "sales.write"],
  ["Sales order", "sales", "#/sales/orders?do=create", "sales.write"],
  ["Counter bill", "counter", "#/pos", "sales.write"],
  ["Purchase order", "truck", "#/procurement/orders?do=create", "procurement.write"],
  ["Item", "boxes", "#/inventory/items?do=create", "inventory.write"],
  ["Customer", "users", "#/sales/customers?do=create", "sales.write"],
  ["Supplier", "factory", "#/procurement/suppliers?do=create", "procurement.write"],
  ["Ticket", "chat", "#/module/support_cmms/tickets?do=create", "cmms.write"],
];

const DEMO = { email: "admin@msme-erp.local", password: "Admin@1234" };

let nav = [];

// ── Addresses: #/area/tab?do=action&q=search ────────────────────────────
function parse(hash) {
  const [path, search = ""] = (hash || "").split("?");
  const item = nav.filter((n) => path === n.route || path.startsWith(`${n.route}/`)).sort((a, b) => b.route.length - a.route.length)[0];
  return { item, sub: item ? path.slice(item.route.length + 1) : "", query: Object.fromEntries(new URLSearchParams(search)) };
}

export function navigate(route) {
  if (location.hash === route) show();
  else location.hash = route;
}

async function show() {
  if (!state.bootstrap) return;
  const { item, sub, query } = parse(location.hash);
  if (!item) {
    // Open the first screen this person may see, which is not the dashboard for every role.
    if (nav.length) history.replaceState(null, "", nav[0].route);
    else $("view-root").innerHTML = html`<div class="card">Your sign-in works, but it has no screens yet. Ask your administrator to give you a role.</div>`;
    if (nav.length) await show();
    return;
  }
  $("app-shell").classList.remove("nav-open");
  document.querySelectorAll("[data-route]").forEach((el) => {
    const on = el.dataset.route === item.route;
    el.classList.toggle("active", on);
    if (on) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
  $("page-title").textContent = item.name;
  document.title = `${item.name} · TarasAI`;
  scrollTo(0, 0);

  const box = document.createElement("div");
  $("view-root").replaceChildren(box);
  const { user, tenant, company } = state.bootstrap;
  const ctx = {
    api, toast, navigate, escapeHtml, user, tenant, company, can, sub, query,
    // Tabs change the address without redrawing the page.
    setSub: (tab) => history.pushState(null, "", `${item.route}/${tab}`),
  };
  try {
    if (BUILTIN[item.route]) await BUILTIN[item.route](box, ctx);
    else await renderExternalModule(box, item, ctx);
  } catch (err) {
    box.innerHTML = html`<div class="error-box" role="alert">This screen did not open. ${err.message}</div>`;
  }
}

// ── Navigation ──────────────────────────────────────────────────────────
// Pages about the person who signed in. An owner may see them all, but has no use for one that isn't about them.
const PERSONAL = { "#/module/my-hr": "/api/v1/hrms/me", "#/module/fleet_driver": "/api/v1/fleet/my/trips" };
async function forThisPerson(items) {
  if (!can("core.admin")) return items;
  const keep = await Promise.all(items.map((it) => !PERSONAL[it.route] || api(PERSONAL[it.route]).then(() => true, (err) => ![403, 404].includes(err.status))));
  return items.filter((_, i) => keep[i]);
}

function buildNav(items) {
  nav = [];
  for (const it of items) {
    const [name, pic] = NAMES[it.id] || [it.label, it.icon];
    nav.push({ ...it, name, icon: pic, group: GROUPS[it.group] ?? it.group ?? "Operations" });
    if (it.id === "sales" && can("sales.write")) nav.push({ id: "pos", name: "Billing counter", icon: "counter", route: "#/pos", group: "Business" });
  }
  if (can("core.admin")) nav.push({ id: "admin", name: "Settings", icon: "settings", route: "#/admin", group: "Company" });
  const groups = [...new Set(nav.map((n) => n.group))];
  $("sidebar-nav").innerHTML = html`${groups.map((g) => html`${g && html`<div class="nav-group">${g}</div>`}${nav.filter((n) => n.group === g).map((n) =>
    html`<button class="nav-item" data-route="${n.route}">${icon(n.icon)}${n.name}</button>`)}`)}`;
  const usual = ["dashboard", "sales", "pos", "inventory", "finance", "manufacturing_kiosk", "manufacturing", "procurement", "qms"]
    .map((id) => nav.find((n) => n.id === id)).filter(Boolean);
  const quick = [...usual, ...nav.filter((n) => !usual.includes(n))].slice(0, 4);
  $("bottom-nav").innerHTML = html`${quick.map((n) => html`<button data-route="${n.route}">${icon(n.icon)}${n.name.replace("Billing counter", "Counter")}</button>`)}
    <button data-menu>${icon("menu")}More</button>`;
  const create = CREATE.filter(([, , route, permission]) => can(permission) && parse(route).item);
  $("new-menu").classList.toggle("hidden", !create.length);
  $("new-list").innerHTML = html`${create.map(([label, pic, route]) => html`<button data-go="${route}">${icon(pic)}${label}</button>`)}`;
}

function toggleNew(on) {
  $("new-list").classList.toggle("hidden", !on);
  $("new-btn").setAttribute("aria-expanded", String(on));
  if (on) $("new-list").querySelector("button")?.focus();
}

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-route], [data-go], [data-menu], #menu-btn, #new-btn, #find-btn");
  if (!e.target.closest("#new-btn")) toggleNew(false);
  if ($("app-shell").classList.contains("nav-open") && !e.target.closest("#sidebar")) $("app-shell").classList.remove("nav-open");
  if (!el) return;
  if (el.id === "menu-btn" || "menu" in el.dataset) $("app-shell").classList.add("nav-open");
  else if (el.id === "new-btn") toggleNew($("new-list").classList.contains("hidden"));
  else if (el.id === "find-btn") openFinder(nav, navigate);
  else navigate(el.dataset.route || el.dataset.go);
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { toggleNew(false); $("app-shell").classList.remove("nav-open"); }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && state.bootstrap) {
    e.preventDefault();
    if (!document.querySelector("dialog[open]")) openFinder(nav, navigate);
  }
});
window.addEventListener("hashchange", () => { if (state.bootstrap) show(); else showFront(); });

// ── Theme ───────────────────────────────────────────────────────────────
function paintTheme() {
  const dark = document.documentElement.dataset.theme === "dark";
  $("theme-toggle").innerHTML = icon(dark ? "sun" : "moon");
  $("theme-toggle").title = dark ? "Use light colours" : "Use dark colours";
  $("theme-toggle").setAttribute("aria-label", $("theme-toggle").title);
}
$("theme-toggle").onclick = () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("erp_theme", next);
  paintTheme();
};

// ── Signing in and out ──────────────────────────────────────────────────
/** A new password ends every sign-in on other devices. This one carries on. */
const sendPassword = (old_password, new_password) => api("/api/v1/auth/change-password", { method: "POST", body: JSON.stringify({ old_password, new_password }) });

async function signOut(everywhere = false) {
  try {
    await api("/api/v1/auth/sign-out", { method: "POST", body: JSON.stringify({ everywhere }) });
  } catch (err) {
    if (err.status !== 401) return toast(`You are still signed in. ${err.message}`, "error");
  }
  clearAuth();
  history.replaceState(null, "", "/#sign-in");
  location.reload();
}

const changePassword = () => openForm({
  title: "Change your password", submit: "Change password", note: html`This signs you out on your other devices. <button type="button" class="link" data-everywhere>Only sign out everywhere</button>`,
  fields: [{ name: "old_password", label: "Current password", type: "password", required: true, wide: true }, { name: "new_password", label: "New password", type: "password", required: true, wide: true, help: "At least 8 characters" }],
  onSubmit: async (d) => {
    await sendPassword(d.old_password, d.new_password);
    toast("Password changed");
  },
}).querySelector("[data-everywhere]").addEventListener("click", () => signOut(true));

/** The step after signing in with a starting password. The server refuses everything else until it is done. */
function choosePassword(old) {
  $("sign-in-card").classList.add("hidden");
  $("password-card").classList.remove("hidden");
  $("password-new").focus();
  $("password-show").onchange = (e) => ["password-new", "password-again"].forEach((id) => { $(id).type = e.target.checked ? "text" : "password"; });
  $("password-form").onsubmit = async (e) => {
    e.preventDefault();
    const submit = e.target.querySelector("[type=submit]");
    const next = $("password-new").value;
    submit.disabled = true;
    try {
      if (next !== $("password-again").value) throw new Error("The two passwords are not the same.");
      if (next === old) throw new Error("Choose a password that is different from the starting one.");
      await sendPassword(old, next);
      $("demo-note").classList.add("hidden");
      e.target.reset();
      await bootApp();
      $("password-card").classList.add("hidden");
      $("sign-in-card").classList.remove("hidden");
    } catch (err) {
      $("password-error").textContent = err.message;
      $("password-error").classList.remove("hidden");
    } finally {
      submit.disabled = false;
    }
  };
}

/** A new installation has no users yet: ask for the business and its owner, then open the app. */
function setUpCompany(codeNeeded) {
  $("sign-in-card").classList.add("hidden");
  $("setup-card").classList.remove("hidden");
  const form = $("setup-form");
  const { gstin, state_code: stateField, password } = form.elements;
  stateField.replaceChildren(new Option("Choose…", ""), ...STATES.map(([code, name]) => new Option(name, code)));
  gstin.onchange = () => { // the first two digits of a GSTIN are the state
    gstin.value = gstin.value.trim().toUpperCase();
    if (STATES.some(([code]) => code === gstin.value.slice(0, 2))) stateField.value = gstin.value.slice(0, 2);
  };
  $("setup-show").onchange = (e) => { password.type = e.target.checked ? "text" : "password"; };
  $("setup-code").classList.toggle("hidden", !codeNeeded);
  form.elements.setup_code.disabled = !codeNeeded;
  form.elements.company_name.focus();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    try {
      await api("/api/v1/setup", { method: "POST", body: JSON.stringify(Object.fromEntries(new FormData(form))) });
      setAuth("default");
      form.reset();
      await bootApp();
      $("setup-card").classList.add("hidden");
      $("sign-in-card").classList.remove("hidden");
    } catch (err) {
      $("setup-error").textContent = err.message;
      $("setup-error").classList.remove("hidden");
    } finally {
      submit.disabled = false;
    }
  };
}

let newInstallation = false;
/** Show the sign-in card even at the plain address, because there is something to say there. */
const askToSignIn = () => { if (!location.hash) history.replaceState(null, "", "/#sign-in"); };

/** Before signing in: the plain address shows what TarasAI is, and #sign-in (or a link to a page inside) asks who you are. */
function showFront() {
  const landing = !location.hash && !newInstallation;
  const wasLanding = !$("landing").classList.contains("hidden");
  $("landing").classList.toggle("hidden", !landing);
  $("login-screen").classList.toggle("hidden", landing);
  if (landing === wasLanding) return;
  scrollTo(0, 0);
  if (wasLanding) $("sign-in-card").querySelector("h2").focus();
}
document.querySelectorAll("[data-scroll]").forEach((el) => {
  el.onclick = () => $(el.dataset.scroll).scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
});

/** Before signing in: a new installation is set up first, and the sample company offers its sign-in. */
async function openSignIn() {
  $("login-privacy").textContent = location.protocol === "https:" ? "Your connection is encrypted." : isSecureContext ? "You are on the computer that runs TarasAI, so your password doesn't leave it." : "";
  let setup = {};
  try {
    setup = await api("/api/v1/setup");
  } catch (err) {
    askToSignIn();
    showLoginError(err.message); // such as a connection that isn't encrypted
  }
  newInstallation = Boolean(setup.needed);
  $("demo-note").classList.toggle("hidden", !setup.sample_company);
  showFront();
  const { google } = await api("/api/v1/auth/options").catch(() => ({}));
  $("google-btn").disabled = !google;
  $("google-note").classList.toggle("hidden", Boolean(google));
  if (setup.needed) setUpCompany(setup.code_needed);
}

async function bootApp() {
  try {
    state.bootstrap = await api("/api/v1/core/bootstrap");
  } catch (err) {
    // Only a refused sign-in signs you out. If the server is just unreachable, keep it and say so.
    if (err.status === 401 || err.status === 403) clearAuth();
    else showLoginError(err.message);
    $("app-shell").classList.add("hidden");
    askToSignIn();
    await openSignIn();
    return;
  }
  const { user, company } = state.bootstrap;
  $("login-screen").classList.add("hidden");
  $("landing").classList.add("hidden");
  $("app-shell").classList.remove("hidden");
  $("user-info").innerHTML = html`<b>${user.full_name}</b><span class="small">${company.name}</span>`;
  buildNav(await forThisPerson(state.bootstrap.nav_items || []));
  showQueue();
  if (nav.some((n) => n.id === "inbox")) import("/modules/dms_portals/bell.js").then((m) => m.startBell()).catch(() => {}); // the app works without it
  await show();
}

// Why Google sent someone back without signing them in
const GOOGLE_SAYS = {
  cancelled: "You stopped the Google sign-in. Try again, or use your password.",
  expired: "That took too long. Try again.",
  not_verified: "Google hasn't verified that email address yet.",
  no_user: "Nobody here uses that Google address. Ask your administrator to add it, or use your password.",
  other_account: "That email belongs to a different Google account than last time. Ask your administrator.",
  needs_code: "This sign-in also needs a code. Use your email and password.",
  not_set_up: "Google sign-in is not set up yet. Use your email and password.",
  unreachable: "Google can't be reached. Check the internet connection, or use your password.",
};

/** Back from Google: note how it went, and take it out of the address. */
function backFromGoogle() {
  const result = new URLSearchParams(location.search).get("google");
  if (!result) return;
  history.replaceState(null, "", "/");
  if (result === "ok") return setAuth(state.tenantId);
  askToSignIn();
  showLoginError(GOOGLE_SAYS[result] || "Google sign-in didn't work. Try again, or use your password.");
}

$("google-btn").onclick = async () => {
  const tenantId = $("login-tenant").value.trim() || "default";
  $("google-btn").disabled = true;
  try {
    const { url } = await api("/api/v1/auth/google/start", { method: "POST", body: JSON.stringify({ tenant_id: tenantId }) });
    state.tenantId = tenantId;
    localStorage.setItem("erp_tenant", tenantId);
    location.assign(url);
  } catch (err) {
    showLoginError(err.message);
    $("google-btn").disabled = false;
  }
};
$("login-show").onchange = (e) => { $("login-password").type = e.target.checked ? "text" : "password"; };

function showLoginError(message) {
  $("login-error").textContent = message;
  $("login-error").classList.remove("hidden");
}

$("login-form").onsubmit = async (e) => {
  e.preventDefault();
  $("login-error").classList.add("hidden");
  const submit = e.target.querySelector("[type=submit]");
  submit.disabled = true;
  try {
    const tenantId = $("login-tenant").value.trim() || "default";
    const email = $("login-email").value.trim();
    const known = `erp_device:${tenantId}:${email.toLowerCase()}`; // so other people's wrong tries never make this browser wait
    const res = await api("/api/v1/auth/login", { method: "POST", body: JSON.stringify({ tenant_id: tenantId, email, password: $("login-password").value, device: localStorage.getItem(known) || "" }) });
    localStorage.setItem(known, res.device);
    setAuth(tenantId);
    if (res.must_change_password) choosePassword($("login-password").value);
    else await bootApp();
  } catch (err) {
    showLoginError(err.message === "Invalid credentials" ? "That email and password don't match." : err.message);
  } finally {
    submit.disabled = false;
  }
};
$("demo-fill").onclick = () => {
  $("login-email").value = DEMO.email;
  $("login-password").value = DEMO.password;
  $("login-form").querySelector("[type=submit]").focus();
};
$("user-info").onclick = () => changePassword();
$("logout-btn").onclick = () => signOut();

$("menu-btn").innerHTML = icon("menu");
$("logout-btn").innerHTML = icon("logout");
$("new-btn").innerHTML = html`${icon("plus")}New`;
$("find-btn").innerHTML = html`${icon("search")}<span>Find anything</span><kbd>${/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl"} K</kbd>`;
paintTheme();
startUi();
backFromGoogle();
await moveOldSession();
if (state.signedIn) bootApp();
else openSignIn();
