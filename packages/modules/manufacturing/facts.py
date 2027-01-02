from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from packages.modules.manufacturing.common import ZERO, ManufacturingBase, round_qty, to_decimal, today_iso
from packages.modules.manufacturing.planning import Demand, add_days, monday


class Job(NamedTuple):
    """Something that has to be made for orders already taken, for which nobody has raised a work order yet."""
    item_id: str
    qty: Decimal
    due: str


def work_to_raise(items: Dict[str, Dict[str, Any]], materials: Callable[[str, Decimal], List[Tuple[str, Decimal]]]) -> Tuple[List[Job], Dict[str, List[Demand]]]:
    """What orders already taken still need made, level by level down the recipes, and the materials that will take.

    Stock and goods on the way go to the earliest need first. What is short in one week is one job.
    """
    level: Dict[str, int] = {}

    def visit(item_id: str, depth: int) -> None:
        if level.get(item_id, -1) < depth <= 40:
            level[item_id] = depth
            for child, _ in materials(item_id, Decimal(1)):
                visit(child, depth + 1)
    for item_id in items:
        visit(item_id, 0)
    jobs: List[Job] = []
    extra: Dict[str, List[Demand]] = {}
    for item_id in sorted(level, key=lambda i: (level[i], i)):
        item = items[item_id]
        if not item["has_recipe"]:
            continue
        have = item["on_hand"] + sum((q for _, q, _ in item["supply"]), ZERO)
        weeks: Dict[str, Tuple[str, Decimal, str]] = {}
        for day, qty, who in sorted([*item["demand"], *extra.get(item_id, [])]):
            have -= qty
            if have < 0:
                first = weeks.get(monday(day), (day, ZERO, who))
                weeks[monday(day)] = (first[0], first[1] - have, first[2])
                have = ZERO
        spare = ZERO
        for day, short, who in weeks.values():
            if short <= spare:
                spare -= short
                continue
            make = item["lot"](short - spare)
            spare += make - short
            jobs.append(Job(item_id, make, day))
            for child, qty in materials(item_id, make):
                extra.setdefault(child, []).append((add_days(day, -max(1, item["lead_time_days"])), qty, who))
    return jobs, extra


def add_load(load: Sequence[Tuple[str, Decimal]], size: Dict[str, Decimal], wanted: Iterable[Tuple[str, Decimal]]) -> List[Tuple[str, Decimal]]:
    """Put minutes that are due on a day into the last weeks that still have room before it.

    What has no room before its day stays in the week it is due, and so runs on into the weeks after.
    """
    weeks = [w for w, _ in load]
    total = dict(load)
    for due, minutes in sorted(wanted, reverse=True):
        carried, room = ZERO, {}
        for week in weeks:
            busy = total[week] + carried
            room[week], carried = max(ZERO, size[week] - busy), max(ZERO, busy - size[week])
        before = [w for w in weeks if w <= add_days(due, -1)] or weeks[:1]
        for week in reversed(before):
            take = min(minutes, room[week])
            total[week] += take
            minutes -= take
        if minutes > 0 and before:
            total[before[-1]] += minutes
    return [(w, total[w]) for w in weeks]


class FactsMixin(ManufacturingBase):
    """What the shop floor can promise, for other modules that plan an order."""

    def planning_facts(self, tid: str, cid: str, item_ids: Iterable[str], weeks: int = 52, others_first: bool = False) -> Dict[str, Any]:
        """Stock, commitments, recipes and working hours behind the given items and everything they are made from.

        The forecast is left out, because the caller plans for a real order. Quantities are Decimals.
        With `others_first`, orders already taken keep the machine time and materials they still need, also where
        nobody has raised their work orders yet. MRP suggestions are then left out, since they cover the same orders.
        """
        with self._in_bulk() as kept:
            facts = self._facts(tid, cid, item_ids, weeks, others_first)
        materials = facts["materials"]

        def later(item_id: str, qty: Decimal) -> List[Tuple[str, Decimal]]:
            """The caller goes on asking after this is done, and gets the recipes that the plan was made with."""
            with self._in_bulk(kept):
                return materials(item_id, qty)

        return {**facts, "materials": later}

    def _facts(self, tid: str, cid: str, item_ids: Iterable[str], weeks: int, others_first: bool) -> Dict[str, Any]:
        main = self._warehouse(tid, cid, None)
        today = today_iso()
        needs, supply = self._committed(tid, cid)
        waiting_orders = set()
        for order, line in self._sales_lines(tid, cid):
            left = to_decimal(line["qty"]) - to_decimal(line["delivered_qty"])
            if left > 0:
                waiting_orders.add(order["order_no"])
                needs.setdefault(line["item_id"], []).append((max(line.get("promised_date") or today, today), left, order["order_no"]))
        items: Dict[str, Dict[str, Any]] = {}
        boms: Dict[str, Dict[str, Any]] = {}
        asked = list(item_ids)
        waiting = [*asked, *(needs if others_first else ())]
        while waiting:
            item_id = waiting.pop()
            if item_id in items:
                continue
            item = self._item(tid, cid, item_id)
            params = self._params(tid, cid, item)
            bom = self._active_bom(tid, cid, item_id) if params["supply_type"] != "buy" else None
            stock = self._balance(tid, cid, item_id, main)
            items[item_id] = {
                "id": item_id, "sku": item["sku"], "name": item["name"], "uom": item["uom"], "supply_type": params["supply_type"], "vendor_id": params["vendor_id"],
                "lead_time_days": int(params["lead_time_days"]), "on_hand": to_decimal(stock["on_hand"]) - to_decimal(stock["quarantined"]), "available": to_decimal(stock["available"]),
                "demand": needs.get(item_id, []), "supply": supply.get(item_id, []), "has_recipe": bool(bom), "standard_cost": self._standard_unit_cost(tid, cid, item_id),
                "steps": self._ops(tid, bom["routing_id"]) if bom else [], "lot": lambda short, p=params: round_qty(self._lot(p, short)),
            }
            if bom:
                boms[item_id] = bom
                waiting += [need["item_id"] for need in self._requirements(tid, cid, bom, Decimal(1))]

        steps_of = {i: row["steps"] for i, row in items.items()}

        def materials(item_id: str, qty: Decimal) -> List[Tuple[str, Decimal]]:
            totals: Dict[str, Decimal] = {}
            for need in self._requirements(tid, cid, boms[item_id], qty) if item_id in boms else []:
                totals[need["item_id"]] = totals.get(need["item_id"], ZERO) + need["qty"]
            return list(totals.items())

        jobs: List[Job] = []
        if others_first:
            jobs, extra = work_to_raise(items, materials)
            items = {i: {**items[i], "demand": [*items[i]["demand"], *((max(day, today), qty, who) for day, qty, who in extra.get(i, []))]} for i in self._below(asked, materials)}
        minutes: Dict[Optional[str], List[Tuple[str, Decimal]]] = {}
        for job in jobs:
            for step in steps_of[job.item_id]:
                if not step["is_subcontract"]:
                    minutes.setdefault(step["work_center_id"], []).append((job.due, to_decimal(step["setup_minutes"]) + to_decimal(step["run_minutes"]) * job.qty))

        plan = self.capacity_plan(tid, cid, weeks, suggestions=not others_first)
        holidays = {h["holiday_date"] for h in self.list_holidays(tid, cid)}
        centres: Dict[str, Dict[str, Any]] = {}
        for row in plan["work_centers"]:
            wc = self._get("mfg_work_centers", tid, row["work_center_id"], "Work center")
            machines = [m for m in self._rows("mfg_machines", tid, work_center_id=wc["id"]) if m["status"] != "retired"]
            by_weekday = {n: ZERO for n in range(1, 8)}
            for shift in self._work_center_shifts(tid, cid, wc["id"]):
                for n in shift["working_days"].split(","):
                    by_weekday[int(n)] += Decimal(self.shift_minutes(shift))
            units = len(machines) or int(wc["stations"])
            by_day = {n: m * units * to_decimal(wc["efficiency_pct"]) / 100 for n, m in by_weekday.items()}
            load = [(w["week_start"], to_decimal(w["needed_minutes"])) for w in row["weeks"]]
            if wc["id"] in minutes:
                size = {week: sum((by_day[n + 1] for n in range(7) if add_days(week, n) >= today and add_days(week, n) not in holidays), ZERO) for week, _ in load}
                load = add_load(load, size, minutes[wc["id"]])
            centres[wc["id"]] = {
                "name": wc["name"], "units": units, "efficiency_pct": float(wc["efficiency_pct"]),
                "by_weekday": by_day, "load": load,
            }
        days = {n for c in centres.values() for n, m in c["by_weekday"].items() if m > 0} or {1, 2, 3, 4, 5, 6}
        return {
            "today": today, "warehouse_id": main, "items": items, "materials": materials, "centres": centres, "holidays": holidays,
            "open_orders": len(waiting_orders), "to_raise": len(jobs), "open_work": sum(len(self._rows("mfg_work_orders", tid, company_id=cid, status=s)) for s in ("released", "in_progress")),
            "is_working": lambda day: day not in holidays and dt.date.fromisoformat(day).isoweekday() in days,
        }

    @staticmethod
    def _below(item_ids: Iterable[str], materials: Callable[[str, Decimal], List[Tuple[str, Decimal]]]) -> List[str]:
        """The given items and everything they are made from."""
        found: List[str] = []
        waiting = list(item_ids)
        while waiting:
            item_id = waiting.pop()
            if item_id not in found:
                found.append(item_id)
                waiting += [child for child, _ in materials(item_id, Decimal(1))]
        return found
