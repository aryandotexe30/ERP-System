// Billing counter. A bill is saved in this browser first and then sent, so billing carries on when the connection drops.
import { api, can, state, toast } from "./api.js";
import { priceFor, priceList, stores } from "./order_lines.js";
import { returnForm } from "./views_sales.js";
import { button, card, dateTime, empty, facts, html, icon, money, openForm, openSheet, printLink, qty, screens, sentence, table } from "./ui.js";

const QUEUE_KEY = "erp_offline_pos_queue";
const SHELF_KEY = "erp_counter_shelf_2";
const STORE_KEY = "erp_counter_store";
const TILL_KEY = "erp_counter_till"; // the open till that this device bills into
const MODES = [["upi", "UPI"], ["cash", "Cash"], ["card", "Card"], ["credit", "On credit"]];

const load = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch { return fallback; } };
const queue = () => load(QUEUE_KEY, []);
const round = (n) => Math.round((n + Number.EPSILON) * 100) / 100;

function saveQueue(list) {
  localStorage.setItem(QUEUE_KEY, JSON.stringify(list));
  showQueue();
}

/** The count of unsent bills in the top bar. */
export function showQueue() {
  const pill = document.getElementById("offline-queue-pill");
  const n = queue().length;
  pill.classList.toggle("hidden", !n || !can("sales.write"));
  pill.innerHTML = html`${icon("clock")}${n} ${n === 1 ? "bill" : "bills"} not sent`;
  pill.onclick = () => { location.hash = "#/pos"; };
}

/** Send saved bills one at a time, so one refused bill does not hold up the rest. Bills already received are skipped by the server. */
async function sendQueue(warehouseId) {
  let sent = 0;
  for (const bill of queue()) {
    let error = "";
    try {
      const { error: _old, ...order } = bill;
      await api("/api/v1/pos/sync-batch", { method: "POST", body: JSON.stringify({ warehouse_id: warehouseId, orders: [order] }) });
    } catch (err) {
      if (err.status === 0) return { sent, offline: true };
      error = err.message;
    }
    saveQueue(error ? queue().map((b) => (b.client_txn_id === bill.client_txn_id ? { ...b, error } : b)) : queue().filter((b) => b.client_txn_id !== bill.client_txn_id));
    if (!error) sent += 1;
  }
  return { sent, offline: false };
}

function totals(items) {
  let net = 0;
  let tax = 0;
  for (const l of items) {
    const base = round(l.qty * l.unit_price);
    net += base;
    tax += round((base * l.tax_rate) / 100);
  }
  return { net: round(net), tax: round(tax), total: round(net + tax) };
}

function receipt(title, when, items, mode, t = totals(items)) {
  const { company } = state.bootstrap;
  openSheet(html`<header><div><h2>${company.name}</h2><div>${company.tax_id && `GSTIN ${company.tax_id}`}</div></div><div class="num"><b>${title}</b><div>${when}</div></div></header>
    <table class="mt-12"><thead><tr><th>Item</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">Amount</th></tr></thead><tbody>${items.map((l) => html`<tr><td>${l.name}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.unit_price)}</td><td class="num">${money(l.qty * l.unit_price)}</td></tr>`)}</tbody></table>
    <table class="sums"><tbody><tr><td>GST</td><td class="num">${money(t.tax)}</td></tr><tr class="total"><td>Total</td><td class="num">${money(t.total)}</td></tr><tr><td>Paid by</td><td class="num">${MODES.find(([id]) => id === mode)?.[1] || sentence(mode)}</td></tr></tbody></table><p class="mt-16">Thank you. Please come again.</p>`);
}

// ── Cash in the till ────────────────────────────────────────────────────
const taken = (shift, mode) => Number(shift.taken?.[mode] || 0);
const difference = (n) => (n === 0 ? "Matches" : html`<b class="${n < 0 && "late"}">${money(Math.abs(n))} ${n < 0 ? "short" : "extra"}</b>`);

function tillCard(till, shifts, offline) {
  if (!can("sales.write") || (offline && !till)) return "";
  if (!till) {
    return card("Cash in the till", html`<p class="muted">Enter the cash you start with, and TarasAI tells you what should be there at closing time.</p>`, {
      actions: html`${shifts.filter((s) => s.status === "open").map((s) => button(`Carry on with ${s.terminal_id}`, "useTill", { id: s.id }))}${button("Open the till", "openTill", {}, "primary")}`,
    });
  }
  if (offline) return "";
  const other = Object.entries(till.taken).filter(([mode]) => mode !== "cash").reduce((sum, [, n]) => sum + n, 0);
  return card(till.terminal_id, facts([["Opened", `${dateTime(till.opened_at)}${till.cashier_name ? `, ${till.cashier_name}` : ""}`], ["Started with", money(till.opening_cash)], ["Bills", till.bills || "None yet"], ["Cash sales", money(taken(till, "cash"))], ["UPI and card", money(other)], ["Should be in the till", html`<b>${money(till.expected_cash)}</b>`]]),
    { actions: button("Count and close", "closeTill") });
}

const tillHistory = (shifts) => {
  const closed = shifts.filter((s) => s.status === "closed");
  return closed.length > 0 && card("Till history", table([
    ["Till", (s) => html`<b>${s.terminal_id}</b><span class="sub">${s.cashier_name}</span>`], ["Closed", (s) => dateTime(s.closed_at)], ["Started with", (s) => money(s.opening_cash), "num"], ["Cash sales", (s) => money(taken(s, "cash")), "num"], ["Taken out", (s) => money(s.paid_out), "num"],
    ["Expected", (s) => money(s.expected_cash), "num"], ["Counted", (s) => money(s.closing_cash), "num"], ["Difference", (s) => html`${difference(Number(s.variance_cash))}${s.note && html`<span class="sub">${s.note}</span>`}`, "num"],
  ], closed, { export: "Till history" }));
};

function openTillForm(view, shifts) {
  const last = shifts.find((s) => s.status === "closed");
  openForm({
    title: "Open the till", submit: "Open the till", note: "Count the cash in the drawer before the first bill.",
    fields: [{ name: "terminal_id", label: "Till name", required: true, value: last?.terminal_id || "Counter 1" }, { name: "opening_cash", label: "Cash in the drawer ₹", type: "number", required: true, value: last ? Number(last.closing_cash) : "", help: last ? `${last.terminal_id} was closed with ${money(last.closing_cash)}` : "Enter 0 if it is empty" }],
    onSubmit: async (d) => {
      const shift = await view.post("/pos/shifts/open", { ...d, opening_cash: Number(d.opening_cash) });
      localStorage.setItem(TILL_KEY, JSON.stringify({ id: shift.id }));
      view.toast(`${shift.terminal_id} is open`);
      view.reload();
    },
  });
}

function closeTillForm(view, till) {
  const gap = (d) => round(Number(d.counted_cash) - (Number(till.expected_cash) - Number(d.paid_out || 0)));
  openForm({
    title: `Close ${till.terminal_id}`, submit: "Close the till", note: `Started with ${money(till.opening_cash)} and took ${money(taken(till, "cash"))} in cash.`,
    fields: [{ name: "counted_cash", label: "Cash you counted ₹", type: "number", required: true }, { name: "paid_out", label: "Cash taken out ₹", type: "number", help: "Refunds, expenses or money put in the bank. Record these in Accounts too." }, { name: "note", label: "Note", wide: true, placeholder: "Why it is short or extra, or what was taken out" }],
    live: (d) => html`Should be there <b>${money(round(Number(till.expected_cash) - Number(d.paid_out || 0)))}</b>${d.counted_cash !== undefined && html`<span class="sub">${difference(gap(d))}</span>`}`,
    onSubmit: async (d) => {
      const shift = await view.post(`/pos/shifts/${till.id}/close`, { ...d, counted_cash: Number(d.counted_cash), paid_out: Number(d.paid_out || 0) });
      localStorage.removeItem(TILL_KEY);
      const n = Number(shift.variance_cash);
      view.toast(n === 0 ? "Till closed. The cash matches." : `Till closed. ${money(Math.abs(n))} ${n < 0 ? "short" : "extra"}.`, n < 0 ? "error" : "");
      view.reload();
    },
  });
}

const cart = new Map(); // item id → quantity, kept while the page is open

async function counter(view) {
  let shelf;
  let offline = false;
  try {
    // The counter sells from one shop, so it shows only the stock that is there.
    const shops = stores((await view.get("/inventory/warehouses")).warehouses);
    if (!shops.length) throw new Error("Add a warehouse in Stock first.");
    const shop = shops.find((w) => w.id === localStorage.getItem(STORE_KEY)) || shops[0];
    const [{ items }, { customers }, prices] = await Promise.all([view.get(`/inventory/items?warehouse_id=${encodeURIComponent(shop.id)}`), view.get("/sales/customers"), priceList(view)]);
    shelf = {
      warehouse: shop.id, shops: shops.map((w) => [w.id, w.name]),
      customers: customers.filter((c) => Number(c.is_active)).map((c) => ({ id: c.id, name: c.name, price_tier: c.price_tier })),
      prices: [...prices],
      items: items.filter((i) => Number(i.selling_price) > 0 && Number(i.is_active) && Number(i.can_be_sold)).map((i) => ({ id: i.id, name: i.name, sku: i.sku, barcode: i.barcode, uom: i.uom, selling_price: Number(i.selling_price), tax_rate: Number(i.tax_rate), available: i.available })),
    };
    localStorage.setItem(SHELF_KEY, JSON.stringify(shelf));
  } catch (err) {
    shelf = load(SHELF_KEY, null);
    if (err.status !== 0 || !shelf) throw err;
    offline = true;
  }
  const [past, tills] = offline ? [null, null] : await Promise.all([view.maybe("/pos/orders"), view.maybe("/pos/shifts")]);
  let till = load(TILL_KEY, null);
  if (tills && till) {
    till = tills.shifts.find((s) => s.id === till.id && s.status === "open") || null;
    if (!till) localStorage.removeItem(TILL_KEY);
  }
  const waiting = queue();
  // A bill sent by another program may carry only item ids
  const sold = (o) => JSON.parse(o.items_json).map((i) => ({ ...i, name: i.name || shelf.items.find((x) => x.id === i.item_id)?.name || "Item" }));
  view.show(html`
    ${offline && html`<div class="note">The server can't be reached. You can keep billing. Bills are saved on this device and sent when the connection is back.</div>`}
    ${waiting.length > 0 && html`<div class="card"><div class="card-head"><div><h3>${waiting.length} ${waiting.length === 1 ? "bill" : "bills"} not sent yet</h3><p>Saved on this device</p></div>${button("Send now", "send", {}, "primary")}</div>
      ${table([["Bill", (b) => b.items.map((i) => `${qty(i.qty)} ${i.name}`).join(", ")], ["Total", (b) => money(totals(b.items).total), "num"], ["Why", (b) => (b.error ? html`<span class="late">${b.error}</span>` : "Waiting for the connection")], ["", (b) => b.error && button("Discard", "discard", { id: b.client_txn_id }), "do"]], waiting)}</div>`}
    ${tillCard(till, tills?.shifts || [], offline)}
    <div class="counter">
      <section class="card">${shelf.shops?.length > 1 && !offline && html`<label>Selling from<select id="shop">${shelf.shops.map(([id, name]) => html`<option value="${id}" ${id === shelf.warehouse && "selected"}>${name}</option>`)}</select></label>`}${shelf.items.length ? html`<label class="search" style="max-width:none">${icon("search")}<span class="sr-only">Find or scan an item</span><input id="scan" type="search" placeholder="Scan a barcode or type a name" autocomplete="off"></label><div class="shelf"></div>`
        : empty("Items with a selling price show up here.", html`<a class="btn" href="#/inventory/items?do=create">Add an item</a>`, "boxes")}</section>
      <section class="card bill" aria-label="Current bill"></section>
    </div>
    ${past?.orders.length > 0 && card("Recent bills", table([["Receipt", (o) => button(o.receipt_no, "receipt", { id: o.id })], ["When", (o) => dateTime(o.synced_at)], ["Items", (o) => sold(o).map((i) => `${qty(i.qty)} ${i.name}`).join(", ")], ["Total", (o) => money(o.grand_total), "num"],
      ["", (o) => html`${o.invoice_id && printLink("invoice", o.invoice_id, "GST invoice")} ${can("sales.write") && o.invoice_id && button("Return", "giveBack", { id: o.id })}`, "do"]], past.orders.slice(0, 10)))}
    ${tillHistory(tills?.shifts || [])}`);

  const shelfBox = view.root.querySelector(".shelf");
  const billBox = view.root.querySelector(".bill");
  const scan = view.root.querySelector("#scan");
  const byId = new Map(shelf.items.map((i) => [i.id, i]));
  const prices = new Map(shelf.prices || []);
  const priceOf = (item, n) => priceFor(item, n, shelf.customers.find((c) => c.id === customer)?.price_tier, prices);
  let mode = "upi";
  let customer = "";

  const drawShelf = () => {
    const wanted = scan.value.trim().toLowerCase();
    const list = shelf.items.filter((i) => `${i.name} ${i.sku} ${i.barcode}`.toLowerCase().includes(wanted));
    shelfBox.innerHTML = html`${list.map((i) => html`<button type="button" class="product" data-add-item="${i.id}" ${i.available <= 0 && "disabled"}><b>${i.name}</b><span><span class="price">${money(priceOf(i, 1))}</span><span class="sub">${i.available > 0 ? `${qty(i.available)} ${i.uom} left` : "Out of stock"}</span></span></button>`)}${!list.length && html`<p class="muted">Nothing matches.</p>`}`;
  };
  const lines = () => [...cart].filter(([id]) => byId.has(id)).map(([id, n]) => ({ item_id: id, name: byId.get(id).name, qty: n, unit_price: priceOf(byId.get(id), n), tax_rate: byId.get(id).tax_rate }));
  const drawBill = () => {
    const items = lines();
    const t = totals(items);
    billBox.innerHTML = html`<div class="card-head"><h3>Bill</h3>${items.length > 0 && html`<button type="button" class="link" data-clear>Clear</button>`}</div>
      ${items.length ? items.map((l) => html`<div class="bill-line"><span>${l.name}<span class="sub">${money(l.unit_price)} + ${qty(l.tax_rate)}% GST</span></span>
        <span class="stepper"><button type="button" data-step="-1" data-id="${l.item_id}" aria-label="One less ${l.name}">−</button><input type="number" min="0" step="any" inputmode="decimal" data-qty="${l.item_id}" value="${l.qty}" aria-label="Quantity of ${l.name}"><button type="button" data-step="1" data-id="${l.item_id}" aria-label="One more ${l.name}">+</button></span>
        <span class="num">${money(l.qty * l.unit_price)}</span></div>`) : html`<p class="muted">Tap an item to add it.</p>`}
      ${items.length > 0 && html`<table class="statement mt-12"><tbody><tr><td>GST</td><td class="num">${money(t.tax)}</td></tr><tr class="total"><td>Total</td><td class="num">${money(t.total)}</td></tr></tbody></table>
        <fieldset class="pay-modes"><legend class="sr-only">How are they paying?</legend>${MODES.map(([id, label]) => html`<label><input type="radio" name="mode" value="${id}" ${id === mode && "checked"}>${label}</label>`)}</fieldset>
        <label>Customer<select data-customer><option value="">Walk-in customer</option>${shelf.customers.map((c) => html`<option value="${c.id}" ${c.id === customer && "selected"}>${c.name}</option>`)}</select></label>
        <button type="button" class="btn btn-primary big" data-act="charge">Take ${money(t.total)}</button>`}`;
  };
  const put = (id, n) => {
    const { available, uom } = byId.get(id);
    if (n > available) toast(`Only ${qty(available)} ${uom} left`, "error");
    const next = Math.min(n, available);
    if (next > 0) cart.set(id, next); else cart.delete(id);
    drawBill();
  };
  const shopPicker = view.root.querySelector("#shop");
  if (shopPicker) shopPicker.onchange = () => { localStorage.setItem(STORE_KEY, shopPicker.value); cart.clear(); view.reload(); };
  if (scan) {
    drawShelf();
    scan.oninput = drawShelf;
    // A barcode scanner types the code and presses Enter.
    scan.onkeydown = (e) => {
      if (e.key !== "Enter" || !scan.value.trim()) return;
      const code = scan.value.trim().toLowerCase();
      const hit = shelf.items.find((i) => i.barcode.toLowerCase() === code || i.sku.toLowerCase() === code);
      const id = hit?.id || (shelfBox.querySelectorAll("[data-add-item]").length === 1 && shelfBox.querySelector("[data-add-item]").dataset.addItem);
      if (!id) return;
      put(id, (cart.get(id) || 0) + 1);
      scan.value = "";
      drawShelf();
    };
    shelfBox.onclick = (e) => {
      const el = e.target.closest("[data-add-item]");
      if (el) put(el.dataset.addItem, (cart.get(el.dataset.addItem) || 0) + 1);
    };
  }
  billBox.onclick = (e) => {
    const step = e.target.closest("[data-step]");
    if (step) put(step.dataset.id, (cart.get(step.dataset.id) || 0) + Number(step.dataset.step));
    if (e.target.closest("[data-clear]")) { cart.clear(); drawBill(); }
  };
  billBox.onchange = (e) => {
    if (e.target.dataset.qty) put(e.target.dataset.qty, Number(e.target.value) || 0);
    if (e.target.name === "mode") mode = e.target.value;
    if ("customer" in e.target.dataset) { customer = e.target.value; drawShelf(); drawBill(); }
  };
  drawBill();

  view.actions = {
    charge: async () => {
      const items = lines();
      const named = shelf.customers.find((c) => c.id === customer);
      if (mode === "credit" && !named) throw new Error("Choose the customer who will pay later.");
      const bill = { client_txn_id: `BILL-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, items, payments: mode === "credit" ? [] : [{ mode, amount: totals(items).total }], ...(till && { shift_id: till.id }), ...(named && { customer_id: named.id, customer_name: named.name }) };
      saveQueue([...queue(), bill]);
      cart.clear();
      const { offline: down } = await sendQueue(shelf.warehouse);
      const refused = queue().find((b) => b.client_txn_id === bill.client_txn_id && b.error);
      if (refused) toast(`The bill was not accepted. ${refused.error}`, "error");
      else {
        toast(down ? "Saved on this device. It will be sent when the connection is back." : "Bill saved");
        receipt("Receipt", dateTime(new Date().toISOString()), items, mode);
      }
      if (view.current()) view.reload();
    },
    send: async () => {
      const { sent, offline: down } = await sendQueue(shelf.warehouse);
      toast(down ? "Still no connection. The bills are safe on this device." : `${sent} sent${queue().length ? `, ${queue().length} refused` : ""}`, down || queue().length ? "error" : "");
      view.reload();
    },
    openTill: () => openTillForm(view, tills.shifts),
    useTill: ({ id }) => { localStorage.setItem(TILL_KEY, JSON.stringify({ id })); view.reload(); },
    closeTill: () => {
      if (queue().length) throw new Error("Send the waiting bills first, so their cash is counted.");
      return closeTillForm(view, till);
    },
    discard: ({ id }) => { saveQueue(queue().filter((b) => b.client_txn_id !== id)); view.reload(); },
    giveBack: ({ id }) => {
      const o = past.orders.find((x) => x.id === id);
      return returnForm(view, { title: `Return from ${o.receipt_no}`, customer_id: o.customer_id || "walkin", invoice_id: o.invoice_id, lines: sold(o).map((i) => [i.item_id, `${i.name}, ${qty(i.qty)} sold`]) });
    },
    receipt: ({ id }) => {
      const o = past.orders.find((x) => x.id === id);
      receipt(o.receipt_no, dateTime(o.synced_at), sold(o), JSON.parse(o.payments_json)[0]?.mode || "credit", { tax: o.tax_total, total: o.grand_total });
    },
  };
}

export const renderCounter = screens({ base: "/api/v1", screen: counter });
