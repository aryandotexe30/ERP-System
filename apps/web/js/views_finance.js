import { api, escapeHtml, fmtMoney } from "./api.js";

export async function renderFinance(root) {
  const [stmts, ar, ap, gst, journals] = await Promise.all([
    api("/api/v1/finance/reports/statements"),
    api("/api/v1/finance/ar/invoices"),
    api("/api/v1/finance/ap/bills"),
    api("/api/v1/finance/reports/gst"),
    api("/api/v1/finance/journals"),
  ]);

  root.innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Total Assets</div><div class="kpi-value">${fmtMoney(stmts.balance_sheet.total_assets)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Total Liabilities</div><div class="kpi-value">${fmtMoney(stmts.balance_sheet.total_liabilities)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Equity + Profit</div><div class="kpi-value">${fmtMoney(stmts.balance_sheet.total_equity_including_profit)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Net GSTR-3B Payable</div><div class="kpi-value">${fmtMoney(gst.gstr3b_net_payable)}</div></div>
      <div class="kpi-card"><div class="kpi-label">TDS Payable</div><div class="kpi-value">${fmtMoney(gst.tds_payable)}</div></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>AR Invoices (${ar.invoices.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Invoice</th><th>Customer</th><th>Total</th><th>Due</th><th>Status</th></tr></thead>
          <tbody>
            ${ar.invoices.map((i) => `<tr><td>${escapeHtml(i.invoice_no)}</td><td>${escapeHtml(i.customer_name)}</td><td>${fmtMoney(i.grand_total)}</td><td>${fmtMoney(i.balance_due)}</td><td><span class="badge badge-info">${escapeHtml(i.status)}</span></td></tr>`).join("")}
          </tbody>
        </table></div>
      </div>

      <div class="card">
        <h3>AP Vendor Bills (${ap.bills.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Bill</th><th>Vendor</th><th>Match</th><th>Total</th><th>Status</th></tr></thead>
          <tbody>
            ${ap.bills.map((b) => `<tr><td>${escapeHtml(b.bill_no)}</td><td>${escapeHtml(b.vendor_name)}</td><td>${escapeHtml(b.match_status)}</td><td>${fmtMoney(b.grand_total)}</td><td><span class="badge badge-warn">${escapeHtml(b.status)}</span></td></tr>`).join("")}
          </tbody>
        </table></div>
      </div>
    </div>

    <div class="card">
      <h3>General Ledger Journals (${journals.journals.length})</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>Journal No</th><th>Date</th><th>Description</th><th>Debit</th><th>Credit</th></tr></thead>
        <tbody>
          ${journals.journals.map((j) => `<tr><td>${escapeHtml(j.journal_no)}</td><td>${escapeHtml(j.entry_date)}</td><td>${escapeHtml(j.description)}</td><td>${fmtMoney(j.total_debit)}</td><td>${fmtMoney(j.total_credit)}</td></tr>`).join("")}
        </tbody>
      </table></div>
    </div>
  `;
}
