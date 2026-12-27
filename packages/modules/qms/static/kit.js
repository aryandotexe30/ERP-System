// Small view helpers for the quality screens. html`` escapes every value it is given.
class Safe {
  constructor(text) { this.text = text; }
  toString() { return this.text; }
}

const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };

function toMarkup(value) {
  if (value === null || value === undefined || value === false) return "";
  if (value instanceof Safe) return value.text;
  if (Array.isArray(value)) return value.map(toMarkup).join("");
  return String(value).replace(/[&<>"']/g, (c) => ENTITIES[c]);
}

export function html(parts, ...values) {
  return new Safe(parts.reduce((out, part, i) => out + toMarkup(values[i - 1]) + part));
}

export const money = (v) => "₹" + Number(v || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const qty = (v) => Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 4 });
export const words = (v) => String(v || "").replace(/_/g, " ");

const TONES = {
  active: "ok", closed: "ok", passed: "ok", ok: "ok", issued: "ok", resolved: "ok", done: "ok",
  pending: "warn", partial: "warn", rework: "warn", major: "warn", waived: "warn", in_progress: "warn", verification: "warn", due_soon: "warn", adjusted: "warn",
  open: "danger", failed: "danger", missed: "danger", critical: "danger", overdue: "danger", revoked: "danger", out_of_service: "danger", not_calibrated: "danger",
};
export const badge = (status) => html`<span class="badge badge-${TONES[status] || "info"}">${words(status)}</span>`;

export function table(columns, rows, empty = "Nothing here yet.") {
  if (!rows.length) return html`<p class="muted small">${empty}</p>`;
  return html`<div class="table-wrap"><table>
    <thead><tr>${columns.map(([label, , kind]) => html`<th class="${kind === "num" ? "qms-num" : ""}">${label}</th>`)}</tr></thead>
    <tbody>${rows.map((row) => html`<tr>${columns.map(([, cell, kind]) => html`<td class="${kind === "num" ? "qms-num" : ""}">${cell(row)}</td>`)}</tr>`)}</tbody>
  </table></div>`;
}

export const button = (label, act, data = {}, tone = "") =>
  html`<button type="button" class="btn sm ${tone && `btn-${tone}`}" data-act="${act}" data-args="${JSON.stringify(data)}">${label}</button>`;

function input(field, value) {
  const name = field.name;
  const required = field.required ? new Safe("required") : "";
  if (field.type === "select") {
    return html`<select name="${name}" ${required}>
      ${field.required && !value ? html`<option value="">Choose…</option>` : field.required ? "" : html`<option value="">${field.blank || "None"}</option>`}
      ${field.options.map(([v, label]) => html`<option value="${v}" ${String(v) === String(value ?? "") ? new Safe("selected") : ""}>${label}</option>`)}
    </select>`;
  }
  if (field.type === "checkbox") return html`<input type="checkbox" name="${name}" ${value ? new Safe("checked") : ""}>`;
  const step = field.type === "number" ? new Safe(field.signed ? 'step="any"' : 'step="any" min="0"') : "";
  if (field.type === "textarea") return html`<textarea name="${name}" ${required}>${value}</textarea>`;
  return html`<input type="${field.type || "text"}" name="${name}" value="${value ?? ""}" placeholder="${field.placeholder || ""}" ${step} ${required}>`;
}

const fieldMarkup = (field, value) =>
  html`<label class="${field.type === "checkbox" ? "qms-check" : ""}">${field.label}${input(field, value)}</label>`;

function readFields(scope, fields) {
  const out = {};
  for (const field of fields) {
    const el = scope.querySelector(`[name="${field.name}"]`);
    if (field.type === "checkbox") out[field.name] = el.checked;
    else if (el.value.trim() !== "") out[field.name] = el.value.trim();
  }
  return out;
}

/** Open a form. A field with `rows` is a repeating group. onSubmit may throw to keep the form open with its message. */
export function openForm({ title, note, fields, values = {}, submit = "Save", onSubmit }) {
  const dialog = document.createElement("dialog");
  dialog.className = "qms-dialog";
  const plain = fields.filter((f) => !f.rows);
  const groups = fields.filter((f) => f.rows);
  const rowMarkup = (group, row = {}) => html`<div class="qms-row">
    ${group.rows.map((f) => fieldMarkup(f, row[f.name] ?? f.value))}
    <button type="button" class="btn sm btn-ghost" data-remove aria-label="Remove this line">✕</button></div>`;
  dialog.innerHTML = html`<form>
    <h3>${title}</h3>${note && html`<p class="muted small mb-12">${note}</p>`}
    <div class="qms-fields">${plain.map((f) => fieldMarkup(f, values[f.name] ?? f.value))}</div>
    ${groups.map((g) => html`<fieldset data-group="${g.name}"><legend>${g.label}</legend>
      <div data-rows>${(values[g.name] || g.initial || [{}]).map((row) => rowMarkup(g, row))}</div>
      <button type="button" class="btn sm" data-add>Add line</button></fieldset>`)}
    <div class="error-box hidden" role="alert"></div>
    <div class="row gap-8 mt-12"><button class="btn btn-primary">${submit}</button><button type="button" class="btn" data-cancel>Cancel</button></div>
  </form>`;
  document.body.append(dialog);
  dialog.addEventListener("close", () => dialog.remove());
  dialog.addEventListener("click", (e) => {
    if (e.target.closest("[data-cancel]")) dialog.close();
    if (e.target.closest("[data-remove]")) e.target.closest(".qms-row").remove();
    if (e.target.closest("[data-add]")) {
      const box = e.target.closest("[data-group]");
      box.querySelector("[data-rows]").insertAdjacentHTML("beforeend", rowMarkup(groups.find((g) => g.name === box.dataset.group)));
    }
  });
  dialog.querySelector("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const save = e.target.querySelector(".btn-primary");
    const error = e.target.querySelector(".error-box");
    const data = readFields(e.target.querySelector(".qms-fields"), plain);
    for (const g of groups) {
      data[g.name] = [...e.target.querySelectorAll(`[data-group="${g.name}"] .qms-row`)].map((row) => readFields(row, g.rows));
    }
    save.disabled = true;
    try {
      await onSubmit(data);
      dialog.close();
    } catch (err) {
      error.textContent = err.message;
      error.classList.remove("hidden");
      save.disabled = false;
    }
  });
  dialog.showModal();
}

export const STYLES = `
.qms-num { text-align: right; font-variant-numeric: tabular-nums; }
.qms-dialog { margin: auto; width: min(780px, 94vw); max-height: 90vh; overflow: auto; padding: 22px; color: var(--text); background: var(--surface); border: 1px solid var(--border); border-radius: 14px; }
.qms-dialog::backdrop { background: rgba(2, 6, 23, 0.6); }
.qms-dialog h3 { margin-bottom: 10px; }
.qms-fields { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 0 14px; }
.qms-dialog fieldset { border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-bottom: 12px; min-width: 0; }
.qms-dialog legend { padding: 0 6px; font-size: 0.85rem; font-weight: 600; }
.qms-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 0 10px; align-items: end; border-bottom: 1px solid var(--border); margin-bottom: 10px; }
.qms-row [data-remove] { justify-self: start; margin-bottom: 12px; }
.qms-check { display: flex; align-items: center; gap: 8px; }
.qms-check input { width: auto; margin: 0; order: -1; }
.qms-readings td { vertical-align: top; }
.qms-readings input, .qms-readings select { margin-top: 0; min-width: 130px; }
.qms-limits { white-space: nowrap; font-variant-numeric: tabular-nums; }
.qms-facts { display: flex; flex-wrap: wrap; gap: 8px 28px; margin: 12px 0; font-size: 0.88rem; }
.qms-facts span { display: block; color: var(--muted); font-size: 0.78rem; }
.qms-actions { display: flex; gap: 6px; flex-wrap: wrap; }
`;
