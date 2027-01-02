from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Dict, List

from packages.modules.ai_assistant import engines
from packages.modules.dms_portals.common import Actor, DmsBase, choice, dt, json, text, to_decimal

QUALITY_DAYS = 90
LAST_RECEIPTS = 10
LAST_PAID = 12


def local_day(moment: str) -> dt.date:
    """The day of a stored UTC time on this computer's clock."""
    return dt.datetime.fromisoformat(moment).astimezone().date()


def rupees(value: Any) -> str:
    """Indian grouping: 12,34,567.00"""
    whole, paise = f"{abs(to_decimal(value)):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"Rs {'-' if to_decimal(value) < 0 else ''}{','.join([*groups, tail])}.{paise}"


def plain_day(iso: str) -> str:
    day = dt.date.fromisoformat(iso)
    return f"{day.day} {day:%b %Y}"


MESSAGES = {
    "en": {
        "gentle": "Hello {name},\nA small reminder from {company}. This payment is due:\n{lines}\nTotal: {total}\nIf you have already paid, please ignore this message. Thank you.",
        "firm": "Hello {name},\nThese invoices from {company} are past their due date:\n{lines}\nTotal: {total}\nPlease tell us which day you will pay. If something is wrong with an invoice, let us know and we will sort it out.",
        "final": "Hello {name},\nThese invoices from {company} are still unpaid, the oldest {oldest} days after its due date:\n{lines}\nTotal: {total}\nPlease pay within 7 days or call us, so that we can continue supplying you as usual.",
        "line": "- {no}: {amount}, due {due}, {days} days late",
    },
    "hi": {
        "gentle": "नमस्ते {name},\n{company} की ओर से एक छोटा सा अनुस्मारक। यह भुगतान बाकी है:\n{lines}\nकुल: {total}\nअगर आपने भुगतान कर दिया है, तो कृपया इस संदेश पर ध्यान न दें। धन्यवाद।",
        "firm": "नमस्ते {name},\n{company} के इन बिलों की तारीख निकल चुकी है:\n{lines}\nकुल: {total}\nकृपया बताएं कि आप किस दिन भुगतान करेंगे। अगर किसी बिल में कोई गलती है, तो हमें बताएं।",
        "final": "नमस्ते {name},\n{company} के ये बिल अब तक बाकी हैं, सबसे पुराना तय तारीख से {oldest} दिन बाद भी:\n{lines}\nकुल: {total}\nकृपया 7 दिन में भुगतान करें या हमें फ़ोन करें, ताकि हम आपको पहले की तरह माल भेजते रहें।",
        "line": "- {no}: {amount}, तारीख {due}, {days} दिन की देरी",
    },
}


class AdviceMixin(DmsBase):
    """Collects the records and hands them to the engines. Needs no AI and no internet."""

    # ── What to buy ───────────────────────────────────────────────────────
    def weekly_use(self, tid: str, cid: str) -> Dict[str, List[float]]:
        """Use of each item in each of the last full weeks, oldest first, ending yesterday. Sales and issues, not transfers."""
        today = dt.date.today()
        start = {r["item_id"]: local_day(r["first"]) for r in self.db.fetchall("SELECT item_id, MIN(created_at) AS first FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? GROUP BY item_id", (tid, cid))}
        series = {item: [0.0] * min(52, (today - day).days // 7) for item, day in start.items()}
        rows = self.db.fetchall("SELECT item_id, qty_delta, created_at FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND movement_type IN ('sale', 'issue') AND created_at >= ?",
                                (tid, cid, (today - dt.timedelta(days=366)).isoformat()))
        for r in rows:
            back = (today - local_day(r["created_at"])).days
            if back >= 1 and (back - 1) // 7 < len(series[r["item_id"]]):
                series[r["item_id"]][-1 - (back - 1) // 7] -= float(r["qty_delta"])
        return {item: [max(0.0, w) for w in weeks] for item, weeks in series.items()}

    def _purchases(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        """For each item: ordered or asked for and still to arrive, days each delivery took, and who sold it last at what price."""
        found: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"on_order": 0.0, "took": [], "supplier": "", "cost": None, "waiting": []})
        orders = {p["id"]: p for p in self._rows("proc_purchase_orders", tid, "order_date, created_at", company_id=cid)}
        lines = self._rows("proc_po_lines", tid)
        for ln in sorted((x for x in lines if x["po_id"] in orders), key=lambda x: (orders[x["po_id"]]["order_date"], orders[x["po_id"]]["created_at"])):
            po, item = orders[ln["po_id"]], found[ln["item_id"]]
            if po["status"] in ("cancelled", "rejected"):
                continue
            item["supplier"], item["cost"] = po["vendor_name"], float(ln["unit_cost"])
            left = float(to_decimal(ln["qty"]) - to_decimal(ln["received_qty"]))
            if left > 0 and po["status"] in ("draft", "pending_approval", "approved", "partial_received"):
                item["on_order"] += left
                item["waiting"].append(po["po_no"])
        asked = {(ln["requisition_id"], ln["item_id"]): Decimal(0) for ln in lines if ln["requisition_id"]}
        for ln in lines:
            if ln["requisition_id"] and ln["po_id"] in orders and orders[ln["po_id"]]["status"] not in ("cancelled", "rejected"):
                asked[(ln["requisition_id"], ln["item_id"])] += to_decimal(ln["qty"])
        for req in self._rows("proc_requisitions", tid, "created_at, req_no", company_id=cid):
            if req["status"] in ("open", "approved"):
                for line in json.loads(req["items_json"] or "[]"):
                    left = float(to_decimal(line.get("qty") or 0) - asked.get((req["id"], line.get("item_id")), Decimal(0)))
                    if line.get("item_id") and left > 0:
                        found[line["item_id"]]["on_order"] += left
                        found[line["item_id"]]["waiting"].append(req["req_no"])
        receipts = self.db.fetchall("SELECT g.po_id, g.receipt_date, l.item_id FROM proc_grns g JOIN proc_grn_lines l ON l.grn_id = g.id AND l.tenant_id = g.tenant_id WHERE g.tenant_id = ? AND g.company_id = ? ORDER BY g.receipt_date, g.created_at", (tid, cid))
        split = {r["po_id"] for r in self.db.fetchall("SELECT DISTINCT po_id FROM proc_po_calls WHERE tenant_id = ?", (tid,))}
        for r in receipts:
            if r["po_id"] in orders and r["po_id"] not in split:  # deliveries planned for later say nothing about how long buying takes
                days = (dt.date.fromisoformat(r["receipt_date"][:10]) - dt.date.fromisoformat(orders[r["po_id"]]["order_date"][:10])).days
                found[r["item_id"]]["took"].append(max(0, days))
        return found

    def buying_advice(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        who.need("procurement.read")
        use, bought = self.weekly_use(tid, cid), self._purchases(tid, cid)
        made = {r["item_id"] for r in self._rows("mfg_boms", tid, company_id=cid, status="active")} if self.has_table("mfg_boms") else set()
        items = []
        for it in self.services["inventory"].list_items(tid, cid):
            if it["id"] in made or not it["is_active"] or it["item_type"] in ("service", "bundle", "variant_parent") or (it["id"] not in bought and not float(it["reorder_level"])):
                continue
            history = bought[it["id"]] if it["id"] in bought else {"on_order": 0.0, "took": [], "supplier": "", "cost": None, "waiting": []}
            demand = engines.forecast(use.get(it["id"], []))
            delivery = engines.delivery_time(history["took"][-LAST_RECEIPTS:], int(it["lead_time_days"]))
            result = engines.reorder(it["available"], history["on_order"], demand, delivery, float(it["reorder_level"]))
            cost = history["cost"] if history["cost"] is not None else float(it["standard_cost"])
            items.append({"id": it["id"], "sku": it["sku"], "name": it["name"], "uom": it["uom"], "available": it["available"], "on_order": history["on_order"], "orders": history["waiting"], "typed_level": float(it["reorder_level"]),
                          "supplier": history["supplier"], "unit_cost": cost, "value": round(result["qty"] * cost, 2), "demand": demand, "delivery": delivery, **result})
        items.sort(key=lambda i: (not i["buy"], i["order_in"] if i["order_in"] is not None else 1e9, i["sku"]))
        return {"items": items, "made": len(made), "service_level": engines.SERVICE_LEVEL, "cover_weeks": engines.COVER_WEEKS, "value": round(sum(i["value"] for i in items), 2)}

    def request_purchase(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        """Turn chosen lines into a purchase request. The quantities are worked out again here and the person's own changes kept."""
        who.need("procurement.write")
        wanted = data.get("items")
        if not isinstance(wanted, list) or not wanted or not all(isinstance(w, dict) for w in wanted):
            raise ValueError("Choose at least one item")
        known = {i["id"]: i for i in self.buying_advice(tid, cid, who)["items"]}
        lines = []
        for w in wanted:
            item = known.get(text(w.get("item_id")))
            if not item:
                raise ValueError("One of the items can't be bought")
            try:
                qty = float(w.get("qty") or 0)
            except (TypeError, ValueError):
                raise ValueError(f"Enter a quantity for {item['name']}") from None
            if not 0 < qty < 1e9:
                raise ValueError(f"Enter a quantity for {item['name']}")
            lines.append({"item_id": item["id"], "sku": item["sku"], "qty": qty, "estimated_cost": item["unit_cost"]})
        with self.db.transaction(tid):
            made = self.services["procurement"].create_requisition(tid, cid, lines, who.id, source="reorder_advice")
            self._log(tid, who.id, "purchase_requested", "requisition", made["id"], {"lines": len(lines)})
        return {"id": made["id"], "number": made["req_no"]}

    # ── Who to remind ─────────────────────────────────────────────────────
    def late_payments(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        who.need("finance.ar.read")
        today = dt.date.today()
        invoices = [i for i in self._rows("fin_ar_invoices", tid, "due_date, invoice_no", company_id=cid) if i["status"] not in ("draft", "cancelled") and i["invoice_type"] != "proforma"]
        paid_on: Dict[str, str] = {}
        for p in self._rows("fin_payments", tid, company_id=cid, direction="inbound", status="cleared"):
            if p["invoice_id"]:
                paid_on[p["invoice_id"]] = max(paid_on.get(p["invoice_id"], ""), p["payment_date"][:10])
        delays: Dict[str, List[int]] = defaultdict(list)
        for i in invoices:
            if i["status"] == "paid" and i["invoice_type"] != "credit_note" and i["id"] in paid_on:
                delays[i["customer_id"]].append((dt.date.fromisoformat(paid_on[i["id"]]) - dt.date.fromisoformat(i["due_date"][:10])).days)
        customers: Dict[str, Dict[str, Any]] = {}
        credit: Dict[str, Decimal] = defaultdict(Decimal)
        for i in invoices:
            left = to_decimal(i["grand_total"]) - to_decimal(i["paid_amount"])
            if left <= 0:
                continue
            if i["invoice_type"] == "credit_note":
                credit[i["customer_id"]] += left
                continue
            days = (today - dt.date.fromisoformat(i["due_date"][:10])).days
            if days < 1:
                continue
            c = customers.setdefault(i["customer_id"], {"id": i["customer_id"], "name": i["customer_name"], "invoices": [], "owed": Decimal(0)})
            c["invoices"].append({"id": i["id"], "number": i["invoice_no"], "due": i["due_date"][:10], "days_late": days, "left": float(left)})
            c["owed"] += left
        out = []
        for c in customers.values():
            habit = engines.paying_habit(delays[c["id"]][-LAST_PAID:])
            worst = max(x["days_late"] for x in c["invoices"])
            out.append({**c, "owed": float(c["owed"]), "credit": float(credit[c["id"]]), "days_late": worst, "habit": habit, "tone": engines.reminder_tone(worst),
                        "unusual": bool(habit["ok"] and worst > max(habit["worst"], habit["usual"] + 7)), "weight": sum(x["left"] * x["days_late"] for x in c["invoices"])})
        out.sort(key=lambda c: -c["weight"])
        return {"customers": out, "owed": round(sum(c["owed"] for c in out), 2), "invoices": sum(len(c["invoices"]) for c in out)}

    def reminder(self, tid: str, cid: str, who: Actor, customer_id: str, language: Any = "en", tone: Any = None) -> Dict[str, Any]:
        """A message for the person to check and send themselves. Nothing is sent from here."""
        words = MESSAGES[choice(language or "en", "Language", list(MESSAGES))]
        c = next((x for x in self.late_payments(tid, cid, who)["customers"] if x["id"] == customer_id), None)
        if not c:
            raise KeyError("This customer has no late invoices")
        tone = choice(tone or c["tone"], "Tone", ("gentle", "firm", "final"))
        company = next((x["name"] for x in self.services["tenancy"].list_companies(tid) if x["id"] == cid), "")
        profile = self.services["documents"].get_profile(tid, cid) if hasattr(self.services.get("documents"), "get_profile") else {}
        lines = "\n".join(words["line"].format(no=i["number"], amount=rupees(i["left"]), due=plain_day(i["due"]), days=i["days_late"]) for i in c["invoices"])
        contact = self._row("sales_customers", tid, id=customer_id) if self.has_table("sales_customers") else None
        return {"message": words[tone].format(name=c["name"], company=profile.get("name") or company, lines=lines, total=rupees(c["owed"]), oldest=c["days_late"]), "tone": tone, "name": c["name"], "credit": c["credit"],
                "phone": (contact or {}).get("phone", ""), "email": (contact or {}).get("email", "")}

    # ── Quality ───────────────────────────────────────────────────────────
    def quality_advice(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        who.need("qms.read")
        if not self.has_table("qms_inspections"):
            return {"days": QUALITY_DAYS, "overall": engines.rejection(0, 0, 0, 0), "groups": [], "problems": [], "complaints": []}
        today = dt.date.today()

        def period(moment: str) -> int:
            """0 for the last 90 days, 1 for the 90 before, 2 for older."""
            return min(2, max(0, (today - local_day(moment)).days) // QUALITY_DAYS)

        names = {i["id"]: i["name"] for i in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        counts: Dict[Any, List[int]] = defaultdict(lambda: [0, 0, 0, 0])
        for r in self._rows("qms_inspections", tid, company_id=cid):
            when = period(r["inspected_at"] or r["created_at"])
            if r["status"] not in ("passed", "partial", "failed") or when > 1:
                continue
            bad = int(r["status"] != "passed" or to_decimal(r["qty_rejected"]) > 0)
            for key in [("", "All inspections"), ("Item", names.get(r["item_id"], "Unknown item"))] + ([("Supplier", r["party_name"])] if r["party_type"] == "vendor" and r["party_name"] else []):
                counts[key][2 * when] += bad
                counts[key][2 * when + 1] += 1
        overall = engines.rejection(*counts.pop(("", "All inspections"), [0, 0, 0, 0]))
        groups = [{"kind": k, "name": n, **engines.rejection(*c)} for (k, n), c in counts.items() if c[1]]
        groups.sort(key=lambda g: (-g["bad"], -g["lots"], g["name"]))
        problems: Dict[str, Dict[str, Any]] = {}
        for r in self._rows("qms_ncrs", tid, company_id=cid):
            if period(r["created_at"]) == 0:
                p = problems.setdefault(r["defect"].strip().lower(), {"defect": r["defect"].strip(), "times": 0, "open": 0, "loss": Decimal(0), "where": set()})
                p["times"] += 1
                p["open"] += r["status"] != "closed"
                p["loss"] += to_decimal(r["loss_value"])
                p["where"].add(names.get(r["item_id"], "") or r["party_name"])
        ranked = sorted(problems.values(), key=lambda p: (-p["loss"], -p["times"], p["defect"]))
        complaints = [{"number": c["complaint_no"], "customer": c["customer_name"], "subject": c["subject"], "item": names.get(c["item_id"], ""), "severity": c["severity"], "status": c["status"], "received_on": c["received_on"]}
                      for c in self._rows("qms_complaints", tid, "received_on DESC, complaint_no", company_id=cid) if c["status"] == "open" or (today - dt.date.fromisoformat(c["received_on"][:10])).days < QUALITY_DAYS]
        return {"days": QUALITY_DAYS, "overall": overall, "groups": groups, "complaints": complaints,
                "problems": [{**p, "loss": float(p["loss"]), "where": ", ".join(sorted(w for w in p["where"] if w))} for p in ranked]}
