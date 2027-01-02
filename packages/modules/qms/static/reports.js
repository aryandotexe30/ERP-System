import { html, qty, table } from "./kit.js";

export async function reportsTab(view) {
  const s = await view.get("/summary");
  view.show(html`<div class="grid-2">
    <div class="card"><h3>Suppliers, worst first</h3>${table([
      ["Supplier", (v) => v.name], ["Lots", (v) => v.lots, "num"], ["Lots passed", (v) => v.lots_passed, "num"], ["Units received", (v) => qty(v.qty), "num"],
      ["Units rejected", (v) => qty(v.qty_rejected), "num"], ["Rejected", (v) => `${v.reject_pct}%`, "num"]], s.suppliers, "No incoming inspections decided yet.")}</div>
    <div class="card"><h3>Most common defects</h3>${table([["Defect", (d) => d.defect], ["Reports", (d) => d.count, "num"]], s.defects, "No defects reported.")}</div></div>
    ${s.missed_dispatches > 0 && html`<div class="card"><h3>Shipped without inspection: ${s.missed_dispatches}</h3><p class="muted small">Each one has a non-conformance report.</p></div>`}`);
}
