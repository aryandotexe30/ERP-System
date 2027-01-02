import { can } from "/js/api.js";
import { button, card, date, dueNote, empty, figures, html, openForm, rupees, table } from "/js/ui.js";
import { readFile } from "/modules/dms_portals/files.js";
import { orderScreen } from "./order.js";
import { state, writes } from "./shared.js";

const MOST = 5 * 1024 * 1024;
const KINDS = ".pdf,.png,.jpg,.jpeg,.webp,.xlsx,.csv,.tsv,.txt";
const FROM = { api: "By API", email: "By email", file: "File", text: "Pasted" };

export async function incomingTab(view) {
  if (view.query.id) return view.go(orderScreen, view.query.id);
  const { orders, settings, mail } = await view.get("/orders");
  const waiting = orders.filter((o) => ["review", "unread"].includes(o.status));
  const running = orders.filter((o) => o.status === "done" && !["Sent", "Cancelled"].includes(o.stage));
  const late = running.filter((o) => o.late.length);
  const add = writes() && button("Add a customer's PO", "create", {}, "primary");
  view.show(html`
    ${orders.length > 0 && figures([["Need you", waiting.length], ["Being worked on", running.length, late.length > 0 && `${late.length} with something late`, true], ["Worth, before they are sent", rupees(running.reduce((sum, o) => sum + o.value, 0))]])}
    ${card("Orders from customers", table([
      ["Order", (o) => button(o.ref_no, "open", { id: o.id })],
      ["Customer", (o) => html`${o.customer || "Not known yet"}<span class="sub">${o.po_number ? `PO ${o.po_number}` : "No PO number"}</span>`],
      ["Worth", (o) => (o.value ? rupees(o.value) : ""), "num"],
      ["To go", (o) => { const day = o.due || o.needed_by; return day && html`${date(day)}${running.includes(o) && html`<span class="sub">${o.last > day ? `First part. The rest ${date(o.last)}` : dueNote(day)}</span>`}`; }],
      ["What is happening", (o) => html`${state(o)}${note(o) && html`<span class="sub ${o.late?.length && "late"}">${note(o)}</span>`}`],
      ["Came in", (o) => html`${date(o.created_at)}<span class="sub">${FROM[o.source]}</span>`],
    ], orders, {
      empty: empty(html`Add a purchase order a customer sent you. The app reads it, checks it, plans the work on the stock and machines you have, and sets up the sales order, production and purchases.`,
        add && html`${add} ${button("Try a sample", "sample")}`, "tasks"),
      search: "Find an order, customer or PO number", export: "Customer orders",
    }), {
      actions: orders.length > 0 && add,
      note: settings.automatic ? `Orders up to ${rupees(settings.max_value)} that pass every check are set up by themselves. The rest wait for you.` : "Nothing is set up until you say so. You can change that under What runs by itself.",
    })}
    <p class="muted small">${mail.reads ? `Orders emailed to ${mail.address} come in by themselves.${mail.problem ? ` ${mail.problem}` : ""}` : html`No mailbox is connected, so orders that reach you by email are added here by hand.${can("dms.admin") && html` <a href="#/module/inbox/email">Connect one</a>.`}`} You can drop a file anywhere on this page.</p>`);
  view.actions = {
    open: ({ id }) => view.go(orderScreen, id),
    create: () => addForm(view),
    sample: async () => addForm(view, (await view.get("/sample")).text),
  };
  takeDrops(view);
  if (orders.some((o) => ["reading", "planning"].includes(o.status))) setTimeout(() => view.current() && !document.querySelector("dialog[open]") && view.reload(), 2500);
}

function note(o) {
  if (o.status === "done") return o.late[0] || (o.automatic ? "Set up by itself" : "");
  if (o.status === "unread") return o.problem;
  if (o.status !== "review") return "";
  const more = o.waits_for.length - 1;
  return o.waits_for.length ? `${o.waits_for[0]}${more > 0 ? `, and ${more} more` : ""}` : "Planned. One approval sets everything up";
}

async function send(view, body) {
  const order = await view.post("/orders", body);
  view.toast(order.already_here ? `This one is already here as ${order.ref_no}` : `Added as ${order.ref_no}`);
  await view.go(orderScreen, order.id);
}

async function addForm(view, text = "") {
  const { customers } = await view.api("/api/v1/sales/customers");
  const dialog = openForm({
    title: text ? "Try a sample order" : "Add a customer's PO", submit: "Read it", values: { text },
    note: text ? "Made from your own customers and items, as if a customer had sent it. Nothing is set up until you say so." : "PDF, photo, Excel, CSV or text. Or copy the order out of an email and paste it.",
    fields: [
      ...(text ? [] : [{ name: "file", label: "File, up to 5 MB", type: "file", accept: KINDS, wide: true }]),
      { name: "text", label: text ? "The order" : "Or paste the order", type: "textarea", wide: true },
      ...(text ? [] : [{ name: "customer_id", label: "Customer", type: "select", blank: "Find it from the order", options: customers.map((c) => [c.id, c.name]), wide: true }]),
    ],
    onSubmit: async ({ file, ...data }) => {
      if (file && data.text) throw new Error("Choose a file or paste text, not both");
      if (!file && !data.text) throw new Error("Choose a file or paste the order");
      await send(view, file ? { ...data, ...(await readFile(file, MOST)) } : data);
    },
  });
  dialog.querySelector("textarea").rows = 9;
  if (!text) {
    const sample = document.createElement("button");
    Object.assign(sample, { type: "button", className: "btn btn-ghost", textContent: "Use a sample" });
    sample.onclick = async () => { try { dialog.querySelector("textarea").value = (await view.get("/sample")).text; } catch (err) { view.toast(err.message, "error"); } };
    dialog.querySelector(".dialog-foot").append(sample);
  }
}

/** A file dropped on the list is taken in like a chosen one. Other screens leave drops alone. */
function takeDrops(view) {
  const here = () => writes() && view.current();
  view.root.ondragover = (e) => { if (here()) e.preventDefault(); };
  view.root.ondrop = async (e) => {
    if (!here()) return;
    e.preventDefault();
    try {
      for (const file of e.dataTransfer.files) await send(view, await readFile(file, MOST));
    } catch (err) {
      view.toast(err.message, "error");
    }
  };
}
