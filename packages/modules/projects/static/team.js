import { badge, button, card, empty, html, money, openForm, table, today } from "/js/ui.js";
import { addDays, approves, hrs, pct, plans, seesMoney, shortDate, withCleared } from "./shared.js";

export async function teamTab(view, args = {}) {
  const [{ people }, load, used, options] = await Promise.all([
    view.get("/people"), view.get(`/capacity?weeks=8&from=${args.from || today()}`), view.get("/utilisation"), plans() ? view.get("/options") : { users: [], hr_installed: false }]);
  const users = Object.fromEntries(options.users.map((u) => [u.id, u.full_name]));
  const cell = (w) => {
    const full = w.available ? (w.planned / w.available) * 100 : 0;
    const tip = `${hrs(w.planned)} planned, ${hrs(w.available)} available${w.leave_days ? `, ${w.leave_days} days leave` : ""}${w.projects.map((p) => `. ${p.name}: ${hrs(p.hours)}`).join("")}`;
    return html`<td class="cell ${w.over ? "is-over" : full >= 70 ? "is-full" : ""}" data-tip="${tip}">${w.planned ? Math.round(w.planned) : html`<span class="muted">–</span>`}${w.leave_days > 0 && html`<span class="sub">leave ${w.leave_days}</span>`}</td>`;
  };
  const crowded = load.people.filter((p) => p.weeks.some((w) => w.over));
  view.show(html`
    ${people.length > 0 && card("Who has time", html`${crowded.length > 0 && html`<p class="note">${crowded.map((p) => p.name).join(", ")} ${crowded.length === 1 ? "has" : "have"} more work than hours in the red weeks. Move a task or give it to someone with time.</p>`}
      <div class="table-wrap"><table class="proj-load"><thead><tr><th class="name">Hours planned per week</th>${load.weeks.map((w) => html`<th class="cell">${shortDate(w)}</th>`)}</tr></thead>
      <tbody>${load.people.map((p) => html`<tr><td class="name">${p.name}<span class="sub">${hrs(p.weekly_hours)} a week</span></td>${p.weeks.map(cell)}</tr>`)}</tbody></table></div>`,
    { note: "From bookings and the tasks given to each person", actions: html`${button("← Earlier", "shift", { by: -28 })}${button("Later →", "shift", { by: 28 })}` })}
    ${card("Team", table([
      ["Name", (p) => html`<b>${p.name}</b><span class="sub">${p.designation}</span>`], ["Hours a week", (p) => hrs(p.weekly_hours), "num"],
      seesMoney() && ["Costs you per hour", (p) => (p.cost_rate ? money(p.cost_rate) : html`<span class="late">Not set</span>`), "num"], seesMoney() && ["Customer pays per hour", (p) => (p.bill_rate ? money(p.bill_rate) : "–"), "num"],
      plans() && ["Login", (p) => users[p.user_id] || html`<span class="muted">None</span>`], ["", (p) => p.status !== "active" && badge("inactive", "Left")], ["", (p) => approves() && button("Change", "edit", { id: p.id }), "do"],
    ].filter(Boolean), people, { search: people.length > 8 && "Find a person", empty: empty(options.hr_installed ? "Add your employees in HR and they appear here." : "Add the people who work on projects, with what an hour of theirs costs you.", approves() && button("Add person", "add", {}, "primary"), "users") }),
    { note: options.hr_installed && "Employees come from HR. Add only outside people here.", actions: people.length > 0 && approves() && button("Add person", "add", {}, options.hr_installed ? "" : "primary") })}
    ${used.people.some((p) => p.hours) && card("How time was used", table([
      ["Name", (p) => p.name], ["Could work", (p) => hrs(p.available), "num"], ["Recorded", (p) => hrs(p.hours), "num"], ["Charged to customers", (p) => hrs(p.billable), "num"], ["Share charged", (p) => pct(p.billable_pct), "num"],
    ], used.people, { export: "Time used" }), { note: `${shortDate(used.from)} to ${shortDate(used.to)}, on projects` })}`);
  view.actions = {
    shift: ({ by }) => view.go(teamTab, { from: addDays(load.weeks[0], by) }),
    add: () => personForm(view, options),
    edit: ({ id }) => personForm(view, options, people.find((p) => p.id === id)),
  };
}

function personForm(view, options, p) {
  const fromHr = Boolean(p?.hr_employee_id);
  const rate = { name: "bill_rate", label: "Customer pays per hour (₹)", type: "number", help: "Before GST. Used when you charge by the hour." };
  const fields = fromHr ? [rate] : [
    { name: "name", label: "Name", required: true }, { name: "designation", label: "Work" }, { name: "weekly_hours", label: "Hours a week", type: "number", required: true, value: 48 },
    { name: "cost_rate", label: "Costs you per hour (₹)", type: "number", help: "Monthly pay divided by hours worked, about 208 a month." }, rate,
    { name: "user_id", label: "Login for filling in hours", type: "select", options: options.users.map((u) => [u.id, u.full_name]) },
    ...(p ? [{ name: "status", label: "Status", type: "select", required: true, options: [["active", "Working"], ["left", "Left"]] }] : [])];
  openForm({ title: p ? p.name : "Add person", note: fromHr && "Name, hours and cost come from HR.", fields, values: p || {}, onSubmit: (d) => (p ? view.put(`/people/${p.id}`, withCleared(fields, d)) : view.post("/people", d)).then(view.reload) });
}
