import { can } from "/js/api.js";
import { badge, date, dueNote, html, rupees } from "/js/ui.js";

export const write = () => can("sales.write");
export const LEVEL = { hot: ["ok", "Hot"], warm: ["low", "Warm"], cold: ["draft", "Cold"] };
export const pct = (share) => `${Math.round(share * 100)}%`;
export const level = (l) => html`${badge(...LEVEL[l.level])}<span class="sub">${l.score} of 100</span>`;
export const sample = (l) => l.is_sample && html` ${badge("low", "Example")}`;
export const due = (next) => next && html`${next.title}<span class="sub ${next.late && "late"}">${next.late ? `Since ${date(next.due_on)}` : dueNote(next.due_on) || date(next.due_on)}</span>`;
export const product = (l) => l.item_name || l.product_name || l.need;
export const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
export const page = (r) => html`<a href="${r.source_url}" target="_blank" rel="noopener noreferrer nofollow">${r.source_title || r.source_url}</a>, ${r.source_dated ? date(r.source_dated) : "the page gives no date"}`;
export const worth = (v) => (Number(v) ? rupees(v) : "–");

/** Google's terms: its suggestions are shown with its results, as they came. */
export const suggestions = (result) => result.suggestions?.map((w) => html`<iframe title="Google Search suggestions" sandbox="allow-popups allow-popups-to-escape-sandbox" srcdoc="${w}" style="width:100%;height:64px;border:0"></iframe>`);
export const sites = (f, result) => f.sources.map((i) => result.sources[i]).map((s) => html`<span class="sub"><a href="${s.url}" target="_blank" rel="noopener noreferrer nofollow">${s.title}</a></span>`);

/** Draw a screen again while work is running in the background. */
export function again(view, running) {
  if (running) setTimeout(() => { if (view.current() && view.root.isConnected && !document.querySelector("dialog[open]")) view.reload(); }, 4000);
}
