import { api, escapeHtml, fmtMoney, toast } from "./api.js";

export async function renderProcurement(root) {
  const [vendors, pos, grns] = await Promise.all([
    api("/api/v1/procurement/vendors"),
    api("/api/v1/procurement/purchase-orders"),
    api("/api/v1/procurement/grns"),
  ]);

  root.innerHTML = `
    <div class="card">
      <div class="row between mb-12">
        <h3>Vendors &amp; Performance Scorecards (${vendors.vendors.length})</h3>
        <button id="auto-pr-btn" class="btn btn-primary sm">Auto-Generate Reorder PR</button>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>Code</th><th>Name</th><th>GSTIN</th><th>MSME Reg</th><th>On-Time %</th><th>Quality %</th></tr></thead>
        <tbody>
          ${vendors.vendors.map((v) => `<tr><td>${escapeHtml(v.code)}</td><td>${escapeHtml(v.name)}</td><td>${escapeHtml(v.gstin_tax_id)}</td><td>${escapeHtml(v.msme_reg_no)}</td><td>${escapeHtml(v.on_time_rate)}%</td><td>${escapeHtml(v.quality_score)}%</td></tr>`).join("")}
        </tbody>
      </table></div>
    </div>
    <div class="grid-2">
      <div class="card">
        <h3>Purchase Orders (${pos.purchase_orders.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>PO No</th><th>Vendor</th><th>Total</th><th>Status</th></tr></thead>
          <tbody>
            ${pos.purchase_orders.map((p) => `<tr><td>${escapeHtml(p.po_no)}</td><td>${escapeHtml(p.vendor_name)}</td><td>${fmtMoney(p.grand_total)}</td><td><span class="badge badge-info">${escapeHtml(p.status)}</span></td></tr>`).join("")}
          </tbody>
        </table></div>
      </div>
      <div class="card">
        <h3>Goods Receipt Notes (${grns.grns.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>GRN No</th><th>Receipt Date</th><th>QC Hold</th></tr></thead>
          <tbody>
            ${grns.grns.map((g) => `<tr><td>${escapeHtml(g.grn_no)}</td><td>${escapeHtml(g.receipt_date)}</td><td>${g.qc_hold ? "YES" : "NO"}</td></tr>`).join("")}
          </tbody>
        </table></div>
      </div>
    </div>
  `;
  document.getElementById("auto-pr-btn").onclick = async () => {
    const res = await api("/api/v1/procurement/requisitions/auto-reorder", { method: "POST", body: "{}" });
    toast(res.requisition ? `Created ${res.requisition.req_no}` : "No low-stock items to reorder");
  };
}
