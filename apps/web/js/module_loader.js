import { empty, html } from "./ui.js";

/** Load a module's own screen. ctx is described in apps/web/UI_GUIDE.md. */
export async function renderExternalModule(root, navItem, ctx) {
  if (!navItem.frontend_script) {
    root.innerHTML = html`<div class="card">${empty(`${navItem.label} is switched on, but has no screens yet.`)}</div>`;
    return;
  }
  const mod = await import(navItem.frontend_script);
  if (typeof mod.render === "function") await mod.render(root, { ...ctx, module: navItem });
}
