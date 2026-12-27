import { api, escapeHtml, fmtMoney, toast } from "./api.js";

export async function renderInventory(root) {
  const [items, whs] = await Promise.all([api("/api/v1/inventory/items"), api("/api/v1/inventory/warehouses")]);

  root.innerHTML = `
    <div class="card">
      <div class="row between mb-12">
        <h3>Items &amp; Live Stock (${items.items.length})</h3>
        <button id="abc-btn" class="btn btn-primary sm">Run ABC Analysis</button>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>SKU</th><th>Name</th><th>UOM</th><th>On Hand</th><th>Reserved</th><th>ATP</th><th>Value</th><th>ABC</th></tr></thead>
        <tbody>
          ${items.items.map((it) => `<tr><td>${escapeHtml(it.sku)}</td><td>${escapeHtml(it.name)}</td><td>${escapeHtml(it.uom)}</td><td>${escapeHtml(it.on_hand)}</td><td>${escapeHtml(it.reserved)}</td><td>${escapeHtml(it.available)}</td><td>${fmtMoney(it.stock_value)}</td><td><span class="badge badge-info">${escapeHtml(it.abc_class)}</span></td></tr>`).join("")}
        </tbody>
      </table></div>
    </div>
    <div class="card">
      <h3>Warehouses (${whs.warehouses.length})</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>Code</th><th>Name</th><th>Type</th></tr></thead>
        <tbody>
          ${whs.warehouses.map((w) => `<tr><td>${escapeHtml(w.code)}</td><td>${escapeHtml(w.name)}</td><td><span class="badge badge-ok">${escapeHtml(w.warehouse_type)}</span></td></tr>`).join("")}
        </tbody>
      </table></div>
    </div>
  `;
  document.getElementById("abc-btn").onclick = async () => {
    await api("/api/v1/inventory/analytics/abc");
    toast("ABC classification updated");
    renderInventory(root);
  };
}
