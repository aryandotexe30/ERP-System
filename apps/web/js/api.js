// The session itself is in a cookie that scripts can't read. What is kept here only says that there is one.
export const state = {
  signedIn: localStorage.getItem("erp_signed_in") === "1",
  tenantId: localStorage.getItem("erp_tenant") || "default",
  bootstrap: null,
};

export function setAuth(tenantId) {
  state.signedIn = true;
  state.tenantId = tenantId || "default";
  localStorage.setItem("erp_signed_in", "1");
  localStorage.setItem("erp_tenant", state.tenantId);
}

export function clearAuth() {
  state.signedIn = false;
  localStorage.removeItem("erp_signed_in");
}

/** Earlier versions kept the session in this browser's storage. Swap it for a cookie, so nobody has to sign in again. */
export async function moveOldSession() {
  const old = localStorage.getItem("erp_token");
  if (!old) return;
  try {
    await api("/api/v1/auth/session", { method: "POST", headers: { Authorization: `Bearer ${old}` } });
    setAuth(state.tenantId);
  } catch (err) {
    if (err.status === 0) return; // no connection: try again next time
  }
  localStorage.removeItem("erp_token");
}

/** Call the API. Errors carry `status`; status 0 means the server could not be reached. */
export async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", "X-Tenant-ID": state.tenantId, "X-TarasAI-App": "1", ...(options.headers || {}) };
  let res;
  try {
    res = await fetch(path, { ...options, headers });
  } catch {
    throw Object.assign(new Error("Can't reach the server. Check the connection and try again."), { status: 0 });
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 413) throw Object.assign(new Error("That is too large to send. Files can be up to about 3 MB here."), { status: 413 });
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
