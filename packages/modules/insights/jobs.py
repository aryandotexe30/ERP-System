"""The same questions for orders, production, projects and transport. The figures of each module are used as that module works them out."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.core.utils import money_float, qty_float, to_decimal
from packages.modules.insights.facts import Facts
from packages.modules.insights.periods import ZERO, pct, percent, plural, rs

BUCKETS = {"material": "material", "labour": "wages", "machine": "machine time", "overhead": "overheads", "subcontract": "outside work"}


def orders(db: Any, key: Any, today: dt.date) -> Dict[str, Any]:
    """Orders still to deliver, with what they will earn at today's cost of each item."""
    costs: Dict[str, List[Decimal]] = {}
    for r in db.fetchall("SELECT item_id, qty_delta, total_value FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ?", key):
        c = costs.setdefault(r["item_id"], [ZERO, ZERO])
        c[0] += to_decimal(r["qty_delta"])
        c[1] += to_decimal(r["total_value"])
    found: Dict[str, Dict[str, Any]] = {}
    for ln in db.fetchall(
        "SELECT o.id, o.order_no, o.customer_name, o.order_date, l.item_id, l.qty, l.delivered_qty, l.unit_price, l.promised_date, i.name, i.standard_cost, i.item_type FROM sales_orders o "
        "JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id LEFT JOIN inv_items i ON i.tenant_id = l.tenant_id AND i.id = l.item_id "
        "WHERE o.tenant_id = ? AND o.company_id = ? AND o.status IN ('confirmed', 'partial_delivered')", key):
        left = to_decimal(ln["qty"]) - to_decimal(ln["delivered_qty"])
        if left <= 0:
            continue
        o = found.setdefault(ln["id"], {"id": ln["id"], "no": ln["order_no"], "customer": ln["customer_name"], "date": ln["order_date"], "promised": "", "value": ZERO, "cost": ZERO, "no_cost": []})
        held = costs.get(ln["item_id"], [ZERO, ZERO])
        unit = held[1] / held[0] if held[0] > 0 and held[1] > 0 else to_decimal(ln["standard_cost"])
        o["value"] += left * to_decimal(ln["unit_price"])
        o["cost"] += left * unit
        if unit <= 0 and ln["item_type"] != "service":
            o["no_cost"].append(ln["name"])
        if ln["promised_date"] and (not o["promised"] or ln["promised_date"] < o["promised"]):
            o["promised"] = ln["promised_date"]
    rows = []
    for o in found.values():
        profit = o["value"] - o["cost"]
        rows.append({**o, "value": money_float(o["value"]), "cost": money_float(o["cost"]), "profit": money_float(profit) if not o["no_cost"] else None, "margin": pct(profit, o["value"]) if o["value"] > 0 and not o["no_cost"] else None,
                     "late_days": max(0, (today - dt.date.fromisoformat(o["promised"][:10])).days) if o["promised"] else 0})
    rows.sort(key=lambda r: (-r["late_days"], r["promised"] or "9999", r["no"]))
    points = []
    late = [r for r in rows if r["late_days"]]
    if late:
        points.append(f"{plural(len(late), 'order is', 'orders are')} past the promised date, worth {rs(sum(r['value'] for r in late))}. Start with {late[0]['no']} for {late[0]['customer']}, {plural(late[0]['late_days'], 'day')} late.")
    bad = [r for r in rows if r["profit"] is not None and r["profit"] < 0]
    if bad:
        points.append(f"{plural(len(bad), 'order')} will lose {rs(-sum(r['profit'] for r in bad))} at today's cost: {', '.join(r['no'] for r in bad[:3])}. Speak to the customer before you deliver.")
    unknown = sorted({n for r in rows for n in r["no_cost"]})
    if unknown:
        points.append(f"No cost is known for {', '.join(unknown[:3])}, so the profit of their orders is not shown.")
    sure = [r for r in rows if r["profit"] is not None]
    value = sum(r["value"] for r in rows)
    text = f"{plural(len(rows), 'order')} worth {rs(value)} still to deliver." if rows else "No orders are waiting to be delivered."
    if sure:
        text += f" {'They' if len(sure) == len(rows) else 'Those with a known cost'} will earn about {rs(sum(r['profit'] for r in sure))} at today's cost."
    return {"headline": text, "bad": bool(late or bad), "points": points, "rows": rows}


def production(svc: Any, db: Any, key: Any, new: Facts) -> Optional[Dict[str, Any]]:
    """Work orders closed in the period: what they cost against the plan, and where the difference came from."""
    closed = db.fetchall(
        "SELECT w.id, w.item_id, w.qty_received, w.qty_rejected, i.name, i.sku FROM mfg_work_orders w JOIN inv_items i ON i.tenant_id = w.tenant_id AND i.id = w.item_id "
        "WHERE w.tenant_id = ? AND w.company_id = ? AND w.status = 'closed' AND SUBSTR(w.actual_end, 1, 10) >= ? AND SUBSTR(w.actual_end, 1, 10) <= ?", (*key, new.start, new.end))
    if not closed:
        return None
    items: Dict[str, Dict[str, Any]] = {}
    for w in closed:
        it = items.setdefault(w["item_id"], {"id": w["item_id"], "name": w["name"], "sku": w["sku"], "orders": 0, "made": ZERO, "rejected": ZERO, "planned": ZERO, "actual": ZERO, "over": dict.fromkeys(BUCKETS, ZERO)})
        it["orders"] += 1
        it["made"] += to_decimal(w["qty_received"])
        it["rejected"] += to_decimal(w["qty_rejected"])
        for b in svc.production_cost(*key, w["id"])["buckets"]:
            it["planned"] += to_decimal(b["standard"])
            it["actual"] += to_decimal(b["actual"])
            it["over"][b["bucket"]] += to_decimal(b["variance"])
    rows, total, over = [], ZERO, dict.fromkeys(BUCKETS, ZERO)
    for it in items.values():
        extra = it["actual"] - it["planned"]
        total += extra
        for b, v in it["over"].items():
            over[b] += v
        rows.append({**it, "made": qty_float(it["made"]), "rejected": qty_float(it["rejected"]), "rejected_pct": pct(it["rejected"], it["made"] + it["rejected"]), "planned": money_float(it["planned"]), "actual": money_float(it["actual"]),
                     "extra": money_float(extra), "over": {b: money_float(v) for b, v in it["over"].items()}})
    rows.sort(key=lambda r: -r["extra"])
    points = []
    worst = max(over, key=lambda b: over[b])
    if over[worst] > 0:
        points.append(f"The largest overrun is {BUCKETS[worst]}, {rs(over[worst])} over plan.")
    if rows[0]["extra"] > 0 and len(rows) > 1:
        points.append(f"{rows[0]['name']} went over the most, by {rs(rows[0]['extra'])}.")
    scrap = max(rows, key=lambda r: r["rejected_pct"])
    if scrap["rejected_pct"] >= 1:
        points.append(f"{percent(scrap['rejected_pct'])} of {scrap['name']} was rejected. Look for one cause that repeats.")
    planned = sum((it["planned"] for it in items.values()), ZERO)
    return {"headline": f"{plural(len(closed), 'work order')} finished, {rs(abs(total))} ({percent(pct(abs(total), planned))}) {'over' if total > 0 else 'under'} the planned cost.", "bad": total > 0, "points": points, "rows": rows}


def projects(svc: Any, key: Any) -> Optional[Dict[str, Any]]:
    """Projects as they stand today, with what each is heading for."""
    rows = []
    for p in svc.list_projects(*key):
        if p["status"] == "cancelled":
            continue
        m = p["money"]
        rows.append({"id": p["id"], "no": p["project_no"], "name": p["name"], "status": p["status"], "income": m["forecast_income"], "cost": m["cost"], "expected": m["forecast_margin"], "margin": m["forecast_margin_pct"],
                     "ready": m["ready_to_invoice"], "owed": m["owed"], "internal": p["billing_method"] == "non_billable", "alerts": [a["text"] for a in p["alerts"]]})
    if not rows:
        return None
    live = [r for r in rows if r["status"] != "completed" and not r["internal"]]
    points = []
    bad = sorted((r for r in live if r["expected"] < 0), key=lambda r: r["expected"])
    for r in bad[:3]:
        why = [a for a in r["alerts"] if "over budget" in a]
        points.append(f"{r['name']} is heading for a loss of {rs(-r['expected'])}." + (f" {why[0]}." if why else "") + " Agree extra work with the customer in writing, or cut what is still to be spent.")
    ready = sum(r["ready"] for r in rows)
    if ready >= 1:
        points.append(f"{rs(ready)} can be invoiced now. That is the quickest money here.")
    rows.sort(key=lambda r: (r["status"] == "completed", r["expected"]))
    return {"headline": f"{plural(len(live), 'open project')} should earn {rs(sum(r['expected'] for r in live))} in all." if live else "No projects are open.", "bad": bool(bad), "points": points, "rows": rows}


def transport(svc: Any, key: Any, old: Optional[Facts], new: Facts) -> Optional[Dict[str, Any]]:
    now = svc.report(*key, new.start, new.end)
    if not now["totals"]["cost"] and not now["totals"]["trips"]:
        return None
    was = {v["id"]: v for v in svc.report(*key, old.start, old.end)["vehicles"]} if old else {}
    rows = [{**{k: v[k] for k in ("id", "reg_no", "model", "trips", "km", "fuel", "repairs", "total", "freight", "left_over", "cost_per_km", "mileage", "days_off_road")}, "mileage_before": was.get(v["id"], {}).get("mileage")} for v in now["vehicles"]]
    rows.sort(key=lambda r: r["left_over"])
    points = []
    for r in rows:
        if r["mileage"] and r["mileage_before"] and r["mileage"] < r["mileage_before"] * 0.9:
            points.append(f"{r['reg_no']} gives {r['mileage']:g} km a litre, down from {r['mileage_before']:g}. Check for a fault, wrong readings or missing fuel.")
    own = [r for r in rows if r["trips"] and not r["freight"]]
    if own:
        points.append(f"{', '.join(r['reg_no'] for r in own[:3])} earned no freight and cost {rs(sum(r['total'] for r in own))}. If that was for your own goods, compare it with what a transporter would charge.")
    short = [r for r in rows if r["freight"] and r["left_over"] < 0]
    if short:
        points.append(f"{short[0]['reg_no']} cost {rs(-short[0]['left_over'])} more than the freight it earned.")
    repairs = sum(r["repairs"] for r in rows)
    if repairs and repairs * 4 > now["totals"]["cost"]:
        points.append(f"Repairs and tyres were {rs(repairs)}, more than a quarter of the cost. They may not come back next month.")
    unbilled = to_decimal(now["totals"]["freight"]) - (new.parts["transport"][0] if "transport" in new.parts else ZERO)
    if unbilled >= 100:
        points.append(f"{rs(unbilled)} of that freight was not invoiced in this period. Check for finished trips you have not billed.")
    gain = now["totals"]["freight"] - now["totals"]["cost"]
    return {"headline": f"Vehicles cost {rs(now['totals']['cost'])} and earned {rs(now['totals']['freight'])} in freight.", "bad": gain < 0, "points": points, "rows": rows}
