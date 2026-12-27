import { badge, button, card, confirmAction, date, dueNote, empty, figures, html, money, table } from "/js/ui.js";
import { can } from "/js/api.js";
import { CATEGORIES, decide, decisionButtons, nameOf } from "./shared.js";
import { employeeForm, employeeScreen, peopleTab } from "./people.js";
import { settingsForm } from "./setup.js";

export async function todayTab(view) {
  const [o, waiting] = await Promise.all([view.get("/overview"), view.maybe("/approvals")]);
  if (!o.people) {
    const { employees } = await view.get("/employees");
    if (!employees.length) return welcome(view);
  }
  const count = (...states) => states.reduce((n, s) => n + (o.today[s] || 0), 0);
  const total = o.waiting.leave + o.waiting.corrections + o.waiting.claims;
  view.show(html`
    ${figures([["People", o.people, o.joined_this_month ? `${o.joined_this_month} joined this month` : ""], ["On leave today", count("leave", "unpaid_leave", "half_leave")], ["Absent today", count("absent"), o.today.unmarked ? `${o.today.unmarked} have not checked in` : ""],
      ["Waiting for your answer", total, total ? "see below" : "nothing is open", total > 0]])}
    ${!o.settings_confirmed && can("hrms.payroll.run") && card("Before the first payroll", html`<p>Check which of PF, ESI, professional tax and income tax apply to your company. Payroll waits until you have saved this once.</p>`, { actions: button("Check payroll settings", "settings", {}, "primary") })}
    ${waiting && card("Leave requests", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.reason}</div>`], ["Leave", (r) => r.leave_type], ["Dates", (r) => (r.from_date === r.to_date ? date(r.from_date) : `${date(r.from_date)} to ${date(r.to_date)}`)],
      ["Days", (r) => r.days, "num"], ["", (r) => decisionButtons(`leave/${r.id}`), "do"]], waiting.leave, "No leave is waiting for an answer."))}
    ${waiting?.corrections.length > 0 && card("Attendance corrections", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.reason}</div>`], ["Date", (r) => date(r.work_date)], ["Time", (r) => `${r.check_in} to ${r.check_out}`], ["", (r) => decisionButtons(`corrections/${r.id}`), "do"]], waiting.corrections))}
    ${waiting?.claims.length > 0 && card("Expense claims", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.description}</div>`], ["For", (r) => nameOf(CATEGORIES, r.category)], ["Date", (r) => date(r.spent_on)], ["Amount", (r) => money(r.amount), "num"],
      ["", (r) => html`${r.has_receipt && button("Receipt", "receipt", { id: r.id })}${decisionButtons(`claims/${r.id}`)}`, "do"]], waiting.claims))}
    ${o.tasks.length > 0 && card("Joining and leaving", table([["Name", (t) => button(t.full_name, "open", { id: t.employee_id })], ["Step", (t) => t.title], ["Due", (t) => html`${date(t.due_on)}<div class="sub">${dueNote(t.due_on)}</div>`], ["", (t) => button("Done", "done", { id: t.id }), "do"]], o.tasks))}
    <div class="grid-2">
      ${card("Coming up", o.dates.length ? table([["Name", (d) => button(d.full_name, "open", { id: d.employee_id })], ["What", (d) => d.what], ["Date", (d) => html`${date(d.date)}<div class="sub">${dueNote(d.date)}</div>`]], o.dates) : html`<p class="muted">Nothing in the next weeks.</p>`, { note: "Papers and certificates that run out, probation, contracts and last days" })}
      ${card("Holidays", o.holidays.length ? table([["Holiday", (h) => h.name], ["Date", (h) => date(h.holiday_date)]], o.holidays) : html`<p class="muted">None in the next 30 days.</p>`)}
    </div>`);
  view.actions = {
    ...decide(view, (id) => `/${id}/decide`),
    open: ({ id }) => view.jump("people", employeeScreen, id),
    done: ({ id }) => view.post(`/tasks/${id}`).then(view.reload),
    settings: () => settingsForm(view),
    receipt: ({ id }) => view.get(`/claims/${id}/receipt`).then((f) => import("./shared.js").then((m) => m.openStored(f))),
  };
}

function welcome(view) {
  view.show(card("Start with your people", html`${empty(html`<p>Add your first employee. A general shift, common leave types and a pay structure are set up for you, and you can change them later in Setup.</p>`, html`<div class="actions">${button("Add employee", "add", {}, "primary")}
    ${can("hrms.payroll.run") && button("Load sample staff", "sample")}</div>`, "users")}`));
  view.actions = {
    add: () => employeeForm(view, null, (id) => view.jump("people", employeeScreen, id)),
    sample: () => confirmAction("Load sample staff?", "This adds eight invented people with two paid months of salary. It posts to this company's ledger and cannot be removed, so use it only to try things out.", "Load sample staff", async () => {
      await view.post("/sample-data");
      view.jump("people", peopleTab);
    }),
  };
}
