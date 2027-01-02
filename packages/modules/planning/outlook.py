"""Collects the records behind the weeks ahead, plays them through and turns the result into risks with a chance and a rupee cost."""
from __future__ import annotations

import datetime as dt
import json
import random
import statistics
from bisect import bisect_right
from collections import defaultdict
from itertools import accumulate
from typing import Any, Dict, List, Mapping, Optional, Tuple

from packages.core.utils import utc_now_iso
from packages.modules.planning import chance, engines, history, scenarios

INTEREST = 0.12         # a year, on money that is tied up
MISSES = 10             # earlier cash forecasts that are compared with what came
LATE = 30               # days after the due date that count as very late
SLOW_MONTHS = 3         # stock for longer than this is money standing still
SHOWN = 0.05            # chances below this are left out
OPEN = ("confirmed", "partial_delivered")
DAYS_IN_WEEK_SHARE = 7 / engines.DAYS_IN_MONTH


def grouped(value: float) -> str:
    """Indian grouping: 12,34,567"""
    whole = f"{abs(value):.0f}"
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ("-" if value < 0 else "") + ",".join([*groups, tail])


def rupees(value: float) -> str:
    return f"₹{grouped(value)}"


def days_between(first: str, last: str) -> int:
    return (dt.date.fromisoformat(last[:10]) - dt.date.fromisoformat(first[:10])).days


class OutlookMixin:
    db: Any
    services: Dict[str, Any]
    inventory: Any
    manufacturing: Any
    plan: Any
    settings: Any
    _usage: Any

    # ── What happened before ───────────────────────────────────────────────
    def _payments(self, tid: str, cid: str) -> Tuple[List[Dict[str, Any]], Dict[str, List[Tuple[str, float]]]]:
        """Customer invoices, and for each the days and amounts it was paid."""
        invoices = [i for i in self.db.fetchall("SELECT id, invoice_no, invoice_type, customer_id, customer_name, issue_date, due_date, grand_total, paid_amount, status FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? ORDER BY due_date, invoice_no", (tid, cid))
                    if i["status"] not in ("draft", "cancelled") and i["invoice_type"] != "proforma"]
        paid: Dict[str, List[Tuple[str, float]]] = defaultdict(list)
        for p in self.db.fetchall("SELECT invoice_id, payment_date, amount FROM fin_payments WHERE tenant_id = ? AND company_id = ? AND direction = 'inbound' AND status = 'cleared' ORDER BY payment_date", (tid, cid)):
            if p["invoice_id"]:
                paid[p["invoice_id"]].append((p["payment_date"][:10], float(p["amount"])))
        return invoices, paid

    @staticmethod
    def _cases(invoices: List[Dict[str, Any]], paid: Mapping[str, List[Tuple[str, float]]], today: str) -> Dict[str, List[Tuple[float, bool]]]:
        """For each customer, as it was known on that day: how late each invoice was paid, or how late it is and still open. In the order they were due."""
        out: Dict[str, List[Tuple[float, bool]]] = defaultdict(list)
        for i in invoices:
            if i["invoice_type"] == "credit_note" or i["issue_date"][:10] > today:
                continue
            seen = [(day, amount) for day, amount in paid.get(i["id"], []) if day <= today]
            if sum(a for _, a in seen) >= float(i["grand_total"]) - 0.5 and seen:
                out[i["customer_id"]].append((days_between(i["due_date"], seen[-1][0]), False))
            elif i["due_date"][:10] < today:
                out[i["customer_id"]].append((days_between(i["due_date"], today), True))
        return out

    def _receipts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Goods received, with the days they took and how much later than promised they came. Planned split deliveries are left out."""
        rows = self.db.fetchall(
            "SELECT l.item_id, g.receipt_date, p.order_date, p.expected_date, p.vendor_id, p.po_no FROM proc_grns g JOIN proc_grn_lines l ON l.tenant_id = g.tenant_id AND l.grn_id = g.id JOIN proc_purchase_orders p ON p.tenant_id = g.tenant_id AND p.id = g.po_id "
            "WHERE g.tenant_id = ? AND g.company_id = ? AND NOT EXISTS (SELECT 1 FROM proc_po_calls c WHERE c.tenant_id = p.tenant_id AND c.po_id = p.id) ORDER BY g.receipt_date, g.created_at", (tid, cid))
        return [{**r, "took": max(0, days_between(r["order_date"], r["receipt_date"])), "late": days_between(r["expected_date"], r["receipt_date"])} for r in rows]

    # ── The world the weeks are played in ──────────────────────────────────
    def _world(self, tid: str, cid: str, plan: Dict[str, Any]) -> Dict[str, Any]:
        today, fin = dt.date.fromisoformat(plan["today"]), self.services["finance"]
        iso = plan["today"]
        invoices, paid = self._payments(tid, cid)
        cases = self._cases(invoices, paid, iso)
        delays = {c: [d for d, is_open in rows if not is_open] for c, rows in cases.items()}
        everyone = [d for rows in delays.values() for d in rows]
        customers = {c["id"]: c for c in self.db.fetchall("SELECT id, name, payment_terms_days FROM sales_customers WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        buyers = {c: chance.Buyer(float(row["payment_terms_days"] or 0), chance.habit(cases.get(c, []), everyone) or [0.0]) for c, row in customers.items()}
        credit: Dict[str, float] = defaultdict(float)
        for i in invoices:
            if i["invoice_type"] == "credit_note":
                credit[i["customer_id"]] += float(i["grand_total"]) - float(i["paid_amount"])
        owed = []
        for i in invoices:
            left = float(i["grand_total"]) - float(i["paid_amount"])
            if i["invoice_type"] == "credit_note" or left <= 0:
                continue
            used = min(left, credit[i["customer_id"]])
            credit[i["customer_id"]] -= used
            if left > used:
                buyers.setdefault(i["customer_id"], chance.Buyer(30.0, chance.blend([], everyone) or [0.0]))
                owed.append(chance.Owed(i["customer_id"], left - used, days_between(iso, i["due_date"])))
        own = sorted(days_between(r["due_date"], r["payment_date"]) for r in self.db.fetchall("SELECT b.due_date, p.payment_date FROM fin_payments p JOIN fin_ap_bills b ON b.tenant_id = p.tenant_id AND b.id = p.bill_id WHERE p.tenant_id = ? AND p.company_id = ? AND p.direction = 'outbound' AND p.status = 'cleared' ORDER BY p.payment_date DESC LIMIT 60", (tid, cid)))
        habit = statistics.median(own) if len(own) >= 10 else 0.0  # days before or after the due date on which you pay your own bills
        bills = [(float(days_between(iso, b["due_date"])) + habit, float(b["grand_total"]) - float(b["paid_amount"])) for b in self.db.fetchall("SELECT due_date, grand_total, paid_amount, status, bill_type FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ?", (tid, cid))
                 if b["status"] not in ("draft", "cancelled") and b["bill_type"] != "debit_note" and float(b["grand_total"]) > float(b["paid_amount"])]

        # Products, with everything below them turned into bought materials and minutes of work.
        rows = {r["id"]: r for r in plan["products"]}
        facts = self.manufacturing.planning_facts(tid, cid, sorted(rows), weeks=1)
        items, usage = facts["items"], self._usage(facts, self.losses(tid, cid))
        stock = {i["id"]: i for i in self.inventory.list_items(tid, cid)}
        lines = self.db.fetchall("SELECT o.id, o.order_no, o.customer_id, o.status, o.order_date, o.non_cancellable, l.item_id, l.qty, l.delivered_qty, l.unit_price, l.promised_date FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id "
                                 "WHERE o.tenant_id = ? AND o.company_id = ? ORDER BY o.order_date, o.order_no", (tid, cid))
        since = (today - dt.timedelta(days=180)).isoformat()
        worth: Dict[str, List[float]] = defaultdict(lambda: [0.0, 0.0])
        for ln in lines:
            if ln["order_date"] >= since and ln["status"] != "cancelled":
                worth[ln["item_id"]][0] += float(ln["qty"]) * float(ln["unit_price"])
                worth[ln["item_id"]][1] += float(ln["qty"])
        price = {i: worth[i][0] / worth[i][1] if i in worth and worth[i][1] else float(stock[i]["selling_price"] or 0) for i in rows}
        weekly = {i: self._weekly(plan["coming"], r["sales_next"], today) for i, r in rows.items()}
        bought = {i for i, f in items.items() if not f["has_recipe"]}
        products = []
        for i, r in rows.items():
            made = {i: 1.0, **usage.get(i, {})}
            minutes: Dict[str, float] = defaultdict(float)
            for part, each in made.items():
                a_week = max(1.0, each * statistics.fmean(weekly[i]))
                for step in items[part]["steps"]:
                    if step["work_center_id"] and not int(step["is_subcontract"] or 0):
                        minutes[step["work_center_id"]] += each * (float(step["run_minutes"]) + float(step["setup_minutes"]) / a_week)
            shares = [(c["id"], c["next"][1]) for c in r["customers"] if c["next"] and c["id"]]
            total = sum(q for _, q in shares)
            products.append(chance.Product(i, weekly[i], r["spread"] / r["per_month"] if r["per_month"] and r["stocked"] else 0.0, price[i], float(items[i]["on_hand"]),
                                           {m: q for m, q in made.items() if m in bought and m != i} if i not in bought else {i: 1.0}, dict(minutes), [(c, q / total) for c, q in shares] if total else [], float(stock[i]["tax_rate"] or 0) / 100))
        products = [p._replace(stock=0.0) if p.id in bought else p for p in products]  # goods that are bought and sold are counted as material

        # Open orders. Large single ones come on top of the forecast.
        large = {(o["number"], i): o for i, r in rows.items() for o in r["large"]}
        big_orders = [ln for ln in lines if self._is_large(ln, rows)]
        risk = chance.cancel_chance(sum(1 for ln in big_orders if ln["status"] == "cancelled"), sum(1 for ln in big_orders if ln["status"] not in OPEN))
        orders = []
        for ln in lines:
            left = float(ln["qty"]) - float(ln["delivered_qty"])
            if ln["status"] in OPEN and left > 0 and ln["item_id"] in rows:
                extra = (ln["order_no"], ln["item_id"]) in large
                orders.append(chance.Sale(ln["order_no"], ln["customer_id"], ln["item_id"], left, float(ln["unit_price"]), max(0.0, days_between(iso, ln["promised_date"] or iso)), 0.0 if int(ln["non_cancellable"] or 0) or not extra else risk, extra))

        materials, sources = self._materials(tid, cid, plan, items, usage, bought, products, orders, stock, today)
        ends, taxes = self._month_ends(today)
        balance = lambda code: float(fin.get_account_balance(tid, cid, code)["balance"])  # noqa: E731
        codes = {"1000", "1010"} | {b["gl_account_code"] for b in self.db.fetchall("SELECT gl_account_code FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        running, months = self._running_costs(tid, cid, today)
        world = chance.World(sum(balance(c) for c in codes), products, materials, buyers, owed, bills, orders, {k: float(sum(c["by_weekday"].values())) for k, c in facts["centres"].items()}, running, ends, taxes,
                             tax_owed=sum(balance(c) for c in ("2110", "2120", "2130")) - balance("1300"), misses=self._misses(tid, cid, today, sorted(codes)))
        return {"world": world, "rows": rows, "items": items, "customers": customers, "delays": delays, "sources": sources, "centres": facts["centres"], "running_months": months, "big_orders": len(big_orders)}

    def _misses(self, tid: str, cid: str, today: dt.date, codes: List[str]) -> List[List[float]]:
        """For one forecast of each of the last weeks: what was in the bank at the end of each week since, less what was expected then."""
        first = (today - dt.timedelta(days=7 * (MISSES + 1))).isoformat()
        kept = [(dt.date.fromisoformat(r["day"]), json.loads(r["values_json"]).get("cash") or []) for r in self.db.fetchall("SELECT day, values_json FROM plan_days WHERE tenant_id = ? AND company_id = ? AND day >= ? AND day < ? ORDER BY day DESC", (tid, cid, first, today.isoformat()))]
        marks = ", ".join("?" for _ in codes)
        rows = self.db.fetchall(f"SELECT j.entry_date, SUM(CAST(l.debit AS REAL) - CAST(l.credit AS REAL)) AS change FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id WHERE l.tenant_id = ? AND l.company_id = ? AND l.account_code IN ({marks}) GROUP BY j.entry_date ORDER BY j.entry_date", (tid, cid, *codes))
        days, sums = [r["entry_date"][:10] for r in rows], list(accumulate(float(r["change"] or 0) for r in rows))
        out: List[List[float]] = []
        last = today
        for day, expected in kept:
            if (last - day).days < 7:
                continue  # those of the next morning are nearly the same
            ends = [(day + dt.timedelta(days=7 * w + 6)).isoformat() for w in range(len(expected))]
            out.append([sums[bisect_right(days, end) - 1] - guess for end, guess in zip(ends, expected) if end < today.isoformat() and bisect_right(days, end)])
            last = day
        return [m for m in out if m][:MISSES]

    @staticmethod
    def _is_large(line: Dict[str, Any], rows: Dict[str, Any]) -> bool:
        r = rows.get(line["item_id"])
        others = sum(c["average"] for c in r["customers"] if c["id"] != line["customer_id"]) if r else 0.0
        return others > 0 and engines.one_off(float(line["qty"]), others) and not any(c["id"] == line["customer_id"] and c["counted"] for c in r["customers"])

    @staticmethod
    def _weekly(coming: List[str], monthly: List[float], today: dt.date) -> List[float]:
        by_month = dict(zip(coming, monthly))
        return [by_month.get(f"{today + dt.timedelta(days=7 * w + 3):%Y-%m}", 0.0) * DAYS_IN_WEEK_SHARE for w in range(chance.WEEKS)]

    @staticmethod
    def _month_ends(today: dt.date) -> Tuple[List[int], List[Tuple[int, int]]]:
        """Weeks in which a month ends, and for each 20th in the horizon: its week and the last week of the month before."""
        ends: List[int] = []
        taxes: List[Tuple[int, int]] = []
        for n in range(7 * chance.WEEKS):
            day = today + dt.timedelta(days=n)
            if (day + dt.timedelta(days=1)).day == 1:
                ends.append(n // 7)
            if day.day == 20:
                taxes.append((n // 7, ends[-1] if ends else -1))
        return ends, taxes

    def _running_costs(self, tid: str, cid: str, today: dt.date) -> Tuple[float, int]:
        """What the last three full months cost apart from goods. Depreciation takes no cash."""
        last = f"{today:%Y-%m}"
        first = history.month_after(last, -3)
        sums: Dict[str, float] = defaultdict(float)
        for r in self.db.fetchall("SELECT j.entry_date, l.debit, l.credit FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id JOIN fin_accounts a ON a.tenant_id = l.tenant_id AND a.company_id = l.company_id AND a.code = l.account_code "
                                  "WHERE l.tenant_id = ? AND l.company_id = ? AND a.account_type = 'expense' AND LOWER(a.name) NOT LIKE ? AND j.status = 'posted' AND j.entry_date >= ? AND j.entry_date < ?", (tid, cid, "%depreciation%", f"{first}-01", f"{last}-01")):
            sums[r["entry_date"][:7]] += float(r["debit"]) - float(r["credit"])
        return (statistics.fmean(sums.values()), len(sums)) if sums else (0.0, 0)

    def _materials(self, tid: str, cid: str, plan: Dict[str, Any], items: Dict[str, Any], usage: Dict[str, Any], bought: Any, products: List[chance.Product], orders: List[chance.Sale], stock: Dict[str, Any], today: dt.date) -> Tuple[List[chance.Material], Dict[str, Dict[str, Any]]]:
        receipts = self._receipts(tid, cid)
        took: Dict[str, List[float]] = defaultdict(list)
        slips: Dict[str, List[float]] = defaultdict(list)
        for r in receipts:
            took[r["item_id"]].append(r["took"])
            slips[r["vendor_id"]].append(r["late"])
        every_slip = [x for rows in slips.values() for x in rows]
        vendors = {v["id"]: v for v in self.db.fetchall("SELECT id, name, payment_terms_days, advance_pct FROM proc_vendors WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        last: Dict[str, Dict[str, Any]] = {}
        sellers: Dict[str, set] = defaultdict(set)
        coming: Dict[str, List[Tuple[float, float]]] = defaultdict(list)
        for po in sorted(self.services["procurement"].list_pos(tid, cid), key=lambda p: (p["order_date"], p["created_at"])):
            if po["status"] in ("cancelled", "rejected"):
                continue
            for ln in po["lines"]:
                last[ln["item_id"]] = {"vendor": po["vendor_id"], "cost": float(ln["unit_cost"])}
                sellers[ln["item_id"]].add(po["vendor_id"])
                if po["status"] in ("draft", "pending_approval", "approved", "partial_received"):
                    split = [(c["due_date"], float(c["left"])) for c in ln["deliveries"]] or [(po["expected_date"], float(ln["qty"]) - float(ln["received_qty"]))]
                    coming[ln["item_id"]] += [(float(days_between(today.isoformat(), day)), left) for day, left in split if left > 0]
        rows = {r["id"]: r for r in [*plan["products"], *plan["materials"]]}
        inside: Dict[str, float] = defaultdict(float)  # material that is already in half-finished goods in the store
        sold = {p.id for p in products}
        for i, f in items.items():
            if i not in bought and i not in sold:
                for m, q in usage.get(i, {}).items():
                    inside[m] += float(f["on_hand"]) * q
        uses = {p.id: p.uses for p in products}
        out, sources = [], {}
        for m in sorted(bought):
            r, f = rows.get(m), items[m]
            if not r:
                continue
            source = last.get(m, {"vendor": f["vendor_id"], "cost": float(f["standard_cost"] or 0) or float(stock[m]["standard_cost"] or 0)})
            vendor = vendors.get(source["vendor"] or "", {})
            typed = float(f["lead_time_days"])
            own = took.get(m, [])[-10:]
            have, late = float(f["on_hand"]) + inside[m], chance.blend(slips.get(source["vendor"], []), every_slip)
            arriving = list(coming.get(m, []))
            # What large orders need beyond the usual stock is bought when the order comes in.
            wanted = sum(o.qty * uses[o.product].get(m, 0.0) for o in orders if o.extra or not rows[o.product]["stocked"])
            missing = wanted - max(0.0, have + sum(q for _, q in arriving) - (r["order_at"] if r["stocked"] else 0.0))
            if missing > 1e-6:
                arriving.append((statistics.fmean(own) if len(own) >= 3 else typed, missing))
            out.append(chance.Material(m, have, source["cost"], r["order_at"] if r["stocked"] else 0.0, r["per_month"], sorted(own) if len(own) >= 3 else [typed], float(vendor.get("payment_terms_days") or 0), float(vendor.get("advance_pct") or 0) / 100, arriving, late, source["vendor"] or "", float(stock[m]["tax_rate"] or 0) / 100))
            sources[m] = {"supplier": vendor.get("name", ""), "vendor_id": source["vendor"], "only": len(sellers.get(m, ())) == 1, "days": statistics.fmean(own) if len(own) >= 3 else typed, "slips": len(slips.get(source["vendor"], []))}
        return out, sources

    # ── The outlook ────────────────────────────────────────────────────────
    def outlook(self, tid: str, cid: str) -> Dict[str, Any]:
        plan = self.plan(tid, cid)
        base = self._world(tid, cid, plan)
        found = chance.play(base["world"])
        floor = plan["settings"]["cash_floor"]
        result = self._describe(plan, base, found, floor)
        return {**result, **self._remember(tid, cid, plan, result)}

    def _describe(self, plan: Dict[str, Any], base: Dict[str, Any], found: Dict[str, Any], floor: float) -> Dict[str, Any]:
        world, today = base["world"], dt.date.fromisoformat(plan["today"])
        monday = [(today + dt.timedelta(days=7 * w)).isoformat() for w in range(chance.WEEKS)]
        cost = {p.id: sum(q * next((m.cost for m in world.materials if m.id == k), 0.0) for k, q in p.uses.items()) for p in world.products}
        product = {p.id: p for p in world.products}
        name = {**{i: f["name"] for i, f in base["items"].items()}, **{c: r["name"] for c, r in base["customers"].items()}}
        sales = defaultdict(float)
        earns = defaultdict(float)
        for p in world.products:
            for c, share in p.buyers:
                sales[c] += sum(p.weekly) * share * p.price
                earns[c] += sum(p.weekly) * share * (p.price - cost[p.id])
        whole = sum(sales.values())
        risks: List[Dict[str, Any]] = []

        def add(kind: str, key: str, title: str, likely: float, amount: float, means: str, do: str, assumes: str, when: Optional[str] = None, rough: bool = False) -> None:
            if likely >= (0.01 if kind == "loss" else SHOWN):
                risks.append({"kind": kind, "key": f"{kind}:{key}", "title": title, "chance": round(likely, 3), "cost": round(amount), "expected": round(likely * amount), "means": means, "do": do, "assumes": assumes, "when": when, "rough": rough})

        below = chance.chance_below(found["lowest_all"], floor)
        dip = next((w for w, c in enumerate(found["cash"]) if c["low"] < floor), None)
        if below:
            add("cash", "", "Cash falls below your limit", below, max(0.0, floor - found["lowest"]["low"]), "In a bad case the bank is this much short", "Collect from the late payers first, and buy only what the plan needs", "the bad case is 1 in 10", monday[dip] if dip is not None else None)
        buyers = []
        for c, b in world.buyers.items():
            mine = [o for o in world.owed if o.buyer == c]
            now, past = sum(o.amount for o in mine), sum(o.amount for o in mine if o.due < 0)
            if not mine and not sales[c]:
                continue
            seen = len(base["delays"].get(c, []))
            likely, usual = chance.chance_over(b.late, LATE), statistics.median(b.late)
            interest = (now or sales[c] / 3) * INTEREST * max(0.0, usual) / 365
            buyers.append({"id": c, "name": name.get(c, ""), "owed": round(now), "overdue": round(past), "terms": b.terms, "late": round(usual), "worst": round(max(b.late)), "very_late": round(likely, 3), "payments": seen, "sales": round(sales[c]), "share": round(sales[c] / whole, 3) if whole else 0.0, "interest": round(interest)})
            add("pay", c, f"{name.get(c, 'A customer')} pays more than {LATE} days late", likely, interest, f"{b.terms:g} days are agreed, and payment usually comes after {b.terms + usual:.0f}. The money you wait for costs interest", "Ask for part of the money with the order, or shorten the credit",
                f"interest of {INTEREST:.0%} a year on what they owe", rough=seen < 3)
            if whole and sales[c] / whole >= 0.25:
                habits = [k["kind"] for r in base["rows"].values() for k in r["customers"]]
                stop = (habits.count(engines.STOPPED) + 0.5) / (habits.count(engines.STOPPED) + habits.count(engines.REGULAR) + 1) / 4
                add("loss", c, f"{name.get(c, '')} stops buying", stop, earns[c], f"They bring {sales[c] / whole:.0%} of your expected sales. This is what they would earn you in three months, before running costs", "Look for more customers for the same products", "as many customers stop as in the past year", rough=True)
        for o in world.orders:
            if o.extra and o.cancel:
                r = base["rows"][o.product]
                keep = max(0.0, o.qty - SLOW_MONTHS * r["average"])
                add("cancel", o.number, f"{name.get(o.buyer, '')} cancels {o.number}", o.cancel, keep * cost[o.product], f"{grouped(o.qty)} {r['uom']} of {r['name']}. Material for what nobody else buys within {SLOW_MONTHS} months", "Get a non-cancellable order or an advance before you buy the material", f"{base['big_orders']} large orders in your records so far", rough=base["big_orders"] < 10)
        suppliers = []
        for m in world.materials:
            r, src, f = base["items"][m.id], base["sources"][m.id], found["materials"][m.id]
            value = f["value"]
            week = None if f["week"] is None else monday[f["week"]]
            late = chance.chance_over(m.late, 7) if m.late else 0.0
            suppliers.append({"id": m.id, "name": r["name"], "supplier": src["supplier"], "only": src["only"], "days": src["days"], "late": round(late, 3), "short": round(f["chance"], 3), "when": week, "value": round(value), "advance": m.advance, "deliveries": src["slips"]})
            margin = self._margin(m.id, product, cost)
            if m.takes:
                add("material", m.id, f"{r['name']} runs out", f["chance"], value * margin, f"Sales worth {rupees(value)} would wait", f"Order more now, not at the usual level{' and find a second supplier' if src['only'] else ''}", "customers who have to wait buy elsewhere", week, rough=src["slips"] < 3)
        for c, f in found["centres"].items():
            stuck = [p for p in world.products if c in p.minutes]
            value = sum(found["products"][p.id]["value"] * found["products"][p.id]["chance"] for p in stuck)
            weeks = [found["products"][p.id]["week"] for p in stuck if found["products"][p.id]["week"] is not None]
            margin = sum(p.price - cost[p.id] for p in stuck) / sum(p.price for p in stuck) if stuck and sum(p.price for p in stuck) else 0.0
            add("machine", c, f"{base['centres'][c]['name']} can't make everything in time", f["chance"], value * margin, f"Sales worth {rupees(value)} would wait. It is busy {f['busy']:.0%} of the time over the 13 weeks", "Agree on part deliveries, add a shift or give work outside", "customers who have to wait buy elsewhere", monday[min(weeks)] if weeks else None)
        needed = plan["settings"]["months_needed"]
        switches = []
        for i, r in base["rows"].items():
            seen = chance.switch([p["qty"] for p in r["past"]], needed)
            if not seen["ok"]:
                continue
            now = r["suggested"] == "stock"
            move = 1 - seen["chance"] if now else seen["chance"]
            switches.append({"id": i, "name": r["name"], "now": r["suggested"], "chance": round(move, 3), "sold": sum(1 for p in r["past"][-12:] if p["qty"] > 0)})
            value = r["in_store"] * cost[i]
            if move >= 0.1:
                add("switch", i, f"{r['name']} should {'no longer be kept in stock' if now else 'be kept in stock'} within 3 months", move, value if now else 0.0, "Stock in the store that will sell slowly" if now else f"It sells often enough, and customers now wait {r['lead_full']['days']:.0f} days", "Make smaller batches" if now else "Start with a small stock", f"it needs sales in {needed} of 12 months")
        for r in [*plan["products"], *plan["materials"]]:
            each = cost.get(r["id"]) or next((m.cost for m in world.materials if m.id == r["id"]), 0.0)
            use = r["average"] if "average" in r else r["per_month"]
            idle = max(0.0, r["free"] - r["on_way"] - SLOW_MONTHS * use) * each
            if idle >= 25000:
                add("idle", r["id"], f"More {r['name']} than {SLOW_MONTHS} months need", 1.0, idle * INTEREST, f"{rupees(idle)} stands still. This is a year's interest on it", "Buy or make none until it is used", f"interest of {INTEREST:.0%} a year")
        risks.sort(key=lambda x: (-x["expected"], -x["chance"]))
        buyers.sort(key=lambda b: -(b["owed"] + b["sales"]))
        suppliers.sort(key=lambda s: (-s["short"], -s["days"]))
        return {
            "today": plan["today"], "floor": floor, "runs": found["runs"], "cash_now": round(world.cash), "running": round(world.running), "running_months": base["running_months"], "weeks": [{"start": monday[w], **{k: round(v) for k, v in c.items()}} for w, c in enumerate(found["cash"])],
            "lowest": {k: round(v) for k, v in found["lowest"].items()}, "below": round(below, 3), "received_30": {k: round(v) for k, v in found["received_30"].items()}, "owed": round(sum(o.amount for o in world.owed)), "sales": round(found["sales"]), "late": round(found["late"]),
            "risks": risks, "buyers": buyers, "suppliers": suppliers, "switches": sorted(switches, key=lambda s: -s["chance"]),
            "choices": {"customers": [{"id": b["id"], "name": b["name"]} for b in buyers], "materials": [{"id": s["id"], "name": s["name"]} for s in suppliers], "centres": [{"id": c, "name": v["name"]} for c, v in base["centres"].items()], "orders": [{"id": o.number, "name": f"{o.number}, {name.get(o.buyer, '')}"} for o in world.orders if o.extra]},
        }

    @staticmethod
    def _margin(material: str, products: Dict[str, chance.Product], cost: Dict[str, float]) -> float:
        using = [p for p in products.values() if p.uses.get(material) and p.price]
        total = sum(p.price * (sum(p.weekly) or 1) for p in using)
        return sum((p.price - cost[p.id]) * (sum(p.weekly) or 1) for p in using) / total if total else 0.0

    # ── What if ────────────────────────────────────────────────────────────
    def what_if(self, tid: str, cid: str, data: Mapping[str, Any]) -> Dict[str, Any]:
        """Play the same weeks again with one or more changes. Every other draw stays the same, so the difference is the change's own."""
        get = lambda key, low, high: self._number(data.get(key) or 0, "The change", low, high)  # type: ignore[attr-defined]  # noqa: E731
        sales, prices, costs = get("sales", -100, 300) / 100, get("prices", -90, 300) / 100, get("costs", -90, 300) / 100
        late, wait, down = get("late_days", -365, 365), get("wait_days", 0, 365), get("down_weeks", 0, chance.WEEKS)
        plan = self.plan(tid, cid)
        base = self._world(tid, cid, plan)
        w, floor = base["world"], plan["settings"]["cash_floor"]
        pick = {k: str(data.get(k) or "") for k in ("customer", "stops", "material", "centre", "order")}
        for key, known in (("customer", w.buyers), ("stops", w.buyers), ("material", {m.id for m in w.materials}), ("centre", w.minutes), ("order", {o.number for o in w.orders})):
            if pick[key] and pick[key] not in known:
                raise ValueError("Choose from the lists")
        changed = scenarios.alter(w, sales=sales, prices=prices, costs=costs, stops=pick["stops"], order=pick["order"])
        changed = scenarios.alter(changed, late=late, customer=pick["customer"])
        changed = scenarios.alter(changed, wait=wait, material=pick["material"])
        changed = scenarios.alter(changed, down=int(down), centre=pick["centre"])
        out = {}
        for key, world in (("now", w), ("then", changed)):
            r = chance.play(world)
            out[key] = {"cash_end": round(r["cash"][-1]["middle"]), "lowest": round(r["lowest"]["middle"]), "lowest_bad": round(r["lowest"]["low"]), "below": round(chance.chance_below(r["lowest_all"], floor), 3), "sales": round(r["sales"]), "late": round(r["late"]), "received_30": round(r["received_30"]["middle"]),
                        "weeks": [round(c["middle"]) for c in r["cash"]],
                        "short": sorted(({"name": base["items"][m]["name"], "chance": round(f["chance"], 3)} for m, f in r["materials"].items() if f["chance"] >= SHOWN), key=lambda s: -s["chance"])}
        return {"today": plan["today"], "floor": floor, **out}

    def situations(self, tid: str, cid: str) -> Dict[str, Any]:
        """What could happen that nobody has asked about yet, and how much each would hurt."""
        plan = self.plan(tid, cid)
        base = self._world(tid, cid, plan)
        vendors = {v["id"]: v["name"] for v in self.db.fetchall("SELECT id, name FROM proc_vendors WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        names = {**{i: f["name"] for i, f in base["items"].items()}, **{c: r["name"] for c, r in base["customers"].items()}, **vendors, **{c: v["name"] for c, v in base["centres"].items()}}
        return {"today": plan["today"], "floor": plan["settings"]["cash_floor"], **scenarios.imagine(base["world"], names)}

    # ── What was predicted on earlier days ─────────────────────────────────
    def _remember(self, tid: str, cid: str, plan: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        """Keep the day's predictions, and say which risks are new or have grown since the last day someone looked."""
        today = plan["today"]
        rows = self.db.fetchall("SELECT day, values_json FROM plan_days WHERE tenant_id = ? AND company_id = ? AND day < ? ORDER BY day DESC LIMIT 1", (tid, cid, today))
        kept = {"risks": {r["key"]: [r["chance"], r["title"]] for r in result["risks"]}, "received_30": result["received_30"], "sales_next": {r["sku"]: [plan["coming"][1], r["sales_next"][1]] for r in plan["products"] if r["stocked"]}, "cash": [w["middle"] for w in result["weeks"]]}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM plan_days WHERE tenant_id = ? AND company_id = ? AND day = ?", (tid, cid, today))
            self.db.execute("INSERT INTO plan_days (tenant_id, company_id, day, values_json, updated_at) VALUES (?, ?, ?, ?, ?)", (tid, cid, today, json.dumps(kept), utc_now_iso()))
        if not rows:
            return {"since": None, "changes": []}
        old = json.loads(rows[0]["values_json"])["risks"]
        changes = [{"title": r["title"], "was": old[r["key"]][0] if r["key"] in old else None, "chance": r["chance"]} for r in result["risks"] if r["key"] not in old or r["chance"] - old[r["key"]][0] >= 0.1]
        gone = [{"title": title, "was": was, "chance": 0.0} for key, (was, title) in old.items() if key not in {r["key"] for r in result["risks"]}]
        return {"since": rows[0]["day"], "changes": changes + gone}

    # ── How often it was right ─────────────────────────────────────────────
    def record(self, tid: str, cid: str) -> Dict[str, Any]:
        """Go back in time, predict with only what was known then, and compare with what happened."""
        today, settings = dt.date.today(), self.settings(tid, cid)
        needed = settings["months_needed"]
        orders = history.read_orders(self.db, tid, cid)
        months = history.full_months(orders, today)
        by_item: Dict[str, List[history.Order]] = defaultdict(list)
        for o in orders:
            by_item[o.item].append(o)
        series = [history.by_month(rows, months) for rows in by_item.values()]
        large = {(o["number"], r["id"]) for r in self.plan(tid, cid)["products"] for o in r["large"]}
        guesses = []
        for item, rows in by_item.items():  # exactly as the planner works: customer by customer, without the large single orders
            usual = [o for o in rows if (o.number, item) not in large]
            for i in range(max(12, len(months) - 12), len(months)):
                then: Dict[str, List[history.Order]] = defaultdict(list)
                for o in rows:
                    if o.day[:7] < months[i]:
                        then[o.customer].append(o)
                if then:
                    old = self._product(item, then, months[:i], [history.month_after(months[i], n) for n in range(engines.HORIZON)], settings, {}, {}, {})  # type: ignore[attr-defined]
                    if old["policy"] == "stock":
                        sold = dict(zip(months, [0.0] * len(months)))
                        for o in usual:
                            if o.day[:7] in sold:
                                sold[o.day[:7]] += o.qty
                        guesses.append((old["demand"]["next"][0], sold[months[i - 1]], sold[months[i]]))
        demand = chance.score_months(guesses)
        invoices, paid = self._payments(tid, cid)
        cash = []
        for back in range(12, 0, -1):
            start = dt.date.fromisoformat(f"{history.month_after(f'{today:%Y-%m}', -back)}-01")
            end = (start + dt.timedelta(days=30)).isoformat()
            iso = start.isoformat()
            if end > today.isoformat():
                continue
            known = self._cases(invoices, paid, (start - dt.timedelta(days=1)).isoformat())
            everyone = [d for rows in known.values() for d, is_open in rows if not is_open]
            if len(everyone) < 10:
                continue
            late = {c: chance.habit(rows, everyone) for c, rows in known.items()}
            strangers = chance.blend([], everyone)
            open_then = [(late.get(i["customer_id"]) or strangers, left, days_between(iso, i["due_date"])) for i in invoices if i["invoice_type"] != "credit_note" and i["issue_date"][:10] < iso
                         for left in [float(i["grand_total"]) - sum(a for d, a in paid.get(i["id"], []) if d < iso)] if left > 0.5]
            sums = []
            for run in range(200):
                rng = random.Random(9176 + run)
                sums.append(sum(left for mine, left, due in open_then if max(0.0, due + chance.draw(mine, rng.random(), -due if due < 0 else None)) < 30))
            sums.sort()
            real = sum(a for i in invoices if i["issue_date"][:10] < iso for d, a in paid.get(i["id"], []) if iso <= d < end)
            cash.append({"start": iso, "low": round(chance.quantile(sums, chance.LOW)), "middle": round(chance.quantile(sums, 0.5)), "high": round(chance.quantile(sums, chance.HIGH)), "real": round(real)})
        deliveries = []
        seen: Dict[str, List[float]] = defaultdict(list)
        for r in self._receipts(tid, cid):
            past = seen[r["item_id"]]
            if len(past) >= 5:
                last = sorted(past[-10:])
                deliveries.append((chance.quantile(last, chance.LOW), chance.quantile(last, 0.5), chance.quantile(last, chance.HIGH), r["took"]))
            past.append(r["took"])
        return {"demand": demand, "collections": {**chance.score_ranges([(c["low"], c["middle"], c["high"], c["real"]) for c in cash]), "rows": cash}, "deliveries": chance.score_ranges(deliveries), "switches": chance.score_switches([s for s in series if len(s) >= 15], needed)}
