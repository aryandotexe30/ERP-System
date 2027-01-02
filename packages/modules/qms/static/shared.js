import { html, qty } from "./kit.js";

export const GATES = [["incoming", "Incoming goods"], ["in_process", "In-process"], ["final", "Finished goods"], ["pre_dispatch", "Before dispatch"]];
export const gateName = (id) => Object.fromEntries(GATES)[id] || "";
export const SEVERITIES = [["minor", "Minor"], ["major", "Major"], ["critical", "Critical"]];
export const itemCell = (r) => (r.item_id ? html`${r.item_name} <span class="muted small">${r.sku}</span>` : "–");
export const itemOptions = (options) => options.items.map((i) => [i.id, `${i.sku} · ${i.name} (${i.uom})`]);
export const stores = (options) => options.warehouses.filter((w) => w.warehouse_type === "standard").map((w) => [w.id, w.name]);
export const today = () => new Date().toLocaleDateString("en-CA");
export const when = (iso) => (iso ? new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "");
export const fact = (label, value) => value ? html`<div><span>${label}</span>${value}</div>` : "";

export function limits(c) {
  if (c.kind !== "numeric") return "Pass or fail";
  const unit = c.unit ? ` ${c.unit}` : "";
  if (c.min_value === null) return `up to ${qty(c.max_value)}${unit}`;
  if (c.max_value === null) return `at least ${qty(c.min_value)}${unit}`;
  return `${qty(c.min_value)} to ${qty(c.max_value)}${unit}`;
}
