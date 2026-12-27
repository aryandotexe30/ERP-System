import { api, escapeHtml, state, toast } from "./api.js";

export async function renderExternalModule(root, navItem, navigate) {
  if (!navItem.frontend_script) {
    root.innerHTML = `<div class="card"><h3>${escapeHtml(navItem.label)}</h3><p class="muted">Module <code>${escapeHtml(navItem.module_id)}</code> is loaded on the backend API without a custom UI script.</p></div>`;
    return;
  }
  const mod = await import(navItem.frontend_script);
  if (typeof mod.render === "function") {
    mod.render(root, {
      api,
      toast,
      navigate,
      escapeHtml,
      user: state.bootstrap?.user || null,
      tenant: state.bootstrap?.tenant || null,
      company: state.bootstrap?.company || null,
      module: navItem,
    });
  }
}
