import { can } from "/js/api.js";
import { badge, button, card, date, html, openForm, qty, sentence, table, today } from "/js/ui.js";

export const KINDS = [["truck", "Truck"], ["trailer", "Trailer"], ["tanker", "Tanker"], ["mini_truck", "Mini truck"], ["pickup", "Pickup"], ["van", "Van"], ["three_wheeler", "Three-wheeler"], ["two_wheeler", "Two-wheeler"], ["car", "Car"], ["bus", "Bus"], ["other", "Other"]];
export const FUELS = [["diesel", "Diesel"], ["petrol", "Petrol"], ["cng", "CNG"], ["electric", "Electric"]];
export const GST = [["0", "None, or not claimed back"], ["5", "5%"], ["12", "12%"], ["18", "18%"], ["28", "28%"], ["40", "40%"]];
export const VIA = [["cash", "Cash"], ["bank", "Bank or UPI"]];
export const label = (list, id) => Object.fromEntries(list)[id] || sentence(id);
export const km = (v) => (v === null || v === undefined ? "–" : `${qty(Math.round(v * 10) / 10)} km`);
// A newly opened screen starts at its top. Drawing the same one again keeps the place.
let shown = null;
export function arrive(key) {
  if (shown !== key) scrollTo(0, 0);
  shown = key;
}
export const writes = () => can("fleet.write");
export const approves = () => can("fleet.approve");

// Which known colour each state of ours takes.
const LOOK = {
  on_road: ["on_road", "On the road"], available: ["available", "Ready"], in_workshop: ["on_hold", "In the workshop"], retired: ["retired", "Not in use"], left: ["inactive", "Left"],
  planned: ["draft", "Planned"], completed: ["pending", "Back, not settled"], settled: ["closed", "Settled"], cancelled: ["cancelled", "Cancelled"],
  done: ["done", "Done"], failed: ["failed", "Not done"], pending: ["draft", "To do"], open: ["open", "Open"], overdue: ["overdue", "Overdue"], due_soon: ["due_soon", "Due soon"],
  ok: ["ok", "Fine"], expired: ["expired", "Expired"], replaced: ["archived", "Replaced"],
};
export const state = (s) => badge(...(LOOK[s] || [s]));

// ── Dates in forms: the screen shows local time, the server gets the zone. ──
export const toInput = (value) => {
  const d = new Date(value);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};
export const fromInput = (value) => (value ? new Date(value).toISOString() : null);

/** A second save of the same surprising odometer reading confirms it. */
export function confirming(field, send) {
  let refused = null;
  return async (data) => {
    if (refused !== null && refused === data[field]) data.confirm_odometer = true;
    try {
      return await send(data);
    } catch (err) {
      if (/save again to confirm/.test(err.message)) refused = data[field];
      throw err;
    }
  };
}

/** Fields for how a cost was paid. ways: ids to offer. */
export function paymentFields(options, ways, { gst = false } = {}) {
  const names = { cash: "Cash", bank: "Bank or UPI", fastag: "FASTag", driver: "Driver, from their advance", supplier: "On credit from a supplier" };
  const offered = ways.filter((w) => w !== "supplier" || options.vendors.length);
  return [
    { name: "paid_from", label: "Paid from", type: "select", required: true, value: offered[0], options: offered.map((w) => [w, names[w]]) },
    offered.includes("supplier") && { name: "vendor_id", label: "Supplier, if on credit", type: "select", options: options.vendors.map((v) => [v.id, v.name]) },
    gst && { name: "gst_rate", label: "GST you claim back", type: "select", required: true, value: "0", options: GST, help: "Added on top of the amount" },
  ].filter(Boolean);
}
export const withGst = (amount, rate) => Number(amount || 0) * (1 + Number(rate || 0) / 100);

// ── Papers ──────────────────────────────────────────────────────────────
const readFile = (file) => new Promise((resolve, reject) => {
  if (file.size > 5 * 1024 * 1024) { reject(new Error("The file is larger than 5 MB. Take a smaller photo or scan.")); return; }
  const reader = new FileReader();
  reader.onload = () => resolve({ name: file.name, type: file.type, data: String(reader.result).split(",")[1] || "" });
  reader.onerror = () => reject(new Error("The file could not be read."));
  reader.readAsDataURL(file);
});

export async function paperForm(view, owner, id, name, kind) {
  const options = await view.get("/options");
  const dialog = openForm({
    title: kind ? `Renew: ${label(options.papers[owner], kind)}` : "Add a paper", note: `For ${name}. You are reminded before it ends.`,
    fields: [
      { name: "kind", label: "Paper", type: "select", required: true, options: options.papers[owner], value: kind },
      { name: "number", label: "Number" }, { name: "issued_on", label: "Valid from", type: "date" }, { name: "expires_on", label: "Valid until", type: "date", help: "Empty only if it never ends" },
      { name: "issuer", label: "Issued by" }, { name: "remind_days", label: "Remind me before (days)", type: "number", value: 30 },
      { name: "file", label: "Photo or scan", type: "file", help: "PDF, JPG or PNG, up to 5 MB" },
      ...(owner === "vehicle" ? [{ name: "cost", label: "What it cost (₹)", type: "number", help: "Leave empty if it is already in your accounts" }, ...paymentFields(options, ["bank", "cash", "supplier"], { gst: true })] : []),
    ],
    onSubmit: async (d) => {
      delete d.file;
      if (!d.cost) for (const key of ["paid_from", "gst_rate", "vendor_id"]) delete d[key];
      const file = dialog.querySelector('[name="file"]').files[0];
      if (file) d.file = await readFile(file);
      await view.post(`/${owner}s/${id}/documents`, d);
      view.toast("Saved");
      view.reload();
    },
  });
}

export async function openPaper(view, id) {
  const { name, type, data } = await view.get(`/documents/${id}/file`);
  const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([bytes], { type }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
}

export const paperActions = (view) => ({
  file: ({ id }) => openPaper(view, id),
  renew: ({ owner, id, name, kind }) => paperForm(view, owner, id, name, kind),
  removePaper: ({ id, name }) => openForm({ title: `Remove ${name}?`, note: "Use this for a wrong entry. An earlier paper of the same kind comes back. Any cost stays in your accounts.", submit: "Remove", onSubmit: () => view.post(`/documents/${id}/remove`).then(view.reload) }),
});

export function paperTable(documents, options, withOwner = false) {
  return table([
    withOwner && ["For", (d) => button(d.owner_name, "owner", { type: d.owner_type, id: d.owner_id })],
    ["Paper", (d) => html`${d.label}${d.number && html`<span class="sub">${d.number}</span>`}`],
    ["Valid until", (d) => (d.expires_on ? date(d.expires_on) : "No end date")],
    ["Left", (d) => (d.status !== "current" || d.days_left === null ? "" : d.days_left < 0 ? html`<span class="late">${-d.days_left} days late</span>` : `${d.days_left} days`)],
    ["Status", (d) => state(d.state)],
    ["", (d) => html`${d.has_file && button("Open file", "file", { id: d.id })}${d.status === "current" && writes() && button("Renew", "renew", { owner: d.owner_type, id: d.owner_id, name: d.owner_name, kind: d.kind })}${
      d.status === "current" && writes() && !withOwner && button("Remove", "removePaper", { id: d.id, name: d.label })}`, "do"],
  ].filter(Boolean), documents, options);
}

export const papersCard = (record, owner) => card("Papers", paperTable(record.documents, "Nothing recorded. Add the insurance, permit and other papers to be reminded before they end."),
  { actions: writes() && button("Add a paper", "addPaper", { owner, id: record.id, name: record.reg_no || record.name }) });

export { today };
