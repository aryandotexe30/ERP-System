import { badge, button, card, confirmAction, html, openForm, table } from "./kit.js";

const IMPORT = "/api/v1/import";
const KINDS = [
  ["items", "Items and stock", "What you buy, make and sell, with the stock you have today"],
  ["customers", "Customers", "Names, GSTIN, address and credit"],
  ["vendors", "Suppliers", "Names, GSTIN, address and days to pay"],
  ["receivables", "Unpaid sales invoices", "What customers still owe you from before. Bring in customers first"],
  ["payables", "Unpaid supplier bills", "What you still owe from before. Bring in suppliers first"],
];
const label = (kind) => KINDS.find(([id]) => id === kind)[1];

const rows = (n) => `${n} ${n === 1 ? "row" : "rows"}`;

const encode = (file) => new Promise((done, fail) => {
  const reader = new FileReader();
  reader.onload = () => done(reader.result.split(",")[1] || "");
  reader.onerror = () => fail(new Error("The file could not be opened."));
  reader.readAsDataURL(file);
});

function sample(kind, columns) {
  const cell = (v) => `"${v.replace(/"/g, '""')}"`;
  const text = [columns.map((c) => cell(c.heading)), columns.map((c) => cell(c.example))].map((r) => r.join(",")).join("\r\n");
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv" }));
  link.download = `${label(kind)}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export async function importTab(view) {
  const [{ kinds }, { warehouses }] = await Promise.all([view.api(`${IMPORT}/guide`), view.api("/api/v1/inventory/warehouses")]);
  view.show(card("Bring in your data", html`<p class="muted">Moving from Tally, Excel or another program? Save the list as an Excel or CSV file and choose it here. It is checked first, and nothing is saved until every row is right.</p>
    ${table([
      ["What", ([, name, note]) => html`<b>${name}</b><span class="sub">${note}</span>`],
      ["Columns", ([id]) => html`<span class="small">${kinds[id].map((c) => (c.required ? `${c.heading} (needed)` : c.heading)).join(", ")}</span>`],
      ["", ([id]) => html`${button("Sample file", "sample", { id })} ${button("Choose file", "choose", { id }, "primary")}`, "do"],
    ], KINDS)}`));
  view.actions = {
    sample: ({ id }) => sample(id, kinds[id]),
    choose: ({ id }) => openForm({
      title: label(id), submit: "Check the file", note: "Nothing is saved yet.",
      fields: [{ name: "file", label: "Excel (.xlsx) or CSV file", type: "file", accept: ".xlsx,.csv,.txt,.xls", wide: true }],
      onSubmit: async ({ file }) => {
        if (!file) throw new Error("Choose a file first.");
        const body = { name: file.name, content: await encode(file) };
        const checked = await view.api(`${IMPORT}/${id}/check`, { method: "POST", body: JSON.stringify(body) });
        view.go(checkedScreen, { id, body, checked, warehouses });
      },
    }),
  };
}

async function checkedScreen(view, { id, body, checked, warehouses }) {
  const { problems, ready_count: ready, ignored } = checked;
  const good = !problems.length;
  view.show(card(body.name, html`<p>${good ? badge("passed", ready === 1 ? "1 row is ready" : `${ready} rows are ready`) : badge("failed", `${problems.length} of ${ready + problems.length} rows need correcting`)}</p>
    <p class="muted small">Columns used: ${checked.columns.join(", ")}.${ignored.length > 0 && ` Left out: ${ignored.join(", ")}.`}</p>
    ${!good && html`<p>Correct these in the file, save it and choose it again.</p>${table([["Row", (p) => p.row, "num"], ["Name", (p) => p.what || "–"], ["What is wrong", (p) => p.problem]], problems, { search: "Find a row", export: "Rows to correct" })}`}`,
    { actions: html`${button("Choose another file", "back")}${good && button(`Bring in ${rows(ready)}`, "save", {}, "primary")}` }));
  const save = async (extra = {}) => {
    const { saved } = await view.api(`${IMPORT}/${id}`, { method: "POST", body: JSON.stringify({ ...body, ...extra }) });
    view.toast(`${rows(saved)} brought in`);
    view.go(importTab);
  };
  const stores = warehouses.filter((w) => w.warehouse_type === "standard").map((w) => [w.id, w.name]);
  view.actions = {
    back: () => view.go(importTab),
    save: () => (id === "items" && checked.columns.includes("Stock in hand")
      ? openForm({ title: "Where is this stock?", submit: `Bring in ${rows(ready)}`, fields: [{ name: "warehouse_id", label: "Warehouse", type: "select", required: true, value: stores[0]?.[0], options: stores }], onSubmit: save })
      : confirmAction(`Bring in ${rows(ready)}?`, `Added to ${label(id).toLowerCase()}.`, "Bring in", () => save())),
  };
}
