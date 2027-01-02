import { badge, button, card, confirmAction, date, dateTime, facts, figures, html, money, openForm, qty, table, today } from "/js/ui.js";
import { CATEGORIES, FILE_TYPES, chosenFile, dayBadge, decide, decisionButtons, editForm, nameOf, openStored, payslip, time } from "./shared.js";
import { addDocument, DOCUMENTS } from "./file.js";
import { reviewBadge, reviewScreen } from "./growth.js";
import { feedbackForm } from "./hiring.js";
import { leaveForm } from "./time.js";
import { loanForm } from "./payroll.js";
import { taxForm } from "./people.js";

const position = () => new Promise((done) => {
  if (!navigator.geolocation) return done({});
  return navigator.geolocation.getCurrentPosition((p) => done({ latitude: p.coords.latitude, longitude: p.coords.longitude }), () => done({}), { enableHighAccuracy: true, timeout: 8000 });
});
const range = (r) => (r.from_date === r.to_date ? date(r.from_date) : `${date(r.from_date)} to ${date(r.to_date)}`);

export async function homeTab(view, whole = false) {
  const m = await view.get("/me");
  const punches = m.today.punches;
  const inside = punches.length % 2 === 1;
  const last = m.payslips[0];
  const started = m.employee.joined_on <= m.today.date;
  const days = m.attendance.filter((d) => d.state !== "out").reverse();
  view.show(html`
    ${card(`Hello, ${m.employee.full_name.split(" ")[0]}`, html`<p>${!started ? `You start on ${date(m.employee.joined_on)}.` : punches.length ? `Checked in at ${time(punches[0])}${punches.length > 1 ? `, last time at ${time(punches[punches.length - 1])}` : ""}.` : "You have not checked in today."}</p>`,
      { note: date(m.today.date), actions: started && button(inside ? "Check out" : "Check in", "check", {}, "primary") })}
    ${figures([...m.leave.filter((b) => b.limited).map((b) => [b.name, `${qty(b.balance)} days`, b.pending ? `${qty(b.pending)} waiting` : "left"]), last && [`Net pay, ${last.month_name}`, money(last.net)]])}
    ${card("My attendance this month", table([["Date", (d) => date(d.date)], ["Status", (d) => dayBadge(d.state)], ["Time", (d) => html`${d.check_in && `${time(d.check_in)} to ${time(d.check_out) || "…"}`}${d.missing_punch && html`<div class="late small">No check-out</div>`}`], ["Late", (d) => (d.late_minutes ? `${d.late_minutes} min` : ""), "num"],
      ["", (d) => !["holiday", "weekly_off", "out"].includes(d.state) && button("Correct", "correct", { day: d.date }), "do"]], days.slice(0, whole ? 31 : 7), "Nothing recorded yet."),
      { actions: !whole && days.length > 7 && button("Whole month", "whole") })}
    ${m.corrections.length > 0 && card("My corrections", table([["Date", (c) => date(c.work_date)], ["Time", (c) => `${c.check_in} to ${c.check_out}`], ["Status", (c) => html`${badge(c.status)}<div class="sub">${c.decision_note}</div>`]], m.corrections))}
    <div class="grid-2">${card("Holidays", table([["Holiday", (h) => h.name], ["Date", (h) => date(h.holiday_date)]], m.holidays, "The holiday list is not entered yet."))}
    ${card("My details", facts([["Job title", m.employee.designation], ["Department", m.employee.department], ["Reports to", m.employee.manager_name], ["Phone", m.employee.personal_phone], ["Email", m.employee.personal_email], ["Address", m.employee.address], ["Emergency contact", [m.employee.emergency_name, m.employee.emergency_phone].filter(Boolean).join(", ")], ["Bank account", m.bank.account_no], ["PAN", m.bank.pan], ["UAN", m.bank.uan]]),
      { actions: button("Edit", "edit") })}</div>`);
  view.actions = {
    whole: () => view.go(homeTab, true),
    check: async () => {
      const got = await view.post("/me/check", await position());
      view.toast(got.outside_site ? "Saved, but you are away from your work site" : `Saved at ${time(got.at)}`);
      view.reload();
    },
    correct: ({ day }) => { const d = m.attendance.find((x) => x.date === day); openForm({ title: `Correct ${date(day)}`, submit: "Send", note: "Your manager or HR approves it.", values: { check_in: time(d.check_in), check_out: time(d.check_out) }, fields: [{ name: "check_in", label: "In", type: "time", required: true }, { name: "check_out", label: "Out", type: "time", required: true }, { name: "reason", label: "Reason", required: true, wide: true }],
      onSubmit: (x) => view.post("/me/corrections", { work_date: day, ...x }).then(view.reload) }); },
    edit: () => editForm({ title: "My details", values: m.employee, fields: [{ name: "personal_phone", label: "Phone", type: "tel" }, { name: "personal_email", label: "Email", type: "email" }, { name: "emergency_name", label: "Emergency contact" }, { name: "emergency_phone", label: "Emergency phone", type: "tel" }, { name: "blood_group", label: "Blood group" }, { name: "address", label: "Address", type: "textarea", wide: true }],
      note: "For other changes, such as your bank account, ask HR.", onSubmit: (d) => view.put("/me", d).then(view.reload) }),
  };
}

export async function requestsTab(view) {
  const m = await view.get("/me");
  view.show(html`
    ${card("My leave", table([["Leave", (r) => r.leave_type], ["Dates", range], ["Days", (r) => r.days, "num"], ["Status", (r) => html`${badge(r.status)}<div class="sub">${r.decision_note}</div>`], ["", (r) => (r.status === "pending" || (r.status === "approved" && r.from_date > today())) && button("Cancel leave", "cancel", { id: r.id }), "do"]], m.leave_requests, "You have not asked for leave yet."), { actions: button("Ask for leave", "leave", {}, "primary") })}
    ${card("My expense claims", table([["What", (c) => html`${c.description}<div class="sub">${c.claim_no}, ${nameOf(CATEGORIES, c.category)}</div>`], ["Date", (c) => date(c.spent_on)], ["Amount", (c) => money(c.amount), "num"], ["Status", (c) => html`${badge(c.status)}<div class="sub">${c.decision_note}</div>`]], m.claims, "Paid for something for work? Claim it here and it comes with your salary."), { actions: button("Claim an expense", "claim") })}
    ${card("My loans and advances", table([["Number", (l) => l.loan_no], ["Amount", (l) => money(l.amount), "num"], ["Still to pay", (l) => money(l.balance), "num"], ["Each month", (l) => money(l.instalment), "num"], ["Status", (l) => badge(l.status === "requested" ? "pending" : l.status)]], m.loans, "None."), { actions: button("Ask for an advance", "loan") })}`);
  view.actions = {
    leave: () => leaveForm(m.leave.map((b) => [b.leave_type_id, b.limited ? `${b.name} (${qty(b.balance)} left)` : b.name]), (d) => view.post("/me/leave", d).then(view.reload)),
    cancel: ({ id }) => confirmAction("Cancel this leave?", "", "Cancel leave", () => view.post(`/me/leave/${id}/cancel`).then(view.reload)),
    loan: () => loanForm((d) => view.post("/me/loans", d).then(view.reload)),
    claim: async () => {
      const { projects } = await view.get("/me/projects");
      openForm({ title: "Claim an expense", submit: "Send claim", fields: [{ name: "description", label: "What it was for", required: true, wide: true }, { name: "category", label: "Type", type: "select", required: true, options: CATEGORIES }, { name: "amount", label: "Amount", type: "number", required: true }, { name: "spent_on", label: "Date", type: "date", required: true, value: today() },
        ...(projects.length ? [{ name: "project_id", label: "Project", type: "select", options: projects.map((p) => [p.id, p.name]) }] : []), { name: "receipt", label: "Photo or PDF of the bill", type: "file", accept: FILE_TYPES }],
        onSubmit: async (d) => { await view.post("/me/claims", { ...d, receipt: await chosenFile(d.receipt) }); view.reload(); } });
    },
  };
}

export async function payTab(view) {
  const m = await view.get("/me");
  const year = m.tax.tax_year;
  const { totals } = await view.get(`/me/year?year=${year}`);
  view.show(html`
    ${card("My payslips", table([["Month", (s) => button(s.month_name, "slip", { id: s.id })], ["Gross", (s) => money(s.gross), "num"], ["Deductions", (s) => money(s.deductions), "num"], ["Net pay", (s) => money(s.net), "num"]], m.payslips, "Your payslips appear here once payroll is approved."))}
    ${card(`Income tax ${year}-${year + 1}`, facts([["Tax regime", m.tax.regime === "new" ? "New" : "Old"], ["Gross pay so far", money(totals.gross)], ["Provident fund so far", money(totals.pf)], ["Income tax so far", money(totals.tds)], ["Proofs", m.tax.regime === "old" ? (m.tax.verified ? "Checked by HR" : "Waiting for HR") : ""]]), { note: "Tell us your regime, savings and rent, so the right tax is deducted each month.", actions: button("My tax declaration", "tax") })}`);
  view.actions = {
    slip: async ({ id }) => payslip(await view.get(`/me/payslips/${id}`)),
    tax: () => taxForm({ title: "My tax declaration", note: "Amounts are for April to March. HR asks for proofs before the year ends. Saving again means your proofs are checked again.", tax: m.tax, submit: "Save", onSubmit: (d) => view.put("/me/tax", d).then(view.reload) }),
  };
}

export async function teamTab(view) {
  const [{ team }, { interviews }, reviews] = await Promise.all([view.get("/me"), view.get("/me/interviews"), view.get("/me/reviews")]);
  if (!team.people.length && !interviews.length && !reviews.team.length) return view.show(card("My team", html`<p class="muted">Nobody reports to you.</p>`));
  const mark = (i) => (i.status === "planned" ? html`${i.has_file && button("Résumé", "resume", { id: i.candidate_id })}${button("Give feedback", "feedback", { id: i.id })}` : badge(i.status));
  view.show(html`${interviews.length > 0 && card("Interviews", table([["Candidate", (i) => html`${i.candidate}<div class="sub">${i.job}</div>`], ["When", (i) => html`${dateTime(i.starts_at)}<div class="sub">${i.place}</div>`], ["", mark, "do"]], interviews))}
    ${reviews.team.length > 0 && card("Reviews", table([["Name", (r) => button(r.full_name, "review", { id: r.id })], ["Round", (r) => r.cycle], ["Status", (r) => reviewBadge(r)]], reviews.team))}
    ${card("My team today", table([["Name", (p) => p.full_name], ["Job title", (p) => p.designation], ["Today", (p) => dayBadge(p.state)]], team.people))}
    ${card("Leave to approve", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.reason}</div>`], ["Leave", (r) => r.leave_type], ["Dates", range], ["Days", (r) => r.days, "num"], ["", (r) => decisionButtons(`leave/${r.id}`), "do"]], team.leave, "Nothing is waiting."))}
    ${team.corrections.length > 0 && card("Attendance corrections", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.reason}</div>`], ["Date", (r) => date(r.work_date)], ["Time", (r) => `${r.check_in} to ${r.check_out}`], ["", (r) => decisionButtons(`corrections/${r.id}`), "do"]], team.corrections))}
    ${team.claims.length > 0 && card("Expense claims", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.description}</div>`], ["Date", (r) => date(r.spent_on)], ["Amount", (r) => money(r.amount), "num"], ["", (r) => decisionButtons(`claims/${r.id}`), "do"]], team.claims))}`);
  view.actions = {
    ...decide(view, (id) => `/me/team/${id}/decide`),
    resume: ({ id }) => view.get(`/me/candidates/${id}/file`).then(openStored), feedback: ({ id }) => feedbackForm((d) => view.post(`/me/interviews/${id}/finish`, d).then(view.reload)),
    review: ({ id }) => view.go(reviewScreen, { id, own: true, back: teamTab }),
  };
  return undefined;
}

export async function goalsTab(view) {
  const { mine } = await view.get("/me/reviews");
  view.show(card("My goals and reviews", table([["Round", (r) => button(r.cycle, "open", { id: r.id })], ["Reviewed by", (r) => r.reviewer], ["Status", (r) => reviewBadge(r)], ["Result", (r) => (r.rating ? `${r.rating} of 5` : ""), "num"]], mine, "When a review round starts, you agree your goals here.")));
  view.actions = { open: ({ id }) => view.go(reviewScreen, { id, own: true, back: goalsTab }) };
}

export async function fileTab(view) {
  const f = await view.get("/me/file");
  view.show(html`${card("My documents", table([["Document", (d) => html`${d.name}<div class="sub">${nameOf(DOCUMENTS, d.kind)}</div>`], ["Valid until", (d) => date(d.expires_on)], ["", (d) => d.has_file && button("Open", "file", { id: d.id }), "do"]], f.documents, "Add your ID, certificates and licences, so HR does not have to ask for them."), { actions: button("Add document", "add", {}, "primary") })}
    ${card("Company things I have", table([["Item", (a) => a.name], ["Number", (a) => a.asset_no], ["Serial number", (a) => a.serial_no]], f.assets, "Nothing is given to you."))}
    ${card("My training", table([["Training", (t) => t.title], ["Date", (t) => date(t.held_on)], ["Place", (t) => t.place], ["Status", (t) => badge(t.status === "invited" ? "planned" : t.status)], ["Valid until", (t) => date(t.expires_on)]], f.trainings, "No training is planned."))}`);
  view.actions = { file: ({ id }) => view.get(`/me/documents/${id}/file`).then(openStored), add: () => addDocument((d) => view.post("/me/documents", d).then(view.reload), true) };
}
