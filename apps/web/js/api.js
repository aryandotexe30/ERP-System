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

export async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", "X-Tenant-ID": state.tenantId, ...(options.headers || {}) };
  if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

export function fmtMoney(val) {
  const n = Number(val || 0);
  return "₹" + n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function toast(msg) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 2800);
}
