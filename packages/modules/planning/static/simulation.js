import { badge, button, card, date, figures, html, rupees, rupeesShort, table } from "/js/ui.js";

const percent = (v) => `${Math.round(v * 100)}%`;
const DID = [["hours", "Working hours"], ["made", "Made"], ["bought", "Ordered"], ["came", "Came in"], ["sent", "Sent out"]];
const MORE = { stops: "critical", pays_later: "low", slow_supplier: "low", machine_stops: "critical", strike: "critical", power_cuts: "low", bad_batch: "low", price_rise: "low", short_delivery: "low", cancels: "critical", lost_lead: "draft" };
const list = (items) => html`<ul class="plain">${items.map((i) => html`<li>${i}</li>`)}</ul>`;

/** Cash on every day, both ways, with a mark on the day that is shown. */
function cashLines(days, old) {
  const values = [...days, ...old].map((d) => d.figures.cash).concat(0);
  const top = Math.max(...values);
  const span = top - Math.min(...values) || 1;
  const x = (i) => (i / Math.max(1, days.length - 1)) * 100;
  const y = (v) => ((top - v) / span) * 92 + 4;
  const line = (rows) => rows.map((d, i) => `${x(i).toFixed(2)},${y(d.figures.cash).toFixed(2)}`).join(" ");
  return html`<svg viewBox="0 0 100 100" preserveAspectRatio="none" width="100%" height="180" role="img" aria-label="Cash and bank day by day. Planner: from ${rupeesShort(days[0].figures.cash)} to ${rupeesShort(days[days.length - 1].figures.cash)}. Old way: to ${rupeesShort(old[old.length - 1].figures.cash)}">
      <line x1="0" x2="100" y1="${y(0)}" y2="${y(0)}" stroke="var(--danger)" stroke-width="1" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"></line>
      <polyline points="${line(old)}" fill="none" stroke="var(--muted)" stroke-width="1.5" stroke-dasharray="3 3" vector-effect="non-scaling-stroke"></polyline>
      <polyline points="${line(days)}" fill="none" stroke="var(--accent)" stroke-width="2" vector-effect="non-scaling-stroke"></polyline>
      <line data-mark x1="0" x2="0" y1="0" y2="100" stroke="var(--text)" stroke-width="1" vector-effect="non-scaling-stroke"></line></svg>
    <p class="muted small">Cash and bank. Solid line: the planner's way. Dotted: the old way, with the same customers and troubles. Dashed: nothing left in the bank.</p>`;
}

function oneDay(d, old) {
  const f = d.figures;
  const did = DID.filter(([key]) => d.did[key]);
  return html`
    ${figures([["Cash and bank", rupees(f.cash), `Old way ${rupeesShort(old.figures.cash)}`, f.cash < 0], ["Stock", rupees(f.raw + f.half + f.finished), `Old way ${rupeesShort(old.figures.raw + old.figures.half + old.figures.finished)}`],
      ["Customer orders late", f.late_orders, f.late_value ? `${rupees(f.late_value)}. Old way ${old.figures.late_orders}` : `Old way ${old.figures.late_orders}`, f.late_orders > 0], ["Customers owe you", rupees(f.owed)]])}
    <div class="grid-2"><div>
      <h4>What happened</h4>${d.events.length ? html`<ul class="plain">${d.events.map((e) => html`<li>${badge(MORE[e.kind] || "info", "Invented")} ${e.text}</li>`)}</ul>` : html`<p class="muted">Nothing unusual.</p>`}
      <h4>What the planner warned about</h4>${d.warnings.length ? html`<ul class="plain">${d.warnings.map((w) => html`<li><b>${w.title}</b>, chance ${percent(w.chance)}${w.when && `, from the week of ${date(w.when)}`}<span class="sub">${w.do}</span></li>`)}</ul>` : html`<p class="muted">No new warning.</p>`}</div>
    <div>${did.length ? did.map(([key, label]) => html`<h4>${label}</h4>${list(d.did[key])}`) : html`<h4>What was done</h4><p class="muted">Nothing. ${new Date(`${d.day}T00:00:00`).getDay() === 0 ? "It is Sunday." : ""}</p>`}</div></div>`;
}

const better = (a, b, more) => (a === b ? "" : (a > b) === more ? "Planner" : "Old way");

export async function simulationTab(view) {
  const r = await view.get("/simulation");
  const { days, totals: p, learned, score } = r.planner;
  const old = r.old.days;
  const o = r.old.totals;
  const rows = [
    ["Sent in time, by value", percent(o.on_time), percent(p.on_time), better(p.on_time, o.on_time, true)], ["What was late came after", `${o.late_days} days`, `${p.late_days} days`, better(p.late_days, o.late_days, false)],
    ["Sent out", rupees(o.sent), rupees(p.sent), better(p.sent, o.sent, true)], ["Stock, on average", rupees(o.stock), rupees(p.stock), better(p.stock, o.stock, false)],
    ["Cash at the end", rupees(o.cash_end), rupees(p.cash_end), better(p.cash_end, o.cash_end, true)], ["Lowest cash", rupees(o.cash_low), rupees(p.cash_low), better(p.cash_low, o.cash_low, true)],
    o.worth_end !== undefined && ["Cash, stock and what customers owe, less what you owe", rupees(o.worth_end), rupees(p.worth_end), better(p.worth_end, o.worth_end, true)],
    ["Days on which a material had run out", o.days_out, p.days_out, better(p.days_out, o.days_out, false)], ["Changeovers", `${o.changeovers}, ${o.lost_hours} hours`, `${p.changeovers}, ${p.lost_hours} hours`, better(p.lost_hours, o.lost_hours, false)],
    ["Rolls thrown away", percent1(o), percent1(p), better(percent1(p), percent1(o), false)], ["Overtime", `${o.overtime} hours`, `${p.overtime} hours`, better(p.overtime, o.overtime, false)],
  ].filter(Boolean);
  const troubles = days.flatMap((d, i) => d.events.map((e) => ({ ...e, day: d.day, i })));
  const m = score.materials;
  const unheeded = r.old.score.materials;
  let at = 0;
  let timer = 0;
  view.show(html`
    ${card("This company is simulated", html`<p>Nothing on these screens is a real customer, order or payment. From ${date(r.from)} to ${date(r.to)} the company was played forward day by day. Chance picked the troubles. The planner was not told about them: each morning it looked at the records, warned, ordered material and planned the machines, and it had to find out by itself what had changed.</p>
      <p class="muted">No AI was used. Every warning is calculated. Simulation number ${r.seed}: another number gives other troubles on other days.</p>`)}
    ${card("Day by day", html`<div class="actions">${button("Back", "step", { by: -1 })}${button("Play", "play", {}, "primary")}${button("Next day", "step", { by: 1 })}${button("Next trouble", "trouble")}</div>
      <label>${html`<b data-date></b>`}<input type="range" min="0" max="${days.length - 1}" value="0" data-day aria-label="Day of the simulation"></label>
      ${cashLines(days, old)}<div data-one style="margin-top:12px"></div>`)}
    ${card("The same three months, run two ways", table([["", (x) => x[0]], ["Old way", (x) => x[1], "num"], ["With the planner", (x) => x[2], "num"], ["Better", (x) => (x[3] ? badge(x[3] === "Planner" ? "ok" : "low", x[3]) : "Same")]], rows, ""), { note: "Same orders, same troubles, same luck. Old way: buy on Mondays, make on Mondays and Thursdays, by fixed levels. Both may work overtime. One simulation is partly luck, so play a few numbers before you judge" })}
    ${card("Where the planner is still weak", html`<ul class="plain"><li>It changes the machines over more often than the old way, to keep more dates with less stock.</li><li>It can't see a new trouble before it shows in the records. A customer who starts to pay late is noticed once invoices are overdue for longer than usual, so cash looks too good until then.</li><li>It notices a customer who stays away, or orders more, only after the month has ended.</li><li>It keeps little stock and makes what it can from the material that is there, so cores, cartons or film can be used up some days before the next delivery. When a supplier is suddenly slower, it learns this only from deliveries that come late, and a machine can stand still until then.</li></ul>`)}
    ${card("What the planner learned by itself", table([
      ["What changed", (x) => html`${x.event}<span class="sub">From ${date(x.began)}</span>`], ["What the planner looks at", (x) => x.belief], ["Before", (x) => x.before, "num"], ["On the last day", (x) => x.now, "num"], ["Truth", (x) => x.truth, "num"],
      ["Found out", (x) => (x.noticed ? html`${date(x.noticed)}<span class="sub">after ${Math.round((new Date(x.noticed) - new Date(x.began)) / 86400000)} days</span>` : badge("low", "Not fully yet"))],
    ], learned, ""), { note: "Found out: the day on which the planner's figure had moved clearly towards the truth. Forecasts move once a month, so a change in orders takes longest" })}
    ${card("Were the warnings right?", figures([
      ["Real cash inside the predicted range", `${score.cash.inside} of ${score.cash.tests}`, "1 to 4 weeks ahead. 8 in 10 should be. It is less when a large customer starts to pay late, because that shows only after weeks"], ["Warnings that a material runs out", `${unheeded.right} of ${unheeded.warnings} came true`, "Checked in the old way, where nobody acted on them"],
      ["Times a material ran out", `${m.ran_out}, old way ${unheeded.ran_out}`, `Without a warning in the four weeks before: ${m.surprises}, old way ${unheeded.surprises}`, m.surprises > 0]]))}
    ${card("Everything that was invented", table([["Day", (e) => button(date(e.day), "goto", { i: e.i })], ["What happened", (e) => e.text]], troubles, { export: "Simulated events" }), { note: "Choose a day to see what the planner did" })}`);

  const slider = view.root.querySelector("[data-day]");
  const show = (i) => {
    at = Math.max(0, Math.min(days.length - 1, i));
    slider.value = at;
    view.root.querySelector("[data-date]").textContent = `${date(days[at].day)}, day ${at + 1} of ${days.length}`;
    view.root.querySelector("[data-one]").innerHTML = oneDay(days[at], old[at]);
    const mark = view.root.querySelector("[data-mark]");
    ["x1", "x2"].forEach((k) => mark.setAttribute(k, (at / Math.max(1, days.length - 1)) * 100));
  };
  const stop = () => {
    clearInterval(timer);
    timer = 0;
    const b = view.root.querySelector('[data-act="play"]');
    if (b) b.textContent = "Play";
  };
  slider.oninput = () => { stop(); show(Number(slider.value)); };
  show(0);
  view.actions = {
    step: ({ by }) => { stop(); show(at + Number(by)); },
    trouble: () => { stop(); show((troubles.find((t) => t.i > at) || troubles[0] || { i: 0 }).i); },
    goto: ({ i }) => { stop(); show(Number(i)); slider.scrollIntoView({ block: "center" }); },
    play: () => {
      if (timer) { stop(); return; }
      if (at >= days.length - 1) show(0);
      view.root.querySelector('[data-act="play"]').textContent = "Pause";
      timer = setInterval(() => {
        if (!slider.isConnected || at >= days.length - 1) { stop(); return; }
        show(at + 1);
      }, 900);
    },
  };
}

function percent1(t) {
  return `${((100 * t.rejected) / (t.made + t.rejected)).toFixed(1)}%`;
}
