import { badge, button, html, openForm, qty, table, words } from "./kit.js";

const itemCell = (r) => html`${r.item_name} <span class="muted small">${r.sku}</span>`;
const shortDate = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

/** One row per item, one column per week. */
function weekGrid(rows, empty) {
  const weeks = [...new Set(rows.map((r) => r.week_start))].sort();
  const items = [...new Map(rows.map((r) => [r.item_id, r])).values()];
  const cell = (item, week) => rows.filter((r) => r.item_id === item.item_id && r.week_start === week).map((r) =>
    html`<div>${qty(r.qty)} ${r.status && r.status !== "planned" ? badge(r.status) : r.source === "manual" ? html`<span class="muted small">by hand</span>` : ""}</div>`);
  return table([["Item", itemCell], ...weeks.map((w) => [shortDate(w), (item) => cell(item, w), "num"])], items, empty);
}

export async function planningTab(view) {
  const [{ forecasts }, { mps }, mrp, capacity, { items }, { params }, { vendors }] = await Promise.all([
    view.get("/planning/forecasts"), view.get("/planning/mps"), view.get("/planning/mrp"), view.get("/planning/capacity?weeks=6"),
    view.api("/api/v1/inventory/items"), view.get("/planning/params"), view.get("/subcontract/options"),
  ]);
  const open = mrp.orders.filter((o) => o.status === "suggested");
  view.show(html`
    <div class="card"><div class="row between wrap gap-8 mb-12"><h3>1. Demand forecast</h3><div class="mfg-actions">${button("Set a week", "forecast")} ${button("Forecast from past sales", "forecastAuto", {}, "primary")}</div></div>
      ${weekGrid(forecasts, "No forecast yet. Open sales orders are always planned for, with or without one.")}</div>
    <div class="card"><div class="row between wrap gap-8 mb-12"><h3>2. Master schedule</h3><div class="mfg-actions">${button("Fix a week", "mps")} ${button("Build schedule", "mpsAuto", {}, "primary")}</div></div>
      ${weekGrid(mps, "Not built yet. It turns demand into weekly quantities for the goods you make.")}</div>
    <div class="card"><div class="row between wrap gap-8 mb-12"><h3>3. What to make and buy</h3><div class="mfg-actions">${button("Planning rules", "params")} ${button("Run MRP", "mrp", {}, "primary")}</div></div>
      ${mrp.run && html`<p class="muted small mb-12">${mrp.run.run_no}, run ${new Date(mrp.run.created_at).toLocaleString("en-IN")}. Running it again replaces suggestions you have not acted on.</p>`}
      ${table([
        ["Do", (o) => words(o.supply_type)], ["Item", itemCell], ["Quantity", (o) => html`${qty(o.qty)} ${o.uom}`, "num"],
        ["Start", (o) => (o.supply_type === "expedite" ? "" : shortDate(o.start_date))], ["Needed", (o) => html`${shortDate(o.due_date)} ${o.is_late ? html`<span class="badge badge-danger">late start</span>` : ""}`],
        ["Because of", (o) => [...new Set(o.pegging.map((p) => p.source))].join(", ")],
        ["", (o) => (o.status === "converted" ? badge("converted") : o.supply_type === "expedite" ? html`<span class="muted small">Ask for it sooner</span>` : button({ make: "Create work order", buy: "Order", subcontract: "Send to job work" }[o.supply_type], "convert", { id: o.id }))],
      ], mrp.orders, mrp.run ? "Nothing to do: stock and open orders cover the demand." : "Not run yet.")}
      ${open.length > 0 && html`<p class="muted small mt-12">${open.length} suggestion(s) open.</p>`}</div>
    <div class="card"><h3>4. Capacity: how full each work center is</h3>
      ${table([["Work center", (c) => c.name], ...capacity.weeks.map((w, i) => [shortDate(w), (c) => {
        const cell = c.weeks[i];
        const label = cell.load_pct === null ? (cell.needed_minutes ? "no working time" : "–") : `${cell.load_pct}%`;
        return html`<span title="${qty(cell.needed_minutes)} of ${qty(cell.available_minutes)} minutes" class="${cell.overloaded ? "badge badge-danger" : ""}">${label}</span>`;
      }, "num"])], capacity.work_centers, "Add work centers first.")}
      <p class="muted small mt-12">Includes open job cards, unreleased work orders and the suggestions above.</p></div>`);

  const itemField = { name: "item_id", label: "Item", type: "select", required: true, options: items.map((i) => [i.id, `${i.sku} · ${i.name}`]) };
  const vendorOptions = vendors.map((v) => [v.id, v.name]);
  const today = new Date().toLocaleDateString("en-CA");
  const save = (path) => (d) => view.post(path, d).then(view.reload);
  const weekForm = (title, note, path) => () => openForm({
    title, note, onSubmit: save(path),
    fields: [itemField, { name: "week", label: "Any day in the week", type: "date", required: true, value: today }, { name: "qty", label: "Quantity", type: "number", required: true }],
  });
  view.actions = {
    forecast: weekForm("Set a week's forecast", "", "/planning/forecasts"),
    mps: weekForm("Fix a week in the schedule", "Fixed weeks are kept when the schedule is rebuilt. Enter 0 to clear one.", "/planning/mps"),
    forecastAuto: () => openForm({ title: "Forecast from past sales", submit: "Forecast", note: "Uses average weekly sales. Weeks you set by hand are kept.", onSubmit: save("/planning/forecasts/generate"),
      fields: [{ name: "lookback_weeks", label: "Weeks to look back", type: "number", value: 12, required: true }, { name: "weeks", label: "Weeks to forecast", type: "number", value: 8, required: true }] }),
    mpsAuto: () => view.post("/planning/mps/generate").then(view.reload),
    mrp: () => view.post("/planning/mrp/run").then(view.reload),
    params: () => openForm({
      title: "Planning rules for an item", note: params.length ? `Already set for ${params.map((p) => p.sku).join(", ")}. Saving again changes only what you fill in.` : "Without rules, items with a BOM are made and the rest are bought, in the exact quantity needed.",
      onSubmit: save("/planning/params"),
      fields: [itemField,
        { name: "supply_type", label: "How we get it", type: "select", blank: "Leave as is", options: [["make", "Make"], ["buy", "Buy"], ["subcontract", "Job work"]] },
        { name: "lot_policy", label: "Order size", type: "select", blank: "Leave as is", options: [["lot_for_lot", "Exactly what is needed"], ["fixed", "Fixed lots"], ["min_multiple", "Minimum, then multiples"]] },
        { name: "lot_size", label: "Lot or multiple", type: "number" }, { name: "min_lot", label: "Minimum order", type: "number" },
        { name: "lead_time_days", label: "Lead time, days", type: "number" }, { name: "safety_stock", label: "Safety stock", type: "number" },
        { name: "vendor_id", label: "Usual vendor", type: "select", blank: "Leave as is", options: vendorOptions }],
    }),
    convert: async ({ id }) => {
      const order = mrp.orders.find((o) => o.id === id);
      const send = async (d) => {
        const made = await view.post(`/planning/mrp/orders/${id}/convert`, d);
        view.toast(`Created ${words(made.type)} ${made.number}`);
        view.reload();
      };
      if (order.supply_type === "make") return send({});
      const outside = order.supply_type === "subcontract";
      return openForm({
        title: `Order ${qty(order.qty)} ${order.uom} of ${order.item_name}`, submit: "Create", onSubmit: send,
        note: outside ? "" : "With a vendor this creates a purchase order at standard cost. Without one it creates a requisition.",
        fields: [{ name: "vendor_id", label: "Vendor", type: "select", blank: outside ? "Usual vendor" : "Usual vendor, or a requisition", options: vendorOptions }, ...(outside ? [{ name: "rate", label: "Rate ₹ per unit", type: "number", required: true }] : [])],
      });
    },
  };
}
