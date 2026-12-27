import { badge, button, card, facts, html, money, openForm, qty, table } from "/js/ui.js";
import { PRIORITIES, itemOptions, named, people, two } from "./shared.js";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const HAPPENS = [["notify", "Flag it as escalated"], ["raise_priority", "Raise the priority"], ["reassign", "Give it to"]];
const rule = (e, team) => `At ${e.at_pct}% of the time to ${e.clock === "respond" ? "answer" : "fix"}: ${named(HAPPENS, e.action).toLowerCase()}${e.user_id ? ` ${named(team, e.user_id)}` : ""}`;

export async function settingsTab(view) {
  const [{ settings: s, policies, warranty_terms: terms }, o] = await Promise.all([view.get("/settings"), view.get("/options")]);
  const team = people(o.agents);
  const workdays = (p) => String(p.working_days).split(",").map((d) => DAYS[d - 1].slice(0, 3)).join(", ");
  view.show(html`
    ${policies.map((p) => card(`Service promise: ${p.name}`, html`${table([["Priority", ([id]) => named(PRIORITIES, id)], ["First answer within", ([id]) => `${qty(p.targets[id][0])} h`, "num"], ["Fixed within", ([id]) => `${qty(p.targets[id][1])} h`, "num"]], PRIORITIES)}
      <p class="mt-12">${p.round_the_clock ? "Hours count day and night." : `Only opening hours count: ${p.day_start} to ${p.day_end}, ${workdays(p)}.`} ${p.holidays.length > 0 && `${p.holidays.length} holidays left out.`}</p>
      <ul class="muted small mt-8">${p.escalations.map((e) => html`<li>${rule(e, team)}</li>`)}</ul>`, { note: p.is_default ? "Used unless a contract promises something else" : "Used by contracts that name it", actions: button("Change", "policy", { id: p.id }) }))}
    <div class="actions mb-12">${button("Add another service promise", "policy")}</div>
    <div class="grid-2"><div>
    ${card("Rates and reminders", facts([["A customer pays for an hour", money(s.labour_charge_rate)], ["Visit charge", money(s.visit_charge)], ["An hour costs you", money(s.labour_cost_rate)], ["GST on service", `${s.tax_rate}%`], ["Service code (SAC)", s.sac_code], ["Contract renewal reminder", `${s.renewal_days} days before`], ["Solved tickets close after", `${s.autoclose_days} days`]]), { actions: button("Change", "rates") })}
    ${card("Usual warranty", table([["Item", (t) => two(t.item_name, t.sku)], ["Warranty", (t) => `${t.months} months`, "num"], ["", (t) => button("Change", "term", { item_id: t.item_id, months: t.months }), "do"]], terms, "None set. Set one, and units you deliver appear under Equipment with their warranty running."), { actions: button("Set a warranty", "term") })}</div>
    <div>${card("How tickets come in", html`<ul class="todo">
      ${[["Phone and walk-in", "Your staff log them.", "active", "Works now"], ["Email", "No mailbox is connected. Paste an email under Tickets to make a ticket of it.", "draft", "Not connected"], ["WhatsApp and chat", "No account is connected. Paste the message under Tickets. Replies open in WhatsApp ready to send.", "draft", "Not connected"]].map(([name, note, look, label]) => html`<li><div class="what"><b>${name}</b><div class="muted small">${note}</div></div>${badge(look, label)}</li>`)}</ul>
      <p class="muted small mt-12">To connect a mailbox, a website form or a chat service later, your IT person sends each message to <code>POST /api/v1/support/intake</code>.</p>`)}
    ${card("Your service team", html`<p>${o.technicians.length ? html`Can work on jobs: ${o.technicians.map((t) => t.name).join(", ")}.` : "Nobody can work on jobs yet."}</p><p class="muted small mt-8">Add people under Settings, Users. Give technicians the ServiceTechnician role and the helpdesk the SupportAgent role.</p>`)}</div></div>`);
  view.actions = {
    rates: () => openForm({ title: "Rates and reminders", values: s, fields: [
      { name: "labour_charge_rate", label: "A customer pays for an hour", type: "number", required: true }, { name: "visit_charge", label: "Visit charge", type: "number", required: true }, { name: "labour_cost_rate", label: "An hour costs you", type: "number", required: true, help: "Used to show which contracts pay off" },
      { name: "tax_rate", label: "GST % on service", type: "number", required: true }, { name: "sac_code", label: "Service code (SAC)", required: true }, { name: "renewal_days", label: "Remind this many days before a contract ends", type: "number", required: true }, { name: "autoclose_days", label: "Close solved tickets after how many days", type: "number", required: true }],
      onSubmit: (d) => view.put("/settings", d).then(view.reload) }),
    term: (values) => openForm({ title: "Usual warranty", values, fields: [{ name: "item_id", label: "Item", type: "select", required: true, options: itemOptions(o) }, { name: "months", label: "Months", type: "number", required: true, help: "0 for no warranty. Units already sold keep theirs." }], onSubmit: (d) => view.post("/warranty-terms", d).then(view.reload) }),
    policy: ({ id }) => policyForm(view, policies.find((p) => p.id === id), team),
  };
}

function policyForm(view, p, team) {
  const from = p || { day_start: "09:30", day_end: "18:30", working_days: "1,2,3,4,5,6", holidays: [], escalations: [], targets: { urgent: [1, 4], high: [2, 8], normal: [4, 24], low: [8, 48] } };
  const values = { name: from.name, day_start: from.day_start, day_end: from.day_end, holidays: from.holidays.join("\n"), round_the_clock: from.round_the_clock, is_default: from.is_default, escalations: from.escalations };
  for (const [id] of PRIORITIES) [values[`${id}_0`], values[`${id}_1`]] = from.targets[id];
  const open = new Set(String(from.working_days).split(","));
  openForm({
    title: p ? `Change ${p.name}` : "New service promise", values,
    fields: [{ name: "name", label: "Name", required: true, placeholder: "Gold customers" }, { name: "is_default", label: "Use for everyone without a contract promise", type: "checkbox" },
      ...PRIORITIES.flatMap(([id, label]) => [{ heading: `${label} tickets` }, { name: `${id}_0`, label: "Answer within, hours", type: "number", required: true }, { name: `${id}_1`, label: "Fixed within, hours", type: "number", required: true }]),
      { heading: "Which hours count" }, { name: "round_the_clock", label: "Count hours day and night", type: "checkbox", wide: true }, { name: "day_start", label: "Opens at", type: "time" }, { name: "day_end", label: "Closes at", type: "time" },
      ...DAYS.map((d, i) => ({ name: `day_${i + 1}`, label: `Open on ${d}`, type: "checkbox", value: open.has(String(i + 1)) })), { name: "holidays", label: "Holidays, one date per line", type: "textarea", wide: true, placeholder: "2027-01-26" },
      { name: "escalations", label: "When time runs out", initial: from.escalations, rows: [{ name: "clock", label: "Time to", type: "select", required: true, value: "resolve", options: [["respond", "Answer"], ["resolve", "Fix"]] }, { name: "at_pct", label: "At % of it", type: "number", required: true, value: 100 }, { name: "action", label: "Then", type: "select", required: true, value: "notify", options: HAPPENS }, { name: "user_id", label: "Person", type: "select", options: team, blank: "Nobody" }] }],
    onSubmit: async (d) => {
      const body = { ...d, targets: Object.fromEntries(PRIORITIES.map(([id]) => [id, [d[`${id}_0`], d[`${id}_1`]]])), working_days: DAYS.map((_, i) => i + 1).filter((n) => d[`day_${n}`]) };
      await (p ? view.put(`/policies/${p.id}`, body) : view.post("/policies", body));
      view.reload();
    },
  });
}
