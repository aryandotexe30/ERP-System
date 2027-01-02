import { badge, button, date, html, money, openForm, openSheet, table, today } from "/js/ui.js";
import { STATES } from "/js/india.js";

export const STATE_OPTIONS = STATES.filter(([code]) => code !== "97");
export const options = (rows, label = (r) => r.name) => rows.map((r) => [r.id, label(r)]);
export const people = (choices) => options(choices.people.filter((p) => p.status === "active"), (p) => `${p.full_name} · ${p.employee_no}`);
export const EMPLOYMENT = [["permanent", "Permanent"], ["probation", "On probation"], ["fixed_term", "Fixed term"], ["contract", "Contract"], ["apprentice", "Apprentice"], ["intern", "Intern"]];
export const CATEGORIES = [["travel", "Travel"], ["fuel", "Fuel"], ["food", "Food"], ["lodging", "Hotel"], ["office", "Office supplies"], ["phone", "Phone and internet"], ["other", "Other"]];
export const DAYS = [["0", "Monday"], ["1", "Tuesday"], ["2", "Wednesday"], ["3", "Thursday"], ["4", "Friday"], ["5", "Saturday"], ["6", "Sunday"]];
export const nameOf = (list, value) => Object.fromEntries(list)[value] || value || "";
export const time = (stamp) => (stamp ? stamp.slice(11, 16) : "");
export const headcount = (n) => `${n} ${n === 1 ? "person" : "people"}`;
export const thisMonth = () => today().slice(0, 7);
export const monthName = (period) => new Date(`${period}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
export const shiftMonth = (period, step) => {
  const n = Number(period.slice(0, 4)) * 12 + Number(period.slice(5)) - 1 + step;
  return `${Math.floor(n / 12)}-${String((n % 12) + 1).padStart(2, "0")}`;
};
export const taxYear = (day = today()) => (Number(day.slice(5, 7)) >= 4 ? Number(day.slice(0, 4)) : Number(day.slice(0, 4)) - 1);

const DAY_WORDS = {
  present: ["Present", "present"], half_day: ["Half day", "pending"], absent: ["Absent", "rejected"], leave: ["On leave", "info"], unpaid_leave: ["Unpaid leave", "pending"], half_leave: ["Half-day leave", "info"],
  holiday: ["Holiday", "draft"], weekly_off: ["Day off", "draft"], unmarked: ["No record", "draft"], out: ["Not employed", "draft"],
};
export const dayBadge = (state) => badge(DAY_WORDS[state]?.[1] === "present" ? "ok" : DAY_WORDS[state]?.[1] || state, DAY_WORDS[state]?.[0] || state);

/** A form that also sends the fields left empty, so that a value can be cleared. */
export const editForm = (form) => openForm({ ...form, onSubmit: (data) => form.onSubmit({ ...Object.fromEntries(form.fields.filter((f) => !f.rows).map((f) => [f.name, ""])), ...data }) });

export const FILE_TYPES = ".pdf,.jpg,.jpeg,.png,.webp,.doc,.docx";

/** A file from a form, as the API expects it. */
export async function chosenFile(file) {
  if (!file) return null;
  if (file.size > 5 * 1024 * 1024) throw new Error("The file is larger than 5 MB");
  const url = await new Promise((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result);
    reader.onerror = () => fail(new Error("The file could not be read"));
    reader.readAsDataURL(file);
  });
  return { filename: file.name, content_type: file.type, content: url.split(",")[1] || "" };
}

export function saveFile(name, content, type = "text/csv") {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

/** Open a stored file, which the API sends as base64. */
export function openStored({ filename, content_type: type, content }) {
  saveFile(filename, Uint8Array.from(atob(content), (c) => c.charCodeAt(0)), type);
}

/** One tick box for each person, and what was ticked. */
export const pickPeople = (list, chosen = []) => [{ heading: "People" }, ...list.map(([id, label]) => ({ name: `person_${id}`, label, type: "checkbox", value: chosen.includes(id) }))];
export const picked = (data) => Object.keys(data).filter((k) => k.startsWith("person_") && data[k]).map((k) => k.slice(7));

/** Approve and Reject for one request. path(id) is where the decision goes. */
export const decisionButtons = (id) => html`${button("Approve", "approve", { id }, "primary")}${button("Reject", "reject", { id })}`;
export const decide = (view, path) => ({
  approve: ({ id }) => view.post(path(id), { decision: "approved" }).then(() => { view.toast("Approved"); view.reload(); }),
  reject: ({ id }) => openForm({
    title: "Reject this request", submit: "Reject", tone: "danger", fields: [{ name: "note", label: "Reason", wide: true, required: true, help: "The person will see this" }],
    onSubmit: (d) => view.post(path(id), { decision: "rejected", ...d }).then(view.reload),
  }),
});

export function payslip(s) {
  const d = s.data;
  const e = d.employee;
  const detail = [["Employee", `${e.full_name} (${e.employee_no})`], ["Designation", e.designation], ["Department", e.department], ["Joined on", date(e.joined_on)], ["PAN", e.pan], ["UAN", e.uan], ["ESI number", Number(d.esi.wage) ? e.esi_no : ""],
    ["Bank account", e.account_no && `${e.bank_name} ••••${e.account_no.slice(-4)}`], ["Paid days", `${Number(d.days.paid)} of ${Number(d.days.month)}`], ["Unpaid days", Number(d.days.unpaid) || ""]].filter(([, v]) => v);
  openSheet(html`<header><div><h2>${s.company}</h2><div>${s.company_address}</div><div style="margin-top:4px"><b>Payslip for ${s.month_name}</b></div></div><div style="text-align:right">${s.status === "draft" ? html`<b>DRAFT</b>` : s.paid_on ? `Paid on ${date(s.paid_on)}` : ""}</div></header>
    <div class="parties" style="flex-wrap:wrap;justify-content:flex-start">${detail.map(([label, value]) => html`<div style="min-width:150px"><div style="font-size:.8em">${label}</div><b>${value}</b></div>`)}</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:0 28px">
      ${table([["Earnings", (x) => x.name], ["Amount", (x) => money(x.amount), "num"]], [...d.earnings.filter((x) => Number(x.amount) || Number(x.full)), { name: html`<b>Gross pay</b>`, amount: s.gross }])}
      ${table([["Deductions", (x) => x.name], ["Amount", (x) => money(x.amount), "num"]], [...d.deductions, { name: html`<b>Total deductions</b>`, amount: s.deductions }])}</div>
    ${d.claims.length > 0 && table([["Expenses paid back", (x) => `${x.claim_no}: ${x.description}`], ["Amount", (x) => money(x.amount), "num"]], d.claims)}
    <table class="sums"><tbody><tr class="total"><td>Net pay</td><td class="num">${money(s.net)}</td></tr></tbody></table>
    <p style="margin-top:10px">${s.net_in_words}</p>
    <p style="margin-top:16px;font-size:.85em">Tax year so far: gross ${money(s.year_so_far.gross)}, income tax ${money(s.year_so_far.tds)}. Employer's share this month: provident fund ${money(d.pf.employer)}, ESI ${money(d.esi.employer)}.</p>`);
}

/** Month heading with buttons to the months around it. */
export const monthBar = (period) => html`<div class="actions">${button("← Earlier", "month", { period: shiftMonth(period, -1) })}<b>${monthName(period)}</b>${period < thisMonth() && button("Later →", "month", { period: shiftMonth(period, 1) })}</div>`;
