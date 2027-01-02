import { badge, bindPeriod, button, can, card, date, empty, figures, html, money, openForm, periodBar, query, rupees, table } from "./kit.js";

const now = new Date();
const thisYear = now.getFullYear() - (now.getMonth() < 3 ? 1 : 0);
const chosen = { year: String(thisYear) };
const STATE = { good: ["matched", "On plan"], fast: ["partial", "Ahead of plan"], over: ["overdue", "Over budget"], behind: ["partial", "Behind plan"] };
const label = (y) => `${y}-${String(Number(y) + 1).slice(2)}`;

export async function budgetsTab(view) {
  const [b, c] = await Promise.all([view.get(`/budgets/${chosen.year}`), view.get(`/cost-centres${query()}`)]);
  const write = can("finance.write");
  const costs = b.rows.filter((r) => !r.income && !r.centre_id);
  const sum = (key) => costs.reduce((s, r) => s + r[key], 0);
  view.show(html`
    ${costs.length > 0 && figures([["Cost budget for the year", rupees(sum("budget"))], ["Spent so far", rupees(sum("actual")), sum("actual") > sum("plan") ? "More than planned by now" : "Within the plan", sum("actual") > sum("plan")], ["Planned by now", rupees(sum("plan"))], ["Left to spend", rupees(sum("left"))]])}
    ${card(`Budget for ${label(b.year)}`, table([
      ["Account", (r) => html`<div><b>${r.name}</b><span class="sub">${r.centre || "Whole business"}</span></div>`], ["Budget for the year", (r) => money(r.budget), "num"], ["Planned by now", (r) => money(r.plan), "num"], ["In your books", (r) => money(r.actual), "num"], ["Left", (r) => html`<span class="${r.left < 0 && !r.income && "late"}">${money(r.left)}</span>`, "num"], ["Used", (r) => `${r.used}%`, "num"],
      ["", (r) => badge(...STATE[r.state])], ["", (r) => write && button("Change", "budget", { code: r.code, centre: r.centre_id }), "do"],
    ], b.rows, { search: "Find an account", export: `Budget ${label(b.year)}`, empty: empty("Set what you plan to spend and earn in the year. The app compares it with your books, by days.", write && button("Set a budget", "budget", {}, "primary"), "report") }),
      { note: b.on < b.end ? `Up to ${date(b.on)}. The plan by now is the share of the year that has passed` : "The whole year", actions: html`${[thisYear, thisYear - 1, thisYear + 1].filter((y) => String(y) !== b.year).map((y) => button(label(y), "year", { year: y }))}${write && b.rows.length > 0 && button("Set a budget", "budget", {}, "primary")}` })}
    ${periodBar()}
    ${card("Income and costs by cost centre", table([["Cost centre", (r) => (r.id ? html`<b>${r.name}</b>` : r.name)], ["Income", (r) => money(r.income), "num"], ["Costs", (r) => money(r.costs), "num"], ["Result", (r) => html`<span class="${r.result < 0 && "late"}">${money(r.result)}</span>`, "num"]],
      c.rows.length ? [...c.rows, { id: "total", name: "All, as in the profit and loss", income: c.income, costs: c.costs, result: c.result }] : [], { export: "Cost centres", empty: "Nothing in this period." }),
      { note: "A cost centre is a part of the business you want to follow, such as a branch, a machine shop or a vehicle. Projects are here too. Choose it on an expense or a bill", actions: write && button("Add cost centre", "centre") })}`);
  bindPeriod(view);
  view.actions = {
    year: ({ year }) => { chosen.year = String(year); view.reload(); },
    centre: () => openForm({ title: "Add a cost centre", fields: [{ name: "name", label: "Name", required: true, placeholder: "Pune branch" }, { name: "code", label: "Short code", placeholder: "PUNE" }], onSubmit: (d) => view.post("/cost-centres", d).then(view.reload) }),
    budget: async ({ code, centre }) => {
      const { accounts } = await view.api("/api/v1/finance/accounts");
      const old = code && b.rows.find((r) => r.code === code && r.centre_id === (centre || ""));
      const options = accounts.filter((a) => ["expense", "cogs", "revenue"].includes(a.account_type)).map((a) => [a.code, `${a.name}${a.account_type === "revenue" ? " (income)" : ""}`]);
      openForm({
        title: old ? `Budget: ${old.name}` : `Set a budget for ${label(b.year)}`, submit: "Save budget",
        fields: [!old && { name: "account_code", label: "Account", type: "select", required: true, options }, !old && { name: "cost_center_id", label: "Cost centre", type: "select", blank: "Whole business", options: b.centres.map((x) => [x.id, x.name]) }, { name: "amount", label: "For the whole year ₹", type: "number", required: true, value: old ? old.budget : "", help: old ? "Zero takes the budget away" : "" }].filter(Boolean),
        onSubmit: (d) => view.post("/budgets", { ...(old ? { account_code: old.code, cost_center_id: old.centre_id } : {}), ...d, year: b.year }).then(view.reload),
      });
    },
  };
}
