"""Where new leads come from without AI: your own records, and a file."""
from __future__ import annotations

import datetime as dt
import re
from statistics import median
from typing import Any, Callable, Dict, List, Tuple

from packages.modules.dms_portals.common import new_id, text, utc_now_iso
from packages.modules.leads import engines
from packages.modules.reports.importer import day, number, read_rows, state

MAX_ROWS = 2000
ORDER = ("stopped", "quote", "also", "lost")
ASK_AGAIN = {"price": "Your price or theirs may have moved", "delivery": "You may be able to deliver sooner now", "sample": "Worth another try if you changed the product", "answer": "They never said no", "timing": "They may need it now", "terms": "Your terms or theirs may have changed"}
COLUMNS: Tuple[Tuple[str, str, Tuple[str, ...], str], ...] = (  # field, heading, other headings in exports, example
    ("company_name", "Business", ("company", "company name", "business name", "sender company", "organisation", "organization", "firm"), "Example Packaging"),
    ("name", "Contact person", ("name", "contact", "contact name", "sender name", "buyer name", "person"), "A. Kumar"),
    ("phone", "Phone", ("mobile", "mobile number", "mobile no", "phone number", "phone no", "contact number", "contact no", "sender mobile", "whatsapp"), "9000000000"),
    ("email", "Email", ("email id", "e mail", "mail", "sender email", "email address"), "buyer@example.com"),
    ("city", "Town", ("city", "sender city", "location", "place", "district"), "Pune"),
    ("state_code", "State", ("sender state", "state name", "region"), "Maharashtra"),
    ("product_name", "Product", ("product name", "query product name", "product required", "requirement", "item", "subject"), "Packing tape 48mm"),
    ("qty", "Quantity", ("qty", "required quantity", "order quantity"), "500"),
    ("need", "What they wrote", ("message", "query message", "enquiry", "inquiry", "details", "remarks", "notes", "description"), "For sealing export cartons"),
    ("value", "Worth about ₹", ("value", "worth", "estimated value", "amount", "order value"), "25000"),
    ("received_on", "Received on", ("date", "query time", "enquiry date", "inquiry date", "received", "received date", "time"), "15/12/2026"),
    ("website", "Website", ("web site", "url", "web"), "https://example.com"),
)


def _plain(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", heading.lower()).strip()


class FindingMixin:
    db: Any
    services: Dict[str, Any]
    create: Any
    _rows: Any
    _row: Any
    _get: Any
    _insert: Any
    _update: Any
    _log: Any
    _load: Any
    _twin: Any

    # ── Your own records ──────────────────────────────────────────────────
    def from_records(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """People who already know you and could buy again. Each says what in the records points to it."""
        today = dt.date.today()
        year_ago, two_years = (today - dt.timedelta(days=365)).isoformat(), (today - dt.timedelta(days=730)).isoformat()
        out: List[Dict[str, Any]] = []
        orders: Dict[str, List[Dict[str, Any]]] = {}
        for o in self.db.fetchall("SELECT id, customer_id, customer_name, subtotal, created_at FROM sales_orders WHERE tenant_id = ? AND company_id = ? AND status <> 'cancelled' ORDER BY created_at", (tid, cid)):
            orders.setdefault(o["customer_id"], []).append(o)
        names = {c["id"]: c["name"] for c in self._rows("sales_customers", tid, company_id=cid)}

        def add(kind: str, key: str, title: str, why: str, worth: float, **data: Any) -> None:
            out.append({"kind": kind, "origin": f"{kind}:{key}", "name": title, "why": why, "worth": round(worth, 2), "data": data})

        gone = set()
        for customer, mine in orders.items():
            days = sorted({o["created_at"][:10] for o in mine})
            if len(days) < 4 or days[-1] < two_years:
                continue
            gaps = [engines.days_between(a, b) for a, b in zip(days, days[1:])]
            usual = median(gaps)
            quiet = engines.days_between(days[-1], today.isoformat())
            if quiet > max(45, 2.5 * usual, *gaps):  # someone who buys for one season a year has been away as long before
                gone.add(customer)
                add("stopped", customer, names.get(customer, mine[-1]["customer_name"]), f"Ordered {len(mine)} times, usually every {max(1, round(usual))} days. Nothing for {quiet} days, since {_day(days[-1])}.", median(float(o["subtotal"]) for o in mine), customer_id=customer)

        # What customers who buy one product usually buy as well
        buys: Dict[str, set] = {}
        spent: Dict[Tuple[str, str], List[float]] = {}
        product = {i["id"]: i["name"] for i in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ? AND can_be_sold = 1 AND is_active = 1", (tid, cid))}
        for r in self.db.fetchall("SELECT o.customer_id, l.item_id, l.qty, l.unit_price FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id WHERE o.tenant_id = ? AND o.company_id = ? AND o.status <> 'cancelled' AND o.created_at >= ?", (tid, cid, year_ago)):
            if r["item_id"] in product:
                buys.setdefault(r["item_id"], set()).add(r["customer_id"])
                spent.setdefault((r["customer_id"], r["item_id"]), []).append(float(r["qty"]) * float(r["unit_price"]))
        best: Dict[Tuple[str, str], Tuple[float, str, int, int]] = {}
        for a, buyers in buys.items():
            for b, also in buys.items():
                both = len(buyers & also)
                if a != b and both >= 3:
                    for customer in buyers - also:
                        others = len(buyers) - 1  # the customer itself proves nothing
                        if both / others >= 0.6 and customer in names:
                            best[(customer, b)] = max(best.get((customer, b), (0.0, "", 0, 0)), (both / others, a, both, others))
        for (customer, b), (_, a, both, others) in best.items():
            if customer not in gone:
                usual_order = median(v for (c, i), values in spent.items() if i == b for v in values)
                add("also", f"{customer}:{b}", names[customer], f"Buys {product[a]}. {both} of the {others} other customers who buy it also buy {product[b]}.", usual_order, customer_id=customer, item_id=b)

        before = (today - dt.timedelta(days=14)).isoformat()
        for q in self._rows("sales_quotations", tid, "created_at DESC", company_id=cid):
            since = any(o["created_at"] > q["created_at"] for o in orders.get(q["customer_id"], []))
            if not q["order_id"] and not q["opportunity_id"] and q["status"] not in ("project", "rejected", "converted") and year_ago <= q["created_at"][:10] <= before and not since:
                add("quote", q["id"], names.get(q["customer_id"], q["customer_name"]), f"Quote {q['quote_no']} of {_day(q['created_at'])} got no order, and nobody followed it up as a deal.", float(q["subtotal"]), customer_id=q["customer_id"])

        for r in self._load(tid, cid):
            key = engines.reason_key(r["reason_text"])
            if r["outcome"] == "lost" and not r["no_contact"] and key in ASK_AGAIN and two_years <= r["closed_on"] <= (today - dt.timedelta(days=90)).isoformat():
                add("lost", r["id"], r["title"], f"Lost on {_day(r['closed_on'])}: {r['reason_text']}. {ASK_AGAIN[key]}.", r["value"], **{k: r[k] for k in ("customer_id", "item_id", "product_name", "need", "city", "state_code", "website") if r[k]},
                    **({"qty": r["qty"]} if float(r["qty"] or 0) else {}), **{k: r[k] for k in ("name", "company_name", "phone", "email") if r[k]})

        taken = {r["origin"] for r in self._load(tid, cid) if r["origin"] and (r["outcome"] == "open" or r["received_on"] >= (today - dt.timedelta(days=180)).isoformat())}
        taken |= {r["origin"] for r in self._rows("lead_found", tid, company_id=cid, status="dismissed") if r["created_at"][:10] >= (today - dt.timedelta(days=180)).isoformat()}
        return sorted((r for r in out if r["origin"] not in taken), key=lambda r: (ORDER.index(r["kind"]), -r["worth"]))

    def take_record(self, tid: str, cid: str, origin: str, add: bool, actor: str) -> Dict[str, Any]:
        found = next((r for r in self.from_records(tid, cid) if r["origin"] == origin), None)
        if not found:
            raise KeyError("This is no longer on the list")
        if add:
            data = {**found["data"], "source": "customer" if found["data"].get("customer_id") else "found", "estimated_value": found["worth"]}
            return self.create(tid, cid, {**data, "anyway": True}, actor, {"origin": origin, "reason": found["why"]})  # type: ignore[no-any-return]
        with self.db.transaction(tid):
            self._insert("lead_found", {"id": new_id("lfd"), "tenant_id": tid, "company_id": cid, "origin": origin, "name": found["name"], "reason": found["why"], "status": "dismissed", "created_at": utc_now_iso(), "decided_at": utc_now_iso()})
            self._log(tid, actor, "suggestion_dismissed", "lead_found", origin)
        return {"id": ""}

    # ── A file ────────────────────────────────────────────────────────────
    @staticmethod
    def file_guide() -> List[Dict[str, str]]:
        return [{"field": f, "heading": h, "example": e} for f, h, _, e in COLUMNS]

    def check_file(self, tid: str, cid: str, name: str, content: str) -> Dict[str, Any]:
        """Read a list of enquiries. Nothing is saved."""
        rows = [r for r in read_rows(name, content) if any(r)]
        if len(rows) < 2:
            raise ValueError("The file has no rows under its headings")
        if len(rows) > MAX_ROWS + 1:
            raise ValueError(f"The file has more than {MAX_ROWS} rows. Split it")
        places: Dict[str, int] = {}
        for position, heading in enumerate(rows[0]):
            for field, label, others, _ in COLUMNS:
                if field not in places and _plain(heading) in (_plain(label), _plain(field), *others):
                    places[field] = position
                    break
        if not {"company_name", "name"} & set(places):
            raise ValueError("No column with a name was found. The first row needs a heading such as Business or Contact person")
        readers: Dict[str, Callable[[str], Any]] = {"state_code": state, "qty": number, "value": number, "received_on": _received}
        products = {i["name"].strip().lower(): i["id"] for i in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ? AND can_be_sold = 1", (tid, cid))}
        ready, problems, double = [], [], []
        known = [r for r in self._load(tid, cid) if r["outcome"] == "open"]
        today = dt.date.today().isoformat()
        for line, cells in enumerate(rows[1:], 2):
            data: Dict[str, Any] = {}
            what = ""
            try:
                for field, position in places.items():
                    value = cells[position].strip() if position < len(cells) else ""
                    if value:
                        data[field] = readers[field](value) if field in readers else value[:1000 if field == "need" else 190]
                what = data.get("company_name") or data.get("name") or ""
                if not what:
                    raise ValueError("The name is missing")
                if data.get("received_on", today) > today:
                    raise ValueError("The date is still to come")
            except ValueError as exc:
                problems.append({"row": line, "what": what, "problem": str(exc)})
                continue
            twin = self._twin(tid, cid, what, data.get("phone", ""), data.get("email", ""), known)
            if twin:
                double.append({"row": line, "what": what, "problem": f"Same as {twin['title']}"})
                continue
            if data.get("product_name", "").lower() in products:
                data["item_id"] = products[data.pop("product_name").lower()]
            if "value" in data:
                data["estimated_value"] = data.pop("value")
            ready.append(data)
            known.append({"outcome": "open", "title": what, "phone": data.get("phone", ""), "email": data.get("email", "")})
        return {"columns": [h for f, h, _, _ in COLUMNS if f in places], "ignored": [h for i, h in enumerate(rows[0]) if h and i not in places.values()], "ready": ready, "problems": problems, "double": double}

    def save_file(self, tid: str, cid: str, name: str, content: str, source: Any, assigned_to: Any, actor: str) -> Dict[str, Any]:
        """All rows that are right, or nothing when saving fails. Rows with a problem and doubles are left out, as the check showed."""
        found = self.check_file(tid, cid, name, content)
        if source not in ("portal", "campaign", "web", "referral", "email", "found"):
            raise ValueError("Choose where this list came from")
        with self.db.transaction(tid):
            for data in found["ready"]:
                site = data.pop("website", "")
                if re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?", site):
                    data["website"] = site
                self.create(tid, cid, {**data, "source": source, "assigned_to": assigned_to, "anyway": True}, actor, {"origin": "file", "reason": ""})
            self._log(tid, actor, "file_imported", "sales_leads", "", {"file": text(name)[:200], "rows": len(found["ready"])})
        return {"saved": len(found["ready"]), "left_out": len(found["problems"]) + len(found["double"])}


def _received(value: str) -> str:
    """Portals write a time after the date."""
    try:
        return day(value)
    except ValueError:
        return day(re.split(r"[ T]\d{1,2}:", value)[0].strip())


def _day(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day} {d:%b %Y}"



