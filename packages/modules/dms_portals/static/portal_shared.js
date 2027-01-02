import { button, card, date, empty, html, table } from "/js/ui.js";
import { saveFile, size } from "./files.js";

/** The company's own printed page of a record. */
export const printed = (doc, id, label, look = "") => html`<a class="${look}" href="/print.html?${new URLSearchParams({ doc, id, portal: 1 })}" target="_blank" rel="noopener">${label}</a>`;

export const welcome = (me) => html`${me.welcome && html`<div class="note">${me.welcome}</div>`}`;

export async function documentsTab(view) {
  const { documents } = await view.get("/documents");
  view.show(card("Documents for you", table([
    ["Document", (d) => html`${d.title}<span class="sub">${d.description || d.filename}</span>`], ["Size", (d) => size(d.size), "num"], ["Updated", (d) => date(d.updated_at)], ["", (d) => button("Download", "download", { id: d.id }), "do"],
  ], documents, { empty: empty("Price lists, drawings and certificates shared with you will be here.") })));
  view.actions = { download: async ({ id }) => saveFile(await view.get(`/documents/${id}`)) };
}
