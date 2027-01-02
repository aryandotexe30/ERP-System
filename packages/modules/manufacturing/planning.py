from __future__ import annotations

import datetime as dt
import json
from decimal import ROUND_CEILING, Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.manufacturing.common import (
    ZERO, ManufacturingBase, choice, iso_date, new_id, number, required, round_qty, to_decimal, today_iso,
)

MAX_WEEKS = 52
SUPPLY_TYPES = ("make", "buy", "subcontract")
Demand = Tuple[str, Decimal, str]  # date, quantity, what needs it


def monday(day: str) -> str:
    date = dt.date.fromisoformat(day)
    return (date - dt.timedelta(days=date.weekday())).isoformat()


def add_days(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


class PlanningMixin(ManufacturingBase):
    """Demand forecast, master production schedule, material requirements and capacity planning.

    An open sales order is needed on its promised day, or today when it has none, and uses up the forecast around that day.
    """

    # ── Planning rules per item ────────────────────────────────────────────
    def set_item_params(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "item_id")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            now = self._params(tid, cid, item)
            row = {
                "supply_type": choice(data.get("supply_type", now["supply_type"]), "supply_type", SUPPLY_TYPES),
                "lot_policy": choice(data.get("lot_policy", now["lot_policy"]), "lot_policy", ("lot_for_lot", "fixed", "min_multiple")),
                "lot_size": number(data.get("lot_size", now["lot_size"]), "lot_size"),
                "min_lot": number(data.get("min_lot", now["min_lot"]), "min_lot"),
                "lead_time_days": int(number(data.get("lead_time_days", now["lead_time_days"]), "lead_time_days")),
                "safety_stock": number(data.get("safety_stock", now["safety_stock"]), "safety_stock"),
                "vendor_id": data.get("vendor_id", now["vendor_id"]) or None,
            }
            if row["lot_policy"] == "fixed" and row["lot_size"] <= 0:
                raise ValueError("A fixed lot needs a lot_size")
            if row["vendor_id"]:
                self._vendor(tid, cid, row["vendor_id"])
            self.db.execute("DELETE FROM mfg_item_params WHERE tenant_id = ? AND company_id = ? AND item_id = ?", (tid, cid, item["id"]))
            self._insert("mfg_item_params", {"tenant_id": tid, "company_id": cid, "item_id": item["id"], **row})
            self._log(tid, actor, "item_params_set", "inv_item", item["id"])
        return self._label_items(tid, self._rows("mfg_item_params", tid, company_id=cid, item_id=item["id"]))[0]

    def list_item_params(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label_items(tid, self._rows("mfg_item_params", tid, "item_id", company_id=cid))

    def _params(self, tid: str, cid: str, item: Dict[str, Any]) -> Dict[str, Any]:
        rows = self._rows("mfg_item_params", tid, company_id=cid, item_id=item["id"])
        if rows:
            return rows[0]
        return {
            "supply_type": "make" if self._active_bom(tid, cid, item["id"]) else "buy", "lot_policy": "lot_for_lot",
            "lot_size": "0", "min_lot": "0", "lead_time_days": int(item["lead_time_days"]),
            "safety_stock": str(item["safety_stock"]), "vendor_id": None,
        }

    @staticmethod
    def _lot(params: Dict[str, Any], short: Decimal) -> Decimal:
        """Round a shortage up to an order quantity the item's lot rule allows."""
        size = to_decimal(params["lot_size"])
        if params["lot_policy"] == "lot_for_lot" or (size <= 0 and to_decimal(params["min_lot"]) <= 0):
            return short
        need = max(short, to_decimal(params["min_lot"])) if params["lot_policy"] == "min_multiple" else short
        return (need / size).to_integral_value(ROUND_CEILING) * size if size > 0 else need

    # ── Product families ───────────────────────────────────────────────────
    def set_family(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Items of one family run after each other without a changeover. An empty name takes the item out."""
        required(data, "item_id")
        family = str(data.get("family") or "").strip()[:60]
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            self.db.execute("DELETE FROM mfg_families WHERE tenant_id = ? AND company_id = ? AND item_id = ?", (tid, cid, item["id"]))
            if family:
                self._insert("mfg_families", {"tenant_id": tid, "company_id": cid, "item_id": item["id"], "family": family})
            self._log(tid, actor, "family_set", "inv_item", item["id"], {"family": family})
        return {"item_id": item["id"], "family": family}

    def set_changeover(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Minutes a work centre stands still between two families."""
        required(data, "work_center_id", "from_family", "to_family")
        row = {"tenant_id": tid, "company_id": cid, "work_center_id": self._get("mfg_work_centers", tid, data["work_center_id"], "Work center", cid)["id"],
               "from_family": str(data["from_family"]).strip(), "to_family": str(data["to_family"]).strip(), "minutes": number(data.get("minutes", 0), "minutes")}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM mfg_changeovers WHERE tenant_id = ? AND company_id = ? AND work_center_id = ? AND from_family = ? AND to_family = ?",
                            (tid, cid, row["work_center_id"], row["from_family"], row["to_family"]))
            self._insert("mfg_changeovers", row)
            self._log(tid, actor, "changeover_set", "mfg_work_center", row["work_center_id"], {k: str(row[k]) for k in ("from_family", "to_family", "minutes")})
        return {**row, "minutes": float(row["minutes"])}

    def list_changeovers(self, tid: str, cid: str) -> Dict[str, Any]:
        return {"families": self._label_items(tid, self._rows("mfg_families", tid, "family, item_id", company_id=cid)),
                "changeovers": self._rows("mfg_changeovers", tid, "work_center_id, from_family, to_family", company_id=cid)}

    # ── Demand forecast ────────────────────────────────────────────────────
    def set_forecast(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Set one week's forecast by hand. Any date in the week will do."""
        required(data, "item_id", "week")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            week = monday(iso_date(data["week"], "week"))
            self._put_forecast(tid, cid, item["id"], week, round_qty(number(data.get("qty", 0), "qty")), "manual")
            self._log(tid, actor, "forecast_set", "inv_item", item["id"], {"week": week, "qty": str(data.get("qty", 0))})
        return {"item_id": item["id"], "week_start": week}

    def generate_forecast(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Average weekly sales over the past weeks, carried forward. Weeks set by hand are kept."""
        weeks, lookback = self._weeks(data.get("weeks", 8)), self._weeks(data.get("lookback_weeks", 12), "lookback_weeks")
        this_week = monday(today_iso())
        since = add_days(this_week, -7 * lookback)
        sold: Dict[str, Decimal] = {}
        for order, line in self._sales_lines(tid, cid):
            if since <= order["order_date"] < this_week:
                sold[line["item_id"]] = sold.get(line["item_id"], ZERO) + to_decimal(line["qty"])
        with self.db.transaction(tid):
            for item_id, total in sold.items():
                manual = {f["week_start"] for f in self._rows("mfg_forecasts", tid, company_id=cid, item_id=item_id, source="manual")}
                for n in range(weeks):
                    week = add_days(this_week, 7 * n)
                    if week not in manual:
                        self._put_forecast(tid, cid, item_id, week, round_qty(total / lookback), "moving_average")
            self._log(tid, actor, "forecast_generated", "mfg_forecast", cid, {"items": len(sold), "weeks": weeks})
        return {"items": len(sold), "weeks": weeks}

    def _put_forecast(self, tid: str, cid: str, item_id: str, week: str, qty: Decimal, source: str) -> None:
        self.db.execute(
            "DELETE FROM mfg_forecasts WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND week_start = ?", (tid, cid, item_id, week))
        self._insert("mfg_forecasts", {
            "id": new_id("mfc"), "tenant_id": tid, "company_id": cid, "item_id": item_id, "week_start": week, "qty": qty,
            "source": source, "created_at": self.now(),
        })

    def list_forecasts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._rows("mfg_forecasts", tid, "week_start", company_id=cid)
        return self._label_items(tid, [r for r in rows if r["week_start"] >= monday(today_iso())])

    def _weeks(self, value: Any, label: str = "weeks") -> int:
        weeks = int(number(value, label))
        if not 1 <= weeks <= MAX_WEEKS:
            raise ValueError(f"{label} must be from 1 to {MAX_WEEKS}")
        return weeks

    # ── Demand and supply seen by the planner ──────────────────────────────
    def _sales_lines(self, tid: str, cid: str) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        sales = self.services.get("sales")
        orders = sales.list_sales_orders(tid, cid) if sales else []
        return [(o, line) for o in orders if o["status"] not in ("cancelled", "project") for line in o["lines"]]

    def _independent_demand(self, tid: str, cid: str, end: str) -> Dict[str, List[Demand]]:
        """Open sales orders, plus whatever part of the forecast they have not already used up."""
        today, this_week = today_iso(), monday(today_iso())
        demand: Dict[str, List[Demand]] = {}
        used: List[Tuple[str, str, Decimal]] = []  # week, item, quantity
        for order, line in self._sales_lines(tid, cid):
            item_id, left = line["item_id"], to_decimal(line["qty"]) - to_decimal(line["delivered_qty"])
            if left > 0:
                day = max(line.get("promised_date") or today, today)
                demand.setdefault(item_id, []).append((day, left, order["order_no"]))
                if day <= end:
                    used.append((monday(day), item_id, left))
            if order["order_date"] >= this_week and to_decimal(line["delivered_qty"]) > 0:
                used.append((this_week, item_id, to_decimal(line["delivered_qty"])))
        open_weeks: Dict[str, Dict[str, Decimal]] = {}
        for row in self._rows("mfg_forecasts", tid, "week_start", company_id=cid):
            if this_week <= row["week_start"] <= end:
                open_weeks.setdefault(row["item_id"], {})[row["week_start"]] = to_decimal(row["qty"])
        for week, item_id, qty in sorted(used):
            weeks = open_weeks.get(item_id, {})
            # Its own week first, then earlier weeks from the nearest back, then later ones.
            for w in [*sorted((w for w in weeks if w <= week), reverse=True), *sorted(w for w in weeks if w > week)]:
                take = min(qty, weeks[w])
                weeks[w] -= take
                qty -= take
        for item_id, weeks in open_weeks.items():
            for week, left in weeks.items():
                if left > 0:
                    demand.setdefault(item_id, []).append((max(week, today), left, "Forecast"))
        return demand

    def _committed(self, tid: str, cid: str) -> Tuple[Dict[str, List[Demand]], Dict[str, List[Demand]]]:
        """What open orders will still use, and what they will still bring in."""
        today = today_iso()
        needs: Dict[str, List[Demand]] = {}
        supply: Dict[str, List[Demand]] = {}

        def add(target: Dict[str, List[Demand]], item_id: str, day: str, qty: Decimal, source: str) -> None:
            if qty > 0:
                target.setdefault(item_id, []).append((max(day, today), qty, source))

        works = [wo for wo in self._rows("mfg_work_orders", tid, company_id=cid) if wo["status"] in ("draft", "released", "in_progress")]
        materials = self._rows_by("mfg_wo_materials", tid, "wo_id", [wo["id"] for wo in works])
        for wo in works:
            planned = to_decimal(wo["qty_planned"])
            add(supply, wo["item_id"], wo["due_date"], planned - to_decimal(wo["qty_received"]) - to_decimal(wo["qty_rejected"]), wo["wo_no"])
            if wo["status"] == "draft":
                bom = self._get("mfg_boms", tid, wo["bom_id"], "BOM")
                for need in self._requirements(tid, cid, bom, planned, wo["planned_start"]):
                    add(needs, need["item_id"], wo["planned_start"], need["qty"], wo["wo_no"])
            for mat in materials[wo["id"]]:
                add(needs, mat["item_id"], wo["planned_start"], to_decimal(mat["qty_required"]) - to_decimal(mat["qty_issued"]), wo["wo_no"])
        for sc in self._rows("mfg_subcontract_orders", tid, company_id=cid, status="open", order_type="item"):
            add(supply, sc["item_id"], sc["due_date"], to_decimal(sc["qty"]) - to_decimal(sc["qty_received"]) - to_decimal(sc["qty_rejected"]), sc["sc_no"])
            for mat in self._rows("mfg_subcontract_materials", tid, sc_id=sc["id"]):
                add(needs, mat["item_id"], today, to_decimal(mat["qty_required"]) - to_decimal(mat["qty_sent"]), sc["sc_no"])
        purchase_orders = self.services["procurement"].list_pos(tid, cid)
        for po in purchase_orders:
            if po["status"] in ("approved", "pending_approval", "partial_received"):
                for line in po["lines"]:
                    if line["deliveries"]:
                        for call in line["deliveries"]:
                            add(supply, line["item_id"], call["due_date"], to_decimal(call["left"]), po["po_no"])
                    else:
                        add(supply, line["item_id"], po["expected_date"], to_decimal(line["qty"]) - to_decimal(line["received_qty"]), po["po_no"])
        self._add_requisitions(tid, cid, purchase_orders, lambda item, day, qty, src: add(supply, item, day, qty, src))
        return needs, supply

    def _add_requisitions(self, tid: str, cid: str, purchase_orders: List[Dict[str, Any]], add: Any) -> None:
        """Count our requisitions until they are bought.

        Purchase orders do not say which requisition they came from, so an order raised for the same item
        after the requisition is taken as filling it.
        """
        runs = {r["id"] for r in self._rows("mfg_mrp_runs", tid, company_id=cid)}
        bought: Dict[str, List[List[Any]]] = {}
        for po in sorted(purchase_orders, key=lambda p: p["created_at"]):
            for line in po["lines"]:
                bought.setdefault(line["item_id"], []).append([po["created_at"], to_decimal(line["qty"])])
        for row in self._rows("mfg_mrp_orders", tid, "converted_at", status="converted", converted_type="requisition"):
            if row["run_id"] not in runs:
                continue
            left = to_decimal(row["qty"])
            for entry in bought.get(row["item_id"], []):
                if entry[0] >= row["converted_at"]:
                    take = min(left, entry[1])
                    entry[1] -= take
                    left -= take
            add(row["item_id"], row["due_date"], left, "Requisition")

    def _net(self, tid: str, cid: str, item: Dict[str, Any], params: Dict[str, Any], demand: List[Demand], supply: List[Demand]) -> List[Dict[str, Any]]:
        """Walk through time and act whenever stock would drop below the safety level.

        Something already on order is asked for sooner before anything new is ordered.
        """
        level = to_decimal(self.inventory.get_stock_balance(tid, cid, item["id"])["on_hand"]) - to_decimal(params["safety_stock"])
        days = sorted({today_iso(), *(d for d, _, _ in demand)})
        incoming = sorted(supply)
        orders = []
        for day in days:
            while incoming and incoming[0][0] <= day:
                level += incoming.pop(0)[1]
            due = [d for d in demand if d[0] == day]
            level -= sum((d[1] for d in due), ZERO)
            while level < 0 and incoming:
                late = incoming.pop(0)
                level += late[1]
                orders.append({"expedite": True, "due_date": day, "qty": late[1], "pegging": [{"source": f"{late[2]}, due {dt.date.fromisoformat(late[0]):%d %b %Y}", "qty": float(late[1])}]})
            if level < 0:
                qty = round_qty(self._lot(params, -level))
                level += qty
                orders.append({"due_date": day, "qty": qty, "pegging": [{"source": s, "qty": float(q)} for _, q, s in due] or [{"source": "Safety stock", "qty": float(qty)}]})
        return orders

    # ── Master production schedule ─────────────────────────────────────────
    def generate_mps(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> List[Dict[str, Any]]:
        """Propose weekly quantities for finished goods we make. Firm weeks are kept and planned around."""
        end = add_days(monday(today_iso()), 7 * self._weeks(data.get("weeks", 8)) - 1)
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM mfg_mps WHERE tenant_id = ? AND company_id = ? AND status = 'planned'", (tid, cid))
            needs, supply = self._committed(tid, cid)
            for item_id, demand in self._independent_demand(tid, cid, end).items():
                item = self._item(tid, cid, item_id)
                params = self._params(tid, cid, item)
                if params["supply_type"] != "make":
                    continue
                firm = [(max(r["week_start"], today_iso()), to_decimal(r["qty"]), "MPS") for r in self._rows("mfg_mps", tid, company_id=cid, item_id=item_id, status="firm")]
                weekly: Dict[str, Decimal] = {}
                for order in self._net(tid, cid, item, params, demand + needs.get(item_id, []), supply.get(item_id, []) + firm):
                    if order.get("expedite") or order["due_date"] > end:
                        continue
                    week = monday(order["due_date"])
                    weekly[week] = weekly.get(week, ZERO) + order["qty"]
                for week, qty in weekly.items():
                    self._insert_mps(tid, cid, item_id, week, qty, "planned")
            self._log(tid, actor, "mps_generated", "mfg_mps", cid)
        return self.list_mps(tid, cid)

    def set_mps(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> List[Dict[str, Any]]:
        """Fix one week's quantity by hand. Zero clears it."""
        required(data, "item_id", "week")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            if not self._active_bom(tid, cid, item["id"]):
                raise ValueError(f"{item['sku']} has no active BOM")
            week = monday(iso_date(data["week"], "week"))
            if week < monday(today_iso()):
                raise ValueError("That week has passed")
            qty = round_qty(number(data.get("qty", 0), "qty"))
            self.db.execute(
                "DELETE FROM mfg_mps WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND week_start = ? AND status <> 'released'",
                (tid, cid, item["id"], week))
            if qty > 0:
                self._insert_mps(tid, cid, item["id"], week, qty, "firm")
            self._log(tid, actor, "mps_set", "inv_item", item["id"], {"week": week, "qty": str(qty)})
        return self.list_mps(tid, cid)

    def _insert_mps(self, tid: str, cid: str, item_id: str, week: str, qty: Decimal, status: str) -> None:
        self._insert("mfg_mps", {
            "id": new_id("mps"), "tenant_id": tid, "company_id": cid, "item_id": item_id, "week_start": week, "qty": qty,
            "status": status, "created_at": self.now(),
        })

    def list_mps(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label_items(tid, self._rows("mfg_mps", tid, "week_start, item_id", company_id=cid))

    # ── Material requirements planning ─────────────────────────────────────
    def run_mrp(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Work down the BOM levels, netting demand against stock and open orders at each one."""
        today = today_iso()
        end = add_days(monday(today), 7 * self._weeks(data.get("weeks", 8)) - 1)
        with self.db.transaction(tid):
            for old in self._rows("mfg_mrp_runs", tid, company_id=cid):
                self.db.execute(
                    "UPDATE mfg_mrp_orders SET status = 'dismissed' WHERE tenant_id = ? AND run_id = ? AND status = 'suggested'", (tid, old["id"]))
            run_id = new_id("mrp")
            self._insert("mfg_mrp_runs", {
                "id": run_id, "tenant_id": tid, "company_id": cid, "run_no": self.numbering.next_number(tid, cid, "MRP"),
                "horizon_end": end, "created_by": actor, "created_at": self.now(),
            })
            demand = self._independent_demand(tid, cid, end)
            needs, supply = self._committed(tid, cid)
            for item_id, rows in needs.items():
                demand.setdefault(item_id, []).extend(rows)
            schedule: Dict[str, List[Dict[str, Any]]] = {}
            for row in self._rows("mfg_mps", tid, "week_start", company_id=cid):
                if row["status"] != "released" and row["week_start"] <= end:
                    schedule.setdefault(row["item_id"], []).append(row)
            for row in self._rows("mfg_item_params", tid, company_id=cid):
                if to_decimal(row["safety_stock"]) > 0:
                    demand.setdefault(row["item_id"], [])

            levels = self._low_levels(tid, cid)
            pending = {*demand, *schedule}
            while pending:
                # Every parent of an item sits on a lower-numbered level, so its demand is complete here.
                item_id = min(pending, key=lambda i: (levels.get(i, 0), i))
                pending.remove(item_id)
                item = self._item(tid, cid, item_id)
                params = self._params(tid, cid, item)
                mps = [{"due_date": max(r["week_start"], today), "qty": to_decimal(r["qty"]), "mps_id": r["id"],
                        "pegging": [{"source": "Master schedule", "qty": float(r["qty"])}]} for r in schedule.get(item_id, [])]
                planned = [(o["due_date"], o["qty"], "MPS") for o in mps]
                for order in mps + self._net(tid, cid, item, params, demand.get(item_id, []), supply.get(item_id, []) + planned):
                    kind = "expedite" if order.get("expedite") else "make" if order.get("mps_id") else params["supply_type"]
                    ideal = order["due_date"] if kind == "expedite" else add_days(order["due_date"], -int(params["lead_time_days"]))
                    start = max(ideal, today)
                    self._insert("mfg_mrp_orders", {
                        "id": new_id("mro"), "tenant_id": tid, "run_id": run_id, "item_id": item_id, "supply_type": kind,
                        "qty": order["qty"], "start_date": start, "due_date": order["due_date"], "is_late": ideal < today,
                        "low_level": levels.get(item_id, 0), "pegging_json": json.dumps(order["pegging"]), "mps_id": order.get("mps_id"),
                    })
                    bom = self._active_bom(tid, cid, item_id, start) if kind in ("make", "subcontract") else None
                    for need in self._requirements(tid, cid, bom, order["qty"], start) if bom else []:
                        demand.setdefault(need["item_id"], []).append((start, need["qty"], item["sku"]))
                        pending.add(need["item_id"])
            self._log(tid, actor, "mrp_run", "mfg_mrp_run", run_id)
        return self.get_mrp(tid, cid)

    def _low_levels(self, tid: str, cid: str) -> Dict[str, int]:
        """How deep each item sits in the deepest BOM that uses it."""
        children: Dict[str, set] = {}
        for bom in self._rows("mfg_boms", tid, company_id=cid, status="active"):
            children.setdefault(bom["item_id"], set()).update(r["item_id"] for r in self._rows("mfg_bom_lines", tid, bom_id=bom["id"]))
        levels = {item_id: 0 for item_id in children}
        changed = True
        while changed:  # ends because BOMs cannot loop
            changed = False
            for parent, kids in children.items():
                for kid in kids:
                    if levels.get(kid, 0) <= levels[parent]:
                        levels[kid] = levels[parent] + 1
                        changed = True
        return levels

    def get_mrp(self, tid: str, cid: str) -> Dict[str, Any]:
        """The latest run."""
        runs = self._rows("mfg_mrp_runs", tid, "run_no DESC", company_id=cid)
        if not runs:
            return {"run": None, "orders": []}
        orders = self._label_items(tid, self._rows("mfg_mrp_orders", tid, "low_level, due_date, item_id", run_id=runs[0]["id"]))
        for order in orders:
            order["pegging"] = json.loads(order.pop("pegging_json"))
        return {"run": runs[0], "orders": orders}

    def convert_mrp_order(self, tid: str, cid: str, order_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Turn a suggestion into a work order, job work order, purchase order (with a vendor) or requisition."""
        with self.db.transaction(tid):
            order = self._get("mfg_mrp_orders", tid, order_id, "Suggestion")
            self._get("mfg_mrp_runs", tid, order["run_id"], "Suggestion", cid)
            if order["status"] != "suggested":
                raise ValueError(f"This suggestion is already {order['status']}")
            if order["supply_type"] == "expedite":
                raise ValueError("This is already on order. Ask for it sooner on the original order")
            item = self._item(tid, cid, order["item_id"])
            vendor_id = data.get("vendor_id") or self._params(tid, cid, item)["vendor_id"]
            if order["supply_type"] == "make":
                kind = "work_order"
                made = self.create_work_order(tid, cid, {
                    "item_id": item["id"], "qty": order["qty"], "planned_start": order["start_date"], "due_date": order["due_date"]}, actor)
                if order["mps_id"]:
                    self._update("mfg_mps", tid, order["mps_id"], {"status": "released", "wo_id": made["id"]})
            elif order["supply_type"] == "subcontract":
                kind = "subcontract_order"
                if not vendor_id:
                    raise ValueError("Choose a vendor for the job work")
                made = self.create_subcontract_order(tid, cid, {
                    "item_id": item["id"], "qty": order["qty"], "vendor_id": vendor_id, "rate": data.get("rate"), "due_date": order["due_date"]}, actor)
            else:
                line = {"item_id": item["id"], "sku": item["sku"], "description": item["name"], "qty": float(order["qty"]),
                        "unit_cost": float(item["standard_cost"]), "estimated_cost": float(item["standard_cost"]), "tax_rate": float(item["tax_rate"])}
                if vendor_id:
                    kind = "purchase_order"
                    self._vendor(tid, cid, vendor_id)
                    made = self.services["procurement"].create_po(tid, cid, vendor_id, [line], expected_date=order["due_date"], actor_id=actor)
                else:
                    kind = "requisition"
                    made = self.services["procurement"].create_requisition(tid, cid, [line], actor, "Production", "mrp")
            self._update("mfg_mrp_orders", tid, order_id, {
                "status": "converted", "converted_type": kind, "converted_id": made["id"], "converted_at": self.now()})
            self._log(tid, actor, "mrp_order_converted", "mfg_mrp_order", order_id, {"type": kind, "id": made["id"]})
        number_key = {"work_order": "wo_no", "subcontract_order": "sc_no", "purchase_order": "po_no", "requisition": "req_no"}[kind]
        return {"type": kind, "id": made["id"], "number": made[number_key]}

    # ── Capacity ───────────────────────────────────────────────────────────
    def capacity_plan(self, tid: str, cid: str, weeks: Any = 6, suggestions: bool = True) -> Dict[str, Any]:
        """Minutes needed against minutes available per work center and week.

        Counts open job cards, unreleased work orders and the latest MRP suggestions. Each operation
        is placed evenly between its order's start and due dates.
        """
        count = self._weeks(weeks)
        today, first = today_iso(), monday(today_iso())
        starts = [add_days(first, 7 * n) for n in range(count)]
        load: Dict[Tuple[str, str], Decimal] = {}

        def place(wc_id: Optional[str], position: int, total: int, start: str, due: str, minutes: Decimal) -> None:
            if not wc_id or minutes <= 0:
                return
            start, due = max(start, today), max(due, today)
            span = (dt.date.fromisoformat(due) - dt.date.fromisoformat(start)).days
            week = monday(add_days(start, max(span, 0) * position // max(total, 1)))
            load[(wc_id, week)] = load.get((wc_id, week), ZERO) + minutes

        def place_routing(routing_id: Optional[str], qty: Decimal, start: str, due: str) -> None:
            ops = self._ops(tid, routing_id)
            for i, op in enumerate(ops):
                place(op["work_center_id"], i, len(ops), start, due, to_decimal(op["setup_minutes"]) + to_decimal(op["run_minutes"]) * qty)

        works = self._rows("mfg_work_orders", tid, company_id=cid)
        cards_of = self._rows_by("mfg_job_cards", tid, "wo_id", [wo["id"] for wo in works if wo["status"] in ("released", "in_progress")], "seq")
        for wo in works:
            planned = to_decimal(wo["qty_planned"])
            if wo["status"] == "draft":
                place_routing(wo["routing_id"], planned, wo["planned_start"], wo["due_date"])
            elif wo["status"] in ("released", "in_progress"):
                cards = cards_of[wo["id"]]
                for i, card in enumerate(cards):
                    done = (to_decimal(card["qty_good"]) + to_decimal(card["qty_rejected"])) / planned
                    if card["status"] != "completed":
                        place(card["work_center_id"], i, len(cards), wo["planned_start"], wo["due_date"], to_decimal(card["std_minutes"]) * (1 - done))
        for order in self.get_mrp(tid, cid)["orders"] if suggestions else []:
            if order["status"] == "suggested" and order["supply_type"] == "make":
                bom = self._active_bom(tid, cid, order["item_id"], order["start_date"])
                place_routing(bom and bom["routing_id"], to_decimal(order["qty"]), order["start_date"], order["due_date"])

        holidays = {h["holiday_date"] for h in self.list_holidays(tid, cid)}
        centers = []
        for wc in self._rows("mfg_work_centers", tid, "code", company_id=cid):
            machines = [m for m in self._rows("mfg_machines", tid, work_center_id=wc["id"]) if m["status"] != "retired"]
            units = len(machines) or int(wc["stations"])
            shifts = self._work_center_shifts(tid, cid, wc["id"])
            cells = []
            for week in starts:
                minutes = 0
                for n in range(7):
                    day = add_days(week, n)
                    if day >= today and day not in holidays:
                        weekday = str(dt.date.fromisoformat(day).isoweekday())
                        minutes += sum(self.shift_minutes(s) for s in shifts if weekday in s["working_days"].split(","))
                available = Decimal(minutes) * units * to_decimal(wc["efficiency_pct"]) / 100
                needed = load.get((wc["id"], week), ZERO)
                cells.append({
                    "week_start": week, "needed_minutes": round(float(needed), 1), "available_minutes": round(float(available), 1),
                    "load_pct": round(float(needed / available * 100), 1) if available else None, "overloaded": needed > available,
                })
            centers.append({"work_center_id": wc["id"], "code": wc["code"], "name": wc["name"], "weeks": cells})
        return {"weeks": starts, "work_centers": centers}
