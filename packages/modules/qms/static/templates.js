import { badge, button, html, openForm, qty, table } from "./kit.js";
import { GATES, gateName, itemOptions, limits } from "./shared.js";

const target = (t) => (t.item_id ? `${t.sku} · ${t.item_name}` : t.category ? `Category: ${t.category}` : "Every item");
const sample = (t) => ({ all: "Every unit", percent: `${qty(t.sample_value)}% of the lot`, fixed: `${qty(t.sample_value)} per lot` })[t.sample_method];

export async function templatesTab(view) {
  const [{ templates }, options] = await Promise.all([view.get("/templates"), view.get("/options")]);
  view.show(html`<div class="card"><div class="row between mb-12"><h3>Inspection templates</h3>${button("New template", "create", {}, "primary")}</div>
    ${table([
      ["Template", (t) => html`${t.name}<div class="muted small">${t.code} · version ${t.version}</div>`], ["Gate", (t) => gateName(t.gate)],
      ["Applies to", (t) => html`${target(t)}${t.operation && html`<div class="muted small">Operation: ${t.operation}</div>`}`], ["Sample", sample],
      ["Checks", (t) => t.checks.map((c) => html`<div class="small">${c.name}: <span class="muted">${limits(c)}</span>${c.is_critical ? " (critical)" : ""}</div>`)],
      ["Stock", (t) => (t.hold_stock ? "Held until passed" : "Not held")], ["Status", (t) => badge(t.status)],
      ["", (t) => html`<div class="qms-actions">${button("Edit", "edit", { id: t.id })}${button(t.status === "active" ? "Retire" : "Use again", "status", { id: t.id, status: t.status === "active" ? "retired" : "active" })}</div>`],
    ], templates, "No templates yet. Items without one are not inspected.")}</div>`);
  const form = (title, values, onSubmit) => openForm({
    title, values, onSubmit: (d) => onSubmit(d).then(view.reload),
    note: "The most specific template wins: item, then category, then every item.",
    fields: [
      ...(values.id ? [] : [{ name: "code", label: "Code", required: true }]), { name: "name", label: "Name", required: true },
      { name: "gate", label: "Gate", type: "select", required: true, options: GATES },
      { name: "item_id", label: "Item", type: "select", options: itemOptions(options), blank: "Any item" }, { name: "category", label: "Or a whole category" },
      { name: "operation", label: "Operation (in-process only)" },
      { name: "sample_method", label: "How many to check", type: "select", required: true, value: "all", options: [["all", "Every unit"], ["percent", "A percentage"], ["fixed", "A fixed number"]] },
      { name: "sample_value", label: "Percentage or number", type: "number" },
      { name: "hold_stock", label: "Hold stock until passed", type: "checkbox", value: true },
      { name: "checks", label: "Checks", rows: [
        { name: "name", label: "Check", required: true }, { name: "kind", label: "Type", type: "select", required: true, value: "pass_fail", options: [["pass_fail", "Pass or fail"], ["numeric", "Measured"]] },
        { name: "min_value", label: "Minimum", type: "number", signed: true }, { name: "target", label: "Target", type: "number", signed: true }, { name: "max_value", label: "Maximum", type: "number", signed: true },
        { name: "unit", label: "Unit" }, { name: "method", label: "How to check" }, { name: "is_critical", label: "Critical", type: "checkbox" }] },
    ],
  });
  view.actions = {
    create: () => form("New template", {}, (d) => view.post("/templates", d)),
    edit: ({ id }) => {
      const t = templates.find((x) => x.id === id);
      form(`Edit ${t.code}`, { ...t, sample_value: t.sample_value || "" }, (d) => view.put(`/templates/${id}`, d));
    },
    status: ({ id, status }) => view.post(`/templates/${id}/status`, { status }).then(view.reload),
  };
}
