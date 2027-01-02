"""Reads what was ordered, month by month."""
from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List, NamedTuple, Tuple

MONTHS_BACK = 36


class Order(NamedTuple):
    item: str
    customer: str   # empty for counter sales without a name
    day: str
    qty: float
    number: str = ""
    left: float = 0.0
    firm: bool = False


def month_after(key: str, count: int = 1) -> str:
    year, month = int(key[:4]), int(key[5:7]) - 1 + count
    return f"{year + month // 12:04d}-{month % 12 + 1:02d}"


def month_span(first: str, last: str) -> List[str]:
    """Every month from first to last, both included."""
    out = []
    while first <= last:
        out.append(first)
        first = month_after(first)
    return out


def read_orders(db: Any, tid: str, cid: str) -> List[Order]:
    """Sales orders and counter bills. A cancelled order was no demand, and a project is planned under Projects."""
    out = [Order(r["item_id"], r["customer_id"], r["order_date"][:10], float(r["qty"]), r["order_no"],
                 max(0.0, float(r["qty"]) - float(r["delivered_qty"])) if r["status"] in ("confirmed", "partial_delivered") else 0.0, bool(int(r["non_cancellable"])))
           for r in db.fetchall(
               "SELECT l.item_id, l.qty, l.delivered_qty, o.customer_id, o.order_date, o.order_no, o.status, o.non_cancellable FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id "
               "WHERE o.tenant_id = ? AND o.company_id = ? AND o.status NOT IN ('cancelled', 'project') ORDER BY o.order_date, o.order_no", (tid, cid))]
    for bill in db.fetchall("SELECT customer_id, items_json, synced_at FROM sales_pos_orders WHERE tenant_id = ? AND company_id = ? ORDER BY synced_at", (tid, cid)):
        day = dt.datetime.fromisoformat(bill["synced_at"]).astimezone().date().isoformat()
        for line in json.loads(bill["items_json"] or "[]"):
            if line.get("item_id") and float(line.get("qty") or 0) > 0:
                out.append(Order(line["item_id"], bill["customer_id"] or "", day, float(line["qty"])))
    return out


def full_months(orders: List[Order], today: dt.date) -> List[str]:
    """The full calendar months there are records for, oldest first, without the running one."""
    if not orders:
        return []
    start = min(o.day for o in orders)
    first = start[:7] if start[8:10] <= "05" else month_after(start[:7])  # books that began mid-month
    last = month_after(f"{today:%Y-%m}", -1)
    return month_span(max(first, month_after(last, 1 - MONTHS_BACK)), last)


def by_month(orders: List[Order], months: List[str]) -> List[float]:
    """Quantity per month, from the first month with an order."""
    sums = {m: 0.0 for m in months}
    for o in orders:
        if o.day[:7] in sums:
            sums[o.day[:7]] += o.qty
    values = [sums[m] for m in months]
    while values and values[0] <= 0:
        values.pop(0)
    return values


def delivery_days(db: Any, tid: str, cid: str, keep: int = 10) -> Tuple[Dict[str, List[int]], Dict[str, Dict[str, Any]]]:
    """For each item: days its last deliveries took, and the open order that comes in planned deliveries, if there is one."""
    took: Dict[str, List[int]] = {}
    for r in db.fetchall(
        "SELECT l.item_id, g.receipt_date, p.order_date FROM proc_grns g JOIN proc_grn_lines l ON l.tenant_id = g.tenant_id AND l.grn_id = g.id JOIN proc_purchase_orders p ON p.tenant_id = g.tenant_id AND p.id = g.po_id "
        "WHERE g.tenant_id = ? AND g.company_id = ? AND NOT EXISTS (SELECT 1 FROM proc_po_calls c WHERE c.tenant_id = p.tenant_id AND c.po_id = p.id) ORDER BY g.receipt_date, g.created_at", (tid, cid)):
        took.setdefault(r["item_id"], []).append(max(0, (dt.date.fromisoformat(r["receipt_date"][:10]) - dt.date.fromisoformat(r["order_date"][:10])).days))
    calls: Dict[Tuple[str, str], List[str]] = {}
    for r in db.fetchall(
        "SELECT l.item_id, p.po_no, c.due_date FROM proc_po_calls c JOIN proc_po_lines l ON l.tenant_id = c.tenant_id AND l.id = c.po_line_id JOIN proc_purchase_orders p ON p.tenant_id = c.tenant_id AND p.id = c.po_id "
        "WHERE c.tenant_id = ? AND p.company_id = ? AND p.status IN ('approved', 'partial_received') AND c.due_date >= ? ORDER BY c.due_date", (tid, cid, dt.date.today().isoformat())):
        calls.setdefault((r["item_id"], r["po_no"]), []).append(r["due_date"])
    regular = {}
    for (item, number), days in calls.items():
        if len(days) >= 2:
            gap = (dt.date.fromisoformat(days[-1]) - dt.date.fromisoformat(days[0])).days / (len(days) - 1)
            regular[item] = {"po_no": number, "every": gap, "until": days[-1]}
    return {i: d[-keep:] for i, d in took.items()}, regular
