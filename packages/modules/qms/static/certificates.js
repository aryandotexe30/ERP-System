import { badge, button, date, html, openForm, qty, table } from "./kit.js";
import { fact, itemCell, limits, when } from "./shared.js";
import { inspectionScreen } from "./inspections.js";
import { ncrScreen } from "./ncrs.js";
import { complaintScreen } from "./complaints.js";

export async function certificatesTab(view) {
  const [{ certificates }, { batches }] = await Promise.all([view.get("/certificates"), view.get("/batches")]);
  view.show(html`<div class="card"><h3>Certificates of analysis</h3>${table([["Number", (c) => button(c.coa_no, "certificate", { id: c.id })], ["Item", itemCell], ["Batch", (c) => c.batch_no || ""], ["Customer", (c) => c.customer_name], ["Issued", (c) => date(c.issued_on)], ["Status", (c) => badge(c.status)]],
      certificates, "None yet. Open an inspection that passed and choose Issue certificate.")}</div>
    <div class="card"><h3>Batches</h3>${table([["Batch", (b) => button(b.batch_no, "batch", { item_id: b.item_id, batch_no: b.batch_no })], ["Item", itemCell], ["In stock", (b) => html`${qty(b.qty)} ${b.uom}`, "num"], ["Last movement", (b) => when(b.last_moved)]],
      batches, "No batch has moved yet.")}</div>`);
  view.actions = { certificate: ({ id }) => view.go(certificateScreen, id), batch: (key) => view.go(batchScreen, key) };
}

const result = (c) => (c.kind === "numeric" ? `${c.readings.map(qty).join(", ")}${c.unit ? ` ${c.unit}` : ""}` : "Pass");
const PRINT = `body{font:14px/1.5 system-ui,sans-serif;color:#111;max-width:760px;margin:32px auto;padding:0 24px}h1{font-size:22px;margin:24px 0 4px}table{width:100%;border-collapse:collapse;margin:20px 0}
th,td{border:1px solid #bbb;padding:7px 9px;text-align:left}th{background:#f2f2f2}dl{display:grid;grid-template-columns:150px 1fr 150px 1fr;gap:4px 12px}dt{color:#555}dd{margin:0}.sign{display:flex;justify-content:space-between;margin-top:64px}
.void{color:#b00020;border:2px solid #b00020;padding:8px;font-weight:700}@media print{button{display:none}}`;

function certificateBody(c, status, reason) {
  const facts = [["Certificate", c.coa_no], ["Date", date(c.issued_on)], ["Product", `${c.item_name} (${c.sku})`], ["Batch", c.batch_no], ["Quantity", `${qty(c.qty)} ${c.uom}`], ["Customer", c.customer], ["Reference", c.reference], ["Inspection", c.insp_no], ["Serials", c.serial_nos.join(", ")]];
  return html`${status === "revoked" && html`<p class="void">REVOKED: ${reason}</p>`}
    <dl>${facts.filter(([, v]) => v).map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl>
    <table><thead><tr><th>Test</th><th>Method</th><th>Specification</th><th>Result</th><th>Verdict</th></tr></thead><tbody>${c.checks.map((k) => html`<tr><td>${k.name}</td><td>${k.method}</td><td>${limits(k)}</td><td>${result(k)}</td><td>Pass</td></tr>`)}</tbody></table>
    ${c.notes && html`<p>${c.notes}</p>`}<p>This batch was inspected and meets the specification above.</p>`;
}

export async function certificateScreen(view, id) {
  const row = await view.get(`/certificates/${id}`);
  const c = row.content;
  view.show(html`<div class="card"><div class="row between wrap gap-12"><h3>${c.coa_no} · ${c.item_name}</h3>${badge(row.status)}</div>
      <div class="facts">${fact("Batch", c.batch_no)}${fact("Quantity", `${qty(c.qty)} ${c.uom}`)}${fact("Customer", c.customer)}${fact("Reference", c.reference)}${fact("Issued", date(c.issued_on))}${fact("Issued by", c.issued_by)}${fact("Revoked because", row.revoke_reason)}</div>
      <div class="actions">${button("← All certificates", "back")}${button("Print or save as PDF", "print", {}, "primary")}${button(`Open ${c.insp_no}`, "inspection")}${row.status === "issued" && button("Revoke", "revoke")}</div></div>
    <div class="card"><h3>Results</h3>${table([["Test", (k) => k.name], ["Method", (k) => k.method], ["Specification", limits], ["Result", result]], c.checks)}</div>`);
  view.actions = {
    back: () => view.go(certificatesTab),
    inspection: () => view.jump("inspections", inspectionScreen, row.inspection_id),
    revoke: () => openForm({ title: `Revoke ${c.coa_no}?`, note: "Tell the customer yourself. The certificate stays on record, marked as revoked.", submit: "Revoke", fields: [{ name: "reason", label: "Reason", required: true }], onSubmit: (d) => view.post(`/certificates/${id}/revoke`, d).then(view.reload) }),
    print: () => {
      const page = window.open("", "_blank");
      if (!page) throw new Error("The browser blocked the print window. Allow pop-ups for this site");
      page.document.write(html`<!doctype html><title>${c.coa_no}</title><style>${PRINT}</style><button>Print or save as PDF</button>
        <h1>Certificate of Analysis</h1><p>${c.company}</p>${certificateBody(c, row.status, row.revoke_reason)}<div class="sign"><div>Inspected by<br>${c.inspected_by}</div><div>Approved by<br>${c.issued_by}</div></div>`);
      page.document.close();
      page.document.querySelector("button").onclick = () => page.print();
    },
  };
}

const OPENS = { inspection: ["inspections", inspectionScreen], ncr: ["ncrs", ncrScreen], complaint: ["complaints", complaintScreen], certificate: ["certificates", certificateScreen] };
export async function batchScreen(view, { item_id: itemId, batch_no: batchNo }) {
  const b = await view.get(`/batch-history?${new URLSearchParams({ item_id: itemId, batch_no: batchNo })}`);
  view.show(html`<div class="card"><h3>Batch ${b.batch_no} · ${b.item_name}</h3>
      <div class="facts">${fact("Item", b.sku)}${fact("Supplier", b.suppliers.join(", "))}${b.stock.map((s) => fact(s.warehouse, `${qty(s.qty)} ${b.uom}`))}${!b.stock.length && fact("In stock", "none")}</div>
      <div class="actions">${button("← All batches", "back")}</div></div>
    <div class="card"><h3>History</h3>${table([["When", (t) => when(t.at)], ["What", (t) => (t.id ? button(t.title, "open", { kind: t.kind, id: t.id }) : t.title)], ["Details", (t) => t.detail]], b.timeline)}</div>`);
  view.actions = { back: () => view.go(certificatesTab), open: ({ kind, id }) => view.jump(...OPENS[kind], id) };
}
