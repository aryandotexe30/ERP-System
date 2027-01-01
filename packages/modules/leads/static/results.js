// The dashboard: how many leads were won and lost, why, and what to do better.
import { badge, barChart, button, card, columnChart, date, empty, figures, html, openForm, rupees, table, today } from "/js/ui.js";
import { pct, plural, worth } from "./kit.js";

const SPANS = [["3", "3 months"], ["6", "6 months"], ["12", "12 months"], ["fy", "This financial year"]];
const VERDICT = { better: ["ok", "Better than the rest"], worse: ["critical", "Worse than the rest"], same: ["draft", "No clear difference"], few: ["draft", "Too few to judge"] };
const month = (iso) => new Date(`${iso}-01T00:00:00`).toLocaleDateString("en-IN", { month: "short" });
const local = (d) => d.toLocaleDateString("en-CA");

function firstDay(span) {
  const now = new Date();
  if (span === "fy") return local(new Date(now.getFullYear() - (now.getMonth() < 3 ? 1 : 0), 3, 1));
  return local(new Date(now.getFullYear(), now.getMonth() - Number(span) + 1, 1));
}

export async function resultsScreen(view, args = { span: "12" }) {
  const from = args.start || firstDay(args.span);
  const r = await view.get(`/results?start=${from}&end=${args.end || today()}`);
  const t = r.total, b = r.before;
  const bar = html`<div class="actions mb-12">${SPANS.map(([id, label]) => button(label, "span", { span: id }, args.span === id ? "primary" : ""))}${button("Choose dates", "dates", {}, args.start ? "primary" : "")}</div>`;
  view.actions = {
    span: ({ span }) => view.go(resultsScreen, { span }),
    dates: () => openForm({ title: "Which period?", submit: "Show", fields: [{ name: "start", label: "From", type: "date", required: true, value: r.start }, { name: "end", label: "To", type: "date", required: true, value: r.end }], onSubmit: (d) => view.go(resultsScreen, d) }),
    open: ({ id }) => view.navigate(`#/module/leads/leads?id=${id}`),
  };
  if (!t.closed && !r.came && !r.open) {
    view.show(html`${bar}${card("Won and lost", empty("No leads yet. Once some are won or lost, this page shows how many, why, and what to do better.", html`<a class="btn btn-primary" href="#/module/leads/find">Find leads</a>`, "search"))}`);
    return;
  }
  const rate = t.enough ? pct(t.rate) : "Too early";
  const change = t.enough && b.enough ? `${pct(b.rate)} in the same time before` : t.enough ? `Probably between ${pct(t.low)} and ${pct(t.high)}` : `${t.closed} closed, needs ${r.min_closed}`;
  const top = Math.max(1, r.path[0][1]);
  const strong = r.improve.filter((i) => i.where === "strong"), better = r.improve.filter((i) => i.where !== "strong");
  const points = (list) => html`<ul class="todo">${list.map((i) => html`<li><span class="what"><b>${i.title}</b><span class="sub">${i.evidence}</span><span>${i.do}</span>${i.worth > 0 && html`<span class="sub">Could be worth ${rupees(i.worth)}. ${i.basis}</span>`}</span>${i.where === "todo" && html`<a class="btn sm btn-primary" href="#/module/leads">Open To do</a>`}</li>`)}</ul>`;
  view.show(html`${bar}
    ${r.samples > 0 && html`<div class="note">${plural(r.samples, "lead")} here ${r.samples === 1 ? "is an example" : "are examples"} with made-up businesses, to show how this page works.</div>`}
    ${figures([["Won", t.won, worth(t.won_value)], ["Lost", t.lost, worth(t.lost_value)], ["Won out of 100", t.enough ? Math.round(t.rate * 100) : "–", t.enough ? change : `${rate}: ${change}`], ["Came in", r.came, `${r.came_open} of them still open`], ["Days to win", r.days_to_win === null ? "–" : Math.round(r.days_to_win), r.days_to_win !== null && "Half took less"],
      ["Open now", r.open, r.likely_value === null ? worth(r.open_value) : `${rupees(r.open_value)}, about ${rupees(r.likely_value)} if you win as often as before`]])}
    <div class="grid-2">
      ${card("Won each month", columnChart(r.months.map((m) => ({ label: month(m.month), value: m.won, tip: `${month(m.month)}: ${m.won} won, ${m.lost} lost` })), String))}
      ${card("Lost each month", columnChart(r.months.map((m) => ({ label: month(m.month), value: m.lost, tip: `${month(m.month)}: ${m.won} won, ${m.lost} lost` })), String))}
    </div>
    ${card("What to do better", html`${better.length ? points(better) : html`<p class="muted">${t.closed < r.min_closed ? `${plural(t.closed, "lead")} closed in this period. From ${r.min_closed} on, this compares what you did with how it ended.` : "Nothing stands out in this period."}</p>`}
      ${r.unknown.length > 0 && html`<p class="muted small">Can't be judged yet, for lack of leads to compare: ${r.unknown.join("; ")}.</p>`}`, { note: "Worked out from your own leads. A difference is shown only when it is unlikely to be luck" })}
    ${strong.length > 0 && card("What goes well", points(strong))}
    <div class="grid-2">
      ${card("How far they get", html`${barChart(r.path.map(([label, value]) => ({ label: `${label} (${pct(value / top)})`, value })), String)}<p class="muted small">Leads that came in during this period. ${r.came_open ? `${r.came_open} are still open and can go further.` : ""}</p>`)}
      ${card("Why leads were lost", r.reasons.length ? table([["Reason", (x) => x.name], ["Leads", (x) => x.leads, "num"], ["Worth", (x) => worth(x.value), "num"]], r.reasons, "") : empty("None lost in this period."))}
    </div>
    ${r.groups.map((g) => g.rows.length > 1 && card(g.label, table([["", (x) => html`<b>${x.name}</b>`], ["Won", (x) => x.won, "num"], ["Lost", (x) => x.lost, "num"], ["Won out of 100", (x) => (x.enough ? html`${Math.round(x.rate * 100)}<span class="sub">likely ${Math.round(x.low * 100)} to ${Math.round(x.high * 100)}</span>` : "–"), "num"], ["Won, worth", (x) => worth(x.won_value), "num"], ["", (x) => badge(...VERDICT[x.verdict])]], g.rows, { export: g.label })))}
    ${card("Every closed lead", table([["Lead", (x) => button(x.title, "open", { id: x.id })], ["Came from", (x) => x.source], ["Wanted", (x) => x.product], ["Worth", (x) => worth(x.value), "num"], ["Ended", (x) => badge(x.outcome)], ["Why", (x) => x.outcome === "lost" && x.reason_text], ["With", (x) => x.person], ["On", (x) => date(x.closed_on)]], r.closed, { empty: "None closed in this period.", search: "Find a lead", export: "Won and lost leads" }))}
    <p class="muted small">Won and lost are counted on the day they were decided. A lead is won when its purchase order is entered or its deal is marked as won.</p>`);
}
