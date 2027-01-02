export const state = {
  token: localStorage.getItem("erp_token") || "",
  tenantId: localStorage.getItem("erp_tenant") || "default",
  bootstrap: null,
};

export function setAuth(token, tenantId) {
  state.token = token;
  state.tenantId = tenantId || "default";
  localStorage.setItem("erp_token", token);
  localStorage.setItem("erp_tenant", state.tenantId);
}

export function clearAuth() {
  state.token = "";
  localStorage.removeItem("erp_token");
}

/** Call the API. Errors carry `status`; status 0 means the server could not be reached. */
export async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", "X-Tenant-ID": state.tenantId, ...(options.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  let res;
  try {
    res = await fetch(path, { ...options, headers });
  } catch {
    throw Object.assign(new Error("Can't reach the server. Check the connection and try again."), { status: 0 });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || `The server answered with an error (${res.status}).`), { status: res.status });
  return data;
}

/** Does the signed-in user hold this permission? Same matching as the server, and only used to hide what would be refused. */
export function can(permission) {
  if (!permission) return true;
  return (state.bootstrap?.user.permissions || []).some((p) =>
    p === "*" || p === permission || (p.endsWith(".*") && permission.startsWith(p.slice(0, -1))) || (p.startsWith("*.") && permission.endsWith(p.slice(1))));
}

export function fmtMoney(val) {
  const n = Number(val || 0);
  return (n < 0 ? "−₹" : "₹") + Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const escapeHtml = (val) => String(val ?? "").replace(/[&<>"']/g, (c) => ENTITIES[c]);

let toastTimer;
export function toast(msg, tone = "") {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.toggle("is-error", tone === "error");
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), tone === "error" ? 6000 : 3000);
}
