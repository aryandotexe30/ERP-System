from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import round_money
from packages.modules.dms_portals.common import Actor, choice, dt, iso_date, json, new_id, number, required, text, to_decimal, utc_now_iso
from packages.modules.dms_portals.portal_views import PortalViewsMixin


class PortalStaffMixin(PortalViewsMixin):
    """The company's side of the portals: price requests, and what customers and suppliers sent in."""

    # ── What came in ───────────────────────────────────────────────────────
    def portal_waiting(self, tid: str, cid: str) -> Dict[str, Any]:
        customers, suppliers = self._parties(tid, cid, "customer"), self._parties(tid, cid, "supplier")
        orders = {r["id"]: r for r in self._rows("proc_purchase_orders", tid, company_id=cid)} if suppliers else {}
        quotes = {r["id"]: r for r in self._rows("sales_quotations", tid, company_id=cid)} if customers else {}
        name = lambda parties, pid: parties.get(pid, {}).get("name", "Removed")  # noqa: E731
        po = lambda pid: orders.get(pid, {}).get("po_no", "")  # noqa: E731
        return {
            "invoices": [{**{k: r[k] for k in ("id", "invoice_no", "invoice_date", "status", "reason", "document_id", "po_id", "created_at")}, "amount": float(r["amount"]), "supplier": name(suppliers, r["vendor_id"]), "po_no": po(r["po_id"]),
                          "receipts": self._open_receipts(tid, cid, r["po_id"]) if r["status"] == "submitted" else []} for r in self._rows("dms_supplier_invoices", tid, "created_at DESC", company_id=cid)[:100]],
            "requests": [{**self._ticket(r), "customer": name(customers, r["customer_id"])} for r in self._rows("dms_portal_requests", tid, "status DESC, updated_at DESC", company_id=cid)[:100]],
            "shipments": [{**{k: r[k] for k in ("id", "asn_no", "ship_date", "arrival_date", "carrier", "tracking_no", "status")}, "lines": json.loads(r["lines_json"]), "supplier": name(suppliers, r["vendor_id"]), "po_no": po(r["po_id"])}
                          for r in self._rows("dms_asns", tid, "status DESC, arrival_date", company_id=cid)[:100]],
            "order_replies": [{**{k: r[k] for k in ("po_id", "response", "promised_date", "note", "replied_by", "created_at")}, "supplier": name(suppliers, r["vendor_id"]), "po_no": po(r["po_id"]),
                               "expected_date": orders.get(r["po_id"], {}).get("expected_date")} for r in self._rows("dms_po_replies", tid, "created_at DESC", company_id=cid)[:100]],
            "quote_replies": [{**{k: r[k] for k in ("quote_id", "response", "note", "replied_by", "created_at")}, "customer": name(customers, r["customer_id"]), "quote_no": quotes.get(r["quote_id"], {}).get("quote_no", ""),
                               "amount": float(quotes.get(r["quote_id"], {}).get("grand_total", 0))} for r in self._rows("dms_quote_replies", tid, "created_at DESC", company_id=cid)[:100]],
        }

    # ── Customer requests kept here when Support is not installed ──────────
    def portal_request(self, tid: str, cid: str, request_id: str) -> Dict[str, Any]:
        row = self._get("dms_portal_requests", tid, cid, request_id, "Request")
        return {**self._ticket(row, [{**m, "text": m["body"]} for m in self._rows("dms_portal_messages", tid, "created_at, id", request_id=row["id"])]), "customer": self._parties(tid, cid, "customer").get(row["customer_id"], {}).get("name", "")}

    def answer_request(self, tid: str, cid: str, who: Actor, request_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, text="A reply")
        with self.db.transaction(tid):
            row = self._get("dms_portal_requests", tid, cid, request_id, "Request")
            self._add_message(tid, row["id"], who.name, False, text(data["text"], 4000), "closed" if data.get("close") else "open")
            self._log(tid, who.id, "request_answered", "dms_portal_request", row["id"])
        return self.portal_request(tid, cid, request_id)

    # ── Shipments ──────────────────────────────────────────────────────────
    def shipment_arrived(self, tid: str, cid: str, who: Actor, asn_id: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("dms_asns", tid, cid, asn_id, "Shipment")
            self._update("dms_asns", tid, row["id"], {"status": "arrived"})
            self._log(tid, who.id, "shipment_arrived", "dms_asn", row["id"])
        return {"id": row["id"], "status": "arrived"}

    def _on_goods(self, tid: str, cid: str, d: Dict[str, Any]) -> None:
        """Receiving goods settles the oldest shipment that was announced for the order."""
        super()._on_goods(tid, cid, d)
        coming = self._rows("dms_asns", tid, "arrival_date, created_at", company_id=cid, po_id=d["po_id"], status="on_the_way")
        if coming:
            self._update("dms_asns", tid, coming[0]["id"], {"status": "arrived"})

    # ── Supplier invoices ──────────────────────────────────────────────────
    def _open_receipts(self, tid: str, cid: str, po_id: str) -> List[Dict[str, Any]]:
        """Goods received for the order that have no bill yet, with what we expect to be charged."""
        billed = {b["grn_id"] for b in self._rows("fin_ap_bills", tid, company_id=cid, po_id=po_id) if b["status"] != "cancelled"}
        lines = self._rows("proc_po_lines", tid, po_id=po_id)
        rates = {l[key]: to_decimal(l["tax_rate"]) for key in ("item_id", "id") for l in lines}  # receipts from before part deliveries name only the item
        out = []
        for grn in self._rows("proc_grns", tid, "created_at", company_id=cid, po_id=po_id):
            if grn["id"] not in billed:
                total = Decimal("0")
                for line in self._rows("proc_grn_lines", tid, grn_id=grn["id"]):
                    base = round_money(to_decimal(line["qty_received"]) * to_decimal(line["unit_cost"]))
                    total += base + round_money(base * rates.get(line.get("po_line_id") or line["item_id"], Decimal("18")) / 100)
                out.append({"id": grn["id"], "grn_no": grn["grn_no"], "receipt_date": grn["receipt_date"], "expected": float(total)})
        return out

    def accept_supplier_invoice(self, tid: str, cid: str, who: Actor, invoice_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Turn a supplier's invoice into a bill for goods that were received."""
        who.need("procurement.write")
        tds = number(data.get("tds_rate") or 0, "TDS")
        if tds > 30:
            raise ValueError("TDS must be 30% or less")
        with self.db.transaction(tid):
            row = self._get("dms_supplier_invoices", tid, cid, invoice_id, "Invoice")
            self.db.lock_row("proc_purchase_orders", tid, row["po_id"])
            row = self._get("dms_supplier_invoices", tid, cid, invoice_id, "Invoice")
            if row["status"] != "submitted":
                raise ValueError("This invoice has already been dealt with")
            receipt = next((r for r in self._open_receipts(tid, cid, row["po_id"]) if r["id"] == text(data.get("grn_id"))), None)
            if not receipt:
                raise ValueError("Choose goods that were received and have no bill yet")
            if abs(to_decimal(row["amount"]) - to_decimal(receipt["expected"])) > 1 and not data.get("accept_difference"):
                raise ValueError(f"The invoice says ₹{float(row['amount']):,.2f}, but these goods come to ₹{receipt['expected']:,.2f}. Tick the box to go on, and only the value of the goods is billed")
            bill = self.services["procurement"].create_3way_matched_bill(tid, cid, receipt["id"], row["invoice_no"], float(tds), who.id)
            self._update("dms_supplier_invoices", tid, row["id"], {"status": "accepted", "bill_id": bill["id"], "decided_by": who.id, "decided_at": utc_now_iso()})
            self._log(tid, who.id, "invoice_accepted", "dms_supplier_invoice", row["id"], {"bill_id": bill["id"]})
        return {"id": row["id"], "status": "accepted", "bill_no": bill["bill_no"], "due_date": bill["due_date"]}

    def reject_supplier_invoice(self, tid: str, cid: str, who: Actor, invoice_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        who.need("procurement.write")
        required(data, reason="A reason")
        with self.db.transaction(tid):
            row = self._get("dms_supplier_invoices", tid, cid, invoice_id, "Invoice")
            self.db.lock_row("proc_purchase_orders", tid, row["po_id"])
            if self._get("dms_supplier_invoices", tid, cid, invoice_id, "Invoice")["status"] != "submitted":
                raise ValueError("This invoice has already been dealt with")
            self._update("dms_supplier_invoices", tid, row["id"], {"status": "rejected", "reason": text(data["reason"], 500), "decided_by": who.id, "decided_at": utc_now_iso()})
            self._log(tid, who.id, "invoice_rejected", "dms_supplier_invoice", row["id"], {"reason": text(data["reason"], 500)})
        return {"id": row["id"], "status": "rejected"}

    # ── Price requests ─────────────────────────────────────────────────────
    def list_price_requests(self, tid: str, cid: str) -> Dict[str, Any]:
        suppliers = self._parties(tid, cid, "supplier")
        if not self.has_table("proc_rfqs"):
            return {"requests": [], "suppliers": [], "items": []}
        out = []
        for rfq in self._rows("proc_rfqs", tid, "created_at DESC", company_id=cid):
            invites = self._rows("dms_rfq_invites", tid, "created_at", rfq_id=rfq["id"])
            prices = self.services["procurement"].compare_rfq_quotes(tid, rfq["id"])
            asked_for = self._row("proc_requisitions", tid, id=rfq["requisition_id"]) if rfq["requisition_id"] else None
            out.append({
                "id": rfq["id"], "rfq_no": rfq["rfq_no"], "title": rfq["title"], "status": rfq["status"], "created_at": rfq["created_at"], "awarded_vendor_id": rfq["awarded_vendor_id"],
                "reply_by": max((i["reply_by"] for i in invites if i["reply_by"]), default=None), "items": self._rfq_items(tid, rfq),
                "lines": [{"item_id": i["item_id"], "qty": float(i["qty"])} for i in json.loads(rfq["items_json"]) if i.get("item_id")],
                "requisition": {"id": asked_for["id"], "req_no": asked_for["req_no"]} if asked_for else None, "order": self.services["procurement"].order_from_prices(tid, rfq["id"]),
                "asked": [{"vendor_id": i["vendor_id"], "name": suppliers.get(i["vendor_id"], {}).get("name", "Removed"), "status": i["status"]} for i in invites],
                "prices": [{k: p[k] for k in ("vendor_id", "vendor_name", "landed_total", "vendor_score", "lead_time_days", "notes")} | {"price": float(p["unit_price_total"]), "freight": float(p["freight_cost"])} for p in prices],
            })
        with_login = {a["party_id"] for a in self._rows("dms_portal_accounts", tid, company_id=cid, kind="supplier") if a["status"] != "disabled"}
        items = self._rows("inv_items", tid, "name", company_id=cid) if self.has_table("inv_items") else []
        return {"requests": out, "suppliers": [{"id": s["id"], "name": s["name"], "has_login": s["id"] in with_login} for s in suppliers.values()], "items": [{k: i[k] for k in ("id", "sku", "name", "uom")} for i in items]}

    def create_price_request(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        who.need("procurement.write")
        required(data, title="A title", items="At least one item", vendor_ids="At least one supplier")
        reply_by = iso_date(data["reply_by"], "Answer by") if data.get("reply_by") else None
        if reply_by and reply_by < dt.date.today().isoformat():
            raise ValueError("The date to answer by has passed")
        items = []
        for line in data["items"]:
            item = self._row("inv_items", tid, company_id=cid, id=text(line.get("item_id")))
            if not item:
                raise KeyError("Item not found")
            items.append({"item_id": item["id"], "sku": item["sku"], "name": item["name"], "qty": float(number(line.get("qty"), "Quantity", above_zero=True)), "note": text(line.get("note"), 200)})
        with self.db.transaction(tid):
            suppliers = self._parties(tid, cid, "supplier")
            chosen = list(dict.fromkeys(text(v) for v in data["vendor_ids"]))
            if any(v not in suppliers for v in chosen):
                raise KeyError("Supplier not found")
            request_id = text(data.get("requisition_id")) or None
            if request_id:
                self.services["procurement"].approved_requisition(tid, cid, request_id)
            rfq = self.services["procurement"].create_rfq(tid, cid, text(data["title"], 200), items, request_id)
            for vendor_id in chosen:
                self._insert("dms_rfq_invites", {"id": new_id("inv"), "tenant_id": tid, "company_id": cid, "rfq_id": rfq["id"], "vendor_id": vendor_id, "reply_by": reply_by, "created_at": utc_now_iso()})
            self._log(tid, who.id, "rfq_sent", "rfq", rfq["id"], {"suppliers": chosen})
        return {"id": rfq["id"], "rfq_no": rfq["rfq_no"]}

    def decide_price_request(self, tid: str, cid: str, who: Actor, rfq_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Choose a supplier, or close the request without one."""
        who.need("procurement.write")
        decision = choice(data.get("decision"), "Decision", ("awarded", "closed"))
        with self.db.transaction(tid):
            rfq = self._get("proc_rfqs", tid, cid, rfq_id, "Price request")
            self.db.lock_row("proc_rfqs", tid, rfq["id"])
            if self._get("proc_rfqs", tid, cid, rfq_id, "Price request")["status"] != "open":
                raise ValueError("This price request is already closed")
            vendor_id = None
            if decision == "awarded":
                vendor_id = text(data.get("vendor_id"))
                if not self._row("proc_rfq_quotes", tid, rfq_id=rfq["id"], vendor_id=vendor_id):
                    raise ValueError("Choose a supplier who gave a price")
            self._update("proc_rfqs", tid, rfq["id"], {"status": decision, "awarded_vendor_id": vendor_id})
            self._log(tid, who.id, f"rfq_{decision}", "rfq", rfq["id"], {"vendor_id": vendor_id})
        return {"id": rfq["id"], "status": decision}
