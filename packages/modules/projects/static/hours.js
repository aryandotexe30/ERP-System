import { can } from "/js/api.js";
import { badge, button, card, date, empty, html, openForm, table, today } from "/js/ui.js";
import { addDays, approves, hrs, shortDate } from "./shared.js";

const STATUS = { draft: ["draft", "Not sent"], submitted: ["submitted", "Waiting"], approved: ["approved", "Approved"], rejected: ["rejected", "Sent back"] };
const state = (e) => html`${e.billing_id ? badge("invoiced") : badge(...STATUS[e.status])}${e.reject_reason && html`<span class="sub">${e.reject_reason}</span>`}`;
const where = (e) => html`${e.project_name}<span class="sub">${e.task_name || e.project_no}</span>`;

// ── The weekly sheet ────────────────────────────────────────────────────
export async function myWeekTab(view, args = {}) {
  const people = approves() ? (await view.get("/people")).people.filter((p) => p.status === "active") : [];
  let sheet;
  try {
    sheet = await view.get(`/week?week=${args.week || today()}${args.person ? `&person_id=${args.person}` : ""}`);
  } catch (err) {
    view.show(card("My hours", empty(err.message, "", "clock")));
    return;
  }
  if (!sheet.person) {
    const names = people.map((p) => html`<option value="${p.id}">${p.name}</option>`);
    view.show(card("My hours", people.length
      ? empty("You are not on the team list, so you have no hours of your own. You can fill in someone else's.", html`<label><span class="sr-only">Person</span><select data-person><option value="">Choose a person</option>${names}</select></label>`, "clock")
      : empty("Add the people who work on projects, then record their hours here.", button("Go to Team", "team", {}, "primary"), "users")));
    view.actions = { team: () => view.navigate("#/module/projects/team") };
    const pick = view.root.querySelector("[data-person]");
    if (pick) pick.onchange = () => pick.value && view.go(myWeekTab, { ...args, person: pick.value });
    return;
  }
  const { days, person } = sheet;
  const lines = [...sheet.lines, ...sheet.suggested.map((s) => ({ ...s, cells: days.map(() => []) })), ...(args.extra || [])]
    .filter((l, i, all) => all.findIndex((o) => o.project_id === l.project_id && o.task_id === l.task_id && !o.is_billable === !l.is_billable) === i);
  const past = (d) => d <= today();
  const open = (cell) => cell.filter((e) => ["draft", "rejected"].includes(e.status)).reduce((s, e) => s + e.hours, 0);
  const sent = (cell) => cell.filter((e) => ["submitted", "approved"].includes(e.status));
  const back = lines.flatMap((l) => l.cells.flat()).filter((e) => e.status === "rejected");
  const day = (d) => html`${new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short" })} ${shortDate(d)}`;
  view.show(card(`Hours of ${person.name}`, html`
    ${back.length > 0 && html`<p class="note">Sent back: ${[...new Set(back.map((e) => e.reject_reason.replace(/[.\s]*$/, ".")))].join(" ")} Correct the hours and send them again.</p>`}
    <div class="row wrap gap-8 mb-12">${button("← Week before", "week", { week: addDays(days[0], -7) })}<b>${shortDate(days[0])} to ${date(days[6])}</b>${days[0] < addDays(today(), -6) && button("Week after →", "week", { week: addDays(days[0], 7) })}
      ${people.length > 1 && html`<label style="margin:0 0 0 auto"><span class="sr-only">Person</span><select data-person style="margin:0">${people.map((p) => (p.id === person.id ? html`<option value="${p.id}" selected>${p.name}</option>` : html`<option value="${p.id}">${p.name}</option>`))}</select></label>`}</div>
    ${lines.length ? html`<div class="table-wrap"><table class="stack proj-week"><thead><tr><th>Work</th>${days.map((d) => html`<th>${day(d)}</th>`)}<th class="num">Total</th></tr></thead>
      <tbody>${lines.map((l, i) => html`<tr data-line="${i}"><td data-label="Work">${where(l)}${!l.is_billable && html`<span class="sub">Not charged to a customer</span>`}</td>
        ${l.cells.map((cell, n) => html`<td class="day" data-label="${day(days[n])}"><span>${sent(cell).length > 0 && html`<span class="sent ${sent(cell).some((e) => e.status === "submitted") && "is-waiting"}">${hrs(sent(cell).reduce((s, e) => s + e.hours, 0))}</span>`}
          ${past(days[n]) && html`<input type="number" min="0" max="24" step="0.25" inputmode="decimal" value="${open(cell) || ""}" aria-label="${l.task_name || l.project_name}, ${day(days[n])}">`}</span></td>`)}
        <td class="num" data-label="Total"><span data-row-total></span></td></tr>`)}</tbody>
      <tfoot><tr><td>All work</td>${days.map((_, n) => html`<td class="num" style="text-align:center" data-day-total="${n}"></td>`)}<td class="num" data-total></td></tr></tfoot></table></div>`
      : empty("Nothing recorded this week. Add the work you did.", "", "clock")}
    <div class="actions mt-16">${button("Add work", "add")}${button("Save for later", "save")}${button("Send for approval", "send", {}, "primary")}<span class="muted" style="align-self:center">Green hours are approved, amber ones wait. ${hrs(sheet.weekly_hours)} is a full week.</span></div>`,
  { actions: button("Quick entry", "quick") }));

  const read = () => [...view.root.querySelectorAll("[data-line]")].map((row) => {
    const l = lines[Number(row.dataset.line)];
    const cells = [...row.querySelectorAll("td.day")];
    return { project_id: l.project_id, task_id: l.task_id, is_billable: Boolean(l.is_billable), hours: cells.map((c) => c.querySelector("input")?.value || 0) };
  });
  const sum = () => {
    const now = read();
    const fixed = (i, n) => sent(lines[i].cells[n]).reduce((s, e) => s + e.hours, 0);
    const value = (i, n) => Number(now[i].hours[n]) + fixed(i, n);
    view.root.querySelectorAll("[data-line]").forEach((row, i) => { row.querySelector("[data-row-total]").textContent = hrs(days.reduce((s, _, n) => s + value(i, n), 0)); });
    let all = 0;
    days.forEach((_, n) => {
      const total = lines.reduce((s, _l, i) => s + value(i, n), 0);
      all += total;
      view.root.querySelector(`[data-day-total="${n}"]`).textContent = total ? hrs(total) : "";
    });
    view.root.querySelector("[data-total]").textContent = hrs(all);
  };
  if (lines.length && view.current()) { sum(); view.root.querySelector(".proj-week").oninput = sum; }
  const chooser = view.root.querySelector("[data-person]");
  if (chooser) chooser.onchange = () => view.go(myWeekTab, { week: days[0], person: chooser.value });
  const save = (submit) => view.post("/week", { person_id: person.id, week: days[0], lines: read(), submit });
  view.actions = {
    week: ({ week }) => view.go(myWeekTab, { week, person: args.person }),
    save: () => save(false).then(() => { view.toast("Saved"); view.reload(); }),
    send: () => save(true).then(() => { view.toast("Sent for approval"); view.go(myWeekTab, { week: days[0], person: args.person }); }),
    quick: () => quickEntry(view, { person_id: person.id }),
    add: async () => {
      const { projects } = await view.get("/time-options");
      openForm({
        title: "Add work", submit: "Add", fields: workFields(projects), onSubmit: async (d) => {
          const [project_id, task_id] = d.work.split("/");
          const p = projects.find((x) => x.id === project_id);
          const line = { project_id, task_id: task_id || null, is_billable: p.billable && d.is_billable, project_no: p.project_no, project_name: p.name, task_name: p.tasks.find((t) => t.id === task_id)?.name || "", cells: days.map(() => []) };
          if (lines.length) await save(false); // keep what is typed
          view.go(myWeekTab, { ...args, week: days[0], extra: [...(args.extra || []), line] });
        },
      });
    },
  };
}

const workFields = (projects) => [
  { name: "work", label: "Project and task", type: "select", required: true, wide: true, options: projects.flatMap((p) => [[`${p.id}/`, `${p.name}, general work`], ...p.tasks.map((t) => [`${p.id}/${t.id}`, `${p.name}: ${t.name}`])]) },
  { name: "is_billable", label: "The customer pays for this", type: "checkbox", value: true }];

export async function quickEntry(view, { person_id, project }) {
  const [{ projects }, team] = await Promise.all([view.get("/time-options"), approves() ? view.get("/people") : null]);
  const people = team && team.people.filter((p) => p.status === "active");
  openForm({
    title: "Record hours", submit: "Send for approval",
    fields: [people && { name: "person_id", label: "Person", type: "select", required: true, value: person_id, options: people.map((p) => [p.id, p.name]) },
      { name: "work_date", label: "Date", type: "date", required: true, value: today() }, { name: "hours", label: "Hours", type: "number", required: true },
      ...workFields(projects.filter((p) => !project || p.id === project)), { name: "note", label: "What was done", wide: true }].filter(Boolean),
    onSubmit: ({ work, ...d }) => {
      const [project_id, task_id] = work.split("/");
      return view.post("/time", { ...d, project_id, task_id: task_id || null }).then(view.reload);
    },
  });
}

// ── Approval ────────────────────────────────────────────────────────────
export async function approvalsTab(view) {
  const { entries } = await view.get("/time?status=submitted");
  const groups = Object.entries(Object.groupBy ? Object.groupBy(entries, (e) => e.person_name) : entries.reduce((g, e) => ({ ...g, [e.person_name]: [...(g[e.person_name] || []), e] }), {}));
  view.show(groups.length ? html`${groups.map(([name, list]) => card(name, table([
    ["Date", (e) => date(e.work_date)], ["Work", where], ["Note", (e) => e.note], ["", (e) => !e.is_billable && html`<span class="muted">Not charged</span>`], ["Hours", (e) => hrs(e.hours), "num"],
    ["", (e) => button("Send back", "back", { ids: [e.id] }, "ghost"), "do"]], [...list].reverse()),
  { note: `${hrs(list.reduce((s, e) => s + e.hours, 0))} on ${new Set(list.map((e) => e.work_date)).size} days`, actions: html`${button("Send all back", "back", { ids: list.map((e) => e.id) })}${button("Approve all", "approve", { ids: list.map((e) => e.id) }, "primary")}` }))}`
    : card("Approve hours", empty("No hours are waiting for you. Once approved, hours count as project cost and can be invoiced.", "", "check")));
  view.actions = {
    approve: ({ ids }) => view.post("/time/decide", { ids, decision: "approved" }).then(() => { view.toast("Approved"); view.reload(); }),
    back: ({ ids }) => sendBack(view, ids),
  };
}

const sendBack = (view, ids) => openForm({
  title: "Send hours back", submit: "Send back", fields: [{ name: "reason", label: "What should be corrected?", required: true, wide: true }],
  onSubmit: (d) => view.post("/time/decide", { ids, decision: "rejected", ...d }).then(view.reload),
});

// ── Hours of one project ────────────────────────────────────────────────
export async function projectHours(view, page) {
  const { p, live } = page;
  const { entries } = await view.get(`/time?project_id=${p.id}`);
  const waiting = entries.filter((e) => e.status === "submitted").map((e) => e.id);
  page.show(card("Hours", table([
    ["Date", (e) => date(e.work_date)], ["Person", (e) => e.person_name], ["Task", (e) => html`${e.task_name || "General work"}${e.note && html`<span class="sub">${e.note}</span>`}`],
    ["Hours", (e) => hrs(e.hours), "num"], ["Charged", (e) => (e.is_billable ? "Yes" : "No")], ["Status", state],
    ["", (e) => approves() && live && e.status === "approved" && !e.billing_id && button("Send back", "back", { ids: [e.id] }, "ghost"), "do"],
  ], entries, { search: entries.length > 8 && "Find a person, task or note", export: `${p.project_no} hours`, empty: empty("No hours yet. Once approved, they count towards this project's cost.", "", "clock") }),
  { note: entries.length > 0 && `${hrs(p.plan.actual_hours)} on tasks${p.plan.est_hours ? `, ${hrs(p.plan.est_hours)} planned` : ""}`,
    actions: html`${approves() && waiting.length > 0 && button(`Approve ${waiting.length} waiting`, "approve", { ids: waiting })}${live && can("projects.time") && button("Record hours", "log", {}, "primary")}` }));
  page.actions({
    log: () => quickEntry(view, { project: p.id }),
    approve: ({ ids }) => view.post("/time/decide", { ids, decision: "approved" }).then(view.reload),
    back: ({ ids }) => sendBack(view, ids),
  });
}
