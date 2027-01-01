import { badge, button, card, confirmAction, dateTime, facts, html, openForm, table } from "/js/ui.js";

/** The company's own email account, for administrators. */
export async function mailTab(view) {
  const m = await view.get("/mail-account");
  const a = m.account;
  const provider = (id) => m.providers.find((p) => p.id === id);
  view.show(html`
    ${card("Email account", a ? html`${facts([["Address", a.address], ["Name on emails", a.from_name], ["Provider", provider(a.provider).name], ["Sending", badge("active", "On")], ["Reading orders", badge(a.read_on ? "active" : "draft", a.read_on ? "On" : "Off")]])}`
      : html`<p class="mb-12">${m.by_server ? "This server sends from an account set up by whoever runs it. Connect your own to send from your address and to pick up orders." : "Connect the address your company writes from. Teams, suppliers and customers then get their messages by email. Until then everything stays ready to send inside this app."}</p>
        <p class="muted small mb-12">Connecting only signs in, to see that it works. Nothing is sent. The password is kept encrypted on this computer and is never shown again.</p>${button("Connect an email account", "connect", {}, "primary")}`,
    { actions: a && html`${button("Change", "connect")}${button("Send me a test", "test")}${button("Disconnect", "remove")}` })}
    ${a && card("Orders that come in by email", html`
      ${a.read_error && html`<div class="error-box">${a.read_error}</div>`}
      ${a.read_on ? html`<p class="mb-12">New mail in ${a.folder === "INBOX" ? "the inbox" : a.folder} is looked at every two minutes. What reads like a customer's purchase order goes to Customer orders, is planned, and waits for an approval. Other mail is left alone and not kept, and nothing in your mailbox is changed.</p>
        ${facts([["Last looked", a.checked_at ? dateTime(a.checked_at) : "Not yet"], ["Messages looked at", a.looked_at]])}
        ${table([["Came in", (t) => dateTime(t.created_at)], ["From", (t) => t.sender], ["Subject", (t) => t.subject], ["What was done", (t) => t.outcome]], m.taken, { empty: "No orders have come in by email yet." })}`
        : html`<p>Off. Switch it on under Change, and customers' purchase orders are picked up from this mailbox.</p>`}`, { actions: a.read_on && button("Look now", "look") })}`);
  view.actions = {
    connect: () => accountForm(view, m),
    test: async () => { const { sent_to: to } = await view.post("/mail-account/test"); view.toast(`Sent to ${to}`); },
    look: async () => { await view.post("/mail-account/read"); await view.reload(); },
    remove: () => confirmAction("Disconnect this account?", "The saved password is deleted. Messages stay ready to send inside the app, and no more mail is read.", "Disconnect", () => view.post("/mail-account/remove").then(view.reload)),
  };
}

function accountForm(view, m) {
  const a = m.account;
  const dialog = openForm({
    title: a ? "Change the email account" : "Connect an email account", submit: a ? "Save" : "Connect", values: a || { provider: "gmail", smtp_port: 587, folder: "INBOX" }, note: "It signs in once to check. Nothing is sent.",
    fields: [
      { name: "provider", label: "Who runs your email?", type: "select", required: true, wide: true, options: m.providers.map((p) => [p.id, p.name]), help: " " },
      { name: "address", label: "Email address", type: "email", required: true }, { name: "from_name", label: "Name people see", placeholder: "Your company" },
      { name: "password", label: "Password or app password", type: "password", required: !a, placeholder: a ? "Leave empty to keep it" : "", wide: true },
      { name: "smtp_host", label: "Sending server", placeholder: "smtp.yourcompany.in" }, { name: "smtp_port", label: "Port", type: "select", required: true, options: [[587, "587"], [465, "465"]] },
      { name: "imap_host", label: "Reading server", placeholder: "imap.yourcompany.in" }, { name: "username", label: "Sign-in name, if it isn't the address" },
      { name: "read_on", label: "Pick up customers' purchase orders from this mailbox", type: "checkbox", wide: true },
      { name: "folder", label: "Folder to look in", wide: true, help: "INBOX is the usual one. Only mail that arrives from now on is read, nothing in the mailbox is changed, and every order waits for a person." },
    ],
    onSubmit: async (d) => { await view.put("/mail-account", d); view.toast("Connected"); await view.reload(); },
    onChange: (name) => name === "provider" && fit(),
  });
  const field = (name) => dialog.querySelector(`[name="${name}"]`);
  field("password").autocomplete = "new-password";
  function fit() {
    const chosen = m.providers.find((p) => p.id === field("provider").value);
    for (const name of ["smtp_host", "smtp_port", "imap_host", "username"]) field(name).closest("label").classList.toggle("hidden", chosen.id !== "other");
    field("provider").closest("label").querySelector(".help").textContent = chosen.help;
  }
  fit();
}
