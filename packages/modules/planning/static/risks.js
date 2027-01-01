import { can } from "/js/api.js";
import { badge, barChart, button, card, date, empty, figures, html, openForm, qty, rupees, rupeesShort, table } from "/js/ui.js";

const percent = (v) => (v > 0 && v < 0.01 ? "Under 1%" : `${Math.round(v * 100)}%`);
const outOf = (v) => (v >= 0.995 ? "Almost certain" : v < 0.05 ? "Unlikely" : `${Math.round(v * 10) || 1} in 10`);
const toneOf = (v) => (v >= 0.5 ? "critical" : v >= 0.2 ? "low" : "draft");
const short = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short" });
const red = (text, bad) => html`<span class="${bad && "late"}">${text}</span>`;
const bullets = (items) => html`<ul>${items.map((i) => html`<li>${i}</li>`)}</ul>`;

/** The cash band: a shaded range that should hold 8 times in 10, the middle line, and the owner's limit. */
function cashChart(weeks, floor) {
  const all = weeks.flatMap((w) => [w.low, w.high]).concat(floor, 0);
  const top = Math.max(...all);
  const span = top - Math.min(...all) || 1;
  const x = (i) => ((i + 0.5) / weeks.length) * 100;
  const y = (v) => ((top - v) / span) * 92 + 4;
  const line = (key) => weeks.map((w, i) => `${x(i).toFixed(2)},${y(w[key]).toFixed(2)}`);
  return html`<svg viewBox="0 0 100 100" preserveAspectRatio="none" width="100%" height="200" role="img" aria-label="${weeks.map((w) => `${short(w.start)}: ${rupeesShort(w.middle)}, from ${rupeesShort(w.low)} to ${rupeesShort(w.high)}`).join(". ")}">
      <polygon points="${[...line("high"), ...line("low").reverse()].join(" ")}" fill="var(--accent)" fill-opacity="0.18"></polygon>
      <polyline points="${line("middle").join(" ")}" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke"></polyline>
      <line x1="0" x2="100" y1="${y(floor)}" y2="${y(floor)}" stroke="var(--danger)" stroke-width="1.5" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"></line></svg>
    <div class="columns-x" aria-hidden="true">${weeks.map((w, i) => html`<span>${i % 2 ? "" : short(w.start)}</span>`)}</div>
    <p class="muted small">Line: most likely. Shaded: 8 in 10 cases fall inside. Dashed: your limit of ${rupees(floor)}.</p>`;
}

const riskTable = (risks) => table([
  ["Risk", (r) => html`<b>${r.title}</b><span class="sub">${r.means}</span>`],
  ["Chance", (r) => html`${badge(toneOf(r.chance), outOf(r.chance))}<span class="sub">${percent(r.chance)}${r.rough && ", rough guess"}</span>`],
  ["When", (r) => (r.when ? html`Week of ${short(r.when)}` : "–")], ["Would cost", (r) => html`${r.cost ? rupees(r.cost) : "–"}<span class="sub">If: ${r.assumes}</span>`, "num"], ["What to do", (r) => r.do],
], risks, { search: "Find a risk", export: "Risks", empty: "Nothing stands out in the next 13 weeks." });

// ── AI, in words ────────────────────────────────────────────────────────
const said = ({ text, unknown }) => html`${text}${unknown.length > 0 && html` <span class="late small">Not found in your figures: ${unknown.join(", ")}</span>`}`;

function aiCard(why) {
  if (why) return card("Explain it with AI", html`<p class="muted">Every figure here is calculated from your records and needs no AI. AI can also explain how the risks hang together, answer questions and suggest what-ifs to try. ${why}</p>`);
  return card("Explain it with AI", html`<form class="fields" data-ask><label class="wide">Your question<input name="question" maxlength="500" placeholder="Leave empty for an explanation of the whole outlook"></label></form>
    <div class="actions">${button("Ask AI", "ask")}</div><div data-answer role="status"></div>`, { note: "AI reads these figures, with product and customer names. It does not calculate." });
}

async function ask(view, tried) {
  const box = view.root.querySelector("[data-answer]");
  const { question } = Object.fromEntries(new FormData(view.root.querySelector("[data-ask]")));
  box.innerHTML = html`<p class="muted">Reading your figures. This can take a minute.</p>`;
  let found;
  try {
    const { id } = await view.post("/ask", { question });
    for (let wait = 1500; box.isConnected; wait = Math.min(wait * 1.3, 8000)) {
      await new Promise((done) => setTimeout(done, wait));
      found = await view.get(`/answers/${id}`);
      if (found.status !== "running") break;
    }
  } catch (error) {
    box.innerHTML = "";
    throw error;
  }
  if (!box.isConnected) return;
  const r = found.result;
  if (found.status === "failed") { box.innerHTML = html`<p class="late">${found.error}</p>`; return; }
  tried.splice(0, tried.length, ...r.what_ifs);
  box.innerHTML = html`<p>${said(r.answer)}</p>${r.points.length > 0 && html`<h4>Why</h4>${bullets(r.points.map(said))}`}${r.first_steps.length > 0 && html`<h4>What to do first</h4>${bullets(r.first_steps.map(said))}`}
    ${r.what_ifs.length > 0 && html`<h4>What-ifs to try</h4><div class="actions">${r.what_ifs.map((w, i) => button(w.title, "try", { i }))}</div>`}<p class="muted small">Written by AI from the figures on this screen. Check before you act on it.</p>`;
}

// ── Risks and cash ──────────────────────────────────────────────────────
export async function risksTab(view) {
  const r = await view.get("/outlook");
  const tried = [];
  const lowWeek = r.weeks.reduce((a, b) => (b.low < a.low ? b : a));
  view.show(html`
    ${figures([["Cash and bank now", rupees(r.cash_now)], ["Lowest in 13 weeks", rupees(r.lowest.middle), `In a bad case ${rupees(r.lowest.low)}`, r.lowest.low < r.floor], ["Chance of falling below your limit", percent(r.below), `Your limit is ${rupees(r.floor)}`, r.below >= 0.1], ["Customers will pay in 30 days", rupees(r.received_30.middle), `${rupeesShort(r.received_30.low)} to ${rupeesShort(r.received_30.high)}, of ${rupeesShort(r.owed)} owed`]])}
    ${card("Expected cash, week by week", cashChart(r.weeks, r.floor), {
      note: `Tightest in the week of ${short(lowWeek.start)}. Counts open invoices and bills, expected sales, material, GST and running costs of ${rupees(r.running)} a month`, actions: can("manufacturing.write") && button("Set the limit", "limit"),
    })}
    ${card("Risks", riskTable(r.risks), { note: "Sorted by chance times cost, over the next 13 weeks. The same sales can be behind more than one risk, so do not add them up" })}
    ${card("What changed", r.since ? (r.changes.length ? table([["Risk", (c) => c.title], ["Then", (c) => (c.was === null ? "Not there" : percent(c.was)), "num"], ["Now", (c) => (c.chance ? percent(c.chance) : "Gone"), "num"]], r.changes, "") : html`<p class="muted">No risk is new or clearly larger.</p>`) : html`<p class="muted">Open this screen again on another day, and it lists the risks that are new, larger or gone.</p>`, { note: r.since && `Since ${date(r.since)}, the last day this was opened` })}
    ${aiCard(r.ai)}
    ${card("How customers pay", table([
      ["Customer", (b) => b.name], ["Owes you", (b) => html`${rupees(b.owed)}${b.overdue > 0 && html`<span class="sub">${rupees(b.overdue)} overdue</span>`}`, "num"], ["Agreed", (b) => `${b.terms} days`, "num"],
      ["Usually pays after", (b) => html`${red(`${Math.max(0, b.terms + b.late)} days`, b.late > 30)}<span class="sub">${b.payments < 12 ? `Only ${b.payments} payments seen` : "From the last 12 payments"}</span>`, "num"], ["Chance of over 30 days late", (b) => percent(b.very_late), "num"], ["Share of expected sales", (b) => percent(b.share), "num"],
    ], r.buyers, { export: "How customers pay", empty: "No invoices or regular orders yet." }))}
    ${card("Materials that could run out", table([
      ["Material", (s) => html`${s.name}<span class="sub">${s.supplier || "No supplier yet"}${s.only && ", your only supplier"}</span>`], ["Takes", (s) => `${qty(Math.round(s.days))} days`, "num"], ["Over a week late", (s) => (s.deliveries >= 3 ? percent(s.late) : "Too few deliveries"), "num"],
      ["Chance of running out", (s) => red(percent(s.short), s.short >= 0.2), "num"], ["First in", (s) => (s.when && s.short >= 0.05 ? `Week of ${short(s.when)}` : "–")], ["Sales waiting for it", (s) => (s.short >= 0.05 ? rupees(s.value) : "–"), "num"],
    ], r.suppliers, { export: "Material risks", empty: "Add bills of materials to see this." }), { note: "If you keep ordering at the usual levels" })}
    ${card("Stock or order, three months from now", table([
      ["Product", (s) => s.name], ["By the figures today", (s) => (s.now === "stock" ? "Keep in stock" : "Make to order")], ["Sold in", (s) => `${s.sold} of 12 months`, "num"], ["Chance that this changes", (s) => red(percent(s.chance), s.chance >= 0.2), "num"],
    ], r.switches, "At least 12 months of sales are needed to predict this."))}
    ${card("Cash in figures", table([["Week from", (w) => date(w.start)], ["Bad case", (w) => red(rupees(w.low), w.low < r.floor), "num"], ["Most likely", (w) => red(rupees(w.middle), w.middle < r.floor), "num"], ["Good case", (w) => rupees(w.high), "num"]], r.weeks, { export: "Expected cash" }), { note: "Each week on its own. The low point can come in a different week, so “Lowest in 13 weeks” at the top is lower than any week here" })}`);
  view.actions = {
    ask: () => ask(view, tried),
    try: ({ i }) => { start = tried[i].values; view.jump("whatif"); },
    limit: () => openForm({ title: "Your cash limit", note: "The least you want in cash and bank. You are warned when it could fall below.", values: { cash_floor: r.floor }, fields: [{ name: "cash_floor", label: "Limit in ₹", type: "number", required: true }], onSubmit: (data) => view.post("/settings", data).then(view.reload) }),
  };
}

// ── What if ─────────────────────────────────────────────────────────────
let start = {};
const READY = [["Everyone pays 30 days later", { late_days: 30 }], ["Sales fall by a fifth", { sales: -20 }], ["Sales grow by a third", { sales: 33 }], ["Material costs 10% more", { costs: 10 }], ["Suppliers are 3 weeks late", { wait_days: 21 }], ["Machines stand still for 2 weeks", { down_weeks: 2 }]];

/** The difference between the two figures as they are shown, so that the row adds up. */
function difference([, key], { now, then }) {
  const share = key === "below";
  const d = share ? Math.round(then[key] * 100) - Math.round(now[key] * 100) : Math.round(then[key]) - Math.round(now[key]);
  return d === 0 ? "None" : `${d > 0 ? "+" : "−"}${share ? `${Math.abs(d)} points` : rupees(Math.abs(d))}`;
}

async function situations(view) {
  const box = view.root.querySelector("[data-situations]");
  const r = await view.get("/situations");
  const list = (rows) => table([
    ["What if", (s) => html`<b>${s.title}</b><span class="sub">${s.seen}</span>${s.cash_end > r.now.cash_end && s.sales < r.now.sales && html`<span class="sub late">More cash is no gain here: you only buy less because you sell less</span>`}`],
    ["Sales you lose", (s) => html`${s.sales < r.now.sales ? red(rupeesShort(r.now.sales - s.sales), true) : "None"}<span class="sub">of ${rupeesShort(r.now.sales)}</span>`, "num"], ["Sent out late", (s) => html`${rupeesShort(s.late)}<span class="sub">expected ${rupeesShort(r.now.late)}</span>`, "num"],
    ["Lowest cash", (s) => html`${red(rupeesShort(s.lowest), s.lowest < r.floor)}<span class="sub">expected ${rupeesShort(r.now.lowest)}</span>`, "num"],
    ["Cash after 13 weeks", (s) => html`${red(rupeesShort(s.cash_end), s.cash_end < r.floor)}<span class="sub">expected ${rupeesShort(r.now.cash_end)}</span>`, "num"],
    ["Prepare", (s) => s.do],
  ], rows, "");
  box.innerHTML = r.single.length ? html`${list(r.single)}${r.pairs.length > 0 && html`<h4>Two at once</h4>${list(r.pairs)}`}<p class="muted small">${r.tried} situations were played. These hurt most: the largest loss of cash and of sales in time comes first.</p>` : html`<p class="muted">${r.tried} situations were played, and none would hurt much.</p>`;
}

export async function whatIfTab(view) {
  const { choices } = await view.get("/outlook");
  const values = start;
  start = {};
  const number = (name, label) => html`<label>${label}<input type="number" step="any" name="${name}" value="${values[name] || 0}"></label>`;
  const pick = (name, label, options, all) => html`<label>${label}<select name="${name}"><option value="">${all}</option>${options.map((o) => html`<option value="${o.id}">${o.name}</option>`)}</select></label>`;
  view.show(html`
    ${card("What if…", html`<div class="actions">${READY.map(([title], i) => button(title, "ready", { i }))}</div>`, { note: "Plays the next 13 weeks again with your change and everything else as it is. Nothing is saved." })}
    ${card("Your own", html`<form class="fields" data-what-if>
      ${number("sales", "Quantity sold, change in %")}${number("prices", "Selling prices, change in %")}${number("costs", "Material prices, change in %")}
      ${number("late_days", "Payment comes later by, days")}${pick("customer", "From", choices.customers, "Every customer")}${pick("stops", "Stops buying", choices.customers, "Nobody")}
      ${number("wait_days", "Deliveries take longer by, days")}${pick("material", "Of", choices.materials, "Every material")}${choices.orders.length > 0 && pick("order", "Cancelled order", choices.orders, "None")}
      ${number("down_weeks", "Machine stands still, weeks")}${pick("centre", "Which", choices.centres, "All of them")}</form>
      <div class="actions">${button("Work it out", "run", {}, "primary")}</div>`)}
    <div data-result role="status"></div>
    ${card("Situations nobody has asked about", html`<div data-situations role="status"><p class="muted">Thinking up situations and playing each one. This takes a few seconds.</p></div>`, { note: "Made up from your own customers, suppliers, machines and orders, and calculated without AI. They are not predictions: they show where you would be hurt most" })}`);
  situations(view).catch((error) => { const box = view.root.querySelector("[data-situations]"); if (box) box.innerHTML = html`<p class="late">${error.message}</p>`; });
  const form = view.root.querySelector("[data-what-if]");
  const box = view.root.querySelector("[data-result]");
  const run = async () => {
    box.innerHTML = html`<p class="muted">Working it out…</p>`;
    let r;
    try {
      r = await view.get(`/what-if?${new URLSearchParams(new FormData(form))}`);
    } catch (error) {
      box.innerHTML = "";
      throw error;
    }
    const lines = [["Lowest cash, most likely", "lowest", rupees, 1], ["Lowest cash, bad case", "lowest_bad", rupees, 1], ["Chance of falling below your limit", "below", percent, -1], ["Cash after 13 weeks", "cash_end", rupees, 1], ["Customers pay in 30 days", "received_30", rupees, 1], ["Sales sent out", "sales", rupees, 1], ["Sales that would go out late", "late", rupees, -1]];
    box.innerHTML = card("The next 13 weeks", html`${table([
      ["", (l) => l[0]], ["As it is", (l) => l[2](r.now[l[1]]), "num"], ["With your change", (l) => red(l[2](r.then[l[1]]), (r.then[l[1]] - r.now[l[1]]) * l[3] < 0), "num"],
      ["Difference", (l) => difference(l, r), "num"],
    ], lines, "")}${r.then.short.length > 0 && html`<h4>Material that would run out</h4>${barChart(r.then.short.slice(0, 6).map((s) => ({ label: s.name, value: s.chance, late: s.chance >= 0.2 })), percent)}`}`);
    box.scrollIntoView({ block: "nearest" });
  };
  form.onsubmit = (e) => { e.preventDefault(); run().catch((error) => view.toast(error.message, "error")); };
  view.actions = {
    run,
    ready: ({ i }) => { form.reset(); form.querySelectorAll("input").forEach((f) => { f.value = READY[i][1][f.name] || 0; }); return run(); },
  };
  if (Object.values(values).some(Number)) await run();
}

// ── How often it was right ──────────────────────────────────────────────
const holds = (s) => `${s.inside} of ${s.tests}`;

export async function recordTab(view) {
  const r = await view.get("/record");
  const c = r.collections;
  const none = "Too little history to check yet.";
  const beats = (d) => (d.miss < d.plain ? "Better than repeating the month before" : "No better than repeating the month before");
  view.show(html`
    ${figures([
      ["Sales forecast is off by", r.demand.miss === null ? "–" : percent(r.demand.miss), r.demand.miss === null ? none : `${beats(r.demand)}, which is off by ${percent(r.demand.plain)}`, r.demand.miss !== null && r.demand.miss >= r.demand.plain],
      ["Customer payments inside the range", c.tests ? holds(c) : "–", c.tests ? `The middle was off by ${percent(c.miss)}` : none], ["Deliveries inside the range", r.deliveries.tests ? holds(r.deliveries) : "–", r.deliveries.tests ? "8 in 10 are expected" : none],
      ["Stock or order, 3 months ahead", r.switches.tests ? `${r.switches.right} of ${r.switches.tests}` : "–", r.switches.tests ? `${r.switches.right > r.switches.plain ? "Better than" : "No better than"} assuming no change, which gets ${r.switches.plain} right` : none, r.switches.tests > 0 && r.switches.right <= r.switches.plain],
    ])}
    ${card("Money from customers: predicted and real", c.rows.length ? table([
      ["30 days from", (w) => date(w.start)], ["Predicted range", (w) => `${rupees(w.low)} to ${rupees(w.high)}`, "num"], ["Most likely", (w) => rupees(w.middle), "num"], ["Really came", (w) => rupees(w.real), "num"], ["", (w) => (w.real >= w.low && w.real <= w.high ? badge("ok", "Inside") : badge("low", "Outside"))],
    ], c.rows, "") : empty(none), { note: "Invoices that were open on that day" })}
    ${card("How this is checked", html`<p>The planner goes back to earlier dates, hides everything that came later, predicts, and compares with what really happened. It does this again each time you open this screen, so it learns from every new order, payment and delivery.</p><p class="muted">The cash weeks as a whole, machine limits and cancellations are not checked this way yet. They are only as good as the parts above and the bills, prices and working hours you entered.</p>`)}`);
}
