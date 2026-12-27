"""The same questions (what happened, why, what to do) for products, customers, cash, stock and buying."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.core.utils import money_float, qty_float, to_decimal
from packages.modules.insights.company import item_change, stopped_customers
from packages.modules.insights.facts import PRODUCTS, Facts, Tally
from packages.modules.insights.periods import ZERO, pct, percent, plural, rs

INTEREST = Decimal("0.12")
KEEP_DAYS = 90
CASH_GROUPS = (
    (("1100",), "Customers owe you more", "Customers owe you less"),
    (("12",), "More money went into stock", "Stock was turned into money"),
    (("2000", "2010"), "You paid suppliers down", "Suppliers gave you more credit"),
    (("1300", "21"), "GST paid ahead or credit waiting", "GST collected and not paid yet"),
    (("2200", "23", "1150", "1370"), "Salaries, TDS and staff loans paid", "Salaries and TDS still to be paid"),
    (("14", "15", "16", "17", "18", "19"), "Machines, vehicles and other assets bought", "Wear and tear counted as a cost, but not paid in cash"),
    (("25", "26", "27", "28", "29"), "Loans paid back", "Loans taken"),
    (("3",), "Money taken out by the owner", "Money put in by the owner"),
)


def _names(tallies: List[Tally], count: int = 3) -> str:
    return ", ".join(t.name for t in tallies[:count])


def _rows(old: Optional[Facts], new: Facts, kind: str) -> List[Dict[str, Any]]:
    now, was = getattr(new, kind), getattr(old, kind) if old else {}
    rows = []
    for key in set(now) | set(was):
        a, b = was.get(key), now.get(key)
        tally = b or Tally(a.name, a.sku)
        row = {"id": key, "name": tally.name, "sku": tally.sku, "qty": qty_float(tally.qty), "sales": money_float(tally.sales), "cost": money_float(tally.cost), "profit": money_float(tally.profit), "margin": pct(tally.profit, tally.sales) if tally.sales > 0 else None, "change": money_float(tally.profit - (a.profit if a else ZERO)) if old else None}
        if old and kind == "items":
            row["why"] = {k: money_float(v) for k, v in item_change(a, b).items()}
        rows.append(row)
    return sorted(rows, key=lambda r: (-r["profit"], r["name"]))


def products(old: Optional[Facts], new: Facts, months: Decimal) -> Dict[str, Any]:
    good = sorted((i for i in new.items.values() if i.profit > 0), key=lambda i: -i.profit)
    bad = sorted((i for i in new.items.values() if i.profit < 0), key=lambda i: i.profit)
    points = []
    if good:
        total, run, few = sum((i.profit for i in good), ZERO), ZERO, 0
        for i in good:
            run, few = run + i.profit, few + 1
            if run >= total * Decimal("0.8"):
                break
        points.append(f"{plural(few, 'product brings', 'products bring')} {percent(pct(run, total))} of the product profit: {_names(good[:few], 5)}. Never run out of these.")
    if bad:
        points.append(f"{plural(len(bad), 'product')} sold below cost and lost {rs(-sum((i.profit for i in bad), ZERO))}: {_names(bad)}. Raise the price, or stop.")
    if old:
        falls = sorted(((i, i.profit - old.items[k].profit) for k, i in new.items.items() if k in old.items and i.profit < old.items[k].profit), key=lambda p: p[1])
        if falls:
            item, change = falls[0]
            key = next(k for k, i in new.items.items() if i is item)
            why = min(item_change(old.items[key], item).items(), key=lambda p: p[1])[0]
            words = {"volume": "fewer were sold", "price": "the price fell", "cost": "each one cost more", "added": "returns were larger than sales", "stopped": "returns were larger than sales"}[why]
            points.append(f"{item.name} fell the most, by {rs(-change)}, mainly because {words}.")
    earned = new.part(PRODUCTS)
    return {"headline": f"Products earned {rs(earned)} on sales of {rs(new.parts[PRODUCTS][0])}." if new.items else "No products were sold in this period.", "bad": earned < 0, "points": points, "rows": _rows(old, new, "items")}


def customers(old: Optional[Facts], new: Facts, months: Decimal, unpaid: List[Dict[str, Any]], today: str) -> Dict[str, Any]:
    owed: Dict[str, List[Decimal]] = {}
    for i in unpaid:
        row = owed.setdefault(i["customer_id"], [ZERO, ZERO])
        row[0] += i["balance"]
        if i["due_date"] < today:
            row[1] += i["balance"]
    rows = _rows(old, new, "customers")
    for r in rows:
        r["owed"], r["overdue"] = (money_float(v) for v in owed.get(r["id"], [ZERO, ZERO]))
    points = []
    late = sum((v[1] for v in owed.values()), ZERO)
    if late > 0:
        top = max(owed.items(), key=lambda kv: kv[1][1])
        name = next(i["customer_name"] for i in unpaid if i["customer_id"] == top[0])
        points.append(f"{rs(late)} is past its due date today, {rs(top[1][1])} of it from {name}. Call them first.")
    if old:
        gone = stopped_customers(old, new)
        if gone:
            points.append(f"{plural(len(gone), 'customer')} bought in the earlier period and not now: {_names(gone)}. They brought {rs(sum((c.profit for c in gone), ZERO))} then. Ask why they stopped.")
    bad = sorted((c for c in new.customers.values() if c.profit < 0), key=lambda c: c.profit)
    if bad:
        points.append(f"You lose money on {plural(len(bad), 'customer')}: {_names(bad)}. Check their prices.")
    buyers = [c for k, c in new.customers.items() if k and c.sales > 0]
    return {"headline": f"{plural(len(buyers), 'customer')} bought products for {rs(sum((c.sales for c in buyers), ZERO))}." if buyers else "No customer bought products in this period.", "bad": bool(bad), "points": points, "rows": rows}


def cash(books: Any, key: Any, new: Facts, unpaid: List[Dict[str, Any]], today: str) -> Dict[str, Any]:
    """From profit to cash. Each step is the change in what the business owns or owes, so the steps end at the real change in cash."""
    accounts, cash_codes = books.accounts(*key), books.cash_codes(*key)
    moved: Dict[str, Decimal] = {}
    opening = ZERO
    for ln in books.lines(*key, new.end):
        code, change = ln["account_code"], to_decimal(ln["credit"]) - to_decimal(ln["debit"])
        if ln["entry_date"] < new.start:
            if code in cash_codes:
                opening -= change
        elif accounts[code]["account_type"] in ("asset", "liability", "equity"):
            moved[code] = moved.get(code, ZERO) + change
    change = -sum((moved.pop(c, ZERO) for c in list(moved) if c in cash_codes), ZERO)
    steps = [{"label": "Profit" if new.net >= 0 else "Loss", "amount": money_float(new.net)}]
    for codes, used, freed in CASH_GROUPS:
        amount = sum((moved.pop(c) for c in list(moved) if c.startswith(codes)), ZERO)
        if amount:
            steps.append({"label": freed if amount > 0 else used, "amount": money_float(amount)})
    steps += [{"label": accounts[code]["name"], "amount": money_float(amount)} for code, amount in moved.items() if amount]
    steps[1:] = sorted(steps[1:], key=lambda s: -abs(s["amount"]))
    late = sum((i["balance"] for i in unpaid if i["due_date"] < today), ZERO)
    points = []
    if new.net > 0 > change:
        points.append("You made a profit and still have less cash. The largest reason is: " + min(steps[1:], key=lambda s: s["amount"])["label"].lower() + ".")
    elif new.net < 0 < change:
        points.append("Cash rose although you made a loss. The largest reason is: " + max(steps[1:], key=lambda s: s["amount"])["label"].lower() + ". That can't go on for long.")
    if late > 0:
        points.append(f"Collecting the {rs(late)} that is overdue today is the quickest cash. At 12% interest a year, waiting for it costs about {rs(late * INTEREST / 12)} a month (an estimate; your loan rate may differ).")
    closing = opening + change
    if closing < 0:
        points.append("Cash and bank are below zero in the books. Check for receipts that were not entered, or an overdraft.")
    return {"headline": f"Cash and bank {'rose' if change >= 0 else 'fell'} by {rs(abs(change))}, to {rs(closing)}.", "bad": change < 0, "points": points, "steps": steps,
            "opening": money_float(opening), "closing": money_float(closing), "change": money_float(change), "agrees": new.net + sum((to_decimal(s["amount"]) for s in steps[1:]), ZERO) == change}


def stock(db: Any, key: Any, today: dt.date) -> Dict[str, Any]:
    """Stock today against what was used in the last 90 days. What would last longer than that is money lying idle."""
    since = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    items: Dict[str, Dict[str, Any]] = {}
    for r in db.fetchall(
        "SELECT s.item_id, s.qty_delta, s.total_value, s.movement_type, s.created_at, i.name, i.sku, i.uom FROM inv_stock_ledger s JOIN inv_items i ON i.tenant_id = s.tenant_id AND i.id = s.item_id "
        "WHERE s.tenant_id = ? AND s.company_id = ?", key):
        it = items.setdefault(r["item_id"], {"id": r["item_id"], "name": r["name"], "sku": r["sku"], "uom": r["uom"], "qty": ZERO, "value": ZERO, "used": ZERO, "first": r["created_at"][:10], "last_used": ""})
        on, delta = r["created_at"][:10], to_decimal(r["qty_delta"])
        it["qty"] += delta
        it["value"] += to_decimal(r["total_value"])
        it["first"] = min(it["first"], on)
        if r["movement_type"] in ("sale", "issue"):
            it["last_used"] = max(it["last_used"], on)
            if on > since:
                it["used"] -= delta
    rows, total, idle_total = [], ZERO, ZERO
    for it in items.values():
        total += it["value"]
        if it["qty"] <= 0 or it["value"] <= 0:
            continue
        known = it["first"] <= since  # too new to judge otherwise
        idle = max(ZERO, it["value"] * (1 - it["used"] / it["qty"])) if known else ZERO
        idle_total += idle
        rows.append({"id": it["id"], "name": it["name"], "sku": it["sku"], "uom": it["uom"], "qty": qty_float(it["qty"]), "value": money_float(it["value"]), "last_used": it["last_used"],
                     "days": int(it["qty"] / it["used"] * KEEP_DAYS) if known and it["used"] > 0 else None, "idle": money_float(idle), "new": not known})
    rows.sort(key=lambda r: (-r["idle"], -r["value"]))
    points = []
    dead = [r for r in rows if not r["new"] and r["days"] is None]
    if dead:
        points.append(f"{plural(len(dead), 'item has', 'items have')} not been sold or used for {KEEP_DAYS} days: {', '.join(r['name'] for r in dead[:3])}. Offer them at a discount or return them.")
    if idle_total > 0:
        points.append(f"{rs(idle_total)} of stock is more than {KEEP_DAYS} days of use. Buying less of it frees that cash over time. At 12% interest a year it costs about {rs(idle_total * INTEREST / 12)} a month to hold (an estimate).")
    return {"headline": f"You hold stock worth {rs(total)} today, {rs(idle_total)} of it more than you use in {KEEP_DAYS} days.", "bad": idle_total > total / 2, "points": points, "rows": rows, "value": money_float(total), "idle": money_float(idle_total)}


def buying(db: Any, key: Any, old: Optional[Facts], new: Facts) -> Dict[str, Any]:
    """What was bought in both periods, and what the change in its rate cost."""
    def bought(f: Facts) -> Dict[str, Tally]:
        out: Dict[str, Tally] = {}
        for r in db.fetchall(
            "SELECT s.item_id, s.qty_delta, s.total_value, i.name, i.sku FROM inv_stock_ledger s JOIN inv_items i ON i.tenant_id = s.tenant_id AND i.id = s.item_id "
            "WHERE s.tenant_id = ? AND s.company_id = ? AND s.ref_type = 'grn' AND SUBSTR(s.created_at, 1, 10) >= ? AND SUBSTR(s.created_at, 1, 10) <= ?", (*key, f.start, f.end)):
            t = out.setdefault(r["item_id"], Tally(r["name"], r["sku"]))
            t.qty += to_decimal(r["qty_delta"])
            t.cost += to_decimal(r["total_value"])
        return {k: t for k, t in out.items() if t.qty > 0}

    now, was = bought(new), bought(old) if old else {}
    total, rows = sum((t.cost for t in now.values()), ZERO), []
    for k, t in now.items():
        a = was.get(k)
        rows.append({"id": k, "name": t.name, "sku": t.sku, "qty": qty_float(t.qty), "spent": money_float(t.cost), "rate": money_float(t.unit_cost), "rate_before": money_float(a.unit_cost) if a else None,
                     "rise": pct(t.unit_cost - a.unit_cost, a.unit_cost) if a and a.unit_cost else None, "effect": money_float((t.unit_cost - a.unit_cost) * t.qty) if a else None})
    rows.sort(key=lambda r: (-(r["effect"] or 0), -r["spent"]))
    dearer = [r for r in rows if (r["effect"] or 0) > 0 and (r["rise"] or 0) >= 0.5]
    cheaper = sum((-r["effect"] for r in rows if (r["effect"] or 0) < 0), 0.0)
    points = []
    if dearer:
        points.append(f"Higher rates cost you {rs(sum(r['effect'] for r in dearer))} more on {plural(len(dearer), 'item')}. {dearer[0]['name']} rose the most in rupees: {percent(dearer[0]['rise'])} dearer. Ask for a second quotation.")
    if cheaper > 0:
        points.append(f"Lower rates saved you {rs(cheaper)}.")
    if len(points) == 0 and rows and was:
        points.append("Rates stayed the same as in the earlier period.")
    return {"headline": f"You received goods worth {rs(total)} from suppliers." if rows else "No goods came in from suppliers in this period.", "bad": bool(dearer), "points": points, "rows": rows}
