import { api, escapeHtml, fmtMoney, toast } from "./api.js";

const POS_QUEUE_KEY = "erp_offline_pos_queue";

function getQueue() {
  try { return JSON.parse(localStorage.getItem(POS_QUEUE_KEY) || "[]"); } catch { return []; }
}
function saveQueue(q) {
  localStorage.setItem(POS_QUEUE_KEY, JSON.stringify(q));
  const pill = document.getElementById("offline-queue-pill");
  if (pill) {
    pill.textContent = `${q.length} POS Queued Offline`;
    pill.classList.toggle("hidden", q.length === 0);
  }
}

export async function renderSalesPOS(root) {
  const [customers, orders, pipeline, items, whs, posOrders] = await Promise.all([
    api("/api/v1/sales/customers"),
    api("/api/v1/sales/orders"),
    api("/api/v1/crm/pipeline"),
    api("/api/v1/inventory/items"),
    api("/api/v1/inventory/warehouses"),
    api("/api/v1/pos/orders"),
  ]);
  const mainWh = (whs.warehouses.find((w) => w.warehouse_type === "standard") || whs.warehouses[0] || {}).id || "";
  const queue = getQueue();
  saveQueue(queue);

  root.innerHTML = `
    <div class="grid-2">
      <div class="card">
        <h3>Offline-First POS Billing Counter</h3>
        <label>Select Item
          <select id="pos-item">${items.items.map((i) => `<option value="${escapeHtml(i.id)}" data-price="${escapeHtml(i.selling_price)}" data-name="${escapeHtml(i.name)}">${escapeHtml(i.sku)} — ${escapeHtml(i.name)} (${fmtMoney(i.selling_price)})</option>`).join("")}</select>
        </label>
        <div class="row gap-8">
          <label class="w-full">Qty <input id="pos-qty" type="number" value="1" min="1"></label>
          <label class="w-full">Payment Mode
            <select id="pos-mode"><option value="upi">UPI / QR</option><option value="cash">Cash</option><option value="card">Card</option></select>
          </label>
        </div>
        <div class="row gap-8 mt-8">
          <button id="pos-queue-btn" class="btn btn-primary">Queue Sale Offline</button>
          <button id="pos-sync-btn" class="btn btn-ok">Sync Offline Batch (${queue.length})</button>
        </div>
        <p class="muted small mt-8">Queued sales persist in browser storage and sync idempotently via <code>client_txn_id</code>.</p>
      </div>

      <div class="card">
        <h3>CRM Pipeline Snapshot</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Stage</th><th>Deals</th></tr></thead>
          <tbody>${Object.entries(pipeline.pipeline).map(([s, list]) => `<tr><td>${escapeHtml(s)}</td><td>${list.length}</td></tr>`).join("")}</tbody>
        </table></div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>Sales Orders (${orders.orders.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Order No</th><th>Customer</th><th>Total</th><th>Status</th></tr></thead>
          <tbody>${orders.orders.map((o) => `<tr><td>${escapeHtml(o.order_no)}</td><td>${escapeHtml(o.customer_name)}</td><td>${fmtMoney(o.grand_total)}</td><td><span class="badge badge-ok">${escapeHtml(o.status)}</span></td></tr>`).join("")}</tbody>
        </table></div>
      </div>
      <div class="card">
        <h3>POS Receipts (${posOrders.orders.length})</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Receipt</th><th>Txn ID</th><th>Total</th><th>Loyalty</th></tr></thead>
          <tbody>${posOrders.orders.map((o) => `<tr><td>${escapeHtml(o.receipt_no)}</td><td>${escapeHtml(o.client_txn_id)}</td><td>${fmtMoney(o.grand_total)}</td><td>+${escapeHtml(o.loyalty_earned)}</td></tr>`).join("")}</tbody>
        </table></div>
      </div>
    </div>
  `;

  document.getElementById("pos-queue-btn").onclick = () => {
    const sel = document.getElementById("pos-item");
    const opt = sel.options[sel.selectedIndex];
    const qty = Number(document.getElementById("pos-qty").value || 1);
    const price = Number(opt.dataset.price || 0);
    const mode = document.getElementById("pos-mode").value;
    const total = Math.round(qty * price * 1.18 * 100) / 100;
    const q = getQueue();
    q.push({
      client_txn_id: `OFFLINE-${Date.now()}`,
      items: [{ item_id: sel.value, name: opt.dataset.name, qty, unit_price: price, tax_rate: 18 }],
      payments: [{ mode, amount: total }],
    });
    saveQueue(q);
    toast(`Saved offline (${q.length} queued)`);
    renderSalesPOS(root);
  };

  document.getElementById("pos-sync-btn").onclick = async () => {
    const q = getQueue();
    if (!q.length) return toast("Nothing queued to sync");
    const res = await api("/api/v1/pos/sync-batch", { method: "POST", body: JSON.stringify({ warehouse_id: mainWh, orders: q }) });
    saveQueue([]);
    toast(`Synced ${res.synced_count} POS order(s)`);
    renderSalesPOS(root);
  };
}
