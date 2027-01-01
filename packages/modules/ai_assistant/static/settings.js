import { badge, button, card, confirmAction, date, figures, html, icon, meter, openForm, table } from "/js/ui.js";

const PROVIDER = {
  anthropic: { name: "Anthropic", home: "a company in the United States", rules: "https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data" },
  google: { name: "Google", home: "a company in the United States", rules: "https://ai.google.dev/gemini-api/terms" },
};
const FREE = html`<div class="note"><b>Google's free use is only for trying this out.</b> On a free key, Google may use what you send to improve its products, and its reviewers may read it. Free use also has small daily limits and no market research. Before you send your real company's records, switch on billing for the key in <a href="https://aistudio.google.com/" target="_blank" rel="noopener noreferrer">Google AI Studio</a>. The ERP can't see which kind of key you have.</div>`;
const link = (url, label) => html`<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;

const dollars = (v) => `$${Number(v).toFixed(2)}`;

export async function settingsTab(view) {
  const s = await view.get("/settings");
  const by = PROVIDER[s.provider];
  const tick = (name, value, on, title, text) => html`<label class="check big-check"><input type="checkbox" name="${name}" value="${value}" ${on ? html`checked` : ""}><span><b>${title}</b>${text && html`<span class="sub">${text}</span>`}</span></label>`;
  view.show(html`
    ${card("Your AI account", s.connected
      ? html`<p>${badge("active", "Connected")} ${by.name} key saved on ${date(s.key_saved_at)}. It is stored encrypted and can't be shown again.</p>${s.provider === "google" && FREE}`
      : html`<p>AI isn't connected. It uses your own account with Anthropic (Claude) or Google (Gemini), and they bill you for what you use.</p>
        <ol class="mt-8" style="padding-left:20px"><li>Open ${link("https://platform.claude.com/", "platform.claude.com")} for Claude, or ${link("https://aistudio.google.com/", "aistudio.google.com")} for Gemini, and make an account with billing.</li><li>Create an API key there and copy it.</li><li>Come back and press Connect.</li></ol>`,
      { actions: s.connected ? html`${button("Change the key", "connect")} ${button("Disconnect", "disconnect")}` : button("Connect", "connect", {}, "primary") })}
    ${card("This month", html`${figures([["Used", dollars(s.used), `of ${dollars(s.monthly_limit)}`, s.used >= s.monthly_limit * 0.9], ["Web searches", s.searches]])}${meter(s.used, s.monthly_limit, s.used >= s.monthly_limit * 0.9)}
      ${s.people.length > 0 && table([["Person", (p) => p.name], ["Requests", (p) => p.requests, "num"], ["Cost", (p) => dollars(p.cost), "num"]], s.people)}`,
      { note: `Worked out from ${by.name}'s list prices in US dollars. Their bill is the final figure, and tax may be added.${s.provider === "google" ? " Free use is counted here as if it were paid." : ""}` })}
    <form class="card settings"><h3>What it may do</h3>
      ${tick("research_on", 1, s.research_on, "Market research on the public web", "Sends the question someone types, and the description below if they leave it ticked. No customers, prices, accounts, salaries or other records are sent.")}
      ${tick("company_data_on", 1, s.company_data_on, "Work with your own records and documents", "Sends what a question or task needs, such as customer names, invoices, sales and profit figures, a purchase order, your product list, prices and stock. Salaries, personal details of staff, and the phone numbers and emails of customers in your lists are left out. A document you give it is sent whole. AI only proposes. A person decides.")}
      <label class="mt-12">What your business does<textarea name="about_business" rows="3" maxlength="600" placeholder="We make monoblock pumps up to 2 HP in Pune and sell to dealers in Maharashtra and Gujarat.">${s.about_business}</textarea><span class="help">Makes research more useful. Write only what you would put on a website.</span></label>
      <label>Monthly limit in US dollars<input type="number" name="monthly_limit" min="0" step="any" inputmode="decimal" value="${s.monthly_limit}" required><span class="help">Requests stop before they could pass it. A research question is likely to cost less than a dollar.</span></label>
      <label>Model<select name="model">${s.models.map((m) => html`<option value="${m.id}" ${m.id === s.model ? html`selected` : ""}>${m.label}</option>`)}</select></label>
      <h4 class="mt-12">Who may use it</h4><p class="muted small mb-12">Administrators always can. Each person still sees only topics that fit their role.</p>
      ${s.all_roles.map((r) => tick("roles", r, s.roles.includes(r), r.replace(/([a-z]|[A-Z](?=[A-Z][a-z]))(?=[A-Z][a-z])/g, "$1 ")))}
      <p class="muted mb-12">${icon("shield")} What is sent goes to ${by.name}, ${by.home}, and is kept under ${link(by.rules, "its rules")}.</p>
      ${button("Save", "save", {}, "primary")}</form>`);
  const form = view.root.querySelector("form.settings");
  form.onsubmit = (e) => e.preventDefault();
  view.actions = {
    connect: () => openForm({
      title: "Connect your AI account", submit: "Check and save", note: "Use a key from Anthropic or Google. It is checked with them, then stored encrypted on this ERP's computer. The check is free. A new key replaces the one before.",
      fields: [{ name: "api_key", label: "API key", type: "password", required: true, wide: true, placeholder: "sk-ant-…, AIza… or AQ.…", help: "Treat it like a password. Never send it by chat or email." }],
      onSubmit: async (d) => { await view.post("/connect", d); view.toast("Connected"); await view.reload(); },
    }),
    disconnect: () => confirmAction("Disconnect AI?", `The key is deleted from the ERP. Saved research stays. To stop the key everywhere, also delete it at ${by.name}.`, "Disconnect", () => view.post("/disconnect").then(view.reload)),
    save: async () => {
      if (!form.reportValidity()) return;
      await view.put("/settings", { research_on: form.research_on.checked, company_data_on: form.company_data_on.checked, about_business: form.about_business.value, monthly_limit: form.monthly_limit.value, model: form.model.value, roles: [...form.querySelectorAll("[name=roles]:checked")].map((b) => b.value) });
      view.toast("Saved");
      await view.reload();
    },
  };
}
