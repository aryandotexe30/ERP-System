import { badge, date, daysUntil, dueNote, html, qty } from "/js/ui.js";

// Each choice as [stored value, words on screen].
export const CHANNELS = [["phone", "Phone"], ["walk_in", "Walk-in"], ["email", "Email"], ["chat", "WhatsApp or chat"], ["portal", "Customer portal"], ["internal", "Own staff"]];
export const CATEGORIES = [["breakdown", "Not working"], ["service", "Service request"], ["installation", "Installation"], ["question", "Question"], ["billing", "Billing"], ["other", "Other"]];
export const PRIORITIES = [["urgent", "Urgent"], ["high", "High"], ["normal", "Normal"], ["low", "Low"]];
export const JOB_KINDS = [["breakdown", "Repair"], ["preventive", "Planned service"], ["predictive", "Early warning"], ["installation", "Installation"], ["inspection", "Inspection"]];
export const COVERAGE = [["comprehensive", "Labour and spare parts"], ["labour_only", "Labour only"]];
export const named = (list, id) => (list.find(([v]) => v === id) || [id, id])[1] || "";

// The shared badge colours, borrowed for this module's own statuses.
const LOOKS = {
  urgent: ["overdue", "Urgent"], high: ["major", "High"], normal: ["draft", "Normal"], low: ["draft", "Low"],
  open: ["open", "Open"], assigned: ["info", "Planned"], travelling: ["running", "On the way"], working: ["running", "Working"], on_hold: ["on_hold", "On hold"], completed: ["done", "Done, to check"],
  closed: ["closed", "Closed"], cancelled: ["draft", "Cancelled"], in_progress: ["running", "In progress"], waiting: ["draft", "Waiting for customer"], resolved: ["resolved", "Solved"],
  in_service: ["active", "Working"], down: ["down", "Stopped"], retired: ["retired", "Retired"], draft: ["draft", "Draft"], upcoming: ["info", "Starts later"], active: ["active", "Active"], expired: ["expired", "Expired"],
  warranty: ["active", "Under warranty"], comprehensive: ["active", "Full contract"], labour_only: ["partial", "Labour contract"], none: ["draft", "No cover"], internal: ["info", "Own machine"],
  pending: ["pending", "Not billed"], billed: ["billed", "Billed"], paused: ["paused", "Paused"], ended: ["closed", "Ended"],
};
export const tag = (id) => { const [look, label] = LOOKS[id] || [id, id]; return badge(look, label); };
export const statusText = (id) => (LOOKS[id] || [id, id])[1];

/** Two-line cell: the main thing, and what belongs to it. */
export const two = (main, sub) => html`${main}${sub && html`<div class="muted small sub">${sub}</div>`}`;
/** A row of choices with one in force. Choosing one runs view.actions[act]({ to }). */
export const choices = (list, current, act) => html`<div class="chips mb-12">${list.map(([id, label]) => html`<button type="button" class="chip" aria-pressed="${id === current}" ${id === current && html`style="border-color:var(--accent);color:var(--accent);font-weight:600"`} data-act="${act}" data-args="${JSON.stringify({ to: id })}">${label}</button>`)}</div>`;
/** A name that opens something, where a boxed button would be too heavy. */
export const link = (label, act, data = {}) => html`<button type="button" class="link" data-act="${act}" data-args="${JSON.stringify(data)}">${label}</button>`;
export const unit = (r) => (r.asset_name ? two(r.asset_name, r.serial_no || r.asset_no) : "");
export const hours = (minutes) => (minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h${minutes % 60 ? ` ${minutes % 60} min` : ""}`);
export const reading = (v, unitName) => `${qty(v)}${unitName ? ` ${unitName}` : ""}`;
export const dueCell = (iso) => (iso ? two(date(iso), dueNote(iso)) : "");

export function timeLeft(iso) {
  const minutes = Math.round((new Date(iso) - Date.now()) / 60000);
  const size = Math.abs(minutes);
  const words = size < 60 ? `${size} min` : size < 2880 ? `${Math.round(size / 60)} h` : `${Math.round(size / 1440)} days`;
  return minutes < 0 ? html`<span class="late">${words} late</span>` : html`${words} left`;
}

/** Where a ticket stands against what was promised: first the answer, then the fix. */
export function promise(t) {
  if (t.status === "resolved" || t.status === "closed") return t.clocks.resolve === "met" ? badge("ok", "In time") : badge("draft", "Late");
  if (t.clocks.resolve === "paused") return html`<span class="muted">Clock paused</span>`;
  return t.first_response_at ? two(timeLeft(t.resolve_due), "to fix") : two(timeLeft(t.respond_due), "to answer");
}

export const itemOptions = (o) => o.items.map((i) => [i.id, `${i.name} · ${i.sku}`]);
export const assetOptions = (list) => list.map((a) => [a.id, [a.name, a.serial_no || a.asset_no, a.customer_name].filter(Boolean).join(" · ")]);
export const people = (list) => list.map((p) => [p.id, p.name]);
export const customerOptions = (o) => o.customers.map((c) => [c.id, c.name]);

const digits = (phone) => String(phone || "").replace(/\D/g, "").replace(/^0+/, "");
export const callLink = (phone) => (digits(phone).length >= 10 ? html`<a href="tel:+${digits(phone).length === 10 ? "91" : ""}${digits(phone)}">${phone}</a>` : phone || "");
export const whatsApp = (phone, message, label = "Send on WhatsApp") => (digits(phone).length >= 10
  ? html`<a class="btn sm" target="_blank" rel="noopener" href="https://wa.me/${digits(phone).length === 10 ? "91" : ""}${digits(phone)}?text=${encodeURIComponent(message)}">${label}</a>` : "");
export const mapLink = (place, label) => html`<a target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(place)}">${label}</a>`;

/** What cover a unit has, in one sentence. */
export function coverText(c) {
  if (c.kind === "warranty") return `Under warranty until ${date(c.until)}. Labour and parts are free.`;
  if (c.kind === "comprehensive") return `Contract ${c.contract_no} until ${date(c.until)}. Labour and parts are free.`;
  if (c.kind === "labour_only") return `Contract ${c.contract_no} until ${date(c.until)}. Labour is free, parts are charged.`;
  return c.kind === "internal" ? "Your own machine." : "No warranty or contract. The customer pays for the visit, labour and parts.";
}
export const soon = (iso, days) => iso && daysUntil(iso) <= days;

/** The top of a printed sheet: who we are on the left, what it is on the right. */
export function letterhead(company, title, number, when) {
  const a = company.address || {};
  const place = [a.line1, a.line2, [a.city, a.pincode].filter(Boolean).join(" "), a.state].filter(Boolean).join(", ");
  return html`<header><div><h2>${company.name}</h2>${place && html`<div>${place}</div>`}${company.tax_id && html`<div>GSTIN ${company.tax_id}</div>`}</div><div style="text-align:right"><b>${title}</b><div>${number}</div><div>${when}</div></div></header>`;
}
