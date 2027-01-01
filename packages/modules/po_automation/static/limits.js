import { can } from "/js/api.js";
import { badge, button, card, confirmAction, date, html, openForm, table } from "/js/ui.js";

const ADDRESS = `${location.origin}/api/v1/po-automation/incoming`;

export async function limitsTab(view) {
  const { settings: s, ai, reads_pdf: pdf, mail } = await view.get("/settings");
  const admin = can("po_automation.limits");
  const keys = admin ? (await view.get("/keys")).keys : [];
  const locked = admin ? "" : html`disabled`;
  const tick = (name, title, text) => html`<label class="check big-check"><input type="checkbox" name="${name}" ${s[name] ? html`checked` : ""} ${locked}><span><b>${title}</b><span class="sub">${text}</span></span></label>`;
  const number = (name, label, help) => html`<label>${label}<input type="number" name="${name}" min="0" step="any" inputmode="decimal" value="${s[name]}" required ${locked}><span class="help">${help}</span></label>`;
  view.show(html`
    <form class="card settings"><h3>What runs by itself</h3>
      ${!admin && html`<p class="note">Only an administrator can change this.</p>`}
      ${tick("automatic", "Set up orders that pass every check without asking me", "The sales order, stock, work orders and purchases are made as soon as the order comes in. Anything outside the limits below waits for a person.")}
      <h4 class="mt-12 mb-12">Limits for that</h4>
      <div class="fields">${number("max_value", "Largest order, with GST (₹)", "A bigger order waits for you.")}${number("price_pct", "Price difference allowed (%)", "Against your own price for that customer.")}
        ${number("match_score", "How sure each item has to be (%)", "95 lets exact codes and names through. A likeness never scores that high.")}${number("pack_days", "Days to pack before sending", "Added to every date in a plan.")}</div>
      ${tick("purchases_wait", "Purchase orders still wait for approval", "Those made without a person are never final until someone approves them.")}
      ${tick("new_customers", "Include a customer's first order", "Otherwise the first order from anyone waits for you.")}
      ${tick("late_orders", "Include orders that can't make the date asked", "Otherwise you decide first.")}
      ${tick("ai_orders", "Include orders that AI read from a scan or photo", "Otherwise a person compares them with the original first.")}
      ${admin && button("Save", "save", {}, "primary")}
      <p class="muted small mt-12">A copied letterhead looks the same as a real one, and the app can't tell who truly sent a document. Keep the largest order at an amount you could bear being wrong about.</p></form>
    ${card("Ways an order can come in", table([["Way", (w) => w[0]], ["State", (w) => badge(w[1] ? "active" : "draft", w[1] ? "Works now" : "Not connected")], ["What it means", (w) => w[2]]], [
      ["File or pasted text", true, pdf ? "Excel, CSV, text and most PDFs made on a computer are read here, without AI." : "Excel, CSV and text are read here, without AI. For PDFs, install the pypdf package on this computer (pip install pypdf), or connect AI."],
      ["Scans and photos", !ai, ai ? `These need AI. ${ai} Until then you can type the lines in beside the picture.` : "Read by AI, on your own AI account."],
      ["From another program", keys.length > 0, keys.length ? "A program with a key can hand in orders." : "Make a key below, and a program can hand in orders."],
      ["Straight from your email", mail.reads, mail.reads ? `New orders sent to ${mail.address} are picked up. They always wait for a person, whatever is chosen above, because an email can be forged.` : "Connect your email account under Inbox, Email account, and switch on picking up orders."],
    ]))}
    ${admin && card("For another program", html`<p class="mb-12">Send a file or the text of an order to this address, with the key in a header named X-API-Key. A key can only hand in orders. It can't read or change anything.</p>
      <div class="code-box mb-12">POST ${ADDRESS}
X-API-Key: your key
Content-Type: application/json

{"filename": "order.pdf", "content_base64": "…", "customer_code": "optional"}</div>
      ${table([["Used by", (k) => k.name], ["Starts with", (k) => k.starts], ["Made on", (k) => date(k.created_at)], ["", (k) => button("Remove", "unkey", k), "do"]], keys, "No keys yet.")}`, { actions: button("Make a key", "key") })}`);
  const form = view.root.querySelector("form.settings");
  form.onsubmit = (e) => e.preventDefault();
  view.actions = {
    save: async () => {
      if (!form.reportValidity()) return;
      await view.put("/settings", Object.fromEntries(Object.keys(s).map((name) => [name, form[name].type === "checkbox" ? form[name].checked : form[name].value])));
      view.toast("Saved");
      await view.reload();
    },
    key: () => openForm({
      title: "Make a key", submit: "Make it", fields: [{ name: "name", label: "What will use it?", placeholder: "Mail forwarder", required: true, wide: true }],
      onSubmit: async (d) => { const { key } = await view.post("/keys", d); await view.reload(); showKey(key); },
    }),
    unkey: (k) => confirmAction(`Remove the key for ${k.name}?`, "The program using it can't hand in orders any more.", "Remove", () => view.api(`/api/v1/po-automation/keys/${k.id}`, { method: "DELETE" }).then(view.reload)),
  };
}

const showKey = (key) => openForm({ title: "Copy the key now", note: "It can't be shown again. Treat it like a password.", submit: "I have copied it", fields: [{ name: "key", label: "Key", value: key, wide: true }], onSubmit: async () => {} });
