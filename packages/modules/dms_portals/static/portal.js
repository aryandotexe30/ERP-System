// The page customers and suppliers sign in to.
import { toast } from "/js/api.js";
import { html, icon, openForm, screens, startUi } from "/js/ui.js";
import { CUSTOMER_TABS } from "./portal_customer.js";
import { SUPPLIER_TABS } from "./portal_supplier.js";
import { portalApi, portalPost, session } from "./portal_api.js";

const host = document.getElementById("portal");
const RULE = "At least 10 characters";

function frame(title, body) {
  host.innerHTML = html`<div class="login-wrapper"><div class="login-art"><div class="brand"><img src="/logo.svg" alt="" width="36" height="36">Portal</div>
      <div><h1>${title}</h1><p>Orders, invoices and answers in one place, at any hour.</p></div><p>For customers and suppliers.</p></div>
    <main class="login-side"><div class="login-card">${body}<div class="error-box hidden" role="alert"></div></div></main></div>`;
}

function onSubmit(run) {
  const form = host.querySelector("form");
  const error = host.querySelector(".error-box");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector(".btn");
    button.disabled = true;
    error.classList.add("hidden");
    try {
      await run(form);
    } catch (err) {
      error.textContent = err.message;
      error.classList.remove("hidden");
      button.disabled = false;
    }
  };
}

function signIn(message) {
  frame("See where your orders and payments stand.", html`<h2>Sign in</h2>${message && html`<p class="note">${message}</p>`}<form>
    <label>Email<input type="email" name="email" autocomplete="username" required></label>
    <label>Password<input type="password" name="password" autocomplete="current-password" required></label>
    <button class="btn btn-primary w-full">Sign in</button></form><p class="muted small mt-16">Forgot your password, or no login yet? Ask the company you deal with for a new link.</p>`);
  onSubmit(async (form) => {
    session.start((await portalPost("/sign-in", { email: form.email.value, password: form.password.value })).token);
    await home();
  });
}

async function invited(token) {
  let who;
  try {
    who = await portalPost("/invitation", { token });
  } catch (err) {
    return signIn(err.message);
  }
  frame(`${who.company} invites you.`, html`<h2>Choose a password</h2><p class="muted mb-12">${who.full_name}, for ${who.party}. You will sign in with ${who.email}.</p><form>
    <input type="hidden" autocomplete="username" value="${who.email}">
    <label>New password<input type="password" name="password" autocomplete="new-password" minlength="10" required><span class="help">${RULE}</span></label>
    <label>Type it again<input type="password" name="again" autocomplete="new-password" minlength="10" required></label>
    <button class="btn btn-primary w-full">Open the portal</button></form>`);
  onSubmit(async (form) => {
    if (form.password.value !== form.again.value) throw new Error("The two passwords are not the same");
    session.start((await portalPost("/invitation/accept", { token, password: form.password.value })).token);
    await home();
  });
}

function signOut(message) {
  session.end();
  signIn(message);
}

async function home() {
  let me;
  try {
    me = await portalApi("/home");
  } catch (err) {
    return signOut(err.status === 401 ? err.message : `${err.message}`);
  }
  document.title = `${me.company.name} · Portal`;
  host.innerHTML = html`<header class="portal-bar"><div class="who-from"><b>${me.company.name}</b><span>${me.party}</span></div>
      <button type="button" class="btn btn-ghost btn-icon" data-password aria-label="Change your password" title="${me.name}: change your password">${icon("users")}</button><button type="button" class="btn btn-ghost btn-icon" data-theme-toggle aria-label="Light or dark colours">${icon("moon")}</button>
      <button type="button" class="btn btn-ghost btn-icon" data-out aria-label="Sign out" title="Sign out">${icon("logout")}</button></header><main class="view-root portal-view"></main>`;
  host.querySelector("[data-out]").onclick = () => portalPost("/sign-out").catch(() => {}).then(() => signOut());
  host.querySelector("[data-password]").onclick = changePassword;
  host.querySelector("[data-theme-toggle]").onclick = () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("erp_theme", next);
  };
  const render = screens({ tabs: me.kind === "customer" ? CUSTOMER_TABS : SUPPLIER_TABS });
  const show = () => render(host.querySelector("main"), {
    toast, sub: location.hash.slice(2), query: {},
    api: (path, options) => portalApi(path, options).catch((err) => { if (err.status === 401) signOut(err.message); throw err; }),
    navigate: (hash) => { location.hash = hash; },
    setSub: (tab) => history.pushState(null, "", `#/${tab}`),
  });
  window.onhashchange = window.onpopstate = () => { if (session.token() && host.querySelector("main.portal-view")) show(); };
  await show();
}

const changePassword = () => openForm({
  title: "Change your password", note: "This signs you out everywhere else.", submit: "Change password",
  fields: [{ name: "old_password", label: "Current password", type: "password", required: true, wide: true }, { name: "new_password", label: "New password", type: "password", required: true, wide: true, help: RULE }],
  onSubmit: async (d) => { session.start((await portalPost("/password", d)).token); toast("Password changed"); },
});

startUi();
const link = new URLSearchParams(location.hash.startsWith("#/") ? "" : location.hash.slice(1));
if (link.has("invite") || link.has("company")) {
  // A plain link means the usual company. The one-time code leaves the address bar at once.
  session.company(link.get("company") || "default");
  history.replaceState(null, "", location.pathname);
}
if (link.has("invite")) invited(link.get("invite"));
else if (session.token()) home();
else signIn();
