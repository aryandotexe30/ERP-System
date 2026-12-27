import { state } from "./api.js";
import { GSTIN, STATES, stateName } from "./india.js";
import { badge, button, card, changed, date, dateTime, empty, facts, html, openForm, qty, rupees, screens, sentence, table } from "./ui.js";

const ROLES = { Admin: "Everything", CFO: "Accounts, reports and approvals", Accountant: "Accounts", SalesManager: "Sales and the billing counter", ProcurementManager: "Purchases and stock", WarehouseManager: "Stock", Auditor: "See everything, change nothing", Viewer: "See most things, change nothing", ProductionManager: "Manufacturing", MachineOperator: "The shop floor screen" };
const roleName = (name) => sentence(name.replace(/([a-z])([A-Z])/g, "$1 $2").toLowerCase()).replace("Cfo", "CFO");

async function companyTab(view) {
  const [status, { profile }] = await Promise.all([view.get("/control-plane/status"), view.get("/core/company-profile")]);
  const { tenant } = state.bootstrap;
  const { metering: used, license, diagnostics } = status;
  view.show(html`<div class="grid-2">
    ${card(profile.legal_name || profile.name, html`${profile.logo && html`<img src="${profile.logo}" alt="Your logo" style="max-height:56px;max-width:200px;margin-bottom:12px">`}
      ${facts([["GSTIN", profile.gstin], ["State", stateName(profile.state_code)], ["Address", [profile.line1, profile.line2, profile.city, profile.pincode].filter(Boolean).join(", ")], ["Phone", profile.phone], ["Bank", [profile.bank_name, profile.bank_account_no].filter(Boolean).join(", ")], ["UPI", profile.upi_id]])}
      ${profile.missing.length > 0 && html`<div class="note">Your invoices still need your ${profile.missing.join(", ")}.</div>`}`, { note: "These details print on your invoices", actions: button("Change", "details", {}, profile.missing.length ? "primary" : "") })}
    ${card("Licence", facts([["Status", badge(license.status === "licensed" ? "active" : license.status, license.status)], ["Valid until", date(license.expires_at)], ["People", `${used.active_users} of ${license.max_users || tenant.max_users}`]]))}</div>
    ${card("Your data", html`<p>${diagnostics.deployment_mode === "saas" ? "Your data is kept in the cloud." : "Your data stays on your own computer. Back it up often, and keep a copy on another disk."}</p>
      ${facts([["Invoices", qty(used.ar_invoices)], ["Items", qty(used.inventory_items)], ["Files", qty(used.stored_files)]])}<div id="saved" role="status"></div>`,
      { actions: html`${button("Export everything", "export")}${button("Back up now", "backup", {}, "primary")}` })}`);
  const saved = (text, path) => { view.root.querySelector("#saved").innerHTML = html`${text}<div class="code-box mt-8">${path}</div>`; };
  view.actions = {
    details: () => detailsForm(view, profile),
    backup: async () => { const r = await view.post("/control-plane/backup"); saved("Backed up. The copy is on the server, here:", r.backup_path); },
    export: async () => { const r = await view.post("/control-plane/export-tenant"); saved("Exported. The file is on the server, here:", r.bundle_path); },
  };
}

const PROFILE = [
  { name: "name", label: "Business name", required: true }, { name: "legal_name", label: "Full legal name" }, { name: "gstin", label: "GSTIN", ...GSTIN }, { name: "state_code", label: "State", type: "select", required: true, options: STATES }, { name: "pan", label: "PAN" }, { name: "udyam_no", label: "Udyam number" },
  { name: "logo", label: "Logo", type: "file", accept: "image/png,image/jpeg,image/webp", wide: true, help: "A PNG or JPG. Leave it empty to keep the one you have." },
  { heading: "Address and contact" }, { name: "line1", label: "Address", wide: true }, { name: "line2", label: "Area", wide: true }, { name: "city", label: "City" }, { name: "pincode", label: "PIN code", pattern: "[1-9][0-9]{5}", patternHelp: "6 digits" }, { name: "phone", label: "Phone", type: "tel" }, { name: "email", label: "Email", type: "email" }, { name: "website", label: "Website" },
  { heading: "Where customers pay you" }, { name: "bank_name", label: "Bank" }, { name: "bank_branch", label: "Branch" }, { name: "bank_account_name", label: "Account name" }, { name: "bank_account_no", label: "Account number" }, { name: "bank_ifsc", label: "IFSC" }, { name: "upi_id", label: "UPI ID", placeholder: "yourshop@bank" },
  { heading: "On printed documents" }, { name: "signatory_name", label: "Who signs", wide: true }, { name: "invoice_terms", label: "Terms on invoices", type: "textarea", wide: true }, { name: "quotation_terms", label: "Terms on quotes", type: "textarea", wide: true }, { name: "purchase_terms", label: "Terms on purchase orders", type: "textarea", wide: true },
];

/** Shrink a picture to fit a printed letterhead, so it stays small in every document. */
async function readLogo(file) {
  const picture = await createImageBitmap(file).catch(() => { throw new Error("That file is not a picture. Use a PNG or JPG."); });
  const scale = Math.min(1, 600 / picture.width, 300 / picture.height);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(picture.width * scale));
  canvas.height = Math.max(1, Math.round(picture.height * scale));
  canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
  const png = canvas.toDataURL("image/png");
  return png.length < 390000 ? png : canvas.toDataURL("image/webp", 0.85);
}

function detailsForm(view, profile) {
  openForm({
    title: "Company details", submit: "Save details", note: "These print on your quotes, invoices, challans and purchase orders.", fields: PROFILE, values: profile,
    onSubmit: async ({ logo, ...d }) => {
      const data = changed(PROFILE.filter((f) => f.name !== "logo"), profile, { ...d, gstin: (d.gstin || "").toUpperCase() });
      if (logo) data.logo = await readLogo(logo);
      const { profile: saved } = await view.put("/core/company-profile", data);
      Object.assign(state.bootstrap.company, { name: saved.name, legal_name: saved.legal_name, tax_id: saved.gstin, state_code: saved.state_code });
      document.querySelector("#user-info .small").textContent = saved.name;
      view.toast("Company details saved");
      view.reload();
    },
  });
}

async function peopleTab(view) {
  const [{ users }, { roles }] = await Promise.all([view.get("/core/users"), view.get("/core/roles")]);
  view.show(card("People", table([
    ["Name", (u) => html`<b>${u.full_name}</b><span class="sub">${u.email}</span>`], ["Department", (u) => u.department], ["Can use", (u) => u.roles.map((r) => html`${roleName(r)}<span class="sub">${ROLES[r]}</span>`)], ["Status", (u) => badge(u.is_active ? "active" : "inactive")],
  ], users, { search: "Find a person", export: "People" }), { actions: button("Add a person", "create", {}, "primary") }));
  view.actions = {
    create: () => openForm({
      title: "Add a person", submit: "Add person", note: "Tell them the password yourself. They can change it after signing in.",
      fields: [{ name: "full_name", label: "Name", required: true }, { name: "email", label: "Email, used to sign in", type: "email", required: true }, { name: "role", label: "What they can use", type: "select", required: true, options: roles.map((r) => [r.name, ROLES[r.name] ? `${roleName(r.name)}: ${ROLES[r.name].toLowerCase()}` : roleName(r.name)]) },
        { name: "department", label: "Department", value: "General" }, { name: "password", label: "Starting password", type: "password", required: true, help: "At least 8 characters" }],
      onSubmit: async ({ role, ...d }) => {
        if (d.password.length < 8) throw new Error("The password needs at least 8 characters.");
        if (users.some((u) => u.email === d.email.toLowerCase())) throw new Error("Someone already signs in with that email.");
        await view.post("/core/users", { ...d, roles: [role] });
        view.toast(`${d.full_name} can sign in now`);
        view.reload();
      },
    }),
  };
}

async function approvalsTab(view) {
  const [{ requests }, { users }] = await Promise.all([view.get("/core/approvals/pending"), view.get("/core/users")]);
  const names = Object.fromEntries(users.map((u) => [u.id, u.full_name]));
  const me = state.bootstrap.user.id;
  view.show(card("Waiting for approval", requests.length ? table([
    ["Request", (r) => html`<b>${r.summary || sentence(r.entity_type)}</b><span class="sub">${sentence(r.entity_type)}</span>`], ["Asked by", (r) => names[r.requested_by] || "–"], ["When", (r) => dateTime(r.created_at)], ["Amount", (r) => rupees(r.amount), "num"],
    ["", (r) => (r.requested_by === me ? html`<span class="muted small">Someone else must decide</span>` : html`${button("Reject", "decide", { id: r.id, decision: "rejected" })} ${button("Approve", "decide", { id: r.id, decision: "approved" }, "primary")}`), "do"],
  ], requests) : empty("Nothing is waiting.", "", "check"), { note: "Large purchases and big discounts need a second person" }));
  view.actions = {
    decide: ({ id, decision }) => openForm({
      title: decision === "approved" ? "Approve this request?" : "Reject this request?", submit: decision === "approved" ? "Approve" : "Reject", fields: [{ name: "comment", label: "Comment", wide: true, required: decision === "rejected" }],
      onSubmit: async (d) => { await view.post(`/core/approvals/${id}/decide`, { ...d, decision }); view.toast(decision === "approved" ? "Approved" : "Rejected"); view.reload(); },
    }),
  };
}

async function historyTab(view) {
  const [{ integrity, logs }, { users }] = await Promise.all([view.get("/core/audit-logs"), view.get("/core/users")]);
  const names = Object.fromEntries(users.map((u) => [u.id, u.full_name]));
  view.show(card("Who did what", table([
    ["When", (l) => dateTime(l.created_at)], ["Who", (l) => names[l.actor_id] || "System"], ["What", (l) => sentence(l.action.replace(/^(fin|inv|proc|sales|core|mfg|qms|finance|procurement|manufacturing|inventory)[._]/, "").replace(/[._]/g, " "))], ["On", (l) => sentence(l.entity_type.replace(/^(fin|inv|proc|sales|core|mfg|qms)_/, ""))],
  ], logs, { search: "Find a person or action", export: "History" }), { note: "Entries can't be edited or removed", actions: integrity.valid ? badge("passed", `${qty(integrity.checked)} entries checked`) : badge("failed", "The history has been altered") }));
}

export const renderAdmin = screens({ base: "/api/v1", tabs: [["company", "Company and data", companyTab], ["people", "People", peopleTab], ["approvals", "Approvals", approvalsTab], ["history", "History", historyTab]] });
