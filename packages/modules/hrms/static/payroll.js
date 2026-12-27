import { badge, button, card, confirmAction, date, facts, figures, html, money, openForm, rupees, statement, table, today } from "/js/ui.js";
import { can } from "/js/api.js";
import { headcount, monthName, payslip, people, saveFile, shiftMonth, thisMonth } from "./shared.js";
import { settingsForm } from "./setup.js";

const WAGES = [["excluded", "An allowance or bonus"], ["wage", "Wages, like basic pay"], ["none", "Neither: not pay for work"]];
const FILES = [["bank", "Bank payment list"], ["register", "Salary register"], ["pf", "PF"], ["ecr", "PF return (ECR)"], ["esi", "ESI"], ["pt", "Professional tax"], ["tds", "Income tax"]];
const STATUS = { draft: "Draft", posted: "Approved, not paid", paid: "Paid" };
const runBadge = (r) => badge(r.status === "posted" ? "pending" : r.status, STATUS[r.status]);

export async function payrollTab(view) {
  const [{ runs }, { inputs }, { loans }, settings, c] = await Promise.all([view.get("/pay-runs"), view.get("/pay-inputs"), view.get("/loans"), view.get("/settings"), view.get("/options")]);
  const last = runs.find((r) => r.kind === "regular");
  const next = last ? shiftMonth(last.period, 1) : thisMonth();
  const open = inputs.filter((i) => !i.slip_id);
  const run = can("hrms.payroll.run");
  view.show(html`
    ${last && figures([[`Net pay, ${last.month_name}`, rupees(last.totals.net), headcount(last.totals.people)], ["Gross pay", rupees(last.totals.gross)], ["Employer's PF and ESI", rupees(last.totals.employer_total)], ["To pay to PF, ESI and tax", rupees(last.totals.pf_employee + last.totals.employer_total + last.totals.esi_employee + last.totals.pt + last.totals.tds)]])}
    ${!settings.confirmed && card("Before the first payroll", html`<p>Check which of PF, ESI, professional tax and income tax apply to your company.</p>`, { actions: button("Check payroll settings", "settings", {}, "primary") })}
    ${card("Payrolls", table([["Month", (r) => button(r.month_name, "open", { id: r.id })], ["Number", (r) => html`${r.run_no}${r.person && html`<div class="sub">Final settlement of ${r.person}</div>`}`], ["People", (r) => r.totals.people, "num"], ["Gross", (r) => money(r.totals.gross), "num"], ["Net pay", (r) => money(r.totals.net), "num"], ["Status", runBadge]],
      runs, { empty: "No payroll yet. Prepare the first month to see every payslip before anything is final.", export: "Payrolls" }), { actions: run && settings.confirmed && button("Prepare a month", "create", {}, last?.status === "draft" ? "" : "primary") })}
    ${card("One-off amounts", table([["Name", (i) => i.full_name], ["What", (i) => i.name], ["Month", (i) => monthName(i.period)], ["Amount", (i) => html`${i.kind === "deduction" && "−"}${money(i.amount)}`, "num"], ["", (i) => run && button("Remove", "remove", { id: i.id }), "do"]], open, "Bonuses, incentives and deductions for the next payroll go here."), { actions: run && button("Add amount", "input") })}
    ${card("Loans and advances", table([["Name", (l) => html`${l.full_name}<div class="sub">${l.loan_no}${l.reason && `, ${l.reason}`}</div>`], ["Amount", (l) => money(l.amount), "num"], ["Still owed", (l) => money(l.balance), "num"], ["Each month", (l) => money(l.instalment), "num"], ["Status", (l) => badge(l.status === "requested" ? "pending" : l.status)],
      ["", (l) => l.status === "requested" && can("hrms.payroll.approve") && html`${button("Approve and pay out", "loanYes", { id: l.id }, "primary")}${button("Reject", "loanNo", { id: l.id })}`, "do"]], loans, "No loans. Instalments come off the salary by themselves."), { actions: run && button("New loan or advance", "loan") })}`);
  const person = { name: "employee_id", label: "Person", type: "select", required: true, options: people(c) };
  view.actions = {
    settings: () => settingsForm(view), open: ({ id }) => view.go(runScreen, id),
    create: () => openForm({ title: "Prepare a month", submit: "Prepare", note: "This works out a draft. Nothing is posted or paid yet.", fields: [{ name: "period", label: "Month", type: "month", required: true, value: next > thisMonth() ? thisMonth() : next }], onSubmit: async (d) => view.go(runScreen, (await view.post("/pay-runs", d)).id) }),
    remove: ({ id }) => view.post(`/pay-inputs/${id}/remove`).then(view.reload),
    input: () => openForm({ title: "Add a one-off amount", fields: [person, { name: "name", label: "What it is", required: true, placeholder: "Diwali bonus" }, { name: "kind", label: "Type", type: "select", required: true, value: "earning", options: [["earning", "Pay it"], ["deduction", "Deduct it"]] }, { name: "amount", label: "Amount", type: "number", required: true },
      { name: "period", label: "Month", type: "month", required: true, value: next }, { name: "wage", label: "For PF and ESI it is", type: "select", required: true, value: "excluded", options: WAGES }, { name: "taxable", label: "Income tax applies", type: "checkbox", value: true }], onSubmit: (d) => view.post("/pay-inputs", d).then(view.reload) }),
    loan: () => loanForm((d) => view.post(`/employees/${d.employee_id}/loans`, d).then(view.reload), [person]),
    loanYes: ({ id }) => confirmAction("Approve and pay out?", "The amount leaves the bank account in Accounts, and instalments start in the chosen month.", "Approve", () => view.post(`/loans/${id}/decide`, { decision: "approved" }).then(view.reload)),
    loanNo: ({ id }) => view.post(`/loans/${id}/decide`, { decision: "rejected" }).then(view.reload),
  };
}

export const loanForm = (onSubmit, extra = []) => openForm({
  title: "Loan or advance", submit: "Send request", fields: [...extra, { name: "kind", label: "Type", type: "select", required: true, value: "advance", options: [["advance", "Salary advance"], ["loan", "Loan"]] }, { name: "amount", label: "Amount", type: "number", required: true },
    { name: "instalment", label: "Pay back each month", type: "number", required: true }, { name: "recover_from", label: "Starting", type: "month", required: true, value: thisMonth() }, { name: "reason", label: "Reason", wide: true }], onSubmit });

export async function runScreen(view, id) {
  const r = await view.get(`/pay-runs/${id}`);
  const t = r.totals;
  const draft = r.status === "draft";
  const run = can("hrms.payroll.run");
  const warned = r.slips.filter((s) => s.data.warnings.length);
  const main = draft ? can("hrms.payroll.approve") && button("Approve", "approve", {}, "primary") : r.status === "posted" && run && button("Mark as paid", "pay", {}, "primary");
  view.show(html`
    ${card(r.person ? `Final settlement of ${r.person}` : `Salaries for ${r.month_name}`, facts([["Number", r.run_no], ["Status", runBadge(r)], ["Prepared by", r.prepared_by_name], ["Approved by", r.approved_by_name], ["Paid on", date(r.paid_on)]]),
      { actions: html`${button("← Payrolls", "back")}${draft && run && html`${button("Work out again", "again")}${button("Delete draft", "remove")}`}${r.status === "posted" && can("hrms.payroll.approve") && button("Reopen", "reopen")}${main}` })}
    ${figures([["Net pay", money(t.net), headcount(t.people)], ["Gross pay", money(t.gross)], ["Deductions", money(t.deductions)], Number(t.reimbursements) > 0 && ["Expenses paid back", money(t.reimbursements)], ["Cost to the company", money(t.gross + t.employer_total + t.reimbursements)]])}
    ${t.skipped.length > 0 && card("Left out of this payroll", table([["Name", (s) => s.full_name], ["Why", (s) => s.reason]], t.skipped), { note: "Fix these and work it out again." })}
    ${draft && warned.length > 0 && card("Please check", table([["Name", (s) => s.data.employee.full_name], ["What", (s) => s.data.warnings.map((w) => html`<div>${w}</div>`)]], warned))}
    ${card("Payslips", table([["Name", (s) => button(s.data.employee.full_name, "slip", { id: s.id })], ["Number", (s) => s.data.employee.employee_no], ["Paid days", (s) => Number(s.data.days.paid), "num"], ["Gross", (s) => money(s.gross), "num"], ["PF", (s) => money(Number(s.data.pf.employee) + Number(s.data.pf.voluntary)), "num"],
      ["ESI", (s) => money(s.data.esi.employee), "num"], ["Tax", (s) => money(Number(s.data.pt) + Number(s.data.tds)), "num"], ["Net pay", (s) => html`<b>${money(s.net)}</b>`, "num"]], r.slips, { search: "Find a person", empty: "There is nobody to pay." }))}
    <div class="grid-2">${card("To pay to the authorities", statement([["Provident fund, employees", t.pf_employee], ["Provident fund, company", t.pension + t.employer_pf], ["PF insurance and administration", t.insurance + t.admin], ["ESI, employees", t.esi_employee], ["ESI, company", t.esi_employer], ["Professional tax", t.pt], ["Income tax (TDS)", t.tds],
      ["Total", t.pf_employee + t.employer_total + t.esi_employee + t.pt + t.tds, "total"]]))}
    ${run && card("Files", html`<div class="actions" style="flex-wrap:wrap">${FILES.filter(([k]) => k !== "bank" || !draft).map(([kind, label]) => button(label, "file", { kind }))}</div>`, { note: "They open in Excel. The PF return is a text file for the EPFO website." })}</div>`);
  const act = (path) => (d = {}) => view.post(`/pay-runs/${id}/${path}`, d).then(view.reload);
  view.actions = {
    back: () => view.go(payrollTab), again: act("recalculate"), slip: async ({ id: slip }) => payslip(await view.get(`/payslips/${slip}`)),
    approve: () => confirmAction("Approve this payroll?", `${headcount(t.people)}, net pay ${money(t.net)}. It is posted to Accounts, payslips appear in My HR, and attendance and leave for the month are locked.`, "Approve", act("approve")),
    pay: () => openForm({ title: "Mark as paid", note: `Records that ${money(t.net)} left the bank. It does not move any money.`, submit: "Mark as paid", fields: [{ name: "paid_on", label: "Paid on", type: "date", required: true, value: today() }], onSubmit: act("pay") }),
    reopen: () => openForm({ title: "Reopen this payroll", note: "The entry in Accounts is reversed and the payslips become a draft again.", submit: "Reopen", fields: [{ name: "reason", label: "Reason", required: true, wide: true }], onSubmit: act("reopen") }),
    remove: () => confirmAction("Delete this draft?", "Attendance, leave and salaries stay as they are.", "Delete draft", () => view.post(`/pay-runs/${id}/delete`).then(() => view.go(payrollTab))),
    file: async ({ kind }) => {
      const f = await view.post(`/pay-runs/${id}/file`, { kind });
      saveFile(f.filename, kind === "ecr" ? f.content : `\ufeff${f.content}`);
      view.toast(f.left_out.length ? `Left out, no ${kind === "ecr" ? "UAN" : "bank details"}: ${f.left_out.join(", ")}` : `${f.rows} lines saved`, f.left_out.length ? "error" : "");
    },
  };
}
