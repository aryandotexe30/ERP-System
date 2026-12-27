// Purchase requests: staff ask for items, a manager decides, and the buyer orders them or asks suppliers for prices.
import { can, state } from "./api.js";
import { badge, button, card, confirmAction, date, dueNote, empty, facts, figures, html, money, openForm, qty, table } from "./ui.js";
import { inUse } from "./order_lines.js";

// The order form and screen live in views_procurement.js, which imports this file.
let screens = {};
export const setOrderScreens = (set) => { screens = set; };

const mayAsk = () => ["procurement.write", "inventory.write", "approvals.write"].some(can);
const buys = () => can("procurement.write");
const decides = () => can("approvals.write");
const asksPrices = () => buys() && can("dms.portal") && (state.bootstrap?.nav_items || []).some((n) => n.id === "portals");
const mine = (r) => r.requested_by === state.bootstrap?.user?.id;
const source = (r) => ({ mrp: "From the production plan", auto_reorder: "Low stock" })[r.source] || r.department;

function stateBadge(r) {
  if (r.status === "open") return badge("pending", "Waiting for approval");
  if (r.status === "converted") return badge("completed", "Ordered");
  if (r.status === "rejected") return r.decided_by === r.requested_by && r.decision_note === "Withdrawn" ? badge("draft", "Withdrawn") : badge("rejected", "Not approved");
  if (r.orders.length) return badge("partial", "Part ordered");
  return r.price_requests.some((p) => p.status !== "closed") ? badge("in_progress", "Getting prices") : badge("approved", "Approved, to order");
}

export async function requestsTab(view) {
  const { requisitions: rows } = await view.get("/requisitions");
  const { id: wanted } = view.query;
  const add = mayAsk() && button("Ask for items", "create", {}, "primary");
  const waiting = rows.filter((r) => r.status === "open");
  const toOrder = rows.filter((r) => r.status === "approved");
  view.show(html`
    ${rows.length > 0 && figures([["Waiting for approval", waiting.length], ["Approved, to order", toOrder.length, toOrder.length > 0 && money(toOrder.reduce((sum, r) => sum + r.items.reduce((s, i) => s + i.left * i.cost, 0), 0))], ["Ordered", rows.filter((r) => r.status === "converted").length]])}
    ${card("Purchase requests", table([
      ["Request", (r) => html`${button(r.req_no, "open", { id: r.id })}<span class="sub">${date(r.created_at)}</span>`], ["Asked by", (r) => html`${r.asked_by || "–"}<span class="sub">${source(r)}</span>`],
      ["Items", (r) => html`${r.items[0] && `${qty(r.items[0].qty)} ${r.items[0].uom} ${r.items[0].name}`}${r.items.length > 1 && html`<span class="sub">and ${r.items.length - 1} more</span>`}`],
      ["Needed by", (r) => (r.needed_by ? html`${date(r.needed_by)}${["open", "approved"].includes(r.status) && html`<span class="sub">${dueNote(r.needed_by)}</span>`}` : "–")], ["Usual cost", (r) => money(r.estimate), "num"], ["Status", stateBadge],
      ["", (r) => (r.status === "open" && decides() ? button("Approve", "approve", { id: r.id }) : r.status === "approved" && buys() && button("Make order", "order", { id: r.id })), "do"],
    ], rows, { search: "Find a request, person or item", export: "Purchase requests", empty: empty("When someone needs something bought, they ask here. A manager approves it, and it becomes an order without typing it again.", add, "truck") }), { actions: rows.length > 0 && add })}`);
  const find = (id) => rows.find((r) => r.id === id);
  view.actions = { ...requestActions(view, find), create: () => askForm(view), open: ({ id = wanted }) => view.go(requestScreen, id) };
}

async function requestScreen(view, id) {
  const r = (await view.get("/requisitions")).requisitions.find((x) => x.id === id);
  if (!r) throw new Error("Purchase request not found.");
  const args = { id };
  const toOrder = r.status === "approved" && buys();
  view.show(html`<section class="card"><div class="card-head"><div><h3>${r.req_no}${r.asked_by && ` · ${r.asked_by}`}</h3>${r.note && html`<p>${r.note}</p>`}</div><div class="actions">${button("All requests", "back")}
      ${r.status === "open" && mine(r) && button("Withdraw", "withdraw", args)}${r.status === "open" && decides() && html`${button("Reject", "reject", args)}${button("Approve", "approve", args, "primary")}`}
      ${toOrder && r.orders.length > 0 && button("Nothing more needed", "finish", args)}${toOrder && asksPrices() && html`<a class="btn sm" href="#/module/portals/prices?do=ask&request=${id}">Ask for prices</a>`}${toOrder && button("Make purchase order", "order", args, "primary")}</div></div>
    ${facts([["Status", stateBadge(r)], ["Asked on", date(r.created_at)], ["For", source(r)], ["Needed by", date(r.needed_by)], ["Usual cost", money(r.estimate)], r.decided_by_name && r.status !== "open" && [r.status === "rejected" ? "Closed by" : "Approved by", `${r.decided_by_name}, ${date(r.decided_at)}`], ["Reason", r.decision_note]].filter((f) => f && f[1]))}
    ${r.status === "open" && !decides() && html`<div class="note">A manager must approve this before it can be ordered.</div>`}
    ${table([["Item", (l) => html`${l.name}${l.note && html`<span class="sub">${l.note}</span>`}`], ["Asked for", (l) => `${qty(l.qty)} ${l.uom}`, "num"], ["Ordered", (l) => qty(l.ordered), "num"], ["Still to order", (l) => (l.left ? html`<b>${qty(l.left)}</b>` : "–"), "num"], ["Usual cost each", (l) => money(l.cost), "num"]], r.items)}</section>
    ${(r.orders.length > 0 || r.price_requests.length > 0) && card("What came of it", table([
      ["Number", (x) => (x.po_no ? button(x.po_no, "purchase", { id: x.id }) : asksPrices() ? html`<a class="btn sm" href="#/module/portals/prices?do=open&id=${x.id}">${x.rfq_no}</a>` : x.rfq_no)], ["What", (x) => (x.po_no ? html`Purchase order<span class="sub">${x.vendor_name}</span>` : "Price request")],
      ["Status", (x) => (x.po_no ? screens.poBadge(x) : badge(x.status === "awarded" ? "completed" : x.status, x.status === "awarded" ? "Supplier chosen" : x.status))],
    ], [...r.price_requests, ...r.orders]))}`);
  view.actions = { ...requestActions(view, () => r), back: () => view.go(requestsTab), purchase: ({ id: po }) => view.jump("orders", screens.orderScreen, po) };
}

const requestActions = (view, find) => {
  const send = async (id, path, data, told) => { await view.post(`/requisitions/${id}/${path}`, data); view.toast(told); await view.reload(); };
  return {
    approve: ({ id }) => send(id, "decide", { decision: "approved" }, `${find(id).req_no} approved`),
    reject: ({ id }) => openForm({
      title: `Reject ${find(id).req_no}?`, submit: "Reject", tone: "danger", fields: [{ name: "reason", label: "Reason", required: true, wide: true, help: "The person who asked sees it" }],
      onSubmit: (d) => send(id, "decide", { decision: "rejected", ...d }, `${find(id).req_no} rejected`),
    }),
    withdraw: ({ id }) => confirmAction(`Withdraw ${find(id).req_no}?`, "Nobody needs to approve it any more.", "Withdraw", () => send(id, "withdraw", {}, "Request withdrawn")),
    finish: ({ id }) => confirmAction("Nothing more needed?", "What is still to order on this request will not be bought.", "Close the request", () => send(id, "finish", {}, "Request closed")),
    order: async ({ id }) => {
      const r = find(id);
      const { vendors } = await view.get("/vendors");
      await screens.orderForm(view, vendors, {
        title: `Order for ${r.req_no}`, note: "Buying from several suppliers? Remove the lines that go to someone else. They stay on the request.", link: { requisition_id: id },
        lines: r.items.filter((i) => i.left > 0).map((i) => ({ item_id: i.item_id, qty: i.left, unit_cost: i.cost || "", tax_rate: i.tax_rate })),
      });
    },
  };
};

async function askForm(view) {
  const { items } = await view.api("/api/v1/inventory/items");
  if (!inUse(items).length) throw new Error("Add an item in Stock first.");
  openForm({
    title: "Ask for items", submit: decides() ? "Save request" : "Send for approval",
    fields: [{ name: "department", label: "For", placeholder: "Machine shop, office, a customer's job" }, { name: "needed_by", label: "Needed by", type: "date" }, { name: "note", label: "Why", wide: true, placeholder: "Stock is running out before the festival orders" },
      { name: "items", label: "Items", rows: [{ name: "item_id", label: "Item", type: "select", required: true, lead: true, options: inUse(items).map((i) => [i.id, `${i.name} (${qty(i.available)} ${i.uom} in stock)`]) }, { name: "qty", label: "Quantity", type: "number", required: true }, { name: "note", label: "Note" }] }],
    onSubmit: async (d) => {
      const r = await view.post("/requisitions", d);
      view.toast(r.status === "approved" ? `${r.req_no} saved` : `${r.req_no} sent for approval`);
      await view.go(requestScreen, r.id);
    },
  });
}
