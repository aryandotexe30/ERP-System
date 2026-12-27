import { api, escapeHtml, fmtMoney, toast } from "./api.js";

export async function renderDashboard(root) {
  const cockpit = await api("/api/v1/bi/cockpit?role=ceo");
  const k = cockpit.kpis;
  const booksPill = document.getElementById("books-status-pill");
  if (booksPill) {
    booksPill.textContent = k.books_balanced ? "Books Balanced" : "Check Trial Balance";
    booksPill.className = `badge ${k.books_balanced ? "badge-ok" : "badge-danger"}`;
  }

  root.innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Revenue</div><div class="kpi-value">${fmtMoney(k.revenue)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Net Profit (${k.net_margin_pct}%)</div><div class="kpi-value">${fmtMoney(k.net_profit)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Cash &amp; Bank</div><div class="kpi-value">${fmtMoney(k.cash_position)}</div></div>
      <div class="kpi-card"><div class="kpi-label">AR Outstanding</div><div class="kpi-value">${fmtMoney(k.ar_outstanding)}</div></div>
      <div class="kpi-card"><div class="kpi-label">AP Outstanding</div><div class="kpi-value">${fmtMoney(k.ap_outstanding)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Inventory Value</div><div class="kpi-value">${fmtMoney(k.inventory_value)}</div></div>
      <div class="kpi-card"><div class="kpi-label">Low Stock Alerts</div><div class="kpi-value">${k.low_stock_alerts}</div></div>
      <div class="kpi-card"><div class="kpi-label">Current Ratio</div><div class="kpi-value">${k.current_ratio}x</div></div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>AI ERP Copilot (Privacy-First Local / Pluggable LLM)</h3>
        <div class="row gap-8 mb-12">
          <input id="ai-q" type="text" placeholder="Ask: overdue invoices, low stock, GST summary, profit &amp; loss, anomalies...">
          <button id="ai-ask-btn" class="btn btn-primary">Ask</button>
        </div>
        <div class="row gap-6 wrap mb-12">
          <button class="btn sm ai-preset" data-q="Show overdue invoices">Overdue AR</button>
          <button class="btn sm ai-preset" data-q="Which items are low stock?">Low Stock</button>
          <button class="btn sm ai-preset" data-q="What is our GST summary?">GST</button>
          <button class="btn sm ai-preset" data-q="Detect anomalies">Anomalies</button>
          <button class="btn sm ai-preset" data-q="Forecast cash flow">Cash Forecast</button>
        </div>
        <div id="ai-output" class="code-box muted">Ask a natural-language question above to query live ERP financials &amp; stock.</div>
      </div>

      <div class="card">
        <h3>AR Aging Buckets &amp; Low Stock Alerts</h3>
        <table>
          <thead><tr><th>Bucket</th><th>Amount</th></tr></thead>
          <tbody>
            ${Object.entries(cockpit.ar_aging).map(([b, v]) => `<tr><td>${escapeHtml(b)}</td><td>${fmtMoney(v)}</td></tr>`).join("")}
          </tbody>
        </table>
        <h3 class="mt-16">Low Stock Items (${cockpit.low_stock_items.length})</h3>
        <div class="table-wrap">
          <table>
            <thead><tr><th>SKU</th><th>Name</th><th>Available</th><th>Reorder</th></tr></thead>
            <tbody>
              ${cockpit.low_stock_items.length
                ? cockpit.low_stock_items.map((it) => `<tr><td>${escapeHtml(it.sku)}</td><td>${escapeHtml(it.name)}</td><td>${escapeHtml(it.available)}</td><td>${escapeHtml(it.reorder_level)}</td></tr>`).join("")
                : `<tr><td colspan="4" class="muted">All SKUs healthy</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;

  async function ask(q) {
    if (!q) return;
    const out = document.getElementById("ai-output");
    out.textContent = "Querying ERP...";
    try {
      const res = await api("/api/v1/ai/copilot", { method: "POST", body: JSON.stringify({ question: q }) });
      out.textContent = `${res.summary}\n\n${JSON.stringify(res.data, null, 2)}`;
      toast(`Intent: ${res.intent}`);
    } catch (err) {
      out.textContent = `Error: ${err.message}`;
    }
  }
  document.getElementById("ai-ask-btn").onclick = () => ask(document.getElementById("ai-q").value);
  root.querySelectorAll(".ai-preset").forEach((b) => (b.onclick = () => {
    document.getElementById("ai-q").value = b.dataset.q;
    ask(b.dataset.q);
  }));
}
