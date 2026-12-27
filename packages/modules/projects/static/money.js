import { GST_RATES, amountInWords } from "/js/india.js";
import { badge, button, card, confirmAction, date, empty, html, money, openForm, openSheet, qty, statement, table, today } from "/js/ui.js";
import { CATEGORIES, nameOf, seesMoney, shortDate } from "./shared.js";

// ── Materials and expenses ──────────────────────────────────────────────
const FROM = { stock: "From your store", paid: "Paid", ap_bill: "Supplier bill", claim: "Employee claim" };

export async function costsSection(view, page) {
  const { p, write } = page;
  const { costs } = await view.get(`/projects/${p.id}/costs`);
  const paid = p.billing_method !== "non_billable";
  page.show(card("Materials and expenses", table([
    ["Date", (c) => date(c.cost_date)],
    ["What", (c) => html`${c.description}<span class="sub">${[c.source_type === "stock" && `${qty(c.net_qty)} ${c.uom}`, c.batch_no && `batch ${c.batch_no}`, c.vendor_name, c.claim_no, c.task_name].filter(Boolean).join(" · ")}</span>`],
    ["Type", (c) => html`${nameOf(CATEGORIES, c.category)}<span class="sub">${FROM[c.source_type] || ""}</span>`],
    seesMoney() && ["Cost before GST", (c) => money(c.amount), "num"],
    paid && ["Customer pays", (c) => (c.status === "reversed" ? "" : c.billing_id ? badge("invoiced") : c.is_billable ? (seesMoney() ? money(c.net_qty * c.bill_rate) : "Yes") : "No"), "num"],
    ["", (c) => (c.status === "reversed" ? badge("cancelled", c.source_type === "stock" ? "Returned" : "Removed") : write && !c.billing_id && (c.source_type === "stock" ? button("Return", "giveback", { id: c.id }) : c.source_type === "paid" && button("Remove", "undo", { id: c.id }))), "do"],
  ].filter(Boolean), costs, { search: costs.length > 8 && "Find a cost", export: `${p.project_no} costs`, empty: empty("Nothing spent yet. Take material from your store or record what you paid, and it counts towards this project.", "", "boxes") }),
  { note: "Everything here is in your accounts and stock at once", actions: write && html`${button("Record expense", "expense")}${button("Use material", "material", {}, "primary")}` }));

  const tasks = { name: "task_id", label: "For task", type: "select", blank: "The whole project", options: p.plan.tasks.map((t) => [t.id, `${t.wbs} ${t.name}`]) };
  const charge = paid ? [{ name: "is_billable", label: p.billing_method === "time_materials" ? "Charge this to the customer" : "Charge this on top of the agreed price", type: "checkbox", value: p.billing_method === "time_materials" }] : [];
  page.actions({
    material: async () => {
      const { items, warehouses } = await view.get("/stock-choices");
      openForm({
        title: "Use material", submit: "Take from store", note: "Stock goes down and its cost is added to this project.",
        fields: [{ name: "item_id", label: "Item", type: "select", required: true, wide: true, options: items.filter((i) => i.available > 0).map((i) => [i.id, `${i.name} (${qty(i.available)} ${i.uom} free)`]) },
          { name: "qty", label: "Quantity", type: "number", required: true }, { name: "warehouse_id", label: "Store", type: "select", required: true, value: warehouses.length === 1 ? warehouses[0].id : warehouses.find((w) => w.name.startsWith("Main"))?.id, options: warehouses.map((w) => [w.id, w.name]) },
          ...(items.some((i) => i.track_batch) ? [{ name: "batch_no", label: "Batch number", help: "Only for items kept by batch." }] : []), ...(items.some((i) => i.track_serial) ? [{ name: "serial_no", label: "Serial number", help: "Only for items kept by serial number." }] : []), tasks, ...charge,
          ...(paid ? [{ name: "bill_rate", label: "Customer pays per unit (₹)", type: "number", help: "If charged. Left empty, your usual price is used." }] : [])],
        onSubmit: (d) => view.post(`/projects/${p.id}/materials`, d).then(view.reload),
      });
    },
    expense: async () => {
      const { vendors } = await view.get("/options");
      openForm({
        title: "Record expense",
        fields: [{ name: "description", label: "What it was for", required: true, wide: true }, { name: "category", label: "Type", type: "select", required: true, value: "expense", options: CATEGORIES.filter(([id]) => id !== "labour") },
          { name: "cost_date", label: "Date", type: "date", required: true, value: today() }, { name: "amount", label: "Amount before GST (₹)", type: "number", required: true },
          { name: "tax_rate", label: "GST you can claim", type: "select", required: true, value: "0", options: GST_RATES },
          { name: "paid_by", label: "How it was paid", type: "select", required: true, value: "bank", options: [["bank", "From the bank"], ["cash", "In cash"], ...(vendors.length ? [["bill", "Supplier's bill, pay later"]] : [])] },
          ...(vendors.length ? [{ name: "vendor_id", label: "Supplier", type: "select", options: vendors.map((v) => [v.id, v.name]), help: "For a bill to pay later." }, { name: "bill_no", label: "Supplier's bill number" }, { name: "tds_rate", label: "TDS you deduct (%)", type: "number", help: "For contractors' bills." }] : []),
          tasks, ...charge],
        live: (d) => (d.amount ? html`<span class="muted">With GST</span> <b>${money(Number(d.amount) * (1 + Number(d.tax_rate || 0) / 100))}</b>` : ""),
        onSubmit: (d) => view.post(`/projects/${p.id}/expenses`, d).then(view.reload),
      });
    },
    giveback: ({ id }) => {
      const c = costs.find((x) => x.id === id);
      openForm({ title: `Return ${c.description}`, submit: "Put back in store", fields: [{ name: "qty", label: `Quantity (${c.uom})`, type: "number", required: true, value: c.net_qty }], onSubmit: (d) => view.post(`/costs/${id}/return`, d).then(view.reload) });
    },
    undo: ({ id }) => confirmAction("Remove this expense?", "The payment is reversed in your accounts too.", "Remove", () => view.post(`/costs/${id}/reverse`).then(view.reload)),
  });
}

// ── Invoices ────────────────────────────────────────────────────────────
export async function invoicesSection(view, page) {
  const { p } = page;
  const b = await view.get(`/projects/${p.id}/billing`);
  const active = p.status !== "cancelled";
  const extras = b.costs.reduce((s, c) => s + c.amount, 0);
  const ready = b.milestones.filter((m) => m.status === "done");
  const costsCard = b.costs.length > 0 && card("Costs to charge", table([["Date", (c) => shortDate(c.cost_date)], ["What", (c) => c.description], ["Quantity", (c) => qty(c.qty), "num"], ["Rate", (c) => money(c.rate), "num"], ["Amount", (c) => money(c.amount), "num"]], b.costs),
    { actions: active && p.billing_method !== "time_materials" && button("Invoice these", "extras", {}, "primary") });
  let next = "";
  if (p.billing_method === "milestone") {
    next = card("Milestones to invoice", table([["Milestone", (m) => html`<b>${m.name}</b>`], ["Due", (m) => date(m.end_date)], ["Amount before GST", (m) => money(m.bill_amount), "num"], ["Status", (m) => (m.status === "done" ? badge("done", "Reached") : badge("draft", "Not reached"))],
      ["", (m) => active && m.status === "done" && button("Invoice", "milestone", { id: m.id }, "primary"), "do"]], b.milestones, p.money.billed_contract ? "Every milestone is invoiced." : "Add milestones with amounts to the plan. Each can be invoiced once it is marked done."),
    { actions: active && ready.length > 1 && button(`Invoice all ${ready.length} reached`, "allMilestones") });
  } else if (p.billing_method === "fixed") {
    next = card("Agreed price", html`${statement([["Agreed price", p.contract_value], ["Invoiced so far", -p.money.billed_contract], ["Left to invoice", b.contract_left, "total"]])}`, { note: `${Math.round(p.plan.progress_pct)}% of the work is done`, actions: active && b.contract_left > 0 && button("Invoice a part", "part", {}, "primary") });
  } else {
    const worth = b.hours.reduce((s, h) => s + h.amount, 0);
    next = card("Hours to charge", table([["Person", (h) => h.person_name], ["Hours", (h) => qty(h.hours), "num"], ["Rate", (h) => (h.rate ? money(h.rate) : html`<span class="late">Not set</span>`), "num"], ["Amount", (h) => money(h.amount), "num"]], b.hours, "No approved hours are waiting to be invoiced."),
      { note: worth + extras > 0 && `${money(worth + extras)} to invoice in all, before GST`, actions: active && (b.hours.length > 0 || b.costs.length > 0) && button("Invoice hours and costs", "used", {}, "primary") });
  }
  page.show(html`${next}${costsCard}
    ${card("Invoices sent", table([["Invoice", (i) => button(i.invoice_no, "print", { id: i.id })], ["Date", (i) => date(i.issue_date)], ["Payment due", (i) => date(i.due_date)], ["Before GST", (i) => money(i.amount), "num"], ["Total", (i) => money(i.grand_total), "num"], ["Still due", (i) => (i.status === "credited" ? "" : money(i.balance_due)), "num"],
      ["Status", (i) => (i.status === "credited" ? html`${badge("cancelled")}<span class="sub">${i.credit_note_no}</span>` : i.balance_due > 0 && i.due_date < today() ? badge("overdue") : badge(i.invoice_status))],
      ["", (i) => i.status !== "credited" && i.balance_due === i.grand_total && button("Cancel", "cancel", { id: i.id, no: i.invoice_no }, "ghost"), "do"]], b.billings, { export: `${p.project_no} invoices`, empty: "No invoices yet." }), { note: "Record payments against these under Accounts" })}`);

  const propose = async (body) => {
    const d = await view.post(`/projects/${p.id}/invoice-preview`, body);
    confirmAction(`Invoice for ${d.customer_name}`, html`<div class="proj-lines-preview">${table([["For", (l) => l.description], ["Qty", (l) => qty(l.qty), "num"], ["Rate", (l) => money(l.unit_price), "num"], ["Amount", (l) => money(l.amount), "num"]], d.lines)}
      ${statement([["Before GST", d.subtotal], [d.other_state ? "IGST" : "CGST and SGST", d.tax_total], ["Total", d.grand_total, "total"]])}<p class="mt-12">Dated ${date(d.issue_date)}, payment due ${date(d.due_date)}.</p></div>`, "Create invoice", async () => {
      const made = await view.post(`/projects/${p.id}/invoices`, body);
      view.toast(`${made.invoice_no} created`);
      view.reload();
    });
  };
  const dates = [{ name: "issue_date", label: "Invoice date", type: "date", required: true, value: today() }, { name: "due_date", label: "Payment due", type: "date", help: "Left empty, 30 days later." }];
  const ask = (title, fields, build) => openForm({ title, submit: "Check invoice", fields: [...fields, ...dates], onSubmit: (d) => propose(build(d)) });
  page.actions({
    milestone: ({ id }) => ask("Invoice milestone", [], (d) => ({ ...d, milestone_ids: [id] })),
    allMilestones: () => ask("Invoice milestones", [], (d) => ({ ...d, milestone_ids: ready.map((m) => m.id) })),
    part: () => ask("Invoice a part", [{ name: "contract_percent", label: "Share of the price (%)", type: "number", help: `Work done so far: ${Math.round(p.plan.progress_pct)}%` }, { name: "contract_amount", label: "Or an amount before GST (₹)", type: "number" }, { name: "note", label: "Text on the invoice", wide: true, value: `${p.name}: part payment` },
      ...(b.costs.length ? [{ name: "costs", label: `Also charge the costs of ${money(extras)}`, type: "checkbox", value: true }] : [])], ({ costs, ...d }) => ({ ...d, cost_ids: costs ? "all" : [] })),
    extras: () => ask("Invoice costs", [], (d) => ({ ...d, cost_ids: "all" })),
    used: () => ask("Invoice hours and costs", [{ name: "hours_until", label: "Hours up to", type: "date", required: true, value: today() }, ...(b.costs.length ? [{ name: "costs", label: `Also charge the costs of ${money(extras)}`, type: "checkbox", value: true }] : [])], ({ costs, ...d }) => ({ ...d, include_hours: true, cost_ids: costs ? "all" : [] })),
    cancel: ({ id, no }) => openForm({ title: `Cancel ${no}?`, tone: "primary", submit: "Cancel invoice", note: "A credit note is made for the full amount. The work on it can be invoiced again.", fields: [{ name: "reason", label: "Reason", required: true, wide: true }], onSubmit: (d) => view.post(`/invoices/${id}/cancel`, d).then(view.reload) }),
    print: ({ id }) => printInvoice(view, id),
  });
}

async function printInvoice(view, id) {
  const d = await view.get(`/invoices/${id}`);
  const place = d.company.address;
  openSheet(html`
    <header><div><h2>${d.company.name}</h2><div>${[place.line1, place.city, place.state, place.pincode].filter(Boolean).join(", ")}</div><div>GSTIN ${d.company.gstin}</div></div>
      <div class="num"><h2>Tax invoice</h2><div>${d.invoice_no}</div><div>${date(d.issue_date)}</div>${d.status === "credited" && html`<b>Cancelled</b>`}</div></header>
    <div class="parties"><div>Billed to<br><b>${d.customer_name}</b>${d.customer_gstin && html`<br>GSTIN ${d.customer_gstin}`}<br>Place of supply: state code ${d.place_of_supply}</div><div class="num">Payment due<br><b>${date(d.due_date)}</b></div></div>
    <div class="table-wrap"><table><thead><tr><th>For</th><th>SAC / HSN</th><th class="num">Qty</th><th class="num">Rate</th><th class="num">GST</th><th class="num">Amount</th></tr></thead>
      <tbody>${d.lines.map((l) => html`<tr><td>${l.description}</td><td>${l.hsn_sac}</td><td class="num">${qty(l.qty)}</td><td class="num">${money(l.unit_price)}</td><td class="num">${qty(l.tax_rate)}%</td><td class="num">${money(l.line_total)}</td></tr>`)}</tbody></table></div>
    <table class="sums"><tbody><tr><td>Before GST</td><td class="num">${money(d.subtotal)}</td></tr>
      ${d.igst_total > 0 ? html`<tr><td>IGST</td><td class="num">${money(d.igst_total)}</td></tr>` : html`<tr><td>CGST</td><td class="num">${money(d.cgst_total)}</td></tr><tr><td>SGST</td><td class="num">${money(d.sgst_total)}</td></tr>`}
      <tr class="total"><td>Total</td><td class="num">${money(d.grand_total)}</td></tr>${d.paid_amount > 0 && html`<tr><td>Received</td><td class="num">${money(d.paid_amount)}</td></tr>`}</tbody></table>
    <p class="mt-16">${amountInWords(d.grand_total)}</p><p class="num" style="margin-top:56px">For ${d.company.name}<br><br><br>Authorised signatory</p>`);
}
