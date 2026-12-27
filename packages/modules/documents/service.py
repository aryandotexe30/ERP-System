from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.core.audit import AuditService
from packages.core.db.base import DatabaseAdapter
from packages.core.tenancy import TenancyService
from packages.modules.documents import upi
from packages.core.utils import money_float, qty_float, round_money, to_decimal
from packages.modules.documents.india import GST_STATES, rupees_in_words, state_label, validate_gstin

ZERO = Decimal("0")
MAX_LOGO_CHARS = 400_000

ADDRESS_FIELDS = ("line1", "line2", "city", "state", "pincode")
CONTACT_FIELDS = ("phone", "email", "website", "pan", "udyam_no")
BANK_FIELDS = ("bank_name", "bank_account_name", "bank_account_no", "bank_ifsc", "bank_branch", "upi_id")
PRINT_FIELDS = ("logo", "signatory_name", "invoice_terms", "quotation_terms", "purchase_terms")
PROFILE_FIELDS = ADDRESS_FIELDS + CONTACT_FIELDS + BANK_FIELDS + PRINT_FIELDS

INVOICE_TITLES = {
    "tax_invoice": "Tax Invoice",
    "credit_note": "Credit Note",
    "debit_note": "Debit Note",
    "proforma": "Proforma Invoice",
}


class DocumentsService:
    """Turns saved records into printable documents, and keeps the company details shown on them."""

    def __init__(self, db: DatabaseAdapter, tenancy: TenancyService, audit: AuditService) -> None:
        self.db = db
        self.tenancy = tenancy
        self.audit = audit
        self._builders = {
            "invoice": self._invoice,
            "quotation": self._quotation,
            "sales_order": self._sales_order,
            "challan": self._challan,
            "purchase_order": self._purchase_order,
            "debit_note": self._supplier_debit_note,
            "receipt": self._receipt,
        }

    # ── Company details ────────────────────────────────────────────────────
    def get_profile(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        company = self.tenancy.get_company(tenant_id, company_id)
        if not company:
            raise KeyError("Company not found")
        details = company["address"]
        profile = {
            "id": company["id"],
            "name": company["name"],
            "legal_name": company["legal_name"],
            "gstin": company["tax_id"],
            "state_code": company["state_code"],
        }
        profile.update({f: details.get(f, "") for f in PROFILE_FIELDS})
        needed = {"line1": "address", "city": "city", "pincode": "PIN code", "gstin": "GSTIN", "phone": "phone number", "bank_account_no": "bank account"}
        profile["missing"] = [label for field, label in needed.items() if not profile[field]]
        return profile

    def update_profile(self, tenant_id: str, company_id: str, changes: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            old = self.get_profile(tenant_id, company_id)
            new = dict(old)
            for field in ("name", "legal_name", "gstin", "state_code") + PROFILE_FIELDS:
                if field in changes:
                    new[field] = str(changes[field] or "").strip()
            if not new["name"]:
                raise ValueError("Company name is required")
            new["legal_name"] = new["legal_name"] or new["name"]
            if "gstin" in changes:
                new["gstin"] = validate_gstin(new["gstin"])
                if new["gstin"]:
                    new["state_code"] = new["gstin"][:2]
            if new["state_code"] not in GST_STATES:
                raise ValueError("Choose the state your company is registered in")
            if "state_code" in changes or "gstin" in changes:
                new["state"] = GST_STATES[new["state_code"]]
            if new["pincode"] and not re.fullmatch(r"[1-9][0-9]{5}", new["pincode"]):
                raise ValueError("PIN code should have 6 digits")
            logo = new["logo"]
            if logo and not re.fullmatch(r"data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+", logo):
                raise ValueError("The logo should be a PNG, JPG or WebP picture")
            if len(logo) > MAX_LOGO_CHARS:
                raise ValueError("The logo is too large. Use a picture smaller than 300 KB")
            if new["upi_id"] and "upi_id" in changes and not upi.valid_id(new["upi_id"]):
                raise ValueError("The UPI ID should look like name@bank")
            company = self.tenancy.get_company(tenant_id, company_id)
            assert company is not None
            details = {**company["address"], **{f: new[f] for f in PROFILE_FIELDS}}
            self.db.execute(
                "UPDATE core_companies SET name = ?, legal_name = ?, tax_id = ?, state_code = ?, address_json = ? WHERE tenant_id = ? AND id = ?",
                (new["name"], new["legal_name"], new["gstin"], new["state_code"], json.dumps(details), tenant_id, company["id"]),
            )
            hidden = ("missing", "logo")
            self.audit.log(
                tenant_id, actor_id, "company.profile_updated", "core_company", company["id"],
                old_values={k: v for k, v in old.items() if k not in hidden and v != new[k]},
                new_values={k: v for k, v in new.items() if k not in hidden and v != old[k]},
            )
        return self.get_profile(tenant_id, company_id)

    # ── Printable documents ────────────────────────────────────────────────
    def build(self, tenant_id: str, company_id: str, doc_type: str, record_id: str) -> Dict[str, Any]:
        builder = self._builders.get(doc_type)
        if not builder:
            raise KeyError(f"Unknown document type: {doc_type}")
        doc = builder(tenant_id, company_id, record_id)
        doc["doc_type"] = doc_type
        doc["company"] = self.get_profile(tenant_id, company_id)
        doc["company"]["state_label"] = state_label(doc["company"]["state_code"])
        if doc_type == "invoice" and doc["show_bank"] and doc["payable"] and doc["balance"] > 0:
            doc["upi_qr"] = upi.payment_qr(doc["company"]["upi_id"], doc["company"]["legal_name"], doc["balance"], doc["number"])
        return doc

    def _record(self, table: str, label: str, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        row = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, record_id))
        if not row:
            raise KeyError(f"{label} not found")
        return row

    def _items(self, tenant_id: str, item_ids: List[Optional[str]]) -> Dict[str, Dict[str, Any]]:
        found = {}
        for item_id in {i for i in item_ids if i}:
            row = self.db.fetchone("SELECT id, sku, name, uom, hsn_sac FROM inv_items WHERE tenant_id = ? AND id = ?", (tenant_id, item_id))
            if row:
                found[item_id] = row
        return found

    def _customer(self, tenant_id: str, customer_id: str, fallback_name: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id)) or {}
        return {
            "name": row.get("name") or fallback_name,
            "address": row.get("billing_address", ""),
            "ship_to": row.get("shipping_address") or row.get("billing_address", ""),
            "gstin": row.get("gstin", ""),
            "state_label": state_label(row.get("state_code")),
            "phone": row.get("phone", ""),
            "email": row.get("email", ""),
        }

    def _lines(self, tenant_id: str, rows: List[Dict[str, Any]], price_key: str, inter_state: bool, discount_pct: Decimal = ZERO) -> Dict[str, Any]:
        """Line table, GST split and HSN summary shared by every priced document."""
        items = self._items(tenant_id, [r.get("item_id") for r in rows])
        lines = []
        by_hsn: Dict[Any, Dict[str, Any]] = {}
        taxable_total = tax_total = ZERO
        for r in rows:
            item = items.get(r.get("item_id") or "", {})
            qty, price, rate = to_decimal(r["qty"]), to_decimal(r[price_key]), to_decimal(r["tax_rate"])
            gross = round_money(qty * price)
            if discount_pct:
                taxable = round_money(qty * price * (1 - discount_pct / 100))
            else:
                taxable = round_money(qty * price - to_decimal(r.get("discount_amount", 0)))
            tax = to_decimal(r["tax_amount"]) if r.get("tax_amount") is not None else round_money(taxable * rate / 100)
            description = r["description"]
            if item and description in (item["id"], item["sku"]):
                description = item["name"]
            hsn = r.get("hsn_sac") or item.get("hsn_sac", "")
            lines.append({
                "sku": item.get("sku", ""), "description": description, "hsn": hsn, "qty": qty_float(qty),
                "uom": item.get("uom", ""), "rate": qty_float(price), "discount": money_float(gross - taxable),
                "taxable": money_float(taxable), "tax_rate": float(rate), "tax": money_float(tax), "total": money_float(taxable + tax),
            })
            bucket = by_hsn.setdefault((hsn, rate), {"taxable": ZERO, "tax": ZERO})
            bucket["taxable"] += taxable
            bucket["tax"] += tax
            taxable_total += taxable
            tax_total += tax
        summary, seen = [], ZERO
        for (hsn, rate), sums in sorted(by_hsn.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            # The document splits its whole tax in two. Each row takes its share of that split, so the rows add up to it exactly.
            before, seen = seen, seen + sums["tax"]
            cgst = ZERO if inter_state else round_money(seen / 2) - round_money(before / 2)
            summary.append({
                "hsn": hsn, "tax_rate": float(rate), "taxable": money_float(sums["taxable"]), "cgst": money_float(cgst),
                "sgst": money_float(ZERO if inter_state else sums["tax"] - cgst), "igst": money_float(sums["tax"] if inter_state else ZERO),
                "tax": money_float(sums["tax"]),
            })
        cgst_total = ZERO if inter_state else round_money(tax_total / 2)
        grand = taxable_total + tax_total
        return {
            "lines": lines,
            "tax_summary": summary,
            "totals": {
                "taxable": money_float(taxable_total), "discount": money_float(sum((to_decimal(l["discount"]) for l in lines), ZERO)),
                "cgst": money_float(cgst_total), "sgst": money_float(ZERO if inter_state else tax_total - cgst_total),
                "igst": money_float(tax_total if inter_state else ZERO), "tax": money_float(tax_total), "grand": money_float(grand),
            },
            "inter_state": inter_state,
            "amount_in_words": rupees_in_words(grand),
        }

    def _inter_state(self, tenant_id: str, company_id: str, other_state: Any) -> bool:
        company = self.tenancy.get_company(tenant_id, company_id) or {}
        return bool(other_state) and str(other_state) != str(company.get("state_code"))

    def _invoice(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        inv = self._record("fin_ar_invoices", "Invoice", tenant_id, company_id, record_id)
        rows = self.db.fetchall("SELECT * FROM fin_ar_invoice_lines WHERE tenant_id = ? AND invoice_id = ?", (tenant_id, record_id))
        body = self._lines(tenant_id, rows, "unit_price", inv["company_state"] != inv["place_of_supply"])
        body["totals"].update({
            "taxable": money_float(inv["subtotal"]), "tax": money_float(inv["tax_total"]), "cgst": money_float(inv["cgst_total"]),
            "sgst": money_float(inv["sgst_total"]), "igst": money_float(inv["igst_total"]), "grand": money_float(inv["grand_total"]),
        })
        body["amount_in_words"] = rupees_in_words(inv["grand_total"])
        meta = [["Date", inv["issue_date"], "date"], ["Due date", inv["due_date"], "date"], ["Place of supply", state_label(inv["place_of_supply"]), ""]]
        ref_type, ref_id = inv.get("ref_type"), inv.get("ref_id")
        if ref_type == "sales_order":
            order = self.db.fetchone("SELECT * FROM sales_orders WHERE tenant_id = ? AND id = ?", (tenant_id, ref_id))
            dispatch = self.db.fetchone("SELECT challan_no, carrier, tracking_no FROM sales_deliveries WHERE tenant_id = ? AND invoice_id = ?", (tenant_id, record_id))
            if order:
                meta += [["Order no.", order["order_no"], ""], *self._customer_po(order)]
            if dispatch:
                meta.append(["Challan no.", dispatch["challan_no"], ""])
                transport = " ".join(x for x in (dispatch["carrier"], dispatch["tracking_no"]) if x)
                if transport:
                    meta.append(["Transport", transport, ""])
        original = self._original_invoice(tenant_id, ref_type, ref_id) if inv["invoice_type"] == "credit_note" else None
        if original:
            meta.append(["Against invoice", f"{original['invoice_no']} dated {original['issue_date']}", ""])
        if inv["invoice_type"] == "credit_note":
            meta = [m for m in meta if m[0] != "Due date"]
        customer = self._customer(tenant_id, inv["customer_id"], inv["customer_name"])
        customer["name"] = inv["customer_name"]
        customer["gstin"] = inv["customer_gstin"] or customer["gstin"]
        registered = inv.get("irn_status") == "registered"
        paid = to_decimal(inv["paid_amount"])
        return {
            "title": INVOICE_TITLES.get(inv["invoice_type"], "Invoice"),
            "number": inv["invoice_no"],
            "party_label": "Bill to",
            "party": customer,
            "meta": meta,
            "terms_key": "invoice_terms",
            "copies": inv["invoice_type"] == "tax_invoice",
            "reverse_charge": "No",
            "paid": money_float(paid),
            "balance": money_float(to_decimal(inv["grand_total"]) - paid),
            "show_bank": inv["invoice_type"] in ("tax_invoice", "proforma", "debit_note"),
            "payable": inv["invoice_type"] in ("tax_invoice", "debit_note") and inv["status"] not in ("draft", "cancelled"),
            "einvoice": {"irn": inv["irn"], "ack_no": inv.get("irp_ack_no"), "ack_date": inv.get("irp_ack_date")} if registered else None,
            "einvoice_pending": bool(customer["gstin"]) and inv.get("irn_status") == "pending_irp",
            **body,
        }

    @staticmethod
    def _customer_po(order: Dict[str, Any]) -> List[List[str]]:
        """The customer's own order number, which their accounts department looks for on a bill."""
        rows = [["Your PO no.", order["customer_po_no"], ""], ["Your PO date", order["customer_po_date"], "date"]]
        return [r for r in rows if r[1]]

    def _original_invoice(self, tenant_id: str, ref_type: Optional[str], ref_id: Optional[str]) -> Optional[Dict[str, Any]]:
        if ref_type != "rma":
            return None
        rma = self.db.fetchone("SELECT order_id FROM sales_rmas WHERE tenant_id = ? AND id = ?", (tenant_id, ref_id))
        if not rma or not rma["order_id"]:
            return None
        return self.db.fetchone(
            "SELECT invoice_no, issue_date FROM fin_ar_invoices WHERE tenant_id = ? AND ref_type = 'sales_order' AND ref_id = ? ORDER BY created_at LIMIT 1",
            (tenant_id, rma["order_id"]),
        )

    def _quotation(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        quote = self._record("sales_quotations", "Quotation", tenant_id, company_id, record_id)
        customer = self._customer(tenant_id, quote["customer_id"], quote["customer_name"])
        state = self.db.fetchone("SELECT state_code FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, quote["customer_id"])) or {}
        body = self._lines(
            tenant_id, json.loads(quote["lines_json"]), "unit_price",
            self._inter_state(tenant_id, company_id, state.get("state_code")), to_decimal(quote["discount_pct"]),
        )
        meta = [["Date", quote["created_at"][:10], "date"]]
        if quote.get("valid_until"):
            meta.append(["Valid until", quote["valid_until"], "date"])
        return {
            "title": "Quotation", "number": quote["quote_no"], "party_label": "Quotation for", "party": customer,
            "meta": meta, "terms_key": "quotation_terms", "show_bank": True, **body,
        }

    def _sales_order(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        order = self._record("sales_orders", "Sales order", tenant_id, company_id, record_id)
        rows = self.db.fetchall("SELECT * FROM sales_order_lines WHERE tenant_id = ? AND order_id = ?", (tenant_id, record_id))
        state = self.db.fetchone("SELECT state_code FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, order["customer_id"])) or {}
        return {
            "title": "Sales Order", "number": order["order_no"], "party_label": "Customer",
            "party": self._customer(tenant_id, order["customer_id"], order["customer_name"]),
            "meta": [["Date", order["order_date"], "date"], *self._customer_po(order)], "terms_key": "quotation_terms", "show_bank": True,
            **self._lines(tenant_id, rows, "unit_price", self._inter_state(tenant_id, company_id, state.get("state_code"))),
        }

    def _challan(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        dispatch = self._record("sales_deliveries", "Delivery challan", tenant_id, company_id, record_id)
        order = self._record("sales_orders", "Sales order", tenant_id, company_id, dispatch["order_id"])
        moved = self.db.fetchall(
            "SELECT item_id, batch_no, serial_no, qty_delta FROM inv_stock_ledger WHERE tenant_id = ? AND ref_type = 'delivery' AND ref_id = ? ORDER BY seq",
            (tenant_id, record_id),
        )
        items = self._items(tenant_id, [m["item_id"] for m in moved])
        lines = [
            {
                "sku": items[m["item_id"]]["sku"], "description": items[m["item_id"]]["name"], "hsn": items[m["item_id"]]["hsn_sac"],
                "batch": m["batch_no"] or m["serial_no"] or "", "qty": abs(qty_float(m["qty_delta"])), "uom": items[m["item_id"]]["uom"],
            }
            for m in moved if m["item_id"] in items
        ]
        meta = [["Date", dispatch["dispatch_date"], "date"], ["Order no.", order["order_no"], ""], *self._customer_po(order)]
        if dispatch["invoice_id"]:
            invoice = self.db.fetchone("SELECT invoice_no FROM fin_ar_invoices WHERE tenant_id = ? AND id = ?", (tenant_id, dispatch["invoice_id"]))
            if invoice:
                meta.append(["Invoice no.", invoice["invoice_no"], ""])
        if dispatch["carrier"]:
            meta.append(["Transporter", dispatch["carrier"], ""])
        if dispatch["tracking_no"]:
            meta.append(["Vehicle / LR no.", dispatch["tracking_no"], ""])
        return {
            "title": "Delivery Challan", "number": dispatch["challan_no"], "party_label": "Deliver to",
            "party": self._customer(tenant_id, order["customer_id"], order["customer_name"]), "meta": meta,
            "lines": lines, "received_by": True, "copies": True,
        }

    def _purchase_order(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        po = self._record("proc_purchase_orders", "Purchase order", tenant_id, company_id, record_id)
        rows = self.db.fetchall("SELECT * FROM proc_po_lines WHERE tenant_id = ? AND po_id = ?", (tenant_id, record_id))
        vendor = self.db.fetchone("SELECT * FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, po["vendor_id"])) or {}
        gstin = vendor.get("gstin_tax_id", "")
        vendor_state = vendor.get("state_code") or gstin[:2]
        meta = [["Date", po["order_date"], "date"], ["Deliver by", po["expected_date"], "date"]]
        if vendor.get("payment_terms_days") is not None:
            meta.append(["Payment terms", f"{vendor['payment_terms_days']} days", ""])
        notice = {
            "pending_approval": "Waiting for approval. Do not send to the supplier yet.",
            "rejected": "This purchase order was rejected.",
            "cancelled": "This purchase order is cancelled.",
        }.get(po["status"])
        return {
            "title": "Purchase Order", "number": po["po_no"], "party_label": "Supplier",
            "party": {
                "name": po["vendor_name"], "address": vendor.get("address", ""), "ship_to": "", "gstin": gstin,
                "state_label": state_label(vendor_state), "phone": vendor.get("phone", ""), "email": vendor.get("email", ""),
            },
            "meta": meta, "terms_key": "purchase_terms", "notice": notice,
            **self._lines(tenant_id, rows, "unit_cost", self._inter_state(tenant_id, company_id, vendor_state)),
        }

    def _supplier_debit_note(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        """Sent to a supplier with goods that go back: what is taken off their account, and against which of their bills."""
        note = self._record("fin_ap_bills", "Debit note", tenant_id, company_id, record_id)
        if note["bill_type"] != "debit_note":
            raise KeyError("Debit note not found")
        rows = self.db.fetchall("SELECT * FROM fin_ap_bill_lines WHERE tenant_id = ? AND bill_id = ?", (tenant_id, record_id))
        vendor = self.db.fetchone("SELECT * FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, note["vendor_id"])) or {}
        gstin = vendor.get("gstin_tax_id", "")
        vendor_state = vendor.get("state_code") or gstin[:2]
        meta = [["Date", note["bill_date"], "date"]]
        back = self.db.fetchone("SELECT return_no, grn_id FROM proc_returns WHERE tenant_id = ? AND id = ?", (tenant_id, note["ref_id"])) if note["ref_type"] == "purchase_return" else None
        if back:
            meta.append(["Return no.", back["return_no"], ""])
            grn = self.db.fetchone("SELECT grn_no FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, back["grn_id"])) if back["grn_id"] else None
            bill = self.db.fetchone(
                "SELECT vendor_invoice_no FROM fin_ap_bills WHERE tenant_id = ? AND grn_id = ? AND vendor_invoice_no <> '' AND status <> 'cancelled' LIMIT 1", (tenant_id, back["grn_id"]),
            ) if grn else None
            if grn:
                meta.append(["Goods receipt no.", grn["grn_no"], ""])
            if bill:
                meta.append(["Against your invoice", bill["vendor_invoice_no"], ""])
        return {
            "title": "Debit Note", "number": note["bill_no"], "party_label": "Supplier",
            "party": {
                "name": note["vendor_name"], "address": vendor.get("address", ""), "ship_to": "", "gstin": gstin,
                "state_label": state_label(vendor_state), "phone": vendor.get("phone", ""), "email": vendor.get("email", ""),
            },
            "meta": meta,
            **self._lines(tenant_id, rows, "unit_cost", self._inter_state(tenant_id, company_id, vendor_state)),
        }

    def _receipt(self, tenant_id: str, company_id: str, record_id: str) -> Dict[str, Any]:
        pay = self._record("fin_payments", "Payment", tenant_id, company_id, record_id)
        inbound = pay["direction"] == "inbound"
        against = ""
        if pay["invoice_id"]:
            inv = self.db.fetchone("SELECT invoice_no, customer_name FROM fin_ar_invoices WHERE tenant_id = ? AND id = ?", (tenant_id, pay["invoice_id"])) or {}
            against, name = inv.get("invoice_no", ""), inv.get("customer_name", "")
        elif pay["bill_id"]:
            bill = self.db.fetchone("SELECT bill_no, vendor_invoice_no, vendor_name FROM fin_ap_bills WHERE tenant_id = ? AND id = ?", (tenant_id, pay["bill_id"])) or {}
            against, name = bill.get("vendor_invoice_no") or bill.get("bill_no", ""), bill.get("vendor_name", "")
        else:
            table = "sales_customers" if pay["party_type"] == "customer" else "proc_vendors"
            name = (self.db.fetchone(f"SELECT name FROM {table} WHERE tenant_id = ? AND id = ?", (tenant_id, pay["party_id"])) or {}).get("name", "")
        party = self._customer(tenant_id, pay["party_id"], name) if inbound else {"name": name}
        meta = [["Date", pay["payment_date"], "date"], ["Paid by", str(pay["payment_mode"]).replace("_", " ").capitalize(), ""]]
        if pay["cheque_no"]:
            meta.append(["Cheque no.", pay["cheque_no"], ""])
        if pay["reference"]:
            meta.append(["Reference", pay["reference"], ""])
        if against:
            meta.append(["Against invoice", against, ""])
        return {
            "title": "Payment Receipt" if inbound else "Payment Voucher", "number": pay["payment_no"],
            "party_label": "Received from" if inbound else "Paid to", "party": party, "meta": meta,
            "amount": money_float(pay["amount"]), "amount_in_words": rupees_in_words(pay["amount"]),
            "notice": "Post-dated cheque, not cleared yet." if pay["status"] == "pdc_pending" else None,
        }
