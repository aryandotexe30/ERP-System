import { badge, button, html, openForm, qty, table } from "./kit.js";
import { GATES, SEVERITIES, fact, gateName, itemCell, itemOptions, limits, stores, when } from "./shared.js";
import { ncrScreen } from "./ncrs.js";
import { certificateScreen } from "./certificates.js";

export async function inspectionsTab(view) {
  const [{ inspections }, summary, { templates }] = await Promise.all([view.get("/inspections"), view.get("/summary"), view.get("/templates")]);
  const waiting = inspections.filter((i) => i.status === "pending");
  const done = inspections.filter((i) => i.status !== "pending");
  const a = summary.attention;
  const attention = [[a.complaints_overdue, "Complaints past their answer date"], [a.capas_overdue, "Corrective actions overdue"], [a.equipment_unusable, "Instruments not fit for use"], [a.equipment_due_soon, "Instruments due for calibration within 30 days"]]
    .filter(([n]) => n > 0).map(([n, label]) => `${label}: ${n}`);
  const columns = (last) => [
    ["Inspection", (i) => button(i.insp_no, "view", { id: i.id })],
    ["Gate", (i) => gateName(i.gate)],
    ["Item", itemCell],
    ["Batch", (i) => i.batch_no || ""],
    ["For", (i) => html`${i.ref_no}${i.party_name && html`<div class="muted small">${i.party_name}</div>`}`],
    ["Quantity", (i) => html`${qty(i.qty)} ${i.uom}`, "num"],
    ...last,
  ];
  view.show(html`
    <div class="kpi-grid">
      ${[["Waiting for inspection", waiting.length], ["Lots on hold", waiting.filter((i) => i.held_qty > 0).length], ["Open non-conformances", summary.open_ncrs],
        ["Passed first time", summary.first_pass_pct === null ? "–" : `${summary.first_pass_pct}%`]]
        .map(([label, value]) => html`<div class="kpi-card"><div class="kpi-label">${label}</div><div class="kpi-value">${value}</div></div>`)}
    </div>
    ${attention.length > 0 && html`<div class="card"><h3>Needs attention</h3><p class="small">${attention.join(" · ")}</p></div>`}
    <div class="card"><div class="row between mb-12"><h3>Waiting for inspection</h3>${button("New inspection", "create", {}, "primary")}</div>
      ${table(columns([["On hold", (i) => (i.held_qty ? qty(i.held_qty) : "no"), "num"]]), waiting, "Nothing is waiting. Inspections open by themselves when goods arrive, production finishes or an order is confirmed for an item with a template.")}</div>
    <div class="card"><h3>Decided</h3>
      ${table(columns([["Rejected", (i) => qty(i.qty_rejected), "num"], ["Result", (i) => badge(i.status)]]), done, "No decisions yet.")}</div>
    ${!templates.length && html`<div class="card"><h3>New here?</h3><p class="muted small mb-12">Load sample templates, a supplier delivery and a few inspections to click through. It adds sample items, stock and ledger entries to this company, and there is no undo button.</p>${button("Load sample data", "sample")}</div>`}`);
  view.actions = {
    view: ({ id }) => view.go(inspectionScreen, id),
    sample: async () => {
      await view.post("/sample-data");
      view.toast("Sample data loaded");
      view.reload();
    },
    create: async () => {
      const options = await view.get("/options");
      openForm({
        title: "New inspection", submit: "Create", note: "For stock you want to check outside the automatic gates.",
        fields: [
          { name: "gate", label: "Type", type: "select", required: true, value: "incoming", options: GATES },
          { name: "item_id", label: "Item", type: "select", required: true, options: itemOptions(options) },
          { name: "qty", label: "Quantity", type: "number", required: true },
          { name: "warehouse_id", label: "Warehouse", type: "select", options: stores(options), blank: "Main" },
          { name: "batch_no", label: "Batch number" },
          { name: "serial_nos", label: "Serials, comma-separated" },
          { name: "template_id", label: "Template", type: "select", blank: "Best match", options: templates.filter((t) => t.status === "active").map((t) => [t.id, t.name]) },
          { name: "ref_no", label: "Reference" },
          { name: "hold_stock", label: "Hold the stock until decided", type: "checkbox", value: true },
        ],
        onSubmit: async (d) => view.go(inspectionScreen, (await view.post("/inspections", d)).id),
      });
    },
  };
}

/** The verdict on a numeric check as it is typed. The server decides again when it is saved. */
function verdict(check, text) {
  const readings = text.split(",").map((r) => r.trim()).filter(Boolean).map(Number);
  if (!readings.length) return "";
  if (readings.some(Number.isNaN)) return html`<span class="muted small">numbers only</span>`;
  const ok = readings.every((r) => (check.min_value === null || r >= check.min_value) && (check.max_value === null || r <= check.max_value));
  return badge(ok ? "passed" : "failed");
}
const shown = (check) => (check.result ? badge(check.result === "pass" ? "passed" : "failed") : "");

export async function inspectionScreen(view, id) {
  const i = await view.get(`/inspections/${id}`);
  const usable = i.status === "pending" && i.checks.some((c) => c.kind === "numeric")
    ? (await view.get("/equipment")).equipment.filter((e) => ["ok", "due_soon"].includes(e.state) || i.checks.some((c) => c.equipment_id === e.id)) : [];
  const open = i.status === "pending";
  view.show(html`
    <div class="card">
      <div class="row between wrap gap-12"><div><h3>${i.insp_no} · ${i.item_name}</h3><div class="muted small">${gateName(i.gate)}${i.template_name && ` · ${i.template_name}, version ${i.template_version}`}</div></div>${badge(i.status)}</div>
      <div class="facts">
        ${fact("Quantity", `${qty(i.qty)} ${i.uom}`)}${fact("Check at least", `${qty(i.sample_qty)} ${i.uom}`)}${fact("Batch", i.batch_no)}${fact("For", i.ref_no)}
        ${fact(i.party_type === "customer" ? "Customer" : "Supplier", i.party_name)}${fact("Serials", i.serial_nos.join(", "))}
        ${open ? fact("On hold in quarantine", i.held_qty ? qty(i.held_qty) : "") : html`${fact("Accepted", qty(i.qty_accepted))}${fact("Rejected", qty(i.qty_rejected))}${fact("Decided", `${i.inspected_by_name} · ${when(i.inspected_at)}`)}`}
      </div>
      ${i.remarks && html`<p class="small mb-12">${i.remarks}</p>`}
      <div class="actions">${button("← All inspections", "back")}
        ${open && i.checks.length > 0 && button("Save readings", "save")}
        ${open && button("Decide", "decide", {}, "primary")}
        ${open && i.ref_type !== "qms_ncr" && button("Skip inspection", "waive")}
        ${["passed", "partial"].includes(i.status) && i.checks.length > 0 && i.checks.every((c) => c.result === "pass") && button("Issue certificate", "certify", {}, "primary")}
        ${i.ncrs.map((n) => button(`Open ${n.ncr_no}`, "ncr", { id: n.id }))}</div>
    </div>
    <div class="card"><h3>Checks</h3>
      ${i.checks.length ? html`<div class="table-wrap"><table class="stack qms-readings">
        <thead><tr><th>Check</th><th>Allowed</th><th>${open ? "Readings, comma-separated" : "Readings"}</th><th>Result</th>${(usable.length > 0 || i.checks.some((c) => c.equipment)) && html`<th>Measured with</th>`}<th>Remark</th></tr></thead>
        <tbody>${i.checks.map((c, n) => html`<tr data-check="${n}">
          <td>${c.name} ${c.is_critical ? badge("critical") : ""}${c.method && html`<div class="muted small">${c.method}</div>`}</td>
          <td class="qms-limits" data-label="Allowed">${limits(c)}${c.target !== null && html`<div class="muted small">target ${qty(c.target)}</div>`}</td>
          <td data-label="Reading">${!open ? c.readings.join(", ") : c.kind === "numeric" ? html`<input data-readings aria-label="Readings for ${c.name}" value="${c.readings.join(", ")}">`
            : html`<select data-result aria-label="Result for ${c.name}">${[["", "Not checked"], ["pass", "Pass"], ["fail", "Fail"]].map(([v, label]) => html`<option value="${v}">${label}</option>`)}</select>`}</td>
          <td data-verdict data-label="Result">${shown(c)}</td>
          ${(usable.length > 0 || i.checks.some((x) => x.equipment)) && html`<td data-label="Measured with">${open && c.kind === "numeric" ? html`<select data-equipment aria-label="Equipment for ${c.name}"><option value="">Not recorded</option>${usable.map((e) => html`<option value="${e.id}">${e.code} · ${e.name}</option>`)}</select>` : c.equipment}</td>`}
          <td data-label="Remark">${open ? html`<input data-remark aria-label="Remark for ${c.name}" value="${c.remark}">` : c.remark}</td></tr>`)}</tbody></table></div>`
        : html`<p class="muted small">No template matched, so there is no checklist. Decide on the quantity directly.</p>`}</div>`);

  const rows = [...view.root.querySelectorAll("[data-check]")];
  for (const row of open ? rows : []) {
    const check = i.checks[row.dataset.check];
    const select = row.querySelector("[data-result]");
    if (select) select.value = check.result;
    const tool = row.querySelector("[data-equipment]");
    if (tool) tool.value = check.equipment_id || "";
    row.oninput = (e) => {
      const cell = row.querySelector("[data-verdict]");
      if (e.target.matches("[data-readings]")) cell.innerHTML = verdict(check, e.target.value);
      if (e.target.matches("[data-result]")) cell.innerHTML = shown({ result: e.target.value });
    };
  }
  const readings = () => rows.map((row) => ({
    id: i.checks[row.dataset.check].id, readings: row.querySelector("[data-readings]")?.value, result: row.querySelector("[data-result]")?.value,
    remark: row.querySelector("[data-remark]").value, equipment_id: row.querySelector("[data-equipment]")?.value,
  }));
  view.actions = {
    back: () => view.go(inspectionsTab),
    ncr: ({ id: ncr }) => view.jump("ncrs", ncrScreen, ncr),
    certify: () => openForm({
      title: "Issue a certificate of analysis", submit: "Issue", note: `Certifies ${qty(i.qty_accepted)} ${i.uom} with the results recorded here.`,
      fields: [{ name: "customer_name", label: "Customer", value: i.party_type === "customer" ? i.party_name : "" }, { name: "reference", label: "Order or invoice number", value: i.party_type === "customer" ? i.ref_no : "" }, { name: "notes", label: "Notes on the certificate", type: "textarea" }],
      onSubmit: async (d) => view.jump("certificates", certificateScreen, (await view.post(`/inspections/${id}/certificate`, d)).id),
    }),
    save: async () => {
      await view.post(`/inspections/${id}/results`, { checks: readings() });
      view.toast("Readings saved");
      view.reload();
    },
    decide: async () => {
      const checks = readings();
      const places = i.held_qty ? stores(await view.get("/options")) : [];
      const saved = checks.length ? await view.post(`/inspections/${id}/results`, { checks }) : i;
      const missing = saved.checks.filter((c) => !c.result);
      if (missing.length) throw new Error(`Record a result first for: ${missing.map((c) => c.name).join(", ")}`);
      const failed = saved.checks.filter((c) => c.result === "fail");
      openForm({
        title: failed.length ? "Some checks failed" : "Accept or reject", submit: "Confirm decision",
        note: `${failed.length ? `${failed.map((c) => c.name).join(", ")} failed. ` : ""}Accepted units ${i.held_qty ? "go back to usable stock" : "carry on"}. Rejected units go to quarantine with a non-conformance report. This cannot be changed afterwards.`,
        fields: [
          { name: "qty_accepted", label: `Accepted, out of ${qty(i.qty)} ${i.uom}`, type: "number", required: true, value: failed.length ? 0 : i.qty },
          ...(places.length > 1 ? [{ name: "warehouse_id", label: "Put accepted units in", type: "select", required: true, value: i.warehouse_id, options: places }] : []),
          ...(!i.batch_no && i.gate === "pre_dispatch" ? [{ name: "batch_no", label: "Batch checked" }] : []),
          ...(i.serial_nos.length ? [{ name: "rejected_serials", label: "Rejected serials, if only some" }] : []),
          { name: "defect", label: "Defect, if any are rejected", placeholder: failed.map((c) => c.name).join(", ") },
          { name: "severity", label: "Severity, if any are rejected", type: "select", options: SEVERITIES, blank: "From the checks" },
          { name: "remarks", label: "Remarks", type: "textarea" },
        ],
        onSubmit: (d) => view.post(`/inspections/${id}/decide`, d).then(view.reload),
      });
    },
    waive: () => openForm({
      title: "Skip this inspection?", submit: "Skip inspection", note: "The units are let through unchecked, and your name and reason stay on record.",
      fields: [{ name: "reason", label: "Reason", required: true }], onSubmit: (d) => view.post(`/inspections/${id}/waive`, d).then(view.reload),
    }),
  };
}
