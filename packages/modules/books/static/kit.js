import { bindPeriod, button, date, html, money, openSheet, query, sentence, today } from "/modules/reports/kit.js";

export * from "/modules/reports/kit.js";

/** A signed ledger balance as an accountant writes it: above zero is a debit. */
export const drcr = (n) => (Math.abs(n) < 0.005 ? "–" : `${money(Math.abs(n))} ${n > 0 ? "Dr" : "Cr"}`);
export const amount = (n) => (n ? money(n) : "");

/** The entry behind a line of a report. */
export async function openEntry(view, id) {
  const j = await view.get(`/journal/${id}`);
  openSheet(html`<header><h2>${j.journal_no}</h2><div>${date(j.entry_date)}</div></header><p class="mt-12">${j.description}</p>
    <table class="mt-12"><thead><tr><th>Account</th><th class="num">Debit</th><th class="num">Credit</th></tr></thead><tbody>${j.lines.map((l) =>
      html`<tr><td>${l.account_name} (${l.account_code})</td><td class="num">${amount(Number(l.debit))}</td><td class="num">${amount(Number(l.credit))}</td></tr>`)}</tbody></table>`);
}
export const entryButton = (e) => button(e.no, "entry", { id: e.journal_id });

// ── The month that the GST screens share ────────────────────────────────
const now = new Date();
const back = new Date(now.getFullYear(), now.getMonth() - 1, 1);
export const gstMonth = { value: `${back.getFullYear()}-${String(back.getMonth() + 1).padStart(2, "0")}` };
export const monthBar = () => html`<div class="card period"><div class="fields"><label>Month<input type="month" name="month" value="${gstMonth.value}" max="${today().slice(0, 7)}"></label></div></div>`;
export function bindMonth(view) {
  view.root.querySelector(".period").onchange = (e) => { if (e.target.value) { gstMonth.value = e.target.value; view.reload(); } };
}

/** Save text as a file on the user's computer. */
export function save(name, text, type) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
/** A chosen file, ready to send. */
export const base64 = (file) => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1] || "");
  reader.onerror = () => fail(new Error("Couldn't read the file."));
  reader.readAsDataURL(file);
});
export { bindPeriod, query, sentence };
