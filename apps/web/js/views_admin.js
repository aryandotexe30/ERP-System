import { api, escapeHtml, toast } from "./api.js";

export async function renderAdmin(root) {
  const [cp, audit, approvals] = await Promise.all([
    api("/api/v1/control-plane/status"),
    api("/api/v1/core/audit-logs"),
    api("/api/v1/core/approvals/pending"),
  ]);

  root.innerHTML = `
    <div class="kpi-grid">
      <div class="kpi-card"><div class="kpi-label">Deployment Mode</div><div class="kpi-value">${escapeHtml(cp.diagnostics.deployment_mode.toUpperCase())}</div></div>
      <div class="kpi-card"><div class="kpi-label">Database Backend</div><div class="kpi-value">${escapeHtml(cp.diagnostics.db_backend.toUpperCase())}</div></div>
      <div class="kpi-card"><div class="kpi-label">Storage Adapter</div><div class="kpi-value">${escapeHtml(cp.diagnostics.storage_backend.toUpperCase())}</div></div>
      <div class="kpi-card"><div class="kpi-label">Audit Chain Integrity</div><div class="kpi-value">${audit.integrity.valid ? "VERIFIED" : "BROKEN"}</div></div>
    </div>

    <div class="card">
      <h3>Operations, Portability &amp; Licensing</h3>
      <div class="row gap-8 wrap">
        <button id="backup-btn" class="btn btn-primary">Create DB Backup</button>
        <button id="export-btn" class="btn">Export Tenant Bundle (.zip)</button>
        <button id="lic-btn" class="btn btn-ok">Issue Offline License</button>
      </div>
      <div id="admin-out" class="code-box muted mt-12">Trigger backup, Cloud &lt;-&gt; On-Prem tenant export, or license generation above.</div>
    </div>

    <div class="card">
      <h3>Immutable Hash-Chained Audit Trail (${audit.integrity.checked} entries)</h3>
      <div class="table-wrap"><table>
        <thead><tr><th>Seq</th><th>Action</th><th>Entity</th><th>Hash</th><th>Timestamp</th></tr></thead>
        <tbody>
          ${audit.logs.slice(0, 20).map((l) => `<tr><td>${escapeHtml(l.seq)}</td><td>${escapeHtml(l.action)}</td><td>${escapeHtml(l.entity_type)}</td><td><code>${escapeHtml(String(l.entry_hash).slice(0, 14))}...</code></td><td>${escapeHtml(l.created_at)}</td></tr>`).join("")}
        </tbody>
      </table></div>
    </div>
    <div class="card">
      <h3>Pending Maker-Checker Approvals (${approvals.requests.length})</h3>
      <p class="muted small">${approvals.requests.length ? "Review pending approvals via API or below." : "No pending approval requests."}</p>
    </div>
  `;

  const out = document.getElementById("admin-out");
  document.getElementById("backup-btn").onclick = async () => {
    const res = await api("/api/v1/control-plane/backup", { method: "POST", body: "{}" });
    out.textContent = JSON.stringify(res, null, 2);
    toast("Database backup created");
  };
  document.getElementById("export-btn").onclick = async () => {
    const res = await api("/api/v1/control-plane/export-tenant", { method: "POST", body: "{}" });
    out.textContent = JSON.stringify(res, null, 2);
    toast("Portable tenant ZIP exported");
  };
  document.getElementById("lic-btn").onclick = async () => {
    const res = await api("/api/v1/control-plane/license/issue", { method: "POST", body: JSON.stringify({ enabled_modules: ["*"], days_valid: 365 }) });
    out.textContent = JSON.stringify(res, null, 2);
    toast("Signed license token issued");
  };
}
