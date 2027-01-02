import { button, card, confirmAction, date, facts, html, money, openForm, qty, sentence, table } from "/js/ui.js";
import { can } from "/js/api.js";
import { DAYS, STATE_OPTIONS, editForm, nameOf } from "./shared.js";

const RULES = { wage: "What counts as wages", pf: "Provident fund", esi: "ESI", pt: "Professional tax", tds: "Income tax", gratuity: "Gratuity" };
const LABELS = { excluded_cap_pct: "Allowances may be up to this % of pay", ceiling: "Wage limit", disabled_ceiling: "Wage limit with a disability", employee_pct: "Employee %", employer_pct: "Employer %", pension_pct: "Of that, pension %", pension_until_age: "Pension until age", insurance_pct: "Insurance %", admin_pct: "Administration %",
  admin_minimum: "Lowest administration charge", exempt_daily_wage: "No employee share up to a daily wage of", min_years: "Years needed", fixed_term_min_years: "Years needed, fixed term", days_per_year: "Days of pay for each year", month_days: "Days in a month", maximum: "Most that is paid" };
const PART_TYPES = [["wage", "Pay, counts as wages"], ["excluded", "Allowance"], ["none", "Pay, not wages"], ["deduction", "Deduction"]];
const label = (key) => LABELS[key] || sentence(key);

export async function settingsForm(view) {
  const s = await view.get("/settings");
  openForm({
    title: "Payroll settings", values: s, note: "PF registration is generally needed from 20 employees and ESI from 10. Switch off what your company is not registered for.",
    fields: [
      { name: "pf_enabled", label: "Provident fund (PF)", type: "checkbox" }, { name: "esi_enabled", label: "ESI", type: "checkbox" }, { name: "pt_enabled", label: "Professional tax", type: "checkbox" }, { name: "tds_enabled", label: "Income tax (TDS)", type: "checkbox" },
      { name: "pf_code", label: "PF establishment code" }, { name: "esi_code", label: "ESI employer code" }, { name: "tan", label: "TAN" },
      { name: "pay_basis", label: "One day's pay is the month divided by", type: "select", required: true, options: [["calendar", "The days in the month"], ["26", "26 working days"]] },
      { name: "unmarked_day", label: "A working day without a record counts as", type: "select", required: true, options: [["present", "Present"], ["absent", "Absent, without pay"]] },
      { name: "late_marks_per_half_day", label: "Late days that cost half a day", type: "number", help: "0 means lateness costs nothing" }, { name: "overtime_rate", label: "Overtime is paid at", type: "number", help: "Times the normal hourly wage. The law asks for 2" },
      { name: "overtime_minimum_minutes", label: "Overtime counts from, minutes", type: "number" }, { name: "leave_year_start", label: "Leave year starts in month", type: "select", required: true, options: [["1", "January"], ["4", "April"]] },
      { name: "outside_site", label: "Phone check-in away from the site", type: "select", required: true, options: [["flag", "Accept and mark it"], ["refuse", "Refuse"]] }, { name: "second_approver", label: "A second person must approve payroll", type: "checkbox" }],
    onSubmit: (d) => view.put("/settings", d).then(() => { view.toast("Saved"); view.reload(); }),
  });
}

export async function setupTab(view) {
  await view.post("/setup");
  const seePay = can("hrms.payroll.view");
  const [settings, lists, { shifts }, { sites }, { holidays }, { leave_types: leaves }, { rules }, pay] = await Promise.all(["/settings", "/checklists", "/shifts", "/sites", "/holidays", "/leave-types", "/rules"].map((p) => view.get(p)).concat(seePay ? view.get("/structures") : { structures: [] }));
  const run = can("hrms.payroll.run");
  const current = Object.values(Object.fromEntries(rules.map((r) => [`${r.kind}${r.state_code}`, r])));
  const offs = (s) => [...s.weekly_offs.map((d) => nameOf(DAYS, String(d))), ...s.off_saturdays.map((n) => `${n}${["th", "st", "nd", "rd"][n] || "th"} Saturday`)].join(", ");
  const on = (v) => (v ? "Yes" : "No");
  view.show(html`
    ${card("Payroll settings", facts([["PF", on(settings.pf_enabled)], ["ESI", on(settings.esi_enabled)], ["Professional tax", on(settings.pt_enabled)], ["Income tax", on(settings.tds_enabled)], ["One day's pay", settings.pay_basis === "26" ? "Month ÷ 26" : "Month ÷ its days"], ["Overtime", `${settings.overtime_rate} times`]]), { note: settings.confirmed ? "" : "Not checked yet. Payroll waits for this.", actions: run && button("Change", "settings", {}, settings.confirmed ? "" : "primary") })}
    ${card("Shifts", table([["Shift", (s) => s.name], ["Time", (s) => `${s.start_time} to ${s.end_time}`], ["Hours", (s) => qty(s.hours), "num"], ["Days off", offs], ["", (s) => button("Edit", "shift", { id: s.id }), "do"]], shifts), { actions: button("Add shift", "shift") })}
    ${card("Leave types", table([["Leave", (t) => html`${t.name} <span class="muted">${t.code}</span>`], ["Days a year", (t) => (t.accrual === "none" ? "No limit" : qty(t.days_per_year)), "num"], ["Given", (t) => ({ yearly: "At the start of the year", monthly: "Every month", none: "" }[t.accrual])], ["Carried forward", (t) => qty(t.carry_forward), "num"],
      ["Paid", (t) => on(t.paid)], ["In use", (t) => on(t.active)], ["", (t) => button("Edit", "leave", { id: t.id }), "do"]], leaves), { note: "Set the days to match your state's shops and establishments or factory rules.", actions: button("Add leave type", "leave") })}
    ${card("Joining and leaving checklists", table([["Checklist", (k) => (k === "joining" ? "When someone joins" : "When someone leaves")], ["Steps", (k) => lists[k].length, "num"], ["", (k) => button("Edit", "checklist", { k }), "do"]], ["joining", "leaving"]), { note: "Each person gets a copy with due dates when they join or leave." })}
    ${card("Holidays", table([["Date", (h) => date(h.holiday_date)], ["Holiday", (h) => h.name], ["Where", (h) => nameOf(STATE_OPTIONS, h.state_code) || "Everywhere"], ["", (h) => button("Remove", "noHoliday", { id: h.id }), "do"]], holidays, "Add your yearly holiday list, so these days are not counted as work."), { actions: button("Add holiday", "holiday") })}
    ${card("Work sites", table([["Site", (s) => s.name], ["Position", (s) => `${s.latitude}, ${s.longitude}`], ["Within", (s) => `${s.radius_m} m`, "num"]], sites, "Add a site to check that people are there when they check in on their phone."), { actions: button("Add site", "site") })}
    ${seePay && card("Pay structures", pay.structures.map((s) => html`<div class="row between wrap gap-12 mt-12"><h4>${s.name}</h4>${run && button("Edit", "structure", { id: s.id })}</div>${table([["Part", (c) => html`${c.name} <span class="muted">${c.code}</span>`], ["Worked out as", (c) => c.formula], ["Counts as wages", (c) => ({ wage: "Yes", excluded: "Only above half of pay", none: "No" }[c.wage])]], s.components)}`), { note: "Changing a structure affects salaries set from now on.", actions: run && button("Add structure", "structure") })}
    ${card("Rates and slabs", table([["Rule", (r) => html`${RULES[r.kind]}<div class="sub">${nameOf(STATE_OPTIONS, r.state_code)}</div>`], ["Since", (r) => date(r.effective_from)], ["Source", (r) => r.source], ["", (r) => html`${button("See", "rule", { k: r.kind, s: r.state_code })}${run && button("New rate", "newRule", { k: r.kind, s: r.state_code })}`, "do"]], current),
      { note: "Checked in December 2026. Ask your accountant to confirm them before the first real payroll, and add a new version whenever a rate changes.", actions: run && button("Add a state's professional tax", "newRule", { k: "pt", s: "" }) })}`);
  const save = (path, id) => (d) => (id ? view.put(`${path}/${id}`, d) : view.post(path, d)).then(view.reload);
  const ruleOf = ({ k, s }) => current.find((r) => r.kind === k && r.state_code === s);
  view.actions = {
    settings: () => settingsForm(view),
    shift: ({ id }) => {
      const old = shifts.find((s) => s.id === id);
      editForm({ title: old ? "Edit shift" : "Add shift", values: old ? { ...old, ...Object.fromEntries(DAYS.map(([d]) => [`off${d}`, old.weekly_offs.includes(Number(d))])), sats: old.off_saturdays.join(", ") } : { off6: true }, fields: [
        { name: "name", label: "Name", required: true }, { name: "start_time", label: "Starts", type: "time", required: true }, { name: "end_time", label: "Ends", type: "time", required: true, help: "Earlier than the start for a night shift" }, { name: "break_minutes", label: "Break, minutes", type: "number", value: 60 }, { name: "grace_minutes", label: "Late after, minutes", type: "number", value: 10 },
        { name: "full_day_hours", label: "Hours for a full day", type: "number", value: 7 }, { name: "half_day_hours", label: "Hours for a half day", type: "number", value: 4 }, { name: "sats", label: "Saturdays off", placeholder: "2, 4", help: "For the second and fourth, write 2, 4" }, ...DAYS.map(([d, name]) => ({ name: `off${d}`, label: `${name} off`, type: "checkbox" }))],
        onSubmit: (d) => save("/shifts", id)({ ...d, weekly_offs: DAYS.map(([n]) => n).filter((n) => d[`off${n}`]), off_saturdays: d.sats.split(",").map((x) => x.trim()).filter(Boolean) }) });
    },
    leave: ({ id }) => editForm({ title: id ? "Edit leave type" : "Add leave type", values: leaves.find((t) => t.id === id), fields: [{ name: "name", label: "Name", required: true }, { name: "code", label: "Short code", required: true }, { name: "days_per_year", label: "Days a year", type: "number" },
      { name: "accrual", label: "Given", type: "select", required: true, value: "yearly", options: [["yearly", "At the start of the year"], ["monthly", "A part every month"], ["none", "No limit"]] }, { name: "carry_forward", label: "Most days carried into a new year", type: "number" },
      { name: "paid", label: "Paid", type: "checkbox", value: true }, { name: "encashable", label: "Paid out on leaving", type: "checkbox" }, { name: "allow_negative", label: "May go below zero", type: "checkbox" }, { name: "active", label: "In use", type: "checkbox", value: true }], onSubmit: save("/leave-types", id) }),
    checklist: ({ k }) => openForm({ title: k === "joining" ? "When someone joins" : "When someone leaves", note: `Days count from the ${k === "joining" ? "joining date" : "last working day"}. Write -2 for two days before it.`, values: { items: lists[k] },
      fields: [{ name: "items", label: "Steps", rows: [{ name: "title", label: "Step", required: true, lead: true }, { name: "days", label: "Days", type: "number", signed: true }] }], onSubmit: (d) => view.post("/checklists", { kind: k, ...d }).then(view.reload) }),
    holiday: () => openForm({ title: "Add holiday", fields: [{ name: "holiday_date", label: "Date", type: "date", required: true }, { name: "name", label: "Name", required: true }, { name: "state_code", label: "Only in", type: "select", options: STATE_OPTIONS, blank: "Everywhere" }], onSubmit: save("/holidays") }),
    noHoliday: ({ id }) => confirmAction("Remove this holiday?", "It becomes a working day again.", "Remove", () => view.post(`/holidays/${id}/remove`).then(view.reload)),
    site: () => openForm({ title: "Add work site", note: "In Google Maps, press and hold on the place to see its two numbers.", fields: [{ name: "name", label: "Name", required: true }, { name: "latitude", label: "Latitude", type: "number", signed: true, required: true }, { name: "longitude", label: "Longitude", type: "number", signed: true, required: true }, { name: "radius_m", label: "Within, metres", type: "number", value: 200 }], onSubmit: save("/sites") }),
    structure: ({ id }) => openForm({ title: id ? "Edit pay structure" : "Add pay structure", values: { name: pay.structures.find((s) => s.id === id)?.name, components: (pay.structures.find((s) => s.id === id) || pay.structures[0])?.components.map((c) => ({ ...c, type: c.kind === "deduction" ? "deduction" : c.wage })) },
      note: "Each part can use GROSS, CTC and the parts above it. Parts worked out each month can also use PAID_DAYS, UNPAID_DAYS, PRESENT_DAYS, LATE_DAYS and OVERTIME_HOURS, for example 500 if UNPAID_DAYS == 0 else 0.",
      fields: [{ name: "name", label: "Name", required: true }, { name: "components", label: "Parts, in order", rows: [{ name: "code", label: "Code", required: true }, { name: "name", label: "Name", required: true, lead: true }, { name: "formula", label: "Worked out as", required: true, lead: true },
        { name: "type", label: "Type", type: "select", required: true, value: "excluded", options: PART_TYPES },
        { name: "when", label: "When", type: "select", required: true, value: "fixed", options: [["fixed", "Fixed"], ["monthly", "Each month"]] }] }], onSubmit: (d) => save("/structures", id)({ ...d, components: d.components.map(({ type, ...c }) => ({ ...c, kind: type === "deduction" ? "deduction" : "earning", wage: type === "deduction" ? "none" : type })) }) }),
    rule: (a) => { const r = ruleOf(a); openForm({ title: `${RULES[r.kind]} ${nameOf(STATE_OPTIONS, r.state_code)}`, note: describe(r.values), submit: "Close", onSubmit: async () => {} }); },
    newRule: (a) => ruleForm(view, a.k, ruleOf(a)),
  };
}

/** A rule in words. */
function describe(values) {
  const line = (key, v) => {
    if (Array.isArray(v)) return `${label(key)}: ${v.map((s) => `above ${money(s.above)} ${s.pct !== undefined ? `${s.pct}%` : money(s.amount)}${s.special_amount ? ` (${money(s.special_amount)} once a year)` : ""}`).join("; ")}`;
    if (v && typeof v === "object") return `${label(key)}: ${Object.entries(v).map(([k, x]) => line(k, x)).join(". ")}`;
    return `${label(key)}: ${v}`;
  };
  return Object.entries(values).map(([k, v]) => line(k, v)).join(". ");
}

function ruleForm(view, kind, old) {
  const common = [{ name: "effective_from", label: "From", type: "date", required: true, help: "Payslips before this date do not change" }, { name: "source", label: "Source", required: true, placeholder: "Notification number and date" }];
  const send = (d, values, state) => view.post("/rules", { kind, state_code: state, effective_from: d.effective_from, source: d.source, values }).then(view.reload);
  if (kind === "pt") {
    const slabRows = [{ name: "above", label: "Pay above", type: "number", required: true }, { name: "amount", label: "Tax", type: "number", required: true }, { name: "special_amount", label: "Tax in the special month", type: "number" }];
    const clean = (rows) => rows.filter((r) => r.above).map((r) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k, Number(v)])));
    openForm({ title: "Professional tax", values: { ...old?.values, state: old?.state_code, special_month: old?.values.special_month }, fields: [...(old ? [] : [{ name: "state", label: "State", type: "select", required: true, options: STATE_OPTIONS }]), ...common,
      { name: "basis", label: "Slabs are for", type: "select", required: true, value: "month", options: [["month", "One month's pay"], ["half_year", "Six months' pay (March and September)"]] }, { name: "special_month", label: "Month with a different amount", type: "number", help: "2 for February" },
      { name: "slabs", label: "Slabs", rows: slabRows }, { name: "women_slabs", label: "Separate slabs for women", initial: [], rows: slabRows }],
      onSubmit: (d) => send(d, { basis: d.basis, slabs: clean(d.slabs), ...(d.women_slabs.length ? { women_slabs: clean(d.women_slabs) } : {}), ...(d.special_month ? { special_month: Number(d.special_month) } : {}) }, old?.state_code || d.state) });
  } else if (kind === "tds") {
    openForm({ title: "Income tax", note: "For a new budget, change the figures below. Keep the names and brackets as they are.", values: { values: JSON.stringify(old.values, null, 2) }, fields: [...common, { name: "values", label: "Slabs and limits", type: "textarea", wide: true, required: true }], onSubmit: (d) => {
      let values;
      try { values = JSON.parse(d.values); } catch { throw new Error("A bracket, comma or quote is missing in the figures"); }
      return send(d, values, "");
    } });
  } else {
    const keys = Object.keys(old.values);
    openForm({ title: RULES[kind], values: old.values, fields: [...common, ...keys.map((k) => ({ name: k, label: label(k), type: "number", required: true }))], onSubmit: (d) => send(d, Object.fromEntries(keys.map((k) => [k, Number(d[k])])), "") });
  }
}
