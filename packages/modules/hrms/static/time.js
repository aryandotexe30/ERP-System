import { badge, button, card, confirmAction, date, html, openForm, qty, table, today } from "/js/ui.js";
import { can } from "/js/api.js";
import { dayBadge, monthBar, options, people, thisMonth, time } from "./shared.js";

const LETTERS = { present: "P", half_day: "½", absent: "A", leave: "L", unpaid_leave: "U", half_leave: "½L", holiday: "H", weekly_off: "–", unmarked: "?", out: "" };
const COLOURS = { absent: "var(--danger)", unpaid_leave: "var(--danger)", half_day: "var(--warn)", unmarked: "var(--warn)", leave: "var(--accent)", half_leave: "var(--accent)" };
const addDays = (iso, n) => { const d = new Date(`${iso}T00:00:00`); d.setDate(d.getDate() + n); return d.toLocaleDateString("en-CA"); };

export async function attendanceTab(view, day = today()) {
  const { people: rows } = await view.get(`/attendance/day?date=${day}`);
  const times = (r) => (r.check_in ? `${time(r.check_in)} to ${time(r.check_out) || "…"}` : "");
  view.show(html`${card(`Attendance on ${date(day)}`, table([
      ["Name", (r) => html`${r.full_name}<div class="sub">${r.designation}</div>`], ["Status", (r) => dayBadge(r.state)], ["Time", (r) => html`${times(r)}${r.missing_punch && html`<div class="late small">No check-out</div>`}${r.outside_site && html`<div class="late small">Away from the site</div>`}`],
      ["Hours", (r) => (r.hours ? qty(r.hours) : ""), "num"], ["Late", (r) => (r.late_minutes ? `${r.late_minutes} min` : ""), "num"],
      ["Overtime", (r) => (r.overtime_minutes ? html`${r.overtime_minutes} min${r.overtime_approved < r.overtime_minutes && html`<div class="sub">${r.overtime_approved ? `${r.overtime_approved} approved` : "not approved"}</div>`}` : ""), "num"],
      ["", (r) => html`${day <= today() && button("Change", "mark", { id: r.id })}${r.overtime_minutes > r.overtime_approved && can("hrms.approve") && button("Approve overtime", "overtime", { id: r.attendance_id, minutes: r.overtime_minutes })}`, "do"]],
    rows, { empty: "Nobody was employed on this day.", search: "Find a person", export: `Attendance ${day}` }),
  { actions: html`${button("← Day before", "day", { day: addDays(day, -1) })}${day < today() && button("Day after →", "day", { day: addDays(day, 1) })}${button("Whole month", "register")}${button("Shift plan", "roster")}${button("Bring in device times", "import", {}, "primary")}` })}`);
  view.actions = {
    day: ({ day: d }) => view.go(attendanceTab, d), register: () => view.go(registerScreen, day.slice(0, 7)), roster: () => view.go(rosterScreen),
    mark: ({ id }) => markForm(view, rows.find((r) => r.id === id), day),
    overtime: ({ id, minutes }) => openForm({ title: "Approve overtime", submit: "Approve", fields: [{ name: "minutes", label: "Minutes to pay", type: "number", required: true, value: minutes }], onSubmit: (d) => view.post("/attendance/overtime", { attendance_id: id, ...d }).then(view.reload) }),
    import: () => importForm(view),
  };
}

function markForm(view, r, day) {
  openForm({
    title: `${r.full_name}, ${date(day)}`, note: "This replaces what the attendance device recorded.", values: { status: ["present", "half_day", "absent"].includes(r.state) ? r.state : "present", check_in: time(r.check_in), check_out: time(r.check_out), note: r.note },
    fields: [{ name: "status", label: "Status", type: "select", required: true, options: [["present", "Present"], ["half_day", "Half day"], ["absent", "Absent"], ["clear", "Go back to the device record"]] }, { name: "check_in", label: "In", type: "time" }, { name: "check_out", label: "Out", type: "time" }, { name: "note", label: "Note", wide: true }],
    onSubmit: (d) => view.post("/attendance", { employee_ids: [r.id], work_date: day, ...d }).then(view.reload),
  });
}

function importForm(view) {
  openForm({
    title: "Bring in device times", submit: "Bring in",
    note: "Export the log from your fingerprint or face device. Each line needs the person's device ID and a date with time, such as 101, 2026-12-01 09:02. Bringing in the same file twice does no harm.",
    fields: [{ name: "file", label: "CSV file", type: "file", accept: ".csv,.txt" }, { name: "csv", label: "Or paste the lines", type: "textarea", wide: true }],
    onSubmit: async (d) => {
      const got = await view.post("/attendance/punches", { csv: d.file ? await d.file.text() : d.csv || "" });
      view.reload();
      if (got.problem_count) openForm({ title: `${got.added} times added, ${got.problem_count} lines skipped`, note: got.problems.join(". "), submit: "Close", onSubmit: async () => {} });
      else view.toast(`${got.added} times added${got.repeated ? `, ${got.repeated} were already there` : ""}`);
    },
  });
}

async function registerScreen(view, period = thisMonth()) {
  const { people: rows } = await view.get(`/attendance?period=${period}`);
  const days = rows[0]?.days || [];
  const waiting = rows.reduce((n, r) => n + r.overtime_waiting, 0);
  view.show(html`${card("Attendance register", html`${monthBar(period)}
    ${rows.length ? html`<div class="table-wrap mt-12"><table><thead><tr><th scope="col">Name</th>${days.map((d) => html`<th scope="col" style="padding:6px 3px;text-align:center">${Number(d.date.slice(8))}</th>`)}<th class="num" scope="col">Unpaid</th><th class="num" scope="col">Late</th></tr></thead>
      <tbody>${rows.map((r) => html`<tr><td style="white-space:nowrap">${r.full_name}</td>${r.days.map((d) => html`<td style="padding:6px 3px;text-align:center;color:${d.date > today() ? "var(--muted)" : COLOURS[d.state] || "inherit"}" title="${d.date}">${d.date > today() && !["leave", "unpaid_leave", "holiday", "weekly_off", "half_leave"].includes(d.state) ? "" : LETTERS[d.state]}</td>`)}
        <td class="num">${qty(r.unpaid_days + r.late_penalty)}</td><td class="num">${r.late_days}</td></tr>`)}</tbody></table></div>
      <p class="muted small mt-12">P present · ½ half day · A absent · L paid leave · U unpaid leave · H holiday · – day off · ? no record</p>` : html`<p class="muted mt-12">Nobody was employed in this month.</p>`}`,
  { actions: html`${button("← Daily view", "back")}${waiting > 0 && can("hrms.approve") && button(`Approve all overtime (${qty(waiting / 60)} hours)`, "overtime", {}, "primary")}` })}`);
  view.actions = {
    back: () => view.go(attendanceTab), month: ({ period: p }) => view.go(registerScreen, p),
    overtime: () => confirmAction("Approve all overtime of this month?", "It is paid with this month's salary.", "Approve", () => view.post("/attendance/overtime", { period }).then(view.reload)),
  };
}

async function rosterScreen(view, from) {
  const start = from || addDays(today(), -((new Date().getDay() + 6) % 7));
  const plan = await view.get(`/roster?from=${start}`);
  const c = await view.get("/options");
  const cell = (d) => (d.state === "work" ? d.shift || "Working" : { out: "", holiday: "Holiday", weekly_off: "Off", leave: "Leave", unpaid_leave: "Leave" }[d.state]);
  view.show(card(`Shift plan from ${date(start)}`, plan.people.length ? html`<div class="table-wrap"><table><thead><tr><th scope="col">Name</th>${plan.dates.map((d) => html`<th scope="col">${new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric" })}</th>`)}</tr></thead>
    <tbody>${plan.people.map((p) => html`<tr><td style="white-space:nowrap">${p.full_name}</td>${p.days.map((d) => html`<td class="${d.state === "work" ? "" : "muted"}">${cell(d)}</td>`)}</tr>`)}</tbody></table></div>` : html`<p class="muted">Add people first.</p>`,
  { note: "Everyone follows their own shift unless you plan something else here.", actions: html`${button("← Daily view", "back")}${button("Week before", "week", { d: addDays(start, -7) })}${button("Week after", "week", { d: addDays(start, 7) })}${button("Plan shifts", "plan", {}, "primary")}` }));
  view.actions = {
    back: () => view.go(attendanceTab), week: ({ d }) => view.go(rosterScreen, d),
    plan: () => openForm({
      title: "Plan shifts", submit: "Save plan", values: { from_date: start, to_date: addDays(start, 6) },
      fields: [{ name: "shift", label: "Shift", type: "select", required: true, options: [...options(c.shifts, (s) => `${s.name}, ${s.start_time} to ${s.end_time}`), ["off", "Day off"], ["default", "Back to their own shift"]] },
        { name: "from_date", label: "From", type: "date", required: true }, { name: "to_date", label: "To", type: "date", required: true }, { name: "who", label: "People", rows: [{ name: "id", label: "Person", type: "select", required: true, lead: true, options: people(c) }] }],
      onSubmit: ({ who, ...d }) => view.post("/roster", { ...d, employee_ids: who.map((w) => w.id) }).then(view.reload),
    }),
  };
}

const LEAVE_FIELDS = (types) => [{ name: "leave_type_id", label: "Leave", type: "select", required: true, options: types }, { name: "from_date", label: "From", type: "date", required: true }, { name: "to_date", label: "To", type: "date", help: "Leave empty for one day" },
  { name: "half_day", label: "Half day only", type: "checkbox" }, { name: "reason", label: "Reason", wide: true }];
export const leaveForm = (types, onSubmit, extra = []) => openForm({ title: "Ask for leave", submit: "Send request", fields: [...extra, ...LEAVE_FIELDS(types)], onSubmit });

export async function leaveTab(view) {
  const [{ requests }, { people: sheet }, c] = await Promise.all([view.get("/leave"), view.get("/leave/balances"), view.get("/options")]);
  const codes = (sheet[0]?.balances || []).filter((b) => b.limited);
  view.show(html`${card("Leave requests", table([["Name", (r) => html`${r.full_name}<div class="sub">${r.request_no}</div>`], ["Leave", (r) => r.leave_type], ["Dates", (r) => (r.from_date === r.to_date ? date(r.from_date) : `${date(r.from_date)} to ${date(r.to_date)}`)], ["Days", (r) => r.days, "num"],
      ["Status", (r) => html`${badge(r.status)}${r.decision_note && html`<div class="sub">${r.decision_note}</div>`}`], ["", (r) => ["pending", "approved"].includes(r.status) && can("hrms.approve") && button("Cancel leave", "cancel", { id: r.id }), "do"]], requests, { empty: "No one has asked for leave yet.", search: "Find a request", export: "Leave" }),
    { note: "Approve or reject on the Today tab.", actions: button("Enter leave for someone", "create", {}, "primary") })}
    ${card("Leave left", table([["Name", (p) => p.full_name], ...codes.map((b) => [b.name, (p) => qty(p.balances.find((x) => x.code === b.code)?.balance), "num"]), ["", (p) => can("hrms.approve") && button("Set balance", "adjust", { id: p.id }), "do"]], sheet, { empty: "Add people first.", search: "Find a person", export: "Leave balances" }))}`);
  view.actions = {
    cancel: ({ id }) => confirmAction("Cancel this leave?", "The days go back to the person's balance.", "Cancel leave", () => view.post(`/leave/${id}/cancel`).then(view.reload)),
    create: () => leaveForm(options(c.leave_types), ({ who, ...d }) => view.post(`/employees/${who}/leave`, d).then(view.reload), [{ name: "who", label: "Person", type: "select", required: true, options: people(c) }]),
    adjust: ({ id }) => openForm({ title: "Set a leave balance", note: "Use this to bring balances from your old register.", fields: [{ name: "leave_type_id", label: "Leave", type: "select", required: true, options: codes.map((b) => [b.leave_type_id, b.name]) },
      { name: "balance", label: "Days left now", type: "number", signed: true, required: true }, { name: "note", label: "Reason", required: true, value: "Brought from the old register" }], onSubmit: (d) => view.post(`/employees/${id}/leave-balance`, d).then(view.reload) }),
  };
}
