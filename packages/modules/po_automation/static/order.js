import { can } from "/js/api.js";
import { button, card, confirmAction, date, dateTime, empty, facts, html, icon, money, notesLink, openForm, qty, rupees, table, today } from "/js/ui.js";
import { previewFile, saveFile } from "/modules/dms_portals/files.js";
import { incomingTab } from "./incoming.js";
import { messageActions, messagesCard } from "./messages.js";
import { lookedCard, planCards, trackCard } from "./plan.js";
import { hours, list, state, sure, writes } from "./shared.js";

/** The background work on a new order, as far as it is. */
const workCard = (o) => card("Working it out", list(o.work.map((x) => html`<li class="${x.found ? "is-ok" : "is-info"}"><span class="mark">${icon(x.found ? "check" : "clock")}</span><div class="what"><b>${x.title}</b><span class="sub">${x.found || "Looking…"}</span></div></li>`)),
  { note: "This runs in the background. You can leave this page, and your Inbox tells you when the plan is ready for your approval." });

const OPEN = ["review", "unread"];

export async function orderScreen(view, id) {
  let [o, { ai }] = await Promise.all([view.get(`/orders/${id}`), view.get("/settings")]);
  if (o.status === "review" && writes()) o = await view.post(`/orders/${id}/refresh`); // sales and work since it came in may have changed the plan
  const open = OPEN.includes(o.status) && writes();
  const asks = o.checks.filter((c) => ["stop", "ask"].includes(c.level));
  const blocked = asks.some((c) => c.level === "stop");
  const ready = o.status === "review" && open && !blocked;
  view.show(html`
    <section class="card"><div class="card-head"><div><h3>${o.customer || o.customer_name || "Customer not known yet"}${o.po_number && html`, PO ${o.po_number}`}</h3><p>${o.ref_no} ${state(o)}</p></div>
      <div class="actions">${button("All orders", "back")}${notesLink("customer_po", o.id)}
        ${open && button("Turn down", "reject")}
        ${o.status === "done" && writes() && !["Sent", "Cancelled"].includes(o.track.stage) && button("Undo everything", "undo")}
        ${["rejected", "undone"].includes(o.status) && writes() && button("Open again", "reopen")}
        ${ready && button("Approve the plan", "go", {}, "primary")}</div></div>
      ${facts([["PO date", o.po_date && date(o.po_date)], ["Wanted by", o.needed_by ? date(o.needed_by) : open && "No date given"], ["Worth with GST", o.value > 0 && money(o.value)], ["Deliver to", o.said.ship_to], ["Came in", dateTime(o.created_at)]])}
      ${open && html`<div class="row gap-6 wrap">${button("Correct these details", "details")}${(o.status === "unread" || o.customer_score < 100) && button("Choose the customer", "customer")}</div>`}</section>
    ${o.status === "reading" && html`<section class="card">${empty("AI is reading the file. This can take a minute or two, and you can leave this page.", "", "clock")}</section>`}
    ${o.status === "planning" && workCard(o)}
    ${o.status === "unread" && html`<div class="note">${o.problem || "This file has not been read yet."} You can also add the lines by hand and compare them with the original below.</div>${o.has_file && !ai && writes() && html`<p class="mb-12">${button("Read it with AI", "read", {}, "primary")}</p>`}`}
    ${o.track && trackCard(o)}
    ${["done", "undone"].includes(o.status) && messagesCard(o)}
    ${o.status === "review" && checksCard(o, open)}
    ${o.status === "review" && lookedCard(o)}
    <div class="grid-main">${linesCard(o, open)}${originalCard(o)}</div>
    ${!["reading", "planning"].includes(o.status) && planCards(o, open, ai)}
    ${o.status === "review" && messagesCard(o)}
    ${card("What has happened", table([["When", (e) => dateTime(e.at)], ["What", (e) => e.what], ["Who", (e) => e.who]], [...o.events].reverse()))}`);

  const at = `/orders/${id}`;
  const redo = async () => { await view.reload(); };
  const line = (lineId) => o.lines.find((ln) => ln.id === lineId);
  view.actions = {
    ...messageActions(view, o),
    back: () => view.go(incomingTab),
    details: () => detailsForm(view, o), customer: () => customerForm(view, o), line: (a) => lineForm(view, o, line(a.id)), pack: (a) => packForm(view, o, line(a.id)),
    add: () => lineForm(view, o),
    sameCustomer: () => view.patch(at, { customer_id: o.customer_id }).then(redo),
    sameItem: (a) => view.patch(`${at}/lines/${a.id}`, { item_id: line(a.id).item_id }).then(redo),
    price: (a) => view.patch(`${at}/lines/${a.id}`, { price_use: a.use }).then(redo),
    option: (a) => view.patch(at, { option_id: a.id }).then(redo),
    again: () => view.post(`${at}/refresh`).then(redo),
    read: () => view.post(`${at}/read`).then(redo),
    advice: () => view.post(`${at}/advice`).then(redo),
    reject: () => reasonForm("Turn this order down?", "Nothing is sent to the customer. You can open it again later.", "Turn down", (d) => view.post(`${at}/reject`, d).then(redo)),
    undo: () => reasonForm("Undo everything?", "Cancels the sales order, work orders and purchases this order set up, frees the stock, and tells everyone on it who had been told. Messages to suppliers or the customer are written for you to send. It is refused once work has started or goods have moved.", "Undo everything", (d) => view.post(`${at}/undo`, d).then(redo)),
    reopen: () => view.post(`${at}/reopen`).then(redo),
    download: async () => saveFile(await view.get(`${at}/original`)),
    go: () => confirmAction("Approve this plan?", whatHappens(o, asks), "Approve", async () => {
      try {
        await view.post(`${at}/go-ahead`, { plan_key: o.plan.key });
      } catch (err) {
        await redo();
        throw err;
      }
      view.toast("Approved. Everything is set up, and your teams are told");
      await redo();
    }),
    handOver: (a) => handOverForm(view, o, a),
    order: (a) => supplierForm(view, o, o.track.links.find((x) => x.id === a.id)),
  };
  showOriginal(view, o);
  if (o.status === "planning") setTimeout(() => view.current() && !document.querySelector("dialog[open]") && view.reload(), 1200);
  if (o.status === "reading" || o.advice.state === "working") setTimeout(() => view.current() && !document.querySelector("dialog[open]") && view.reload(), 3000);
}

function whatHappens(o, asks) {
  const { plan } = o;
  const count = (n, one, many) => n > 0 && `${n} ${n === 1 ? one : many}`;
  const parts = ["a sales order with its stock set aside", count(plan.make.length, "work order", "work orders"), count(plan.outside.length, "job work order", "job work orders"), plan.buy.length > 0 && `purchases for ${count(plan.buy.length, "item", "items")}`].filter(Boolean);
  const said = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0];
  return `This makes ${said}. ${told(o)} You can undo it until work starts.${asks.length ? ` You are accepting ${asks.length === 1 ? "one point" : `${asks.length} points`} listed under Needs you.` : ""}`;
}

function told(o) {
  const inside = o.messages.filter((m) => !m.outside);
  const outside = o.messages.filter((m) => m.outside);
  const alone = outside.filter((m) => m.by_itself && o.mail.connected);
  const staff = inside.length ? `${inside.length} ${inside.length === 1 ? "message goes" : "messages go"} to your teams${o.mail.connected ? ", in the Inbox and by email" : " in the Inbox"}.` : "";
  if (alone.length) return `${staff} ${alone.map((m) => m.to_name).join(", ")} ${alone.length === 1 ? "is" : "are"} emailed too, by your own setting.`;
  return `${staff}${outside.length ? " Messages to people outside wait for you to press Send." : ""}`;
}

// ── What needs a person ─────────────────────────────────────────────────
function fixes(c, o) {
  const id = c.line;
  if (c.key === "customer") return html`${c.level === "ask" && button("Yes", "sameCustomer")}${button(c.level === "ask" ? "Choose another" : "Choose the customer", "customer")}`;
  if (["number", "date"].includes(c.key)) return button(c.key === "number" ? "Enter it" : "Correct it", "details");
  if (c.key === "lines") return button("Add a line", "add");
  if (c.key === "match") return html`${c.level === "ask" && button("Yes", "sameItem", { id })}${button("Choose the item", "line", { id })}`;
  if (c.key === "price" && c.level === "stop" && o.lines.find((ln) => ln.id === id)?.our_price > 0) return html`${button("Use my price", "price", { id, use: "ours" })}${button("Use theirs", "price", { id, use: "theirs" })}`;
  if (c.key === "unit" && c.level === "stop") return html`${can("inventory.write") && button("Say how many", "pack", { id })}${button("Correct the line", "line", { id })}`;
  if (c.key === "people") return html`<a class="btn sm" href="#/module/po_automation/people">Open People</a>`;
  if (id) return button("Correct the line", "line", { id });
  if (c.key === "credit" && c.level === "stop") return html`<a class="btn sm" href="#/sales/customers?q=${encodeURIComponent(o.customer)}">Open the customer</a>`;
  if (["plan", "job_work"].includes(c.key)) return html`<a class="btn sm" href="#/module/manufacturing">Open Manufacturing</a>`;
  return "";
}

const LOOK = { stop: ["is-danger", "alert"], ask: ["", "alert"], info: ["is-info", "dot"], ok: ["is-ok", "check"] };

function checksCard(o, open) {
  const order = ["stop", "ask", "info", "ok"];
  const sorted = [...o.checks].sort((a, b) => order.indexOf(a.level) - order.indexOf(b.level));
  const stops = sorted.filter((c) => c.level === "stop").length;
  const asks = sorted.filter((c) => c.level === "ask").length;
  const note = stops ? `${stops} to put right before it can go ahead` : asks ? "Nothing stops this order. Look at these points, then go ahead" : "Every check passed";
  return card(stops || asks ? "Needs you" : "Checks", list(sorted.map((c) => html`<li class="${LOOK[c.level][0]}"><span class="mark">${icon(LOOK[c.level][1])}</span><div class="what">${c.text}</div>${open && html`<div class="actions">${fixes(c, o)}</div>`}</li>`)),
    { note, actions: open && button("Check again", "again") });
}

// ── The lines, beside the original ──────────────────────────────────────
function linesCard(o, open) {
  return card("What the app understood", table([
    ["On the order", (ln) => html`${ln.description || ln.code || "Added by hand"}${ln.code && ln.description && html`<span class="sub">${ln.code}</span>`}`],
    ["Your item", (ln) => (ln.item_id ? html`${ln.name}<span class="sub">${ln.sku}</span>${ln.confirmed ? html`<span class="sub">Chosen by a person</span>` : html`<span data-tip="${ln.how}">${sure(ln.score)}</span>`}` : html`<span class="late">Not found</span>${ln.others.length > 0 && html`<span class="sub">Closest: ${ln.others[0].name}</span>`}`)],
    ["Quantity", (ln) => (ln.qty ? html`${qty(ln.qty)} ${ln.unit || ln.uom}` : html`<span class="late">Missing</span>`), "num"],
    ["Their price", (ln) => (ln.price ? money(ln.price) : "Not given"), "num"],
    ["Your price", (ln) => (ln.our_price ? html`${money(ln.our_price)}${ln.unit && ln.uom && ln.unit !== ln.uom && html`<span class="sub">a ${ln.uom}</span>`}` : ""), "num"],
    ...(open ? [["", (ln) => button("Correct", "line", { id: ln.id }), "do"]] : []),
  ], o.lines, "No lines yet."), { actions: open && button("Add a line", "add"), note: o.read_by === "ai" ? "Read by AI. Compare it with the original." : "" });
}

const originalCard = (o) => card("The original", html`<div data-original>${o.has_file ? html`<div class="loading"></div>` : asWritten(o.original_text)}</div>`, { note: o.filename, actions: o.has_file && button("Download", "download") });

async function showOriginal(view, o) {
  const box = view.root.querySelector("[data-original]");
  if (!o.has_file || !box) return;
  if (o.content_type === "sheet" || o.content_type === "text/plain") {
    box.innerHTML = html`${asWritten(o.original_text)}`;
    return;
  }
  const file = await view.maybe(`/orders/${o.id}/original`);
  if (view.current()) box.innerHTML = file ? previewFile(file) : html`<p class="muted">The file is no longer in storage.</p>`;
}

/** Text as it came. Rows copied from a spreadsheet keep their columns. */
function asWritten(text) {
  const parts = [];
  for (const row of text.split("\n")) {
    const cells = row.split("\t");
    const grid = cells.filter((cell) => cell.trim()).length > 2;
    if (parts.at(-1)?.grid !== grid) parts.push({ grid, rows: [] });
    parts.at(-1).rows.push(grid ? cells : row.trim());
  }
  return parts.map(({ grid, rows }) => (grid ? html`<div class="table-wrap small"><table><tbody>${rows.map((cells) => html`<tr>${cells.map((cell) => html`<td>${cell}</td>`)}</tr>`)}</tbody></table></div>` : html`<pre class="preview-text">${rows.join("\n")}</pre>`));
}

// ── Forms ───────────────────────────────────────────────────────────────
const reasonForm = (title, note, submit, onSubmit) => openForm({ title, note, submit, onSubmit, fields: [{ name: "reason", label: "Reason, if you want to keep one", wide: true }] });

function detailsForm(view, o) {
  openForm({
    title: "Correct the details", values: o,
    fields: [{ name: "po_number", label: "Customer's PO number", required: true }, { name: "po_date", label: "PO date", type: "date" }, { name: "needed_by", label: "Wanted by", type: "date" }],
    onSubmit: async (d) => { await view.patch(`/orders/${o.id}`, { po_number: d.po_number, po_date: d.po_date || "", needed_by: d.needed_by || "" }); await view.reload(); },
  });
}

async function customerForm(view, o) {
  const { customers } = await view.api("/api/v1/sales/customers");
  openForm({
    title: "Who sent this order?", values: { customer_id: o.customer_id },
    note: o.customer_name && `The order says ${o.customer_name}${o.said.gstins?.length ? `, GSTIN ${o.said.gstins[0]}` : ""}. If this customer is new, add them under Sales first.`,
    fields: [{ name: "customer_id", label: "Customer", type: "select", required: true, options: customers.map((c) => [c.id, c.name]), wide: true }],
    onSubmit: async (d) => { await view.patch(`/orders/${o.id}`, d); await view.reload(); },
  });
}

async function lineForm(view, o, ln) {
  const { items } = await view.get("/catalogue");
  const likely = (ln?.others || []).filter((x) => items.some((i) => i.id === x.item_id));
  const options = [...likely.map((x) => [x.item_id, `${x.name} (${x.sku}), ${x.score}% alike`]), ...items.filter((i) => !likely.some((x) => x.item_id === i.id)).map((i) => [i.id, `${i.name} (${i.sku})`])];
  const dialog = openForm({
    title: ln ? `Line ${ln.line_no}` : "Add a line", values: ln || {},
    note: ln ? html`${ln.raw}${o.customer_id && html`<br>The item you choose is remembered for this customer.`}` : "",
    fields: [{ name: "item_id", label: "Your item", type: "select", required: true, options, wide: true }, { name: "qty", label: "Quantity", type: "number", required: true }, { name: "unit", label: "Unit on the order", placeholder: "As in your stock" }, { name: "price", label: "Price on the order (₹)", type: "number", help: "For one of that unit. Leave empty to use your price." }],
    onSubmit: async (d) => {
      if (!ln) await view.post(`/orders/${o.id}/lines`, d);
      else {
        const same = (name) => String(d[name] ?? "") === String(ln[name] ?? "");
        const data = Object.fromEntries(["item_id", "qty", "unit", "price"].filter((name) => !same(name)).map((name) => [name, d[name] ?? ""]));
        if (!ln.confirmed && !data.item_id) data.item_id = d.item_id;
        await view.patch(`/orders/${o.id}/lines/${ln.id}`, data);
      }
      await view.reload();
    },
  });
  if (!ln) return;
  const remove = document.createElement("button");
  Object.assign(remove, { type: "button", className: "btn btn-ghost", textContent: "Remove this line" });
  remove.onclick = async () => {
    try {
      await view.api(`/api/v1/po-automation/orders/${o.id}/lines/${ln.id}`, { method: "DELETE" });
      dialog.close();
      await view.reload();
    } catch (err) {
      view.toast(err.message, "error");
    }
  };
  dialog.querySelector(".dialog-foot").append(remove);
}

function packForm(view, o, ln) {
  openForm({
    title: `How many ${ln.uom} of ${ln.name} is one ${ln.unit}?`, note: "This is remembered for the item.",
    fields: [{ name: "holds", label: `${ln.uom} in one ${ln.unit}`, type: "number", required: true }],
    onSubmit: async (d) => { await view.post(`/catalogue/${ln.item_id}/packs`, { unit: ln.unit, holds: d.holds }); await view.post(`/orders/${o.id}/refresh`); await view.reload(); },
  });
}

async function handOverForm(view, o, { card: jobCard, person }) {
  const { people } = await view.get(`/orders/${o.id}/stand-ins?${new URLSearchParams({ card: jobCard, person })}`);
  const now = o.track.people.find((w) => w.job_card_id === jobCard && w.employee_id === person);
  if (!people.length) throw new Error("Nobody else is listed for this machine. Add them under People");
  openForm({
    title: `Who takes over from ${now.name}?`, submit: "Give it to them", note: `${now.step}, ${now.item}. Only the work still to come moves.`,
    fields: [{ name: "to", label: "Person", type: "select", required: true, wide: true, options: people.map((x) => [x.id, `${x.name}: ${x.can + 1 >= x.need ? "has time for all of it" : `has time for ${hours(x.can)} of ${hours(x.need)}`}`]) }],
    onSubmit: async (d) => { await view.post(`/orders/${o.id}/hand-over`, { job_card_id: jobCard, employee_id: person, to: d.to }); view.toast("Handed over"); await view.reload(); },
  });
}

async function supplierForm(view, o, link) {
  const { vendors } = await view.api("/api/v1/procurement/vendors");
  if (!vendors.length) throw new Error("Add a supplier under Purchases first");
  openForm({
    title: "Order from a supplier", submit: "Make the purchase order", note: "Nobody has supplied this before. The purchase order may need approval, as usual.",
    fields: [{ name: "vendor_id", label: "Supplier", type: "select", required: true, options: vendors.filter((v) => Number(v.is_active)).map((v) => [v.id, v.name]), wide: true },
      ...link.items.map((i) => ({ name: i.item_id, label: `${i.name}: price for one ${i.uom}, before GST (₹)`, type: "number", required: true, value: i.cost || "", help: `${qty(i.qty)} ${i.uom} needed`, wide: true }))],
    live: (d) => { const sum = link.items.reduce((s, i) => s + i.qty * Number(d[i.item_id] || 0), 0); return sum > 0 && html`Before GST <b>${rupees(sum)}</b>`; },
    onSubmit: async ({ vendor_id, ...costs }) => { await view.post(`/orders/${o.id}/buy`, { requisition_id: link.id, vendor_id, costs }); view.toast(`Ordered on ${date(today())}`); await view.reload(); },
  });
}
