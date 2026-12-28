import { can } from "/js/api.js";
import { badge, button, card, date, empty, figures, html, openForm, qty, rupees, table } from "/js/ui.js";

const MFG = "/api/v1/manufacturing";
const short = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
const whole = (v) => qty(Math.round(v));
const amount = (v) => (v >= 20 ? whole(v) : qty(Math.round(v * 100) / 100));
const time = (minutes) => (minutes < 60 ? `${Math.round(minutes)} min` : Math.round(minutes / 6) === 10 ? "1 hour" : `${qty(Math.round(minutes / 6) / 10)} hours`);
const span = (r) => (r.start === r.end ? short(r.start) : `${short(r.start)} to ${short(r.end)}`);
const late = (text, bad) => html`<span class="${bad && "late"}">${text}</span>`;
const lateness = (p) => (p.late ? html`${late(`${p.late} ${p.late === 1 ? "order" : "orders"}`, true)}<span class="sub">${qty(Math.round(p.late_days * 10) / 10)} days on average</span>` : "None");
const changes = (n) => `${n} ${n === 1 ? "changeover" : "changeovers"}`;
const several = (list, n = 3) => `${list.slice(0, n).join(", ")}${list.length > n ? ` and ${list.length - n} more` : ""}`;

const machine = (m, may) => card(m.name, table([
  ["When", (r) => html`${span(r)}${m.machines > 1 && html`<span class="sub">Machine ${r.machine}</span>`}`],
  ["Make", (r) => html`<b>${r.name}</b><span class="sub">${[r.step, r.family, r.number].filter(Boolean).join(", ")}</span>`],
  ["Quantity to start", (r) => `${whole(r.qty)} ${r.uom}`, "num"], ["Changeover before", (r) => (r.change ? time(r.change) : "None"), "num"], ["Work", (r) => time(r.minutes), "num"],
  ["For", (r) => several(r.for)], ["Needed", (r) => html`${r.needed ? date(r.needed) : "–"}${r.waits && html`<span class="sub">Waits for ${r.waits}</span>`}${r.first && html`<span class="sub">${r.first}</span>`}`],
  ["", (r, i) => may && !r.number && button("Create work order", "make", { centre: m.id, i: m.runs.indexOf(r) }), "do"],
], m.runs, { export: `${m.name} order of work` }), { note: `${changes(m.changeovers)}, ${time(m.minutes)}. Work fills ${Math.round(m.full * 100)}% of the next four weeks` });

export async function productionTab(view) {
  const r = await view.get("/production");
  const may = can("manufacturing.write");
  const [best, dates] = r.plans;
  const tight = r.orders.filter((o) => o.rest > 0);
  const waste = card("What is thrown away", table([
    ["Product", (w) => html`${w.name}<span class="sub">${w.runs} work orders in a year</span>`], ["Rejected", (w) => html`${amount(w.rejected)} ${w.uom}<span class="sub">${qty(Math.round(w.rate * 1000) / 10)}%</span>`, "num"],
    ["To get 1,000 good ones, start", (w) => (w.used ? whole(Math.ceil(w.start)) : "Too few work orders"), "num"], ["Material against the recipe", (w) => (Math.abs(w.material - 1) < 0.005 ? "As planned" : late(`${w.material > 1 ? "+" : "−"}${qty(Math.abs(Math.round((w.material - 1) * 1000) / 10))}%`, w.material > 1)), "num"], ["Cost in a year", (w) => rupees(w.cost), "num"],
  ], r.waste, { export: "Waste", empty: "No rejects recorded in the last year." }), { note: "Already counted in what to make and what to buy" });
  if (!best) {
    view.show(html`${card("Production order", empty(r.problem || "Nothing needs to be made in the next four weeks."), { actions: button("Changeover times", "setup") })}${waste}`);
  } else {
    const saved = dates.minutes - best.minutes;
    view.show(html`
      ${figures([
        ["Changeovers", best.changeovers, `${time(best.minutes)} of machine time`], ["Saved against going by date", saved > 0 ? time(saved) : "None", saved > 0 ? `${dates.changeovers - best.changeovers} fewer changeovers` : "Going by date changes over no more often"],
        ["Late customer orders", best.late, best.late ? `${rupees(tight.reduce((sum, o) => sum + o.rest_value, 0))} can't be ready in time` : "Every promised date is kept", best.late > 0], ["Made early, at most", rupees(best.early), best.early > dates.early ? `${rupees(best.early - dates.early)} more than going by date` : "No more than going by date"],
      ])}
      ${tight.length > 0 && card("Orders that can't all be ready in time", table([
        ["Order", (o) => html`${o.order}<span class="sub">${o.customer}</span>`], ["Product", (o) => o.product], ["Wanted", (o) => html`${whole(o.qty)}<span class="sub">by ${short(o.due)}</span>`, "num"], ["Ready by then", (o) => whole(o.in_time), "num"],
        ["The rest", (o) => html`${late(whole(o.rest), true)}<span class="sub">ready ${short(o.ready)}</span>`, "num"], ["Why", (o) => (o.why ? `Waits for ${o.why}` : `${o.centre} is full. ${time(o.hours * 60)} more would do it`)],
        ["If they won't wait", (o) => html`Say no to ${whole(o.rest)}, worth ${rupees(o.rest_value)}<span class="sub">${o.leave.length ? `Then don't buy: ${o.leave.map((m) => `${amount(m.qty)} ${m.uom} ${m.name}`).join(", ")}` : "No material has to be bought for it"}</span>`],
        ["Earns per machine hour", (o) => (o.per_hour === null ? "–" : rupees(o.per_hour)), "num"],
      ], tight, { export: "Orders at risk" }), { note: "Ask the customer now. When you must choose between orders, the one that earns more per machine hour is worth more" })}
      ${r.machines.map((m) => machine(m, may))}
      ${card("Plans compared", table([["Plan", (p) => html`<b>${p.name}</b>`], ["Changeovers", (p) => html`${p.changeovers}<span class="sub">${time(p.minutes)}, ${rupees(p.minutes_cost)}</span>`, "num"], ["Late for customers", lateness, "num"], ["Made early, at most", (p) => rupees(p.early), "num"], ["Total cost", (p) => rupees(p.cost), "num"]], r.plans, ""), {
        actions: button("Changeover times", "setup"), note: "Kept promises come first, then the lowest cost: machine time, interest at 12% a year on goods made early, and sales at risk while stock is low",
      })}
      ${r.buy.length > 0 && card("Material to order today for this plan", table([["Material", (m) => m.name], ["Quantity", (m) => `${amount(m.qty)} ${m.uom}`, "num"]], r.buy, "", { export: "Material to order" }), { note: "What the next four weeks still lack, if it comes in its usual time. Materials also counts later orders and a month's sales" })}
      ${waste}`);
  }
  view.actions = {
    make: ({ centre, i }) => {
      const run = r.machines.find((m) => m.id === centre).runs[i];
      openForm({
        title: `Work order for ${run.name}`, note: "Saved as a draft. Release it under Manufacturing when you want to start.", submit: "Create work order", values: { qty: Math.ceil(run.qty), planned_start: run.start, due_date: run.end },
        fields: [{ name: "qty", label: `Quantity, ${run.uom}`, type: "number", required: true }, { name: "planned_start", label: "Start", type: "date", required: true }, { name: "due_date", label: "Finished", type: "date", required: true }],
        onSubmit: async (data) => { const made = await view.api(`${MFG}/work-orders`, { method: "POST", body: JSON.stringify({ ...data, item_id: run.item }) }); view.toast(`${made.wo_no} created`); view.reload(); },
      });
    },
    setup: () => view.go(setupScreen),
  };
}

// ── Families and changeover times ───────────────────────────────────────
async function setupScreen(view) {
  const { families, changeovers, centres } = (await view.get("/production")).setup;
  const may = can("manufacturing.write");
  const known = [...new Set(families.map((f) => f.family).filter(Boolean))].sort();
  view.show(html`
    ${card("Changeover times", table([["Machine", (c) => c.centre_name], ["From", (c) => c.from], ["To", (c) => c.to], ["Takes", (c) => time(c.minutes), "num"]], changeovers, "None yet. Give products a family first, then set the time between two families. Until then the usual setup time is used."), {
      note: "Machine time lost between two families", actions: html`${button("Back", "back")}${may && known.length > 1 && button("Set a time", "change", {}, "primary")}`,
    })}
    ${card("Product families", table([["Product", (f) => f.name], ["Family", (f) => f.family || html`<span class="muted">None</span>`], ["", (f) => may && button("Change", "family", { id: f.item_id }), "do"]], families, "Add recipes with work steps under Manufacturing first."), { note: "Products of one family run after each other without a changeover" })}`);
  const pick = (name, label) => ({ name, label, type: "select", required: true, options: known.map((f) => [f, f]) });
  const send = (path, body) => view.api(MFG + path, { method: "POST", body: JSON.stringify(body) }).then(view.reload);
  view.actions = {
    back: () => view.go(productionTab),
    family: ({ id }) => {
      const f = families.find((x) => x.item_id === id);
      openForm({ title: f.name, values: { family: f.family }, fields: [{ name: "family", label: "Family", help: "For example the colour or the glue. Leave empty for none" }], onSubmit: (data) => send("/families", { ...data, item_id: id }) });
    },
    change: () => openForm({
      title: "Changeover time", note: "Machine time lost between two families. Enter the way back separately, because it can take longer.",
      fields: [{ name: "work_center_id", label: "Machine", type: "select", required: true, options: centres.map((c) => [c.id, c.name]) }, pick("from_family", "From family"), pick("to_family", "To family"), { name: "minutes", label: "Minutes", type: "number", required: true }],
      onSubmit: (data) => send("/changeovers", data),
    }),
  };
}
