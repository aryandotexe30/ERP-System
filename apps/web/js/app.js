import { api, clearAuth, escapeHtml, setAuth, state, toast } from "./api.js";
import { renderDashboard } from "./views_dashboard.js";
import { renderFinance } from "./views_finance.js";
import { renderInventory } from "./views_inventory.js";
import { renderProcurement } from "./views_procurement.js";
import { renderSalesPOS } from "./views_sales_pos.js";
import { renderAdmin } from "./views_admin.js";
import { renderExternalModule } from "./module_loader.js";

const BUILTIN_ROUTES = {
  "#/dashboard": { title: "Dashboard & AI Copilot", render: renderDashboard },
  "#/finance": { title: "Finance & Accounting", render: renderFinance },
  "#/inventory": { title: "Inventory & WMS", render: renderInventory },
  "#/procurement": { title: "Procurement & SCM", render: renderProcurement },
  "#/sales": { title: "Sales, CRM & Offline POS", render: renderSalesPOS },
  "#/admin": { title: "Admin, Audit & Control Plane", render: renderAdmin },
};

let navItems = [];

async function navigate(route) {
  const root = document.getElementById("view-root");
  const titleEl = document.getElementById("page-title");
  document.querySelectorAll(".nav-item").forEach((el) => el.classList.toggle("active", el.dataset.route === route));

  const builtin = BUILTIN_ROUTES[route];
  try {
    if (builtin) {
      titleEl.textContent = builtin.title;
      await builtin.render(root);
      return;
    }
    const ext = navItems.find((n) => n.route === route);
    if (ext) {
      titleEl.textContent = ext.label;
      await renderExternalModule(root, ext, navigate);
      return;
    }
    await renderDashboard(root);
  } catch (err) {
    root.innerHTML = `<div class="error-box">Failed to load view: ${escapeHtml(err.message)}</div>`;
  }
}

function buildSidebar(items) {
  const nav = document.getElementById("sidebar-nav");
  const groups = {};
  for (const it of items) {
    const g = it.group || "Modules";
    groups[g] = groups[g] || [];
    groups[g].push(it);
  }
  groups["Platform"] = [{ id: "admin", label: "Admin & Control Plane", route: "#/admin" }];
  nav.innerHTML = Object.entries(groups)
    .map(([g, list]) => `<div class="nav-group">${escapeHtml(g)}</div>` + list.map((it) => `<button class="nav-item" data-route="${escapeHtml(it.route)}">${escapeHtml(it.label)}</button>`).join(""))
    .join("");
  nav.querySelectorAll(".nav-item").forEach((btn) => (btn.onclick = () => navigate(btn.dataset.route)));
}

async function bootApp() {
  try {
    const boot = await api("/api/v1/core/bootstrap");
    state.bootstrap = boot;
    navItems = boot.nav_items || [];
    document.getElementById("login-screen").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");
    document.getElementById("mode-badge").textContent = boot.deployment_mode === "saas" ? "CLOUD SAAS" : "ON-PREMISE";
    document.getElementById("company-subtitle").textContent = `${boot.company.name} • Tenant: ${boot.tenant.slug} • DB: ${boot.db_backend.toUpperCase()}`;
    document.getElementById("user-info").textContent = `${boot.user.full_name} (${boot.user.roles.join(", ")})`;
    buildSidebar(navItems);
    await navigate("#/dashboard");
  } catch {
    clearAuth();
    document.getElementById("login-screen").classList.remove("hidden");
    document.getElementById("app-shell").classList.add("hidden");
  }
}

document.getElementById("login-form").onsubmit = async (e) => {
  e.preventDefault();
  const errBox = document.getElementById("login-error");
  errBox.classList.add("hidden");
  try {
    const tenantId = document.getElementById("login-tenant").value.trim() || "default";
    const email = document.getElementById("login-email").value.trim();
    const password = document.getElementById("login-password").value;
    const res = await api("/api/v1/auth/login", { method: "POST", body: JSON.stringify({ tenant_id: tenantId, email, password }) });
    setAuth(res.access_token, tenantId);
    toast("Signed in");
    await bootApp();
  } catch (err) {
    errBox.textContent = err.message;
    errBox.classList.remove("hidden");
  }
};

document.getElementById("logout-btn").onclick = () => {
  clearAuth();
  location.reload();
};
document.getElementById("theme-toggle").onclick = () => {
  document.body.classList.toggle("light");
};

if (state.token) bootApp();
