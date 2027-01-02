from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
from decimal import Decimal
from functools import partial
from importlib.util import find_spec
from typing import Any, Callable, Dict, List, Optional, Tuple

from packages.core.utils import new_id, round_money, round_qty, to_decimal, today_iso, utc_now_iso
from packages.modules.po_automation import looked, planner, reading
from packages.modules.po_automation.catalogue import picture_type
from packages.modules.po_automation.common import ROBOT, decimal
from packages.modules.po_automation.matching import ItemMatcher, match_customer, plain
from packages.modules.po_automation.people import PeopleMixin
from packages.modules.po_automation.planner import long_date, num
from packages.modules.reports.importer import read_rows as sheet_rows

MAX_FILE = 5_000_000
CLOSED = ("rejected", "undone")
FREE_MAIL = ("gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "yahoo.in", "outlook.com", "hotmail.com", "live.com", "rediffmail.com", "icloud.com", "zohomail.in")


def rupees(value: Any) -> str:
    amount = round_money(value)
    whole, _, paise = f"{abs(amount):.2f}".partition(".")
    return f"{'-' if amount < 0 else ''}₹{num(whole)}{'' if paise == '00' else '.' + paise}"


class OrdersMixin(PeopleMixin):
    """Taking a customer's order in, understanding it, and checking it against the company's records and limits."""

    # ── Taking it in ──────────────────────────────────────────────────────
    def take_in(self, tid: str, cid: str, data: Dict[str, Any], user: Dict[str, Any], source: str = "", sender: str = "") -> Dict[str, Any]:
        """One document in, one incoming order out. The same document again gives back the order it already made."""
        text, name, raw, kind = str(data.get("text") or ""), str(data.get("filename") or "")[:200], b"", "text/plain"
        if data.get("content_base64"):
            try:
                raw = base64.b64decode(str(data["content_base64"]), validate=True)
            except ValueError:
                raise ValueError("The file did not arrive whole. Choose it again") from None
            if len(raw) > MAX_FILE:
                raise ValueError("The file is over 5 MB")
            kind = file_type(raw, name)
        if not raw and not text.strip():
            raise ValueError("Choose a file or paste the order")
        if len(text) > reading.MAX_TEXT:
            raise ValueError("The text is too long for one order")
        customer_id = str(data.get("customer_id") or "")
        if data.get("customer_code"):
            row = self.db.fetchone("SELECT id FROM sales_customers WHERE tenant_id = ? AND company_id = ? AND code = ?", (tid, cid, str(data["customer_code"]).strip().upper()))
            if not row:
                raise ValueError(f"No customer has the code {data['customer_code']}")
            customer_id = row["id"]
        if customer_id:
            self._customer(tid, cid, customer_id)
        document, words = self._read_here(raw, text, name, kind)
        digest = hashlib.sha256(raw or re.sub(r"\s+", " ", text).strip().encode()).hexdigest()
        order_id = new_id("pao")
        key = f"customer-orders/{order_id}" if raw else ""
        if raw:
            self.storage.put(tid, key, raw, kind)
        with self.db.transaction(tid):
            self.db.lock_row("core_companies", tid, cid)  # two copies arriving together are taken one after the other
            same = next((o for o in self._rows("poa_orders", tid, "created_at DESC", company_id=cid, content_hash=digest) if o["status"] not in CLOSED), None)
            if not same:
                self._insert("poa_orders", {
                    "id": order_id, "tenant_id": tid, "company_id": cid, "ref_no": self.numbering.next_number(tid, cid, "CPO"), "source": source or ("file" if raw else "text"), "filename": name, "file_key": key,
                    "content_type": kind, "content_hash": digest, "original_text": (text or words)[:reading.MAX_TEXT], "status": "unread" if document is None else "planning", "started_at": utc_now_iso(), "customer_id": customer_id,
                    "customer_score": 100 if customer_id else 0, "customer_how": "Chosen when it was added" if customer_id else "", "created_by": user["id"], "created_at": utc_now_iso(), "sender": sender,
                })
                self._event(tid, order_id, user["id"], {"api": "Arrived through the API address", "email": f"Arrived by email from {sender}", "text": "Added as text"}.get(source or ("" if raw else "text"), f"Added from {name or 'a file'}"))
                if document is not None:
                    self._keep_reading(tid, cid, order_id, document, "rules")
        if same:
            if key:
                self.storage.delete(tid, key)
            return {**self.get_order(tid, cid, same["id"]), "already_here": True}
        if document is None:
            self.start_ai(tid, cid, order_id, user)
        else:
            self._run(self.settle, tid, cid, order_id)
        return self.get_order(tid, cid, order_id)

    def _read_here(self, raw: bytes, text: str, name: str, kind: str) -> Tuple[Optional[Dict[str, Any]], str]:
        """Read without AI where that is possible. None means the document has no words this program can get at."""
        if not raw:
            return reading.read_text(text), ""
        if kind in ("sheet", "text/plain"):
            rows = sheet_rows(name, base64.b64encode(raw).decode())
            if kind == "text/plain" and not name.lower().endswith((".csv", ".tsv")):
                words = raw.decode("utf-8-sig", "replace")
                return reading.read_text(words), words
            return reading.read_rows(rows), "\n".join("\t".join(r) for r in rows if any(r))
        if kind == "application/pdf":
            words = pdf_words(raw)
            found = reading.read_text(words) if words.strip() else None
            if found and found["lines"]:
                return found, words
        return None, ""

    def _keep_reading(self, tid: str, cid: str, order_id: str, doc: Dict[str, Any], read_by: str) -> None:
        """Save what the document says, and what that means in our own records."""
        order = self._order(tid, cid, order_id)
        own = str((self.services["tenancy"].get_company(tid, cid) or {}).get("tax_id") or "").upper()
        gstins = [g for g in doc["gstins"] if g != own]
        changes: Dict[str, Any] = {
            "read_by": read_by, "status": "planning", "started_at": utc_now_iso(), "work_json": {}, "problem": "", "customer_name": doc["customer_name"], "po_number": doc["po_number"], "po_date": doc["po_date"], "needed_by": doc["needed_by"],
            "read_json": {"gstins": gstins, "ship_to": doc["ship_to"], "total": str(doc["total"]) if doc["total"] is not None else "", "currency": doc["currency"], "skipped": doc["skipped"]},
        }
        if not order["customer_id"]:
            customers = [c for c in self._rows("sales_customers", tid, company_id=cid) if int(c["is_active"])]
            hit = match_customer(customers, doc["customer_name"], gstins, order["original_text"])
            wrote = [c for c in customers if order["sender"] and str(c["email"] or "").strip().lower() == order["sender"]]
            if len(wrote) == 1 and hit["score"] < 90:
                hit = {"customer_id": wrote[0]["id"], "score": 90, "how": "Their saved email address sent it"}
            changes.update(customer_id=hit["customer_id"] or "", customer_score=hit["score"], customer_how=hit["how"])
        self._update("poa_orders", tid, order_id, changes)
        self.db.execute("DELETE FROM poa_order_lines WHERE tenant_id = ? AND order_id = ?", (tid, order_id))
        for n, line in enumerate(doc["lines"], 1):
            self._insert("poa_order_lines", {
                "id": new_id("pal"), "tenant_id": tid, "order_id": order_id, "line_no": n, "raw": line["raw"], "code": " | ".join(c for c in line["codes"] if c != line["description"])[:200], "description": line["description"],
                "unit": line["unit"], "needed_by": line["needed_by"], **{k: str(line[k]) if line[k] is not None else "" for k in ("qty", "price", "tax_rate", "amount")},
            })
        self._event(tid, order_id, ROBOT, f"Read {len(doc['lines'])} {'line' if len(doc['lines']) == 1 else 'lines'}" + (" with AI" if read_by == "ai" else ""))
        self._match_lines(tid, cid, order_id)

    def _match_lines(self, tid: str, cid: str, order_id: str) -> None:
        order = self._order(tid, cid, order_id)
        items = self.db.fetchall("SELECT id, sku, name, barcode, selling_price FROM inv_items WHERE tenant_id = ? AND company_id = ? AND is_active = 1", (tid, cid))
        matcher = ItemMatcher(items, self._rows("poa_item_names", tid, company_id=cid), order["customer_id"])
        for line in self._lines(tid, order_id):
            if int(line["confirmed"]):
                continue
            hit = matcher.match([c for c in line["code"].split(" | ") if c], line["description"], line["price"])
            self._update("poa_order_lines", tid, line["id"], {"item_id": hit["item_id"] or "", "score": hit["score"], "how": hit["how"], "others_json": hit["others"]})

    # ── Looking at it ─────────────────────────────────────────────────────
    def _order(self, tid: str, cid: str, order_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM poa_orders WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, order_id))
        if not row:
            raise KeyError("Customer order not found")
        return row

    def _lines(self, tid: str, order_id: str) -> List[Dict[str, Any]]:
        return self._rows("poa_order_lines", tid, "line_no", order_id=order_id)

    def _event(self, tid: str, order_id: str, actor: str, what: str) -> None:
        last = self.db.fetchone("SELECT COALESCE(MAX(seq), 0) AS n FROM poa_events WHERE tenant_id = ? AND order_id = ?", (tid, order_id))
        self._insert("poa_events", {"id": new_id("pae"), "tenant_id": tid, "order_id": order_id, "seq": int(last["n"]) + 1 if last else 1, "actor": actor, "what": what[:500], "created_at": utc_now_iso()})

    def look(self, tid: str, cid: str, order: Dict[str, Any], tell: Callable[[str, str], None] = lambda stage, found: None) -> Dict[str, Any]:
        """Check an order and plan it from the records as they are now. Changes nothing. `tell` hears what each stage found.

        A check at level "stop" has to be put right first. At level "ask" a person may go ahead all the same.
        """
        limits = self.settings(tid, cid)
        said = json.loads(order["read_json"])
        lines = self._lines(tid, order["id"])
        checks: List[Dict[str, str]] = []

        def note(level: str, key: str, text: str, line: str = "") -> None:
            checks.append({"level": level, "key": key, "text": text, "line": line})

        customer = self._customer(tid, cid, order["customer_id"]) if order["customer_id"] else None
        self._check_customer(tid, cid, order, said, customer, limits, note)
        if not lines:
            note("stop", "lines", "No items were found in this order. Add them by hand, or paste the order as text")
        if said.get("skipped"):
            note("ask", "skipped", f"{len(said['skipped'])} {'row was' if len(said['skipped']) == 1 else 'rows were'} not understood: {'; '.join(said['skipped'][:3])}")
        if said.get("currency", "INR") != "INR":
            note("stop", "currency", f"The order is in {said['currency']}. Only orders in rupees can be handled here")
        if order["read_by"] == "ai":
            note("info" if limits["ai_orders"] else "ask", "ai", "AI read this document. Compare it with the original")

        priced = [self._price_line(tid, cid, line, customer, limits, partial(note, line=line["id"])) for line in lines]
        value = sum((p["total"] for p in priced), Decimal(0))
        ready = bool(lines) and all(p["ok"] for p in priced)
        if ready:
            self._check_money(tid, cid, order, said, customer, priced, value, limits, note)
        found: List[Dict[str, str]] = []

        def hear(stage: str, what: str) -> None:
            found.append({"stage": stage, "title": dict(looked.STAGES)[stage], "found": what})
            tell(stage, what)
        hear("order", looked.order(len(lines), sum(c["level"] in ("stop", "ask") for c in checks)))
        plan = self._plan(tid, cid, order, priced, limits, note, hear) if ready else planner._impossible("The plan is made once every line is clear")
        plan["looked"] = found
        return {"checks": checks, "plan": plan, "value": value, "priced": priced, "blocked": any(c["level"] == "stop" for c in checks), "waits": any(c["level"] in ("stop", "ask") for c in checks)}

    def _check_customer(self, tid: str, cid: str, order: Dict[str, Any], said: Dict[str, Any], customer: Optional[Dict[str, Any]], limits: Dict[str, Any], note: Any) -> None:
        if not customer:
            note("stop", "customer", f"{order['customer_name'] or 'The customer'} is not among your customers. Choose the customer, or add them first")
        else:
            if not int(customer["is_active"]):
                note("stop", "customer", f"{customer['name']} is switched off")
            if int(order["customer_score"]) < 95:
                note("ask", "customer", f"Is this from {customer['name']}? {order['customer_how']}")
            if said.get("gstins") and customer["gstin"] and customer["gstin"].upper() not in said["gstins"]:
                note("ask", "gstin", f"The GSTIN on the order is {said['gstins'][0]}, but {customer['name']} is saved with {customer['gstin']}")
            saved = str(customer["email"] or "").strip().lower()
            if order["sender"] and order["sender"] != saved:
                # Anyone at the customer's own domain will do. Free mail addresses have to match in full.
                place = order["sender"].rpartition("@")[2]
                if not saved:
                    note("info", "sender", f"It came from {order['sender']}. No email address is saved for {customer['name']} to compare it with")
                elif place in FREE_MAIL or place != saved.rpartition("@")[2]:
                    note("ask", "sender", f"It came from {order['sender']}, but {customer['name']} is saved with {saved}. Ask them by phone if you don't know this address")
            before = self.db.fetchone("SELECT id FROM sales_orders WHERE tenant_id = ? AND company_id = ? AND customer_id = ? AND status <> 'cancelled' LIMIT 1", (tid, cid, customer["id"]))
            if not before:
                note("info" if limits["new_customers"] else "ask", "new_customer", f"This is the first order from {customer['name']}")
        if not order["po_number"]:
            note("stop", "number", "No PO number was found. Enter it, so that the same order can't be taken twice")
        elif customer:
            claim = self._rows("poa_claims", tid, company_id=cid, customer_id=customer["id"], po_plain=plain(order["po_number"]))
            if claim and claim[0]["order_id"] != order["id"]:
                first = self._order(tid, cid, claim[0]["order_id"])
                note("stop", "duplicate", f"PO {order['po_number']} from {customer['name']} is already in work as {first['ref_no']}. If this is a changed version, undo that one first")
            twins = [o for o in self._rows("poa_orders", tid, company_id=cid, status="review", customer_id=customer["id"]) if o["id"] != order["id"] and plain(o["po_number"]) == plain(order["po_number"])]
            if twins:
                note("ask", "twin", f"{twins[0]['ref_no']} has the same PO number and is also waiting")
        if order["po_date"] and order["po_date"] > today_iso():
            note("ask", "date", f"The order is dated {long_date(order['po_date'])}, which is in the future")

    def _price_line(self, tid: str, cid: str, line: Dict[str, Any], customer: Optional[Dict[str, Any]], limits: Dict[str, Any], note: Any) -> Dict[str, Any]:
        """What a line means in our item, unit and price. `ok` is false while something has to be put right."""
        where = f"Line {line['line_no']}"
        out: Dict[str, Any] = {"line": line, "ok": False, "total": Decimal(0), "ours": None, "theirs": None, "qty": None, "rate": None}
        qty = to_decimal(line["qty"])
        if not line["item_id"]:
            note("stop", "match", f"{where}: {line['description'] or line['code']} is not in your catalogue. Choose the item")
            return out
        item = self._item(tid, cid, line["item_id"])
        out["item"] = item
        if not int(line["confirmed"]) and int(line["score"]) < limits["match_score"]:
            note("ask", "match", f"{where}: is this {item['name']}? {line['how']}, {line['score']}% sure")
        if not int(item["is_active"]) or not int(item["can_be_sold"]):
            note("stop", "sellable", f"{where}: {item['name']} is not for sale. Change that on the item, or choose another")
            return out
        holds = self.to_stock_units(tid, item, line["unit"])
        if qty <= 0:
            note("stop", "qty", f"{where}: enter the quantity")
            return out
        if not holds:
            note("stop", "unit", f"{where}: the order says {line['unit']}, but {item['name']} is counted in {item['uom']}. Say how many a {line['unit']} holds")
            return out
        out["qty"] = round_qty(qty * holds)
        if out["qty"] <= 0:
            note("stop", "qty", f"{where}: the quantity is too small")
            return out
        if holds != 1:
            note("info", "unit", f"{where}: {num(qty)} {line['unit']} is {num(out['qty'])} {item['uom']} of {item['name']}")
        elif not line["unit"]:
            note("info", "unit", f"{where}: no unit was given, so {item['uom']} is used")
        ours = to_decimal(self.sales.resolve_unit_price(tid, cid, item["id"], float(out["qty"]), customer["price_tier"] if customer else "standard"))
        theirs = round_qty(to_decimal(line["price"]) / holds) if line["price"] else None
        out.update(ours=ours, theirs=theirs)
        if theirs is None or theirs == ours:
            rate = ours
        elif ours <= 0:
            rate = theirs
            note("ask", "price", f"{where}: {item['name']} has no price in your list. The order says {rupees(theirs)}")
        else:
            gap = abs(theirs - ours) / ours * 100
            rate = {"ours": ours, "theirs": theirs}.get(line["price_use"], theirs)
            if gap > to_decimal(limits["price_pct"]):
                if line["price_use"]:
                    note("info", "price", f"{where}: {'your' if line['price_use'] == 'ours' else 'their'} price of {rupees(rate)} was chosen for {item['name']}")
                else:
                    note("stop", "price", f"{where}: the order says {rupees(theirs)} for {item['name']}, your price is {rupees(ours)} ({gap:.1f}% {'lower' if theirs < ours else 'higher'}). Choose which to use")
        if rate <= 0:
            note("stop", "price", f"{where}: {item['name']} has no price. Enter one")
            return out
        if line["tax_rate"] and to_decimal(line["tax_rate"]) not in (to_decimal(item["tax_rate"]), to_decimal(item["tax_rate"]) / 2):  # half is CGST alone
            note("ask", "gst", f"{where}: the order says {num(line['tax_rate'])}% GST, {item['name']} has {num(item['tax_rate'])}%. Yours is used")
        if line["amount"] and line["price"]:
            says, base = to_decimal(line["amount"]), round_money(qty * to_decimal(line["price"]))
            if all(abs(says - round_money(base * f)) > 1 for f in (Decimal(1), 1 + to_decimal(item["tax_rate"]) / 100)):
                note("ask", "sum", f"{where}: {num(qty)} × {rupees(line['price'])} is {rupees(base)}, but the order says {rupees(says)}. There may be a discount")
        base = round_money(out["qty"] * rate)
        out.update(ok=True, rate=rate, total=base + round_money(base * to_decimal(item["tax_rate"]) / 100), base=base)
        return out

    def _check_money(self, tid: str, cid: str, order: Dict[str, Any], said: Dict[str, Any], customer: Optional[Dict[str, Any]], priced: List[Dict[str, Any]], value: Decimal, limits: Dict[str, Any], note: Any) -> None:
        if limits["automatic"] and value > to_decimal(limits["max_value"]):
            note("ask", "value", f"The order is worth {rupees(value)} with GST, above your limit of {rupees(limits['max_value'])} for orders that run by themselves")
        if said.get("total"):
            total = to_decimal(said["total"])
            theirs = sum((to_decimal(p["line"]["qty"]) * to_decimal(p["line"]["price"] or p["rate"]) for p in priced), Decimal(0))
            sums = [theirs, sum((p["base"] for p in priced), Decimal(0)), value]
            if all(abs(total - s) > max(Decimal(2), s / 200) for s in sums):
                note("ask", "total", f"The order's total is {rupees(total)}, but its lines come to {rupees(theirs)} before GST")
        if customer and to_decimal(customer["credit_limit"]) > 0:
            owes = to_decimal(self.finance.get_customer_credit_status(tid, cid, customer["id"], float(customer["credit_limit"]))["outstanding"])
            open_orders = self.db.fetchall("SELECT l.qty, l.delivered_qty, l.line_total FROM sales_order_lines l JOIN sales_orders o ON o.id = l.order_id WHERE o.tenant_id = ? AND o.company_id = ? AND o.customer_id = ? AND o.status IN ('confirmed', 'partial_delivered')", (tid, cid, customer["id"]))
            waiting = sum((to_decimal(r["line_total"]) * (1 - to_decimal(r["delivered_qty"]) / to_decimal(r["qty"])) for r in open_orders if to_decimal(r["qty"]) > 0), Decimal(0))
            reach = round_money(owes + waiting + value)
            limit = to_decimal(customer["credit_limit"])
            if reach > limit:
                note("stop", "credit", f"This takes {customer['name']} to {rupees(reach)}, over the credit limit of {rupees(limit)}. They owe {rupees(owes)} and have {rupees(waiting)} on order. Collect a payment, or raise the limit on the customer")
            else:
                note("ok", "credit", f"Within the credit limit: {rupees(reach)} of {rupees(limit)} with this order")

    def _plan(self, tid: str, cid: str, order: Dict[str, Any], priced: List[Dict[str, Any]], limits: Dict[str, Any], note: Any, hear: Callable[[str, str], None]) -> Dict[str, Any]:
        raw = self.mfg.planning_facts(tid, cid, [p["item"]["id"] for p in priced], others_first=True)
        hear("sales", looked.sales(raw, list(dict.fromkeys(p["item"]["id"] for p in priced))))
        lines = [{"line_id": p["line"]["id"], "item_id": p["item"]["id"], "qty": p["qty"], "needed_by": p["line"]["needed_by"]} for p in priced]
        plan = planner.make_plan(raw, self._requested(tid, cid, raw), lines, order["needed_by"], int(limits["pack_days"]), {i: self._where_to_buy(tid, i, row) for i, row in raw["items"].items() if row["supply_type"] != "make"}, self.crew(tid, cid, raw))
        if not plan["possible"]:
            note("stop", "plan", plan["reason"])
            return plan
        people = plan["people"]
        for text in people["short"]:
            note("ask", "people", f"{text}, so this date may slip")
        for text in self.leave_near(tid, cid, plan):
            note("info", "people", text)
        if people["asked"] and people["nobody_listed"]:
            note("info", "people", f"Nobody is listed for {planner.join(people['nobody_listed'])} yet, so the plan counts only the machine's time there")
        if order["option_id"] in {o["id"] for o in plan["options"]}:
            plan["choice"] = order["option_id"]
            plan["words"] = planner.words_for(plan)
        for stage, what in (("stock", looked.stock(plan)), ("floor", looked.floor(raw, plan)), ("people", looked.people(plan)), ("buy", looked.buy(plan)), ("plan", looked.dates(plan))):
            hear(stage, what)
        chosen = next(o for o in plan["options"] if o["id"] == plan["choice"])
        if plan["needed_by"] and not chosen["on_time"]:
            note("info" if limits["late_orders"] else "ask", "late", f"It can go by {long_date(chosen['last'])}. The customer asked for {long_date(plan['needed_by'])}")
        elif plan["needed_by"]:
            note("ok", "late", f"It can go by {long_date(chosen['last'])}, in time for {long_date(plan['needed_by'])}")
        for job in plan["outside"]:
            if not job.get("vendor_id") or not job.get("unit_cost"):
                note("stop", "job_work", f"{job['name']} is made by a job worker, but no job worker and rate are known. Raise its first job work order under Manufacturing")
        for p in priced:
            cost = raw["items"][p["item"]["id"]]["standard_cost"]
            if cost > p["rate"]:
                note("ask", "cost", f"{p['item']['name']} costs {rupees(cost)} and sells here for {rupees(p['rate'])}, so it loses money")
        plan["value"] = float(sum((p["base"] for p in priced), Decimal(0)))
        return plan

    def _where_to_buy(self, tid: str, item_id: str, row: Dict[str, Any]) -> Dict[str, Any]:
        """The supplier set in planning, or whoever supplied it last, at the last price paid to them."""
        if row["supply_type"] == "subcontract":
            past = self.db.fetchall("SELECT vendor_id, rate AS unit_cost FROM mfg_subcontract_orders WHERE tenant_id = ? AND item_id = ? AND order_type = 'item' AND status <> 'cancelled' ORDER BY created_at DESC, id", (tid, item_id))
        else:
            past = self.db.fetchall("SELECT po.vendor_id, l.unit_cost FROM proc_po_lines l JOIN proc_purchase_orders po ON po.id = l.po_id WHERE l.tenant_id = ? AND l.item_id = ? AND po.status NOT IN ('cancelled', 'rejected') ORDER BY po.created_at DESC, po.po_no DESC", (tid, item_id))
        active = {v["id"]: v["name"] for v in self._rows("proc_vendors", tid, is_active=1)}
        vendor = row["vendor_id"] if row["vendor_id"] in active else next((p["vendor_id"] for p in past if p["vendor_id"] in active), "")
        cost = next((p["unit_cost"] for p in past if p["vendor_id"] == vendor), None if row["supply_type"] == "subcontract" else row["standard_cost"])
        return {"vendor_id": vendor, "vendor": active.get(vendor, ""), "unit_cost": float(cost or 0)}

    def _requested(self, tid: str, cid: str, raw: Dict[str, Any]) -> Dict[str, List[Tuple[str, Decimal, str]]]:
        """Purchase requests this module made that nobody has ordered yet. They count as on the way, so they aren't asked for twice."""
        out: Dict[str, List[Tuple[str, Decimal, str]]] = {}
        for link in self._rows("poa_links", tid, kind="requisition"):
            req = self.procurement.get_requisition(tid, link["ref_id"])
            if req["company_id"] != cid or req["status"] not in ("open", "approved"):
                continue
            for need in req["items"]:
                if need["item_id"] not in raw["items"]:
                    continue
                bought = self.db.fetchall("SELECT l.qty FROM proc_po_lines l JOIN proc_purchase_orders po ON po.id = l.po_id WHERE l.tenant_id = ? AND l.requisition_id = ? AND l.item_id = ? AND po.status NOT IN ('cancelled', 'rejected')", (tid, req["id"], need["item_id"]))
                left = to_decimal(need["qty"]) - sum((to_decimal(b["qty"]) for b in bought), Decimal(0))
                if left > 0:
                    due = (dt.date.today() + dt.timedelta(days=raw["items"][need["item_id"]]["lead_time_days"])).isoformat()
                    out.setdefault(need["item_id"], []).append((due, left, req["req_no"]))
        return out

    # ── Changing it ───────────────────────────────────────────────────────
    def _save_look(self, tid: str, order_id: str, seen: Dict[str, Any]) -> None:
        self._update("poa_orders", tid, order_id, {"checks_json": seen["checks"], "plan_json": seen["plan"], "order_value": round_money(seen["value"])})

    def refresh(self, tid: str, cid: str, order_id: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            order = self._order(tid, cid, order_id)
            if order["status"] == "review":
                self._save_look(tid, order_id, self.look(tid, cid, order))
        return self.get_order(tid, cid, order_id)

    def change(self, tid: str, cid: str, order_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Correct what was read: customer, number, dates or how to send."""
        with self.db.transaction(tid):
            order = self._waiting(tid, cid, order_id, "unread")
            changes: Dict[str, Any] = {}
            for field in ("po_date", "needed_by"):
                if field in data:
                    day = reading.day(data[field])
                    if data[field] and not day:
                        raise ValueError("Enter the date like 31/12/2026")
                    changes[field] = day
            if "po_number" in data:
                changes["po_number"] = str(data["po_number"] or "").strip()[:60]
            if "option_id" in data:
                if data["option_id"] not in ("together", "split"):
                    raise ValueError("Choose how to send it")
                changes["option_id"] = data["option_id"]
            if "customer_id" in data:
                customer = self._customer(tid, cid, data["customer_id"])
                changes.update(customer_id=customer["id"], customer_score=100, customer_how="Chosen by a person")
            if not changes:
                raise ValueError("Nothing was changed")
            self._update("poa_orders", tid, order_id, changes)
            if changes.get("customer_id", order["customer_id"]) != order["customer_id"]:
                self._match_lines(tid, cid, order_id)
            words = {"po_date": "PO date", "needed_by": "date needed", "po_number": "PO number", "option_id": "how to send it", "customer_id": "customer"}
            self._event(tid, order_id, actor, "Changed the " + ", ".join(words[k] for k in changes if k in words))
        return self.refresh(tid, cid, order_id)

    def change_line(self, tid: str, cid: str, order_id: str, line_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Choose the item, correct a figure or settle the price. A chosen item is remembered for this customer."""
        with self.db.transaction(tid):
            order = self._waiting(tid, cid, order_id)
            line = next((ln for ln in self._lines(tid, order_id) if ln["id"] == line_id), None)
            if not line:
                raise KeyError("Line not found")
            changes = self._line_values(tid, cid, data)
            if "item_id" in changes and (line["code"] or line["description"]):
                learn = [c for c in line["code"].split(" | ") if c] or [line["description"]]
                item = self._item(tid, cid, changes["item_id"])
                for name in learn:
                    if order["customer_id"] and len(plain(name)) >= 2 and plain(name) not in (plain(item["sku"]), plain(item["name"])):
                        self._save_name(tid, cid, item["id"], order["customer_id"], name, "learned", actor)
            self._update("poa_order_lines", tid, line_id, changes)
            self._event(tid, order_id, actor, f"Corrected line {line['line_no']}")
        return self.refresh(tid, cid, order_id)

    def add_line(self, tid: str, cid: str, order_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._waiting(tid, cid, order_id, "unread")
            values = self._line_values(tid, cid, {**data, "item_id": data.get("item_id"), "qty": data.get("qty")})
            n = max((int(ln["line_no"]) for ln in self._lines(tid, order_id)), default=0) + 1
            if n > reading.MAX_LINES:
                raise ValueError(f"An order can have up to {reading.MAX_LINES} lines")
            self._insert("poa_order_lines", {"id": new_id("pal"), "tenant_id": tid, "order_id": order_id, "line_no": n, "raw": "Added by hand", **values})
            order = self._order(tid, cid, order_id)
            self._update("poa_orders", tid, order_id, {"status": "review", "problem": "", "read_by": order["read_by"] or "person"})
            self._event(tid, order_id, actor, f"Added line {n} by hand")
        return self.refresh(tid, cid, order_id)

    def remove_line(self, tid: str, cid: str, order_id: str, line_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._waiting(tid, cid, order_id)
            line = next((ln for ln in self._lines(tid, order_id) if ln["id"] == line_id), None)
            if not line:
                raise KeyError("Line not found")
            self.db.execute("DELETE FROM poa_order_lines WHERE tenant_id = ? AND id = ?", (tid, line_id))
            self._event(tid, order_id, actor, f"Removed line {line['line_no']}: {line['raw']}")
        return self.refresh(tid, cid, order_id)

    def _line_values(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        if "item_id" in data:
            out.update(item_id=self._item(tid, cid, data["item_id"])["id"], score=100, how="Chosen by a person", confirmed=1)
        for field, label in (("qty", "The quantity"), ("price", "The price")):
            if data.get(field) not in (None, ""):
                amount = decimal(data[field], label)
                if amount <= 0 or amount > reading.MAX_AMOUNT:
                    raise ValueError(f"{label} should be more than zero")
                out[field] = amount
                out["amount"] = ""  # the printed amount no longer belongs to this line
        if "unit" in data:
            out["unit"] = reading.unit(data["unit"])
        if "price_use" in data:
            if data["price_use"] not in ("ours", "theirs"):
                raise ValueError("Choose your price or theirs")
            out["price_use"] = data["price_use"]
        if not out:
            raise ValueError("Nothing was changed")
        return out

    def _waiting(self, tid: str, cid: str, order_id: str, *also: str) -> Dict[str, Any]:
        self.db.lock_row("poa_orders", tid, order_id)
        order = self._order(tid, cid, order_id)
        if order["status"] not in ("review", *also):
            raise ValueError({"done": "This order is already set up. Undo it first to change it", "reading": "This order is still being read"}.get(order["status"], "This order is closed. Open it again first"))
        return order

    def reject(self, tid: str, cid: str, order_id: str, reason: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._waiting(tid, cid, order_id, "unread")
            self._update("poa_orders", tid, order_id, {"status": "rejected", "decided_by": actor, "decided_at": utc_now_iso()})
            self._event(tid, order_id, actor, "Turned down" + (f": {reason.strip()}" if reason.strip() else ""))
            self._log(tid, actor, "order_rejected", "poa_order", order_id, {"reason": reason[:300]})
        return self.get_order(tid, cid, order_id)

    def reopen(self, tid: str, cid: str, order_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self.db.lock_row("poa_orders", tid, order_id)
            order = self._order(tid, cid, order_id)
            if order["status"] not in CLOSED:
                raise ValueError("This order is already open")
            self._update("poa_orders", tid, order_id, {"status": "review" if order["read_by"] else "unread", "decided_by": "", "decided_at": "", "sales_order_id": "", "automatic": 0})
            self._event(tid, order_id, actor, "Opened again")
        return self.refresh(tid, cid, order_id)


# ── Files ─────────────────────────────────────────────────────────────────
def file_type(raw: bytes, name: str) -> str:
    """What a file really is, whatever its name says."""
    if raw[:5] == b"%PDF-":
        return "application/pdf"
    if raw[:2] == b"PK":
        if name.lower().endswith((".docx", ".pptx", ".odt")):
            raise ValueError("Word files can't be read here. Save it as a PDF, or copy the order and paste it as text")
        return "sheet"
    picture = picture_type(raw)
    if picture:
        return picture
    if b"\x00" in raw[:4000] or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("This kind of file can't be read. Use PDF, PNG, JPEG, Excel (.xlsx), CSV or text")
    return "text/plain"


READS_PDF = find_spec("pypdf") is not None


def pdf_words(raw: bytes) -> str:
    """Words of a PDF that was not scanned. Needs the optional pypdf package, and is empty without it."""
    try:
        import io

        from pypdf import PdfReader  # type: ignore

        return "\n".join(page.extract_text(extraction_mode="layout") or "" for page in PdfReader(io.BytesIO(raw)).pages[:30])
    except Exception:  # not installed, or a damaged file: AI or a person can still read it
        return ""
