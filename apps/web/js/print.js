// One printable document: /print.html?doc=<type>&id=<record id>
import { api, moveOldSession, state } from "./api.js";
import { date, html, qty } from "./ui.js";

const $ = (id) => document.getElementById(id);
const amount = (v) => Number(v || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const rupees = (v) => `₹${amount(v)}`;
const percent = (v) => `${qty(v)}%`;

function companyHead(d, copy) {
  const c = d.company;
  const place = [c.line1, c.line2, [c.city, c.state].filter(Boolean).join(", "), c.pincode && `PIN ${c.pincode}`].filter(Boolean).join(", ");
  const contact = [c.phone && `Phone ${c.phone}`, c.email, c.website].filter(Boolean).join("  |  ");
  const ids = [c.gstin && `GSTIN ${c.gstin}`, c.pan && `PAN ${c.pan}`, c.udyam_no && `Udyam ${c.udyam_no}`].filter(Boolean).join("  |  ");
  return html`<header class="head">
    <div class="seller">${c.logo && html`<img src="${c.logo}" alt="">`}<div><h1>${c.legal_name || c.name}</h1><div>${place}</div><div>${contact}</div><div><b>${ids}</b></div></div></div>
    <div class="title"><h2>${d.title}</h2><div class="number">${d.number}</div>${copy && html`<div class="copy">${copy}</div>`}</div></header>`;
}

function partyBox(label, party, address, full = true) {
  return html`<div><h3>${label}</h3><b>${party.name}</b>${address && html`<div class="lines-text">${address}</div>`}
    ${full && html`${party.state_label && html`<div>State: ${party.state_label}</div>`}${party.gstin && html`<div>GSTIN ${party.gstin}</div>`}${party.phone && html`<div>Phone ${party.phone}</div>`}`}</div>`;
}

function metaList(d) {
  const rows = d.meta.map(([label, value, kind]) => [label, kind === "date" ? date(value) : value]).filter(([, v]) => v);
  if (d.reverse_charge) rows.push(["Reverse charge", d.reverse_charge]);
  return html`<dl>${rows.map(([label, value]) => html`<dt>${label}</dt><dd>${value}</dd>`)}</dl>`;
}

function pricedLines(d) {
  const discounted = d.totals.discount > 0;
  const heads = [["#"], ["Item"], ["HSN/SAC"], ["Quantity", 1], ["Rate ₹", 1], discounted && ["Discount ₹", 1], ["Taxable ₹", 1], ["GST", 1], ["Amount ₹", 1]].filter(Boolean);
  return html`<div class="scroll"><table><thead><tr>${heads.map(([h, num]) => html`<th class="${num && "num"}">${h}</th>`)}</tr></thead><tbody>
    ${d.lines.map((l, i) => html`<tr><td>${i + 1}</td><td>${l.description}${l.sku && html`<small>${l.sku}</small>`}</td><td>${l.hsn}</td><td class="num">${qty(l.qty)} ${l.uom}</td><td class="num">${Number(l.rate).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 4 })}</td>
      ${discounted && html`<td class="num">${amount(l.discount)}</td>`}<td class="num">${amount(l.taxable)}</td><td class="num">${percent(l.tax_rate)}</td><td class="num">${amount(l.total)}</td></tr>`)}</tbody></table></div>`;
}

function totals(d) {
  const t = d.totals;
  const rows = [["Taxable value", t.taxable], ...(d.inter_state ? [["IGST", t.igst]] : [["CGST", t.cgst], ["SGST", t.sgst]])];
  return html`<div class="sum"><div><h3>Amount in words</h3><p class="words">${d.amount_in_words}</p>${taxTable(d)}</div>
    <table><tbody>${rows.map(([label, v]) => html`<tr><td>${label}</td><td class="num">${amount(v)}</td></tr>`)}
      <tr class="grand"><td>Total</td><td class="num">${rupees(t.grand)}</td></tr>
      ${d.paid > 0 && html`<tr><td>Received</td><td class="num">${amount(d.paid)}</td></tr><tr><td><b>Balance due</b></td><td class="num"><b>${rupees(d.balance)}</b></td></tr>`}</tbody></table></div>`;
}

function taxTable(d) {
  const taxes = d.inter_state ? [["IGST ₹", "igst"]] : [["CGST ₹", "cgst"], ["SGST ₹", "sgst"]];
  return html`<table class="hsn"><thead><tr><th>HSN/SAC</th><th class="num">GST</th><th class="num">Taxable ₹</th>${taxes.map(([h]) => html`<th class="num">${h}</th>`)}</tr></thead><tbody>
    ${d.tax_summary.map((s) => html`<tr><td>${s.hsn || "Not set"}</td><td class="num">${percent(s.tax_rate)}</td><td class="num">${amount(s.taxable)}</td>${taxes.map(([, k]) => html`<td class="num">${amount(s[k])}</td>`)}</tr>`)}</tbody></table>`;
}

function challanLines(d) {
  const batches = d.lines.some((l) => l.batch);
  return html`<div class="scroll"><table><thead><tr><th>#</th><th>Item</th><th>HSN/SAC</th>${batches && html`<th>Batch or serial</th>`}<th class="num">Quantity</th></tr></thead><tbody>
    ${d.lines.map((l, i) => html`<tr><td>${i + 1}</td><td>${l.description}<small>${l.sku}</small></td><td>${l.hsn}</td>${batches && html`<td>${l.batch}</td>`}<td class="num">${qty(l.qty)} ${l.uom}</td></tr>`)}</tbody></table></div>`;
}

/** The UPI code, drawn as one path so that it prints sharp. The viewBox leaves the white border that scanners need. */
function payCode(d) {
  const { rows } = d.upi_qr;
  const path = rows.flatMap((row, y) => [...row.matchAll(/1+/g)].map((run) => `M${run.index} ${y}h${run[0].length}v1h-${run[0].length}z`)).join("");
  return html`<figure class="upi"><svg viewBox="-4 -4 ${rows.length + 8} ${rows.length + 8}" shape-rendering="crispEdges" role="img" aria-label="UPI code to pay ${rupees(d.balance)}"><path d="${path}"/></svg><figcaption>Scan with any UPI app<br><b>${rupees(d.balance)}</b></figcaption></figure>`;
}

function foot(d) {
  const c = d.company;
  const bank = [["Bank", [c.bank_name, c.bank_branch].filter(Boolean).join(", ")], ["Account name", c.bank_account_name], ["Account no.", c.bank_account_no], ["IFSC", c.bank_ifsc], ["UPI", c.upi_id]].filter(([, v]) => v);
  const terms = d.terms_key && c[d.terms_key];
  return html`<footer class="foot"><div>${terms && html`<h3>Terms</h3><div class="lines-text">${terms}</div>`}${d.received_by && html`<h3>Received in good condition</h3><br><br>Name, signature and date`}</div>
    <div class="pay">${d.show_bank && bank.length > 0 && html`<div><h3>Pay to</h3><dl>${bank.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl></div>`}${d.upi_qr && payCode(d)}</div>
    <div class="sign"><b>For ${c.legal_name || c.name}</b><div>${c.signatory_name && html`${c.signatory_name}<br>`}Authorised signatory</div></div></footer>`;
}

function render(d, copy) {
  const middle = d.amount !== undefined
    ? html`<div class="amount">${rupees(d.amount)}</div><p class="words">${d.amount_in_words}</p>`
    : d.totals ? html`${pricedLines(d)}${totals(d)}` : challanLines(d);
  const shipTo = d.party.ship_to && d.party.ship_to !== d.party.address;
  $("page").innerHTML = html`${d.notice && html`<p class="notice">${d.notice}</p>`}${companyHead(d, copy)}
    <section class="who">${partyBox(d.party_label, d.party, d.received_by && d.party.ship_to ? d.party.ship_to : d.party.address)}
      ${shipTo && !d.received_by ? partyBox("Ship to", d.party, d.party.ship_to, false) : html`<div></div>`}${metaList(d)}</section>
    ${middle}
    ${d.einvoice && html`<div class="einvoice"><b>e-Invoice</b> IRN ${d.einvoice.irn}<br>Acknowledgement ${d.einvoice.ack_no}, ${d.einvoice.ack_date}</div>`}
    ${foot(d)}`;
  $("page").removeAttribute("aria-busy");
}

function hints(d) {
  const notes = [];
  if (d.company.missing.length) notes.push(`Your ${d.company.missing.join(", ")} will be missing on this document. Add it in Settings, under Company details.`);
  if (d.doc_type === "invoice" && d.lines.some((l) => !l.hsn)) notes.push("Some lines have no HSN or SAC code. Add the code to the item, or to the line when billing a service.");
  if (d.upi_qr && d.balance > 100000) notes.push("Many banks stop UPI payments above ₹1 lakh. The customer may need to pay this one by bank transfer.");
  if (d.payable && d.balance > 0 && !d.company.upi_id) notes.push("Add your UPI ID in Settings, under Company details, and customers can scan a code here to pay.");
  if (d.einvoice_pending) notes.push("This is a normal GST invoice. If e-invoicing applies to your business, register it on the government e-invoice portal and record its IRN before sending it.");
  $("hints").innerHTML = html`${notes.map((n) => html`<p>${n}</p>`)}`;
  $("hints").hidden = !notes.length;
}

function whatsapp(d) {
  const digits = String(d.party.phone || "").replace(/\D/g, "").replace(/^0+/, "");
  if (digits.length < 10) return;
  const total = d.amount ?? d.totals?.grand;
  const text = `Hello, here are the details of ${d.title.toLowerCase()} ${d.number}${total === undefined ? "" : ` for ${rupees(total)}`} from ${d.company.name}. I am attaching the PDF.`;
  $("whatsapp").href = `https://wa.me/${digits.length === 10 ? `91${digits}` : digits}?text=${encodeURIComponent(text)}`;
  $("whatsapp").title = "Save the PDF first, then attach it in WhatsApp";
  $("whatsapp").hidden = false;
}

async function start() {
  const query = new URLSearchParams(location.search);
  const portal = query.has("portal"); // opened by a customer or supplier, with their own sign-in
  if (!portal) await moveOldSession();
  if (!portal && !state.signedIn) throw new Error("Sign in to TarasAI first, then open this document again.");
  const which = `${encodeURIComponent(query.get("doc"))}/${encodeURIComponent(query.get("id"))}`;
  const d = portal ? await (await import("/modules/dms_portals/portal_api.js")).portalApi(`/print/${which}`) : await api(`/api/v1/documents/${which}`);
  document.title = `${d.title} ${d.number}`; // becomes the file name of the PDF
  const draw = () => render(d, d.copies ? $("copy").value : "");
  if (!portal) { hints(d); whatsapp(d); }
  $("copy-box").hidden = !d.copies;
  if (d.doc_type === "challan") $("copy").replaceChildren(...["Original for consignee", "Duplicate for transporter", "Triplicate for consignor"].map((t) => new Option(t)));
  $("copy").onchange = draw;
  draw();
  $("print").onclick = () => window.print();
  $("close").onclick = () => { window.close(); if (!window.closed) location.href = "/"; };
  $("bar").hidden = false;
}

start().catch((err) => {
  $("page").innerHTML = html`<p class="failed" role="alert">${err.message}<br><a href="/">Go to TarasAI</a></p>`;
});
