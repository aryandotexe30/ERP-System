from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Tuple

from packages.modules.manufacturing.common import ZERO, ManufacturingBase, round_qty, to_decimal, today_iso


class FactsMixin(ManufacturingBase):
    """What the shop floor can promise, for other modules that plan an order."""

    def planning_facts(self, tid: str, cid: str, item_ids: Iterable[str], weeks: int = 52) -> Dict[str, Any]:
        """Stock, commitments, recipes and working hours behind the given items and everything they are made from.

        The forecast is left out, because the caller plans for a real order. Quantities are Decimals.
        """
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
        waiting = list(item_ids)
        while waiting:
            item_id = waiting.pop()
            if item_id in items:
                continue
            item = self._item(tid, cid, item_id)
            params = self._params(tid, cid, item)
            bom = self._active_bom(tid, cid, item_id) if params["supply_type"] != "buy" else None
            stock = self.inventory.get_stock_balance(tid, cid, item_id, main)
            items[item_id] = {
                "id": item_id, "sku": item["sku"], "name": item["name"], "uom": item["uom"], "supply_type": params["supply_type"], "vendor_id": params["vendor_id"],
                "lead_time_days": int(params["lead_time_days"]), "on_hand": to_decimal(stock["on_hand"]) - to_decimal(stock["quarantined"]), "available": to_decimal(stock["available"]),
                "demand": needs.get(item_id, []), "supply": supply.get(item_id, []), "has_recipe": bool(bom), "standard_cost": self._standard_unit_cost(tid, cid, item_id),
                "steps": self._ops(tid, bom["routing_id"]) if bom else [], "lot": lambda short, p=params: round_qty(self._lot(p, short)),
            }
            if bom:
                boms[item_id] = bom
                waiting += [need["item_id"] for need in self._requirements(tid, cid, bom, Decimal(1))]

        def materials(item_id: str, qty: Decimal) -> List[Tuple[str, Decimal]]:
            totals: Dict[str, Decimal] = {}
            for need in self._requirements(tid, cid, boms[item_id], qty) if item_id in boms else []:
                totals[need["item_id"]] = totals.get(need["item_id"], ZERO) + need["qty"]
            return list(totals.items())

        plan = self.capacity_plan(tid, cid, weeks)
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
            centres[wc["id"]] = {
                "name": wc["name"], "units": units, "efficiency_pct": float(wc["efficiency_pct"]),
                "by_weekday": {n: m * units * to_decimal(wc["efficiency_pct"]) / 100 for n, m in by_weekday.items()},
                "load": [(w["week_start"], to_decimal(w["needed_minutes"])) for w in row["weeks"]],
            }
        days = {n for c in centres.values() for n, m in c["by_weekday"].items() if m > 0} or {1, 2, 3, 4, 5, 6}
        return {
            "today": today, "warehouse_id": main, "items": items, "materials": materials, "centres": centres, "holidays": holidays,
            "open_orders": len(waiting_orders), "open_work": sum(len(self._rows("mfg_work_orders", tid, company_id=cid, status=s)) for s in ("released", "in_progress")),
            "is_working": lambda day: day not in holidays and dt.date.fromisoformat(day).isoweekday() in days,
        }
