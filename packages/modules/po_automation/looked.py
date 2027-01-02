"""What was looked at for an order, and what was found, in one line each. Every figure comes from the plan or the facts behind it."""
from __future__ import annotations

from typing import Any, Dict, List

from packages.modules.po_automation.planner import join, long_date, num

STAGES = (("order", "The customer's purchase order"), ("sales", "Sales orders already taken"), ("stock", "Stock in the store and on the way"), ("floor", "Work orders and machines"),
          ("people", "People and machine operators"), ("buy", "What has to be bought"), ("plan", "The plan and its dates"))


def _count(n: int, one: str, many: str) -> str:
    return f"{n if n else 'No'} {one if n == 1 else many}"


def order(lines: int, asks: int) -> str:
    return f"{_count(lines, 'line', 'lines')} read. " + (f"{_count(asks, 'point needs', 'points need')} you" if asks else "Customer, items and prices are clear")


def sales(raw: Dict[str, Any], wanted: List[str]) -> str:
    waiting = [(raw["items"][i]["name"], [q for _, q, ref in raw["items"][i]["demand"]]) for i in wanted]
    same = [f"{num(sum(q))} {name}" for name, q in waiting if q]
    return f"{_count(raw['open_orders'], 'sales order is', 'sales orders are')} open. " + (f"Others already wait for {join(same[:3])}" if same else "None of them wait for these goods")


def stock(plan: Dict[str, Any]) -> str:
    short = [s for s in plan["stock"] if s["short"]]
    if not short:
        return f"Enough of {'it' if len(plan['stock']) == 1 else 'everything'} is free"
    lacks = [f"{num(s['short'])} {s['uom']} of {s['name']}" for s in short[:3]]
    return f"{len(plan['stock']) - len(short)} of {_count(len(plan['stock']), 'item is', 'items are')} there in full. Short of {join(lacks)}{' and more' if len(short) > 3 else ''}"


def floor(raw: Dict[str, Any], plan: Dict[str, Any]) -> str:
    used = {s.get("centre_id") for m in plan["make"] for s in m["steps"]}
    busy = []
    for wc, centre in raw["centres"].items():
        size = sum(centre["by_weekday"].values()) * 2
        if wc in used and size > 0:
            busy.append(f"{centre['name']} is {min(100, round(sum(m for _, m in centre['load'][:2]) / size * 100))}% taken")
    return f"{_count(raw['open_work'], 'work order is', 'work orders are')} on the floor" + (f", and {_count(raw['to_raise'], 'more is', 'more are')} still to be raised for orders already taken" if raw.get("to_raise") else "") + (f". {join(busy[:3])} this week and next" if busy else "")


def people(plan: Dict[str, Any]) -> str:
    found = plan["people"]
    if not plan["make"]:
        return "Nothing has to be made, so nobody is needed"
    if not found["asked"]:
        return "No staff are entered under HR & Payroll, so people are not part of this plan"
    missing = f"Nobody is listed yet for {join(found['nobody_listed'])}" if found["nobody_listed"] else ""
    if not found["rows"]:
        return missing or "No one is needed on a machine"
    free = [r["name"] for r in found["rows"] if r["left"] + r["here"] >= 15]
    full = [r["name"] for r in found["rows"] if r["left"] + r["here"] < 15 and r["shift"]]
    away = [r["name"] for r in found["rows"] if not r["shift"]]
    out = [f"{_count(len(found['rows']), 'person', 'people')} can do this work"]
    for names, one, many in ((free, "has time", "have time"), (full, "is taken by other work", "are taken by other work"), (away, "is away", "are away")):
        if names:
            out.append(f"{join(names)} {one if len(names) == 1 else many}")
    return ". ".join([*out, *([missing] if missing else [])])


def buy(plan: Dict[str, Any]) -> str:
    if not plan["buy"] and not plan["outside"]:
        return "Nothing"
    sellers = {b["vendor"] for b in [*plan["buy"], *plan["outside"]] if b.get("vendor")}
    unknown = sum(not b.get("vendor") for b in [*plan["buy"], *plan["outside"]])
    return f"{_count(len(plan['buy']) + len(plan['outside']), 'item', 'items')}" + (f" from {join(sorted(sellers))}" if sellers else "") + (f". {_count(unknown, 'has', 'have')} no supplier yet" if unknown else "")


def dates(plan: Dict[str, Any]) -> str:
    chosen = next(o for o in plan["options"] if o["id"] == plan["choice"])
    need = f". The customer asked for {long_date(plan['needed_by'])}" if plan["needed_by"] else ""
    return f"Everything can go by {long_date(chosen['last'])}{need}"

