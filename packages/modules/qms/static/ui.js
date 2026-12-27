import { STYLES, html } from "./kit.js";
import { inspectionsTab } from "./inspections.js";
import { ncrsTab } from "./ncrs.js";
import { capasTab } from "./capas.js";
import { complaintsTab } from "./complaints.js";
import { certificatesTab } from "./certificates.js";
import { equipmentTab } from "./equipment.js";
import { templatesTab } from "./templates.js";
import { reportsTab } from "./reports.js";

const BASE = "/api/v1/qms";
const TABS = [
  ["inspections", "Inspections", inspectionsTab],
  ["ncrs", "Non-conformances", ncrsTab],
  ["capas", "Corrective actions", capasTab],
  ["complaints", "Complaints", complaintsTab],
  ["certificates", "Certificates & batches", certificatesTab],
  ["equipment", "Calibration", equipmentTab],
  ["templates", "Templates", templatesTab],
  ["reports", "Supplier quality", reportsTab],
];

export function render(container, ctx) {
  container.innerHTML = "";
  if (!document.getElementById("qms-styles")) {
    const style = document.createElement("style");
    style.id = "qms-styles";
    style.textContent = STYLES;
    document.head.append(style);
  }
  const root = document.createElement("div");
  container.append(root);
  open(root, ctx, TABS[0][2], TABS[0][0]);
}

/** Draw a screen. Each draw gets its own view object, so a slow answer never overwrites a newer screen. */
async function open(root, ctx, screen, tab, args) {
  const token = (root.qmsToken = Symbol("view"));
  const send = (method) => (path, body = {}) => ctx.api(BASE + path, { method, body: JSON.stringify(body) });
  const view = {
    root, get: (path) => ctx.api(BASE + path), post: send("POST"), put: send("PUT"), toast: ctx.toast, actions: {},
    reload: () => open(root, ctx, screen, tab, args),
    go: (next, nextArgs) => open(root, ctx, next, tab, nextArgs),
    jump: (nextTab, next, nextArgs) => open(root, ctx, next, nextTab, nextArgs),
    show(body) {
      if (root.qmsToken !== token) return;
      root.innerHTML = html`<div class="tabs" role="tablist">${TABS.map(([id, label]) =>
        html`<button type="button" role="tab" aria-selected="${id === tab}" class="tab ${id === tab && "active"}" data-tab="${id}">${label}</button>`)}</div>${body}`;
    },
  };
  root.oninput = null;
  root.onclick = async (e) => {
    const tabButton = e.target.closest("[data-tab]");
    if (tabButton) {
      const [id, , next] = TABS.find(([t]) => t === tabButton.dataset.tab);
      open(root, ctx, next, id);
      return;
    }
    const el = e.target.closest("[data-act]");
    if (!el) return;
    el.disabled = true;
    try {
      await view.actions[el.dataset.act](JSON.parse(el.dataset.args));
    } catch (err) {
      ctx.toast(err.message);
    } finally {
      el.disabled = false;
    }
  };
  if (!root.innerHTML) view.show(html`<p class="muted">Loading…</p>`);
  try {
    await screen(view, args);
  } catch (err) {
    view.show(html`<div class="error-box">${err.message}</div>`);
  }
}
