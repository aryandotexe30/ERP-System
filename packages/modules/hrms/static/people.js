import { button, card, confirmAction, date, facts, html, money, openForm, table, today } from "/js/ui.js";
import { can } from "/js/api.js";
import { EMPLOYMENT, STATE_OPTIONS, editForm, nameOf, options, people, taxYear, thisMonth } from "./shared.js";
import { fileActions, fileCards } from "./file.js";
import { runScreen } from "./payroll.js";

const GENDERS = [["female", "Female"], ["male", "Male"], ["other", "Other"]];
const YES = (v) => (Number(v) ? "Yes" : "No");

export async function peopleTab(view) {
  const [{ employees }, { departments }] = await Promise.all([view.get("/employees"), view.get("/departments")]);
  const now = employees.filter((e) => e.status === "active");
  const left = employees.filter((e) => e.status !== "active");
  view.show(html`
    ${card("People", table([["Name", (e) => button(e.full_name, "open", { id: e.id })], ["Number", (e) => e.employee_no], ["Work", (e) => html`${e.designation}<div class="sub">${e.department}</div>`], ["Reports to", (e) => e.manager_name],
      ["Phone", (e) => e.work_phone], ["Joined", (e) => date(e.joined_on)], ["Type", (e) => nameOf(EMPLOYMENT, e.employment_type)]], now, { empty: "No one is added yet.", search: "Find a person", export: "People" }),
    { actions: html`${button("Who reports to whom", "chart")}${button("Add employee", "create", {}, "primary")}` })}
    ${card("Departments", table([["Department", (d) => d.name], ["People", (d) => d.people, "num"], ["", (d) => button("Edit", "department", { id: d.id }), "do"]], departments, "Departments are optional. They group people and split salary cost between cost centres."), { actions: button("Add department", "department") })}
    ${left.length > 0 && card("People who left", table([["Name", (e) => button(e.full_name, "open", { id: e.id })], ["Number", (e) => e.employee_no], ["Work", (e) => e.designation], ["Last day", (e) => date(e.exit_date)]], left, { search: "Find a person" }))}`);
  view.actions = {
    open: ({ id }) => view.go(employeeScreen, id),
    chart: () => view.go(chartScreen),
    create: () => employeeForm(view, null, (id) => view.go(employeeScreen, id)),
    department: async ({ id }) => {
      const old = departments.find((d) => d.id === id);
      const { cost_centers: centers } = await view.get("/cost-centers");
      editForm({ title: old ? "Edit department" : "Add department", values: old, fields: [{ name: "name", label: "Name", required: true }, { name: "cost_center_id", label: "Cost centre in Accounts", type: "select", options: options(centers) }],
        onSubmit: (d) => (id ? view.put(`/departments/${id}`, d) : view.post("/departments", d)).then(view.reload) });
    },
  };
}

async function chartScreen(view) {
  const { employees } = await view.get("/employees");
  const active = employees.filter((e) => e.status === "active");
  const ids = new Set(active.map((e) => e.id));
  const branch = (boss) => {
    const team = active.filter((e) => (boss ? e.manager_id === boss : !ids.has(e.manager_id)));
    return team.length > 0 && html`<ul class="tree">${team.map((e) =>
      html`<li>${button(e.full_name, "open", { id: e.id }, "ghost")} <span class="muted small">${e.designation}</span>${branch(e.id)}</li>`)}</ul>`;
  };
  view.show(card("Who reports to whom", html`${branch(null)}`, { actions: button("← People", "back") }));
  view.actions = { back: () => view.go(peopleTab), open: ({ id }) => view.go(employeeScreen, id) };
}

export async function employeeForm(view, employee, after) {
  const c = await view.get("/options");
  const fields = [
    { name: "full_name", label: "Full name", required: true }, !employee && { name: "employee_no", label: "Employee number", placeholder: "Given automatically" }, { name: "designation", label: "Job title" },
    { name: "department_id", label: "Department", type: "select", options: options(c.departments) }, { name: "manager_id", label: "Reports to", type: "select", options: people(c).filter(([id]) => id !== employee?.id), blank: "No one" },
    { name: "joined_on", label: "Joined on", type: "date", required: true, value: today() }, { name: "employment_type", label: "Type", type: "select", required: true, value: "permanent", options: EMPLOYMENT },
    { name: "work_state", label: "Works in", type: "select", options: STATE_OPTIONS, blank: "Same as the company", help: "Decides professional tax and holidays" },
    { name: "work_phone", label: "Phone", type: "tel" }, { name: "work_email", label: "Email", type: "email" },
    { name: "shift_id", label: "Shift", type: "select", options: options(c.shifts, (s) => `${s.name}, ${s.start_time} to ${s.end_time}`), blank: "General shift" },
    c.sites.length > 0 && { name: "site_id", label: "Checks in at", type: "select", options: options(c.sites), blank: "Anywhere" }, { name: "biometric_id", label: "ID on the attendance device" },
    c.branches.length > 0 && { name: "branch_id", label: "Branch", type: "select", options: options(c.branches) },
    { name: "date_of_birth", label: "Date of birth", type: "date", help: "Ends the pension share at 58" }, { name: "gender", label: "Gender", type: "select", options: GENDERS, blank: "Not given", help: "Some states tax women differently" },
    { name: "probation_until", label: "Probation until", type: "date" }, { name: "contract_until", label: "Contract until", type: "date" },
    { name: "personal_phone", label: "Personal phone", type: "tel" }, { name: "personal_email", label: "Personal email", type: "email" }, { name: "blood_group", label: "Blood group" }, { name: "emergency_name", label: "Emergency contact" }, { name: "emergency_phone", label: "Emergency phone", type: "tel" },
    { name: "address", label: "Home address", type: "textarea", wide: true }, { name: "track_attendance", label: "Attendance is recorded", type: "checkbox", value: true }, { name: "overtime_eligible", label: "Gets paid overtime", type: "checkbox" },
  ].filter(Boolean);
  editForm({
    title: employee ? "Edit details" : "Add employee", note: employee ? "" : "Only the name and joining date are needed now.", values: employee || {}, fields,
    onSubmit: async (d) => after((await (employee ? view.put(`/employees/${employee.id}`, d) : view.post("/employees", d))).id),
  });
}

export async function employeeScreen(view, id) {
  const year = taxYear();
  const [e, file, pay] = await Promise.all([view.get(`/employees/${id}`), view.get(`/employees/${id}/file`), can("hrms.payroll.view") ? view.maybe(`/employees/${id}/pay`) : null]);
  const tax = pay && await view.maybe(`/employees/${id}/tax?year=${year}`);
  const statement = pay && await view.maybe(`/employees/${id}/year?year=${year}`);
  const salary = pay?.salaries[0];
  const p = pay?.profile;
  const canPay = can("hrms.payroll.run");
  view.show(html`
    ${card(e.full_name, html`${e.exit_date && html`<p><b>Last working day: ${date(e.exit_date)}.</b> ${e.exit_reason}</p>`}
      ${facts([["Number", e.employee_no], ["Job title", e.designation], ["Department", e.department], ["Reports to", e.manager_name], ["Type", nameOf(EMPLOYMENT, e.employment_type)], ["Joined", date(e.joined_on)], ["Probation until", date(e.probation_until)], ["Contract until", date(e.contract_until)],
        ["Shift", e.shift_name], ["Works in", nameOf(STATE_OPTIONS, e.work_state)], ["Phone", e.work_phone], ["Email", e.work_email], ["Device ID", e.biometric_id], ["Overtime", YES(e.overtime_eligible)], ["Login", e.login_email || "None yet"]])}`,
    { note: [e.designation, e.department].filter(Boolean).join(", "), actions: html`${button("← People", "back")}${button("Edit details", "edit", {}, "primary")}${e.login_email ? button("Remove login", "unlink") : button("Give a login", "login")}
      ${e.exit_date ? html`${canPay && button("Final settlement", "settle")}${e.status === "active" && button("Cancel leaving", "stay")}` : button("Is leaving", "exit")}` })}
    ${pay && card("Salary", salary ? html`${facts([["Gross a month", money(salary.monthly_gross)], ["Cost to company a year", money(salary.annual_ctc)], ["Since", date(salary.effective_from)], ["Structure", salary.structure_name]])}
      ${table([["Part", (x) => x.name], ["Monthly", (x) => (x.when === "fixed" ? money(x.amount) : "Worked out each month"), "num"]], salary.lines)}
      ${pay.salaries.length > 1 && html`<h4 class="mt-16">Earlier</h4>${table([["From", (x) => date(x.effective_from)], ["Gross a month", (x) => money(x.monthly_gross), "num"], ["Reason", (x) => x.reason]], pay.salaries.slice(1))}`}` : html`<p class="muted">No salary is set, so payroll leaves this person out.</p>`,
    { actions: canPay && button(salary ? "Change salary" : "Set salary", "salary", {}, salary ? "" : "primary") })}
    ${pay && card("Bank and statutory details", facts([["Bank", p.bank_name], ["Account", p.account_no], ["IFSC", p.ifsc], ["PAN", p.pan], ["UAN", p.uan], ["ESI number", p.esi_no],
      ["Provident fund", { auto: "By the wage limit", member: "Always", none: "Not covered" }[p.pf_mode]], ["ESI", { auto: "By the wage limit", covered: "Always", none: "Not covered" }[p.esi_mode]], ["Voluntary PF", Number(p.voluntary_pf_pct) ? `${p.voluntary_pf_pct}%` : ""]]), { actions: canPay && button("Edit", "profile") })}
    ${tax && card(`Income tax ${year}-${year + 1}`, html`${facts([["Tax regime", tax.regime === "new" ? "New" : "Old"], ["Proofs", tax.regime === "old" ? (tax.verified ? "Checked" : "Not checked yet") : ""], ["Gross so far", money(statement?.totals.gross)], ["Tax so far", money(statement?.totals.tds)],
      ["Expected taxable income", statement?.tax.taxable_income && money(statement.tax.taxable_income)], ["Expected tax for the year", statement?.tax.annual_tax && money(statement.tax.annual_tax)]])}`, { actions: canPay && button("Declaration and proofs", "tax") })}
    ${fileCards(e, file)}
    ${card("Personal details", [e.date_of_birth, e.gender, e.personal_phone, e.personal_email, e.blood_group, e.emergency_name, e.address].some(Boolean) ? facts([["Date of birth", date(e.date_of_birth)], ["Gender", nameOf(GENDERS, e.gender)], ["Personal phone", e.personal_phone], ["Personal email", e.personal_email], ["Blood group", e.blood_group], ["Emergency contact", [e.emergency_name, e.emergency_phone].filter(Boolean).join(", ")], ["Address", e.address]]) : html`<p class="muted">Nothing is entered yet. The person can also add this in My HR.</p>`)}
    ${e.reports.length > 0 && card("Team", table([["Name", (r) => button(r.full_name, "open", { id: r.id })], ["Job title", (r) => r.designation]], e.reports))}`);
  const act = (path) => (d) => view.post(`/employees/${id}/${path}`, d).then(view.reload);
  view.actions = {
    ...fileActions(view, e),
    back: () => view.go(peopleTab), open: ({ id: other }) => view.go(employeeScreen, other), edit: () => employeeForm(view, e, view.reload),
    exit: () => openForm({ title: `${e.full_name} is leaving`, note: "They stay active and are paid up to this day. After that you can prepare the final settlement.", submit: "Save",
      fields: [{ name: "exit_date", label: "Last working day", type: "date", required: true }, { name: "exit_reason", label: "Reason", required: true, placeholder: "Resigned" }], onSubmit: act("exit") }),
    stay: () => confirmAction("Cancel leaving?", "The last working day is removed.", "Yes, they stay", act("cancel-exit")),
    settle: () => confirmAction("Prepare the final settlement?", `It covers the salary up to ${date(e.exit_date)}, unused earned leave, gratuity where due, open loans and approved claims. You check it before it is paid.`, "Prepare", async () => view.jump("payroll", runScreen, (await view.post("/pay-runs", { employee_id: id })).id)),
    unlink: () => confirmAction("Remove the login from this person?", "The login itself stays, but it no longer opens this person's record in My HR.", "Remove", act("remove-login")),
    login: async () => {
      const { logins } = await view.get("/logins");
      openForm({ title: "Give a login", note: "With a login, people check in, ask for leave and see their payslips in My HR. They see nothing else.", submit: "Save", values: { email: e.work_email },
        fields: [{ name: "email", label: "Email for a new login", type: "email" }, { name: "user_id", label: "Or use a login that exists", type: "select", options: logins.map((l) => [l.id, `${l.full_name} · ${l.email}`]), blank: "Make a new one" }],
        onSubmit: async (d) => {
          const made = await view.post(`/employees/${id}/login`, d);
          view.reload();
          if (made.temporary_password) openForm({ title: "Login ready", note: "Give these to the person now. The password is not shown again, and they are asked to change it when they sign in.", submit: "Done",
            values: { email: made.email, password: made.temporary_password }, fields: [{ name: "email", label: "Email" }, { name: "password", label: "Starting password" }], onSubmit: async () => {} });
        } });
    },
    salary: () => salaryForm(view, e, salary),
    profile: () => editForm({ title: "Bank and statutory details", values: p, fields: [
      { name: "bank_name", label: "Bank" }, { name: "account_no", label: "Account number" }, { name: "ifsc", label: "IFSC", placeholder: "HDFC0001234" }, { name: "pan", label: "PAN", placeholder: "ABCDE1234F" }, { name: "uan", label: "UAN", help: "12 digits" }, { name: "esi_no", label: "ESI number" },
      { name: "pf_mode", label: "Provident fund", type: "select", required: true, options: [["auto", "Covered when the wage is within the limit"], ["member", "Already a member: always covered"], ["none", "Not covered"]] },
      { name: "pension_mode", label: "Pension part of PF", type: "select", required: true, options: [["auto", "By the wage limit"], ["yes", "Yes"], ["no", "No"]] },
      { name: "esi_mode", label: "ESI", type: "select", required: true, options: [["auto", "Covered when the wage is within the limit"], ["covered", "Covered until this half-year ends"], ["none", "Not covered"]] },
      { name: "voluntary_pf_pct", label: "Voluntary PF, % of wages", type: "number" }, { name: "pf_on_actual", label: "PF on the full wage, not only up to the limit", type: "checkbox" }, { name: "disabled", label: "Person with a disability (higher ESI limit)", type: "checkbox" }, { name: "pt_exempt", label: "Exempt from professional tax", type: "checkbox" }],
      onSubmit: (d) => view.put(`/employees/${id}/pay-profile`, d).then(view.reload) }),
    tax: () => taxForm({ title: "Tax declaration and proofs", note: "Enter what the proofs support. From January to March only these amounts count.", tax, submit: "Save checked amounts", onSubmit: (d) => view.put(`/employees/${id}/tax`, d).then(view.reload) }),
  };
}

export function taxForm({ title, note, tax, submit, onSubmit }) {
  const amount = (name, label, help) => ({ name, label, help, type: "number" });
  openForm({ title, note, submit, values: { regime: tax.regime, ...tax.declared, ...tax.verified }, fields: [
    { name: "regime", label: "Tax regime", type: "select", required: true, options: [["new", "New regime: lower rates, no savings counted"], ["old", "Old regime: savings and rent counted"]] },
    amount("rent_paid", "Rent paid in the year"), { name: "metro", label: "Rented home is in Delhi, Mumbai, Kolkata or Chennai", type: "checkbox" }, amount("section_80c", "Savings such as LIC, PPF, school fees", "Up to 1.5 lakh with your PF"), amount("nps_extra", "Extra NPS", "Up to 50,000"),
    amount("medical_insurance", "Health insurance premium"), amount("home_loan_interest", "Home loan interest", "Up to 2 lakh"), amount("other", "Other deductions"), amount("other_income", "Other income to tax"),
    amount("previous_salary", "Salary already paid this tax year", "By an earlier employer, or by you before you started using this payroll"), amount("previous_tax", "Tax already deducted from it")], onSubmit: (d) => onSubmit({ ...d, tax_year: tax.tax_year }) });
}

async function salaryForm(view, e, current) {
  const { structures } = await view.get("/structures");
  let shown = "";
  const dialog = openForm({
    title: current ? "Change salary" : "Set salary", submit: "Save salary",
    note: "If it starts in a month that is already paid, the difference is added to the next payroll.",
    fields: [{ name: "basis", label: "Amount is", type: "select", required: true, value: "ctc", options: [["ctc", "Cost to company, a year"], ["gross", "Gross pay, a month"]] }, { name: "amount", label: "Amount", type: "number", required: true },
      { name: "effective_from", label: "From", type: "date", required: true, value: current ? `${thisMonth()}-01` : e.joined_on > `${thisMonth()}-01` ? e.joined_on : `${thisMonth()}-01`, help: "First of a month, or the joining date" },
      { name: "structure_id", label: "Pay structure", type: "select", required: true, value: structures[0]?.id, options: options(structures) }, { name: "reason", label: "Reason", placeholder: "Yearly rise" }],
    live: () => html`<div data-breakdown class="small">${shown}</div>`,
    onSubmit: (d) => view.post(`/employees/${e.id}/pay`, d).then(view.reload),
  });
  let timer;
  dialog.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const d = Object.fromEntries(["basis", "amount", "effective_from", "structure_id"].map((n) => [n, dialog.querySelector(`[name="${n}"]`)?.value]));
      if (!Number(d.amount)) return;
      try {
        const p = await view.post(`/employees/${e.id}/pay-preview`, d);
        shown = html`Gross <b>${money(p.monthly_gross)}</b> a month: ${p.lines.filter((x) => x.when === "fixed").map((x) => `${x.name} ${money(x.amount)}`).join(", ")}. Employer adds PF ${money(p.employer_pf)} and ESI ${money(p.employer_esi)}.`;
      } catch (err) { shown = html`<span class="late">${err.message}</span>`; }
      const box = dialog.querySelector("[data-breakdown]");
      if (box) box.innerHTML = html`${shown}`;
    }, 350);
  });
}
