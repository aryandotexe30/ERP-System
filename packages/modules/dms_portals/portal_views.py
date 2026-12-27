from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.modules.dms_portals.common import choice, dt, iso_date, json, long_date, new_id, number, required, text, to_decimal, utc_now_iso
from packages.modules.dms_portals.documents import PRIVATE, decode_file
from packages.modules.dms_portals.notifications import rupees
from packages.modules.dms_portals.portal_accounts import PortalAccount, PortalAccountsMixin

ZERO = Decimal("0")
INVOICE_FILE = 8 * 1024 * 1024
FILE_STARTS = {"pdf": (b"%PDF-", "application/pdf"), "png": (b"\x89PNG\r\n\x1a\n", "image/png"), "jpg": (b"\xff\xd8\xff", "image/jpeg"), "jpeg": (b"\xff\xd8\xff", "image/jpeg")}
PO_SHOWN = ("approved", "partial_received", "received", "billed")
DAILY_LIMIT = 50


def only(row: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    """Named fields only, so a column added to a table later is never sent outside by accident."""
    return {k: float(v) if k in _NUMBERS and v is not None else v for k, v in ((k, row[k]) for k in keys)}


_NUMBERS = {"subtotal", "tax_total", "grand_total", "paid_amount", "balance_due", "qty", "delivered_qty", "received_qty", "unit_price", "unit_cost", "tax_rate", "line_total", "amount",
            "discount_pct", "cgst_total", "sgst_total", "igst_total", "tds_amount", "unit_price_total", "freight_cost"}


class PortalViewsMixin(PortalAccountsMixin):
    """What customers and suppliers see and send. Every query filters by the account's own tenant, company and party."""

    # ── Shared ─────────────────────────────────────────────────────────────
    def _own(self, me: PortalAccount, table: str, party_column: str, order: str = "created_at DESC", **where: Any) -> List[Dict[str, Any]]:
        if not self.has_table(table):
            return []
        return self._rows(table, me.tenant_id, order, **{"company_id": me.company_id, party_column: me.party_id, **where})

    def _own_one(self, me: PortalAccount, table: str, party_column: str, row_id: Any) -> Dict[str, Any]:
        found = self._own(me, table, party_column, id=text(row_id))
        if not found:
            raise KeyError("Not found")
        return found[0]

    @staticmethod
    def _need(me: PortalAccount, kind: str) -> None:
        if me.kind != kind:
            raise PermissionError("This belongs to the other portal")

    def _today_count(self, me: PortalAccount, table: str) -> None:
        """An upper bound on what one login can send in a day."""
        row = self.db.fetchone(f"SELECT COUNT(*) AS c FROM {table} WHERE tenant_id = ? AND company_id = ? AND {'customer_id' if me.kind == 'customer' else 'vendor_id'} = ? AND created_at >= ?",
                               (me.tenant_id, me.company_id, me.party_id, dt.datetime.now(dt.timezone.utc).date().isoformat()))
        if int((row or {"c": 0})["c"]) >= DAILY_LIMIT:
            raise ValueError("You have sent a lot today. Please call us, or try again tomorrow")

    def portal_home(self, me: PortalAccount) -> Dict[str, Any]:
        company = self.services["tenancy"].get_company(me.tenant_id, me.company_id) or {}
        address = company.get("address") or {}
        base = {
            "kind": me.kind, "name": me.name, "email": me.email, "party": me.party["name"], "welcome": self.portal_settings(me.tenant_id, me.company_id)["welcome"],
            "party_gstin": me.party.get("gstin") or me.party.get("gstin_tax_id") or "",
            "company": {"name": company.get("legal_name") or company.get("name", ""), "gstin": company.get("tax_id", ""),
                        "address": ", ".join(str(address[k]) for k in ("line1", "city", "state", "pincode") if address.get(k))},
        }
        if me.kind == "customer":
            invoices, orders = self.customer_invoices(me), self.customer_orders(me)
            due = [i for i in invoices if i["balance_due"] > 0 and i["kind"] != "credit_note"]
            statement = self.customer_statement(me)
            still_open = [o for o in orders if o["state"] not in ("delivered", "cancelled")]
            return {**base, "balance": statement["closing"], "overdue": round(sum(i["balance_due"] for i in due if i["overdue"]), 2), "invoices_due": due[:5],
                    "open_orders": still_open[:5], "open_count": len(still_open), "quotes_waiting": sum(1 for q in self.customer_quotes(me) if q["can_reply"])}
        orders, payments = self.supplier_orders(me), self.supplier_payments(me)
        return {**base, "to_answer": sum(1 for o in orders if not o["reply"] and o["open"]), "price_requests": sum(1 for r in self.supplier_requests(me) if r["can_reply"] and not r["reply"] and r["state"] != "declined"),
                "to_deliver": sum(1 for o in orders if o["open"]), "owed": payments["owed"]}

    def portal_documents(self, me: PortalAccount) -> List[Dict[str, Any]]:
        out = []
        for share in self._rows("dms_shares", me.tenant_id, "shared_at DESC", company_id=me.company_id, party_kind=me.kind, party_id=me.party_id):
            doc = self._shared_document(me, share["document_id"])
            if doc:
                file = self._row("dms_document_versions", me.tenant_id, document_id=doc["id"], version=doc["current_version"]) or {}
                out.append({"id": doc["id"], "title": doc["title"], "description": doc["description"], "filename": file.get("filename", ""), "size": file.get("size", 0), "updated_at": doc["updated_at"]})
        return out

    def _shared_document(self, me: PortalAccount, document_id: Any) -> Optional[Dict[str, Any]]:
        doc_id = text(document_id)
        if not self._row("dms_shares", me.tenant_id, company_id=me.company_id, party_kind=me.kind, party_id=me.party_id, document_id=doc_id):
            return None
        if any(l["entity_type"] not in self._types or self._types[l["entity_type"]].permission.startswith(PRIVATE) for l in self._links(me.tenant_id, doc_id)):
            return None
        return self._row("dms_documents", me.tenant_id, company_id=me.company_id, id=doc_id, status="active")

    def portal_file(self, me: PortalAccount, document_id: Any) -> Dict[str, Any]:
        """Only the current version, so an older draft is never handed out."""
        doc = self._shared_document(me, document_id)
        if not doc:
            raise KeyError("Not found")
        self._log(me.tenant_id, me.actor, "document_opened", "dms_document", doc["id"])
        return {k: v for k, v in self._file(me.tenant_id, doc).items() if k != "version"}

    def portal_print(self, me: PortalAccount, doc_type: str, record_id: str) -> Dict[str, Any]:
        """The same printed page the company sends, for a record this account may already see."""
        lists = {("customer", "quotation"): self.customer_quotes, ("customer", "invoice"): self.customer_invoices, ("supplier", "purchase_order"): self.supplier_orders}
        printer, own = self.services.get("documents"), lists.get((me.kind, doc_type))
        if not printer or not own or not any(r["id"] == record_id for r in own(me)):
            raise KeyError("Not found")
        doc = printer.build(me.tenant_id, me.company_id, doc_type, record_id)
        doc["company"] = {**{k: v for k, v in doc["company"].items() if k not in ("id", "missing")}, "missing": []}  # what is still to be filled in is for staff
        return {**doc, "einvoice_pending": False}

    # ── Customer: quotes ───────────────────────────────────────────────────
    def _quote(self, me: PortalAccount, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if row["status"] == "draft":
            return None
        if row["approval_request_id"]:  # a big discount still waiting for approval inside the company
            request = self._row("core_approval_requests", me.tenant_id, id=row["approval_request_id"])
            if not request or request["status"] != "approved":
                return None
        reply = self._row("dms_quote_replies", me.tenant_id, quote_id=row["id"], customer_id=me.party_id)
        lines = [only(l, "description", "qty", "unit_price", "tax_rate", "line_total") for l in json.loads(row["lines_json"])]
        status = reply["response"] if reply and row["status"] in ("sent", "accepted", "rejected") else row["status"]
        if status == "project":  # agreed, and being done as a project
            status = "converted"
        if status == "sent" and row.get("valid_until") and row["valid_until"] < dt.date.today().isoformat():
            status = "expired"
        return {**only(row, "id", "quote_no", "created_at", "subtotal", "discount_pct", "tax_total", "grand_total"), "valid_until": row.get("valid_until"), "status": status, "lines": lines, "can_reply": status == "sent",
                "reply": only(reply, "response", "replied_by", "note", "created_at") if reply else None}

    def customer_quotes(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "customer")
        return [q for q in (self._quote(me, r) for r in self._own(me, "sales_quotations", "customer_id")) if q]

    def reply_to_quote(self, me: PortalAccount, quote_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "customer")
        response = choice(data.get("response"), "Answer", ("accepted", "rejected"))
        with self.db.transaction(me.tenant_id):
            row = self._own_one(me, "sales_quotations", "customer_id", quote_id)
            self.db.lock_row("sales_quotations", me.tenant_id, row["id"])
            quote = self._quote(me, self._own_one(me, "sales_quotations", "customer_id", quote_id))
            if not quote:
                raise KeyError("Not found")
            if not quote["can_reply"]:
                raise ValueError("This quote is no longer valid. Ask us for a new one" if quote["status"] == "expired" else "This quote has already been answered")
            note = text(data.get("note"), 1000)
            self._insert("dms_quote_replies", {"tenant_id": me.tenant_id, "company_id": me.company_id, "quote_id": row["id"], "customer_id": me.party_id, "response": response, "replied_by": me.name,
                                               "note": note, "created_at": utc_now_iso()})
            self._update("sales_quotations", me.tenant_id, row["id"], {"status": response, "e_signed_by": f"{me.name} <{me.email}>" if response == "accepted" else None})
            self._log(me.tenant_id, me.actor, f"quote_{response}", "quotation", row["id"], {"note": note})
            self._tell_staff(me, "portal_quote", {"response": response if response == "accepted" else "declined", "number": row["quote_no"], "note": note}, row["id"])
        return self._quote(me, self._own_one(me, "sales_quotations", "customer_id", quote_id)) or {}

    def _tell_staff(self, me: PortalAccount, event: str, values: Dict[str, Any], ref_id: str) -> None:
        self.notice(me.tenant_id, me.company_id, event, {"party": me.party["name"], **values}, link="#/module/portals/waiting", ref_id=ref_id)

    # ── Customer: orders, deliveries, invoices ─────────────────────────────
    def customer_orders(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "customer")
        out = []
        for row in self._own(me, "sales_orders", "customer_id"):
            lines = [only(l, "description", "qty", "delivered_qty", "unit_price", "tax_rate", "line_total") for l in self._rows("sales_order_lines", me.tenant_id, order_id=row["id"])]
            sent = [only(d, "challan_no", "dispatch_date", "carrier", "tracking_no") for d in self._rows("sales_deliveries", me.tenant_id, "created_at", company_id=me.company_id, order_id=row["id"])]
            state = "cancelled" if row["status"] == "cancelled" else "delivered" if lines and all(l["delivered_qty"] >= l["qty"] for l in lines) else "part_sent" if any(l["delivered_qty"] > 0 for l in lines) else "in_progress"
            out.append({**only(row, "id", "order_no", "order_date", "subtotal", "tax_total", "grand_total"), "state": state, "lines": lines, "shipments": sent})
        return out

    @staticmethod
    def _balance(row: Dict[str, Any]) -> float:
        return float(to_decimal(row["grand_total"]) - to_decimal(row["paid_amount"]))

    def customer_invoices(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "customer")
        today = dt.date.today().isoformat()
        out = []
        for row in self._own(me, "fin_ar_invoices", "customer_id"):
            if row["status"] == "draft":
                continue
            due = self._balance(row) if row["status"] not in ("cancelled", "paid") and row["invoice_type"] != "proforma" else 0.0
            out.append({**only(row, "id", "invoice_no", "issue_date", "due_date", "subtotal", "tax_total", "grand_total", "paid_amount", "status"), "kind": row["invoice_type"], "balance_due": due,
                        "overdue": due > 0 and row["due_date"] < today and row["invoice_type"] != "credit_note"})
        return out

    def customer_invoice(self, me: PortalAccount, invoice_id: str) -> Dict[str, Any]:
        self._need(me, "customer")
        row = self._own_one(me, "fin_ar_invoices", "customer_id", invoice_id)
        if row["status"] == "draft":
            raise KeyError("Not found")
        lines = [only(l, "description", "hsn_sac", "qty", "unit_price", "tax_rate", "line_total") for l in self._rows("fin_ar_invoice_lines", me.tenant_id, invoice_id=row["id"])]
        return {**only(row, "id", "invoice_no", "issue_date", "due_date", "customer_name", "customer_gstin", "place_of_supply", "subtotal", "tax_total", "cgst_total", "sgst_total", "igst_total", "grand_total",
                       "paid_amount", "status", "irn"), "kind": row["invoice_type"], "balance_due": self._balance(row), "lines": lines}

    def customer_statement(self, me: PortalAccount, date_from: Any = "", date_to: Any = "") -> Dict[str, Any]:
        """Invoices add to what they owe; credit notes and cleared payments take it down."""
        self._need(me, "customer")
        start, end = iso_date(date_from, "From") if date_from else "", iso_date(date_to, "To") if date_to else "9999-12-31"
        entries = []
        for r in self._own(me, "fin_ar_invoices", "customer_id"):
            if r["status"] in ("draft", "cancelled") or r["invoice_type"] == "proforma":
                continue
            credit = r["invoice_type"] == "credit_note"
            entries.append((r["issue_date"], r["created_at"], {"credit_note": "Credit note", "debit_note": "Debit note", "opening_balance": "Balance brought in"}.get(r["invoice_type"], "Invoice"), r["invoice_no"], to_decimal(r["grand_total"]) * (-1 if credit else 1)))
        for r in self._own(me, "fin_payments", "party_id", party_type="customer"):
            if r["status"] == "cleared":
                paid_in = r["direction"] == "inbound"
                entries.append((r["payment_date"], r["created_at"], "Payment received" if paid_in else "Refund", r["payment_no"], to_decimal(r["amount"]) * (-1 if paid_in else 1)))
        opening = sum((e[4] for e in entries if e[0] < start), ZERO)
        balance, lines = opening, []
        for day, _, what, no, amount in sorted(e for e in entries if start <= e[0] <= end):
            balance += amount
            lines.append({"date": day, "what": what, "number": no, "added": float(amount) if amount > 0 else 0, "taken_off": float(-amount) if amount < 0 else 0, "balance": float(balance)})
        return {"from": start, "to": "" if end.startswith("9999") else end, "opening": float(opening), "closing": float(balance), "lines": lines}

    # ── Customer: help ─────────────────────────────────────────────────────
    def _helpdesk(self, tid: str) -> Any:
        """The Support module when it is installed, switched on and offers portal tickets. Otherwise requests are kept here."""
        desk = self.services.get("cmms")
        tenant = self.services["tenancy"].get_tenant(tid) or {}
        on = self.services["licensing"].is_module_enabled(tid, "support_cmms", tenant.get("enabled_modules"))
        names = ("portal_create_ticket", "portal_list_tickets", "portal_get_ticket", "portal_reply")
        return desk if desk and on and all(hasattr(desk, n) for n in names) else None

    @staticmethod
    def _ticket(row: Dict[str, Any], messages: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        shown = {k: row.get(k) for k in ("id", "number", "subject", "description", "status", "priority", "created_at", "updated_at")}
        return shown if messages is None else {**shown, "messages": [{"author": m.get("author"), "text": m.get("text", m.get("body")), "created_at": m.get("created_at"), "from_customer": bool(m.get("from_customer"))} for m in messages]}

    def customer_tickets(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "customer")
        desk = self._helpdesk(me.tenant_id)
        rows = desk.portal_list_tickets(me.tenant_id, me.company_id, me.party_id) if desk else self._own(me, "dms_portal_requests", "customer_id")
        return [self._ticket(r) for r in rows]

    def customer_ticket(self, me: PortalAccount, ticket_id: str) -> Dict[str, Any]:
        self._need(me, "customer")
        desk = self._helpdesk(me.tenant_id)
        if desk:
            row = desk.portal_get_ticket(me.tenant_id, me.company_id, me.party_id, text(ticket_id))
            return self._ticket(row, row.get("messages") or [])
        row = self._own_one(me, "dms_portal_requests", "customer_id", ticket_id)
        return self._ticket(row, self._rows("dms_portal_messages", me.tenant_id, "created_at, id", request_id=row["id"]))

    def raise_ticket(self, me: PortalAccount, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "customer")
        required(data, subject="A subject", description="A description")
        clean = {"subject": text(data["subject"], 200), "description": text(data["description"], 4000), "priority": choice(data.get("priority") or "normal", "Priority", ("low", "normal", "high", "urgent"))}
        desk = self._helpdesk(me.tenant_id)
        if desk:
            today = dt.datetime.now(dt.timezone.utc).date().isoformat()
            if sum(1 for t in self.customer_tickets(me) if str(t["created_at"]) >= today) >= DAILY_LIMIT:
                raise ValueError("You have sent a lot today. Please call us, or try again tomorrow")
            row = desk.portal_create_ticket(me.tenant_id, me.company_id, me.party_id, {**clean, "contact_name": me.name, "contact_email": me.email})
            return self._ticket(row)
        self._today_count(me, "dms_portal_requests")
        with self.db.transaction(me.tenant_id):
            now, no = utc_now_iso(), self.numbering.next_number(me.tenant_id, me.company_id, "REQ")
            row = {"id": new_id("req"), "tenant_id": me.tenant_id, "company_id": me.company_id, "customer_id": me.party_id, "number": no, **clean, "status": "open", "created_at": now, "updated_at": now}
            self._insert("dms_portal_requests", row)
            self._log(me.tenant_id, me.actor, "request_raised", "dms_portal_request", row["id"])
            self._tell_staff(me, "portal_request", {"subject": clean["subject"], "text": clean["description"][:240]}, row["id"])
        return self._ticket(row)

    def reply_to_ticket(self, me: PortalAccount, ticket_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "customer")
        required(data, text="A message")
        body = text(data["text"], 4000)
        desk = self._helpdesk(me.tenant_id)
        if desk:
            desk.portal_reply(me.tenant_id, me.company_id, me.party_id, text(ticket_id), body, me.name)
            return self.customer_ticket(me, ticket_id)
        with self.db.transaction(me.tenant_id):
            row = self._own_one(me, "dms_portal_requests", "customer_id", ticket_id)
            sent = self.db.fetchone("SELECT COUNT(*) AS c FROM dms_portal_messages WHERE tenant_id = ? AND request_id = ? AND from_customer = 1", (me.tenant_id, row["id"])) or {"c": 0}
            if int(sent["c"]) >= 200:
                raise ValueError("This conversation is full. Please start a new request")
            self._add_message(me.tenant_id, row["id"], me.name, True, body)
            self._tell_staff(me, "portal_request", {"subject": row["subject"], "text": body[:240]}, row["id"])
        return self.customer_ticket(me, ticket_id)

    def _add_message(self, tid: str, request_id: str, author: str, from_customer: bool, body: str, status: str = "open") -> None:
        now = utc_now_iso()
        self._insert("dms_portal_messages", {"id": new_id("msg"), "tenant_id": tid, "request_id": request_id, "author": author, "from_customer": from_customer, "body": body, "created_at": now})
        self._update("dms_portal_requests", tid, request_id, {"status": status, "updated_at": now})

    # ── Supplier: price requests ───────────────────────────────────────────
    def _request(self, me: PortalAccount, invite: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rfq = self._row("proc_rfqs", me.tenant_id, company_id=me.company_id, id=invite["rfq_id"])
        if not rfq:
            return None
        late = bool(invite["reply_by"]) and invite["reply_by"] < dt.date.today().isoformat()
        mine = self._my_price(me, rfq["id"])
        won = rfq["status"] == "awarded" and rfq["awarded_vendor_id"] == me.party_id
        return {"id": rfq["id"], "rfq_no": rfq["rfq_no"], "title": rfq["title"], "reply_by": invite["reply_by"], "created_at": invite["created_at"], "can_reply": rfq["status"] == "open" and not late,
                "state": "won" if won else "closed" if rfq["status"] != "open" or late else invite["status"], "items": self._rfq_items(me.tenant_id, rfq),
                "reply": only(mine, "unit_price_total", "freight_cost", "lead_time_days", "notes", "created_at") if mine else None}

    def _rfq_items(self, tid: str, rfq: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Names and quantities only: the lines can also hold what the company expects to pay."""
        out = []
        for line in json.loads(rfq["items_json"]):
            item = (self._row("inv_items", tid, company_id=rfq["company_id"], id=line["item_id"]) if line.get("item_id") else None) or {}
            out.append({"name": item.get("name") or line.get("name") or line.get("description") or "", "code": item.get("sku", ""), "uom": item.get("uom", ""), "qty": float(line.get("qty") or 0), "note": line.get("note", "")})
        return out

    def _my_price(self, me: PortalAccount, rfq_id: str) -> Optional[Dict[str, Any]]:
        return next(iter(self._rows("proc_rfq_quotes", me.tenant_id, "created_at DESC", rfq_id=rfq_id, vendor_id=me.party_id)), None)

    def supplier_requests(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "supplier")
        return [r for r in (self._request(me, i) for i in self._own(me, "dms_rfq_invites", "vendor_id")) if r] if self.has_table("proc_rfqs") else []

    def reply_to_request(self, me: PortalAccount, rfq_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "supplier")
        declined = bool(data.get("declined"))
        with self.db.transaction(me.tenant_id):
            invite = next(iter(self._own(me, "dms_rfq_invites", "vendor_id", rfq_id=text(rfq_id))), None)
            request = self._request(me, invite) if invite else None
            if not invite or not request:
                raise KeyError("Not found")
            self.db.lock_row("dms_rfq_invites", me.tenant_id, invite["id"])
            if not request["can_reply"]:
                raise ValueError("This price request is closed")
            mine = self._my_price(me, request["id"])
            if declined:
                if mine:
                    self.db.execute("DELETE FROM proc_rfq_quotes WHERE tenant_id = ? AND id = ?", (me.tenant_id, mine["id"]))
                told = "They can't supply this"
            else:
                price, freight = number(data.get("unit_price_total"), "Price", above_zero=True), number(data.get("freight_cost") or 0, "Freight")
                days = int(number(data.get("lead_time_days"), "Days to deliver"))
                if days > 730:
                    raise ValueError("Days to deliver must be 730 or less")
                notes = text(data.get("notes"), 1000)
                if mine:
                    self._update("proc_rfq_quotes", me.tenant_id, mine["id"], {"unit_price_total": f"{price:.2f}", "freight_cost": f"{freight:.2f}", "lead_time_days": days, "notes": notes, "created_at": utc_now_iso()})
                else:
                    self.services["procurement"].submit_rfq_quote(me.tenant_id, request["id"], me.party_id, float(price), float(freight), days, notes)
                told = f"{rupees(price)} plus {rupees(freight)} freight, {days} days"
            self._update("dms_rfq_invites", me.tenant_id, invite["id"], {"status": "declined" if declined else "replied"})
            self._log(me.tenant_id, me.actor, "rfq_declined" if declined else "rfq_answered", "rfq", request["id"], {"answer": told})
            self._tell_staff(me, "portal_price", {"number": request["rfq_no"], "text": told}, invite["id"])
        return next(r for r in self.supplier_requests(me) if r["id"] == request["id"])

    # ── Supplier: purchase orders and shipments ────────────────────────────
    def _own_po(self, me: PortalAccount, po_id: Any) -> Dict[str, Any]:
        row = self._own_one(me, "proc_purchase_orders", "vendor_id", po_id)
        if row["status"] not in PO_SHOWN:  # still being decided inside the company
            raise KeyError("Not found")
        return row

    def _asns(self, me: PortalAccount, po_id: str) -> List[Dict[str, Any]]:
        return [{**only(a, "id", "asn_no", "ship_date", "arrival_date", "carrier", "tracking_no", "status"), "lines": json.loads(a["lines_json"])}
                for a in self._own(me, "dms_asns", "vendor_id", "created_at", po_id=po_id)]

    def supplier_orders(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "supplier")
        out = []
        for row in self._own(me, "proc_purchase_orders", "vendor_id"):
            if row["status"] not in PO_SHOWN:
                continue
            reply = self._row("dms_po_replies", me.tenant_id, po_id=row["id"], vendor_id=me.party_id)
            asns = self._asns(me, row["id"])
            coming: Dict[str, float] = {}
            for a in asns:
                if a["status"] == "on_the_way":
                    for l in a["lines"]:
                        coming[l["line_id"]] = coming.get(l["line_id"], 0) + float(l["qty"])
            lines = []
            for l in self._rows("proc_po_lines", me.tenant_id, po_id=row["id"]):
                shown = only(l, "id", "description", "qty", "received_qty", "unit_cost", "tax_rate", "line_total")
                lines.append({**shown, "on_the_way": coming.get(l["id"], 0), "to_send": round(max(0.0, shown["qty"] - shown["received_qty"] - coming.get(l["id"], 0)), 4)})
            out.append({**only(row, "id", "po_no", "order_date", "expected_date", "subtotal", "tax_total", "grand_total", "status"), "lines": lines, "shipments": asns, "open": any(l["received_qty"] < l["qty"] for l in lines),
                        "reply": only(reply, "response", "promised_date", "note", "created_at") if reply else None})
        return out

    def supplier_order(self, me: PortalAccount, po_id: Any) -> Dict[str, Any]:
        self._need(me, "supplier")
        row = self._own_po(me, po_id)
        return next(o for o in self.supplier_orders(me) if o["id"] == row["id"])

    def reply_to_order(self, me: PortalAccount, po_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "supplier")
        response, note = choice(data.get("response"), "Answer", ("accepted", "question")), text(data.get("note"), 1000)
        if response == "question" and not note:
            raise ValueError("Write your question")
        promised = iso_date(data["promised_date"], "Delivery date") if data.get("promised_date") else None
        with self.db.transaction(me.tenant_id):
            po = self._own_po(me, po_id)
            self.db.lock_row("proc_purchase_orders", me.tenant_id, po["id"])
            if po["status"] == "billed":
                raise ValueError("This order is already complete")
            self.db.execute("DELETE FROM dms_po_replies WHERE tenant_id = ? AND po_id = ?", (me.tenant_id, po["id"]))
            self._insert("dms_po_replies", {"tenant_id": me.tenant_id, "company_id": me.company_id, "po_id": po["id"], "vendor_id": me.party_id, "response": response, "promised_date": promised, "note": note,
                                            "replied_by": me.name, "created_at": utc_now_iso()})
            self._log(me.tenant_id, me.actor, f"po_{response}", "purchase_order", po["id"], {"promised_date": promised, "note": note})
            told = "Accepted" + (f", delivery on {long_date(promised)}" if promised else "") if response == "accepted" else "Question"
            self._tell_staff(me, "portal_order", {"number": po["po_no"], "text": f"{told}. {note}".strip()}, po["id"])
        return self.supplier_order(me, po_id)

    def send_shipment(self, me: PortalAccount, po_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """An advance shipment notice. It does not touch stock: that happens when staff receive the goods."""
        self._need(me, "supplier")
        ship, arrive = iso_date(data.get("ship_date"), "Sent on"), iso_date(data.get("arrival_date"), "Arriving on")
        if arrive < ship:
            raise ValueError("The goods can't arrive before they are sent")
        if not isinstance(data.get("lines"), list) or not all(isinstance(line, dict) for line in data["lines"]):
            raise ValueError("Say what you are sending")
        self._today_count(me, "dms_asns")
        with self.db.transaction(me.tenant_id):
            self.db.lock_row("proc_purchase_orders", me.tenant_id, self._own_po(me, po_id)["id"])
            order = self.supplier_order(me, po_id)
            known, lines = {l["id"]: l for l in order["lines"]}, []
            for line in data["lines"]:
                qty = number(line.get("qty") or 0, "Quantity")
                found = known.pop(text(line.get("line_id")), None)
                if not found:
                    raise ValueError("Each item of the order can be listed once")
                if float(qty) > found["to_send"]:
                    raise ValueError(f"Only {found['to_send']:g} of {found['description']} is still to be sent")
                if qty > 0:
                    lines.append({"line_id": found["id"], "description": found["description"], "qty": float(qty)})
            if not lines:
                raise ValueError("Enter a quantity for at least one item")
            row = {"id": new_id("asn"), "tenant_id": me.tenant_id, "company_id": me.company_id, "asn_no": self.numbering.next_number(me.tenant_id, me.company_id, "ASN"), "po_id": order["id"], "vendor_id": me.party_id,
                   "ship_date": ship, "arrival_date": arrive, "carrier": text(data.get("carrier"), 120), "tracking_no": text(data.get("tracking_no"), 120), "lines_json": lines, "created_by": me.actor, "created_at": utc_now_iso()}
            self._insert("dms_asns", row)
            self._log(me.tenant_id, me.actor, "shipment_sent", "purchase_order", order["id"], {"asn_no": row["asn_no"]})
            self._tell_staff(me, "portal_shipment", {"number": order["po_no"], "date": long_date(arrive)}, row["id"])
        return self.supplier_order(me, po_id)

    # ── Supplier: invoices and payments ────────────────────────────────────
    def supplier_invoices(self, me: PortalAccount) -> List[Dict[str, Any]]:
        self._need(me, "supplier")
        numbers = {p["id"]: p["po_no"] for p in self._own(me, "proc_purchase_orders", "vendor_id")}
        return [{**only(r, "id", "invoice_no", "invoice_date", "amount", "status", "reason", "created_at"), "po_no": numbers.get(r["po_id"], "")} for r in self._own(me, "dms_supplier_invoices", "vendor_id")]

    def send_invoice(self, me: PortalAccount, data: Dict[str, Any]) -> Dict[str, Any]:
        self._need(me, "supplier")
        required(data, po_id="The order", invoice_no="The invoice number", invoice_date="The invoice date")
        day, amount, no = iso_date(data["invoice_date"], "Invoice date"), number(data.get("amount"), "Amount", above_zero=True), text(data["invoice_no"], 60)
        if day > (dt.date.today() + dt.timedelta(days=1)).isoformat():
            raise ValueError("The invoice date is in the future")
        file = self._outside_file(data) if data.get("content_base64") else None
        self._today_count(me, "dms_supplier_invoices")
        with self.db.transaction(me.tenant_id):
            self.db.lock_row("proc_vendors", me.tenant_id, me.party_id)
            po = self._own_po(me, data["po_id"])
            if any(r["invoice_no"].lower() == no.lower() and r["status"] != "rejected" for r in self._own(me, "dms_supplier_invoices", "vendor_id")) or \
                    any(b["vendor_invoice_no"].lower() == no.lower() for b in self._own(me, "fin_ap_bills", "vendor_id")):
                raise ValueError(f"Invoice {no} has already been sent")
            doc_id = None
            if file:
                folder = self._system_folder(me.tenant_id, me.company_id, "purchases")
                doc_id = self._store_document(me.tenant_id, me.company_id, me.actor, folder, file, {"title": f"Invoice {no}, {me.party['name']}", "tags": ["supplier invoice"]}, read_text=False)
                self._link(me.tenant_id, me.actor, doc_id, {"type": "purchase_order", "id": po["id"], "number": po["po_no"]})
            row = {"id": new_id("sinv"), "tenant_id": me.tenant_id, "company_id": me.company_id, "vendor_id": me.party_id, "po_id": po["id"], "invoice_no": no, "invoice_date": day, "amount": f"{amount:.2f}",
                   "document_id": doc_id, "created_by": me.actor, "created_at": utc_now_iso()}
            self._insert("dms_supplier_invoices", row)
            self._log(me.tenant_id, me.actor, "invoice_sent", "purchase_order", po["id"], {"invoice_no": no, "amount": row["amount"]})
            self._tell_staff(me, "portal_invoice", {"number": no, "amount": f"{rupees(amount)} for {po['po_no']}"}, row["id"])
        return next(i for i in self.supplier_invoices(me) if i["id"] == row["id"])

    @staticmethod
    def _outside_file(data: Dict[str, Any]) -> Dict[str, Any]:
        """A PDF or photo whose contents match its name. Nothing else is taken from outside."""
        file = decode_file(data, INVOICE_FILE)
        start, content_type = FILE_STARTS.get(file["filename"].rsplit(".", 1)[-1].lower(), (b"", ""))
        if not start or not file["raw"].startswith(start):
            raise ValueError("Attach a PDF, JPG or PNG file")
        return {**file, "content_type": content_type}

    def supplier_payments(self, me: PortalAccount) -> Dict[str, Any]:
        self._need(me, "supplier")
        bills = []
        for row in self._own(me, "fin_ap_bills", "vendor_id"):
            if row["status"] not in ("draft", "cancelled"):
                bills.append({"kind": row["bill_type"], **only(row, "id", "bill_no", "vendor_invoice_no", "bill_date", "due_date", "grand_total", "tds_amount", "paid_amount", "status"), "balance_due": self._balance(row)})
        by_id = {b["id"]: b["vendor_invoice_no"] or b["bill_no"] for b in bills}
        paid = [{**only(p, "payment_no", "payment_date", "amount", "payment_mode", "reference"), "for": by_id.get(p["bill_id"], "")}
                for p in self._own(me, "fin_payments", "party_id", party_type="vendor") if p["status"] == "cleared" and p["direction"] == "outbound"]
        owed = sum((to_decimal(b["grand_total"]) * (-1 if b["kind"] == "debit_note" else 1) for b in bills), ZERO)
        for p in self._own(me, "fin_payments", "party_id", party_type="vendor"):
            if p["status"] == "cleared":  # advances count too; money that came back adds again
                owed += to_decimal(p["amount"]) * (-1 if p["direction"] == "outbound" else 1)
        return {"bills": bills, "payments": paid, "owed": float(owed)}
