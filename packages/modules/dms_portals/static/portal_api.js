// The portal's own connection. It never uses or touches a staff sign-in.
const KEY = "erp_portal_token";
const COMPANY = "erp_portal_company";

export const session = {
  token: () => localStorage.getItem(KEY) || "",
  start: (token) => localStorage.setItem(KEY, token),
  end: () => localStorage.removeItem(KEY),
  company: (id) => (id === undefined ? localStorage.getItem(COMPANY) || "default" : localStorage.setItem(COMPANY, id)),
};

export async function portalApi(path, options = {}) {
  const headers = { "Content-Type": "application/json", "X-Tenant-ID": session.company() };
  if (session.token()) headers.Authorization = `Portal ${session.token()}`;
  let res;
  try {
    res = await fetch(`/api/v1/portal${path}`, { ...options, headers });
  } catch {
    throw Object.assign(new Error("Can't reach the server. Check the connection and try again."), { status: 0 });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || "Something went wrong. Please try again."), { status: res.status });
  return data;
}

export const portalPost = (path, body = {}) => portalApi(path, { method: "POST", body: JSON.stringify(body) });
