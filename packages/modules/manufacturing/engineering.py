from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.manufacturing.common import (
    ZERO, ManufacturingBase, choice, iso_date, new_id, number, positive, positive_qty, present, required,
    round_cost, round_money, round_qty, to_decimal, today_iso,
)

HUNDRED = Decimal("100")
COST_BUCKETS = ("material", "labour", "machine", "overhead", "subcontract")


class EngineeringMixin(ManufacturingBase):
    """Work centers, shifts, routings, multi-level BOMs and recipes, versions and change notes."""

    # ── Work centers, machines, shifts, holidays ───────────────────────────
    def create_work_center(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "code", "name")
        stations = int(positive(data.get("stations", 1), "stations"))
        if stations < 1:
            raise ValueError("stations must be at least 1")
        wc_id = new_id("mwc")
        with self.db.transaction(tid):
            self._unique_code("mfg_work_centers", tid, cid, data["code"])
            self._insert("mfg_work_centers", {
                "id": wc_id, "tenant_id": tid, "company_id": cid,
                "code": str(data["code"]).upper().strip(), "name": str(data["name"]).strip(),
                "center_type": choice(data.get("center_type", "machine"), "center_type", ("machine", "labour", "assembly")),
                "labour_rate": number(data.get("labour_rate", 0), "labour_rate"),
                "machine_rate": number(data.get("machine_rate", 0), "machine_rate"),
                "overhead_rate": number(data.get("overhead_rate", 0), "overhead_rate"),
                "stations": stations,
                "efficiency_pct": positive(data.get("efficiency_pct", 100), "efficiency_pct"),
                "created_at": self.now(),
            })
            for shift_id in data.get("shift_ids") or []:
                self._get("mfg_shifts", tid, shift_id, "Shift", cid)
                self._insert("mfg_work_center_shifts", {"tenant_id": tid, "work_center_id": wc_id, "shift_id": shift_id})
            self._log(tid, actor, "work_center_created", "mfg_work_center", wc_id, {"code": data["code"]})
        return present(self._get("mfg_work_centers", tid, wc_id, "Work center"))

    def list_work_centers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        out = []
        for wc in self._rows("mfg_work_centers", tid, "code", company_id=cid):
            shifts = self._work_center_shifts(tid, cid, wc["id"])
            out.append({
                **present(wc),
                "machines": self._rows("mfg_machines", tid, "code", work_center_id=wc["id"]),
                "shifts": shifts,
            })
        return out

    def create_machine(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "work_center_id", "code", "name")
        with self.db.transaction(tid):
            self._get("mfg_work_centers", tid, data["work_center_id"], "Work center", cid)
            self._unique_code("mfg_machines", tid, cid, data["code"])
            mid = new_id("mmc")
            self._insert("mfg_machines", {
                "id": mid, "tenant_id": tid, "company_id": cid, "work_center_id": data["work_center_id"],
                "code": str(data["code"]).upper().strip(), "name": str(data["name"]).strip(), "created_at": self.now(),
            })
            self._log(tid, actor, "machine_created", "mfg_machine", mid, {"code": data["code"]})
        return self._get("mfg_machines", tid, mid, "Machine")

    def create_shift(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "code", "name", "start_time", "end_time")
        days = sorted({int(number(d, "working_days")) for d in str(data.get("working_days", "1,2,3,4,5,6")).split(",")})
        if not days or days[0] < 1 or days[-1] > 7:
            raise ValueError("working_days must be ISO weekdays from 1 (Monday) to 7 (Sunday)")
        row = {
            "id": new_id("msh"), "tenant_id": tid, "company_id": cid,
            "code": str(data["code"]).upper().strip(), "name": str(data["name"]).strip(),
            "start_time": str(data["start_time"]), "end_time": str(data["end_time"]),
            "break_minutes": int(number(data.get("break_minutes", 0), "break_minutes")),
            "working_days": ",".join(map(str, days)), "created_at": self.now(),
        }
        if self.shift_minutes(row) <= 0:
            raise ValueError("The break is longer than the shift")
        with self.db.transaction(tid):
            self._unique_code("mfg_shifts", tid, cid, row["code"])
            self._insert("mfg_shifts", row)
            self._log(tid, actor, "shift_created", "mfg_shift", row["id"], {"code": row["code"]})
        return row

    def list_shifts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{**s, "net_minutes": self.shift_minutes(s)} for s in self._rows("mfg_shifts", tid, "code", company_id=cid)]

    @staticmethod
    def shift_minutes(shift: Dict[str, Any]) -> int:
        """Working minutes in a shift. A shift that ends at or before its start runs past midnight."""
        try:
            start, end = (dt.datetime.strptime(shift[k], "%H:%M") for k in ("start_time", "end_time"))
        except ValueError:
            raise ValueError("Shift times must look like 09:00") from None
        minutes = int((end - start).total_seconds() // 60)
        return (minutes if minutes > 0 else minutes + 1440) - int(shift["break_minutes"])

    def add_holiday(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "date", "name")
        day = iso_date(data["date"], "date")
        with self.db.transaction(tid):
            if self._rows("mfg_holidays", tid, company_id=cid, holiday_date=day):
                raise ValueError(f"{day} is already a holiday")
            row = {"id": new_id("mho"), "tenant_id": tid, "company_id": cid, "holiday_date": day, "name": str(data["name"]).strip()}
            self._insert("mfg_holidays", row)
        return row

    def list_holidays(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._rows("mfg_holidays", tid, "holiday_date", company_id=cid)

    def _work_center_shifts(self, tid: str, cid: str, wc_id: str) -> List[Dict[str, Any]]:
        ids = {r["shift_id"] for r in self._rows("mfg_work_center_shifts", tid, work_center_id=wc_id)}
        return [s for s in self._rows("mfg_shifts", tid, "code", company_id=cid) if s["id"] in ids]

    def _unique_code(self, table: str, tid: str, cid: str, code: Any) -> None:
        if self._rows(table, tid, company_id=cid, code=str(code).upper().strip()):
            raise ValueError(f"Code {str(code).upper().strip()} is already in use")

    # ── Routings ───────────────────────────────────────────────────────────
    def create_routing(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "code", "name", "operations")
        rid = new_id("mrt")
        with self.db.transaction(tid):
            self._unique_code("mfg_routings", tid, cid, data["code"])
            self._insert("mfg_routings", {
                "id": rid, "tenant_id": tid, "company_id": cid, "code": str(data["code"]).upper().strip(),
                "name": str(data["name"]).strip(), "created_at": self.now(),
            })
            seen = set()
            for idx, op in enumerate(data["operations"], start=1):
                required(op, "name")
                seq = int(positive(op.get("seq") or idx * 10, "seq"))
                if seq in seen:
                    raise ValueError(f"Operation {seq} appears twice")
                seen.add(seq)
                outside = bool(op.get("is_subcontract"))
                if not outside:
                    self._get("mfg_work_centers", tid, op.get("work_center_id"), "Work center", cid)
                self._insert("mfg_routing_ops", {
                    "id": new_id("mro"), "tenant_id": tid, "routing_id": rid, "seq": seq, "name": str(op["name"]).strip(),
                    "work_center_id": None if outside else op["work_center_id"],
                    "setup_minutes": number(op.get("setup_minutes", 0), "setup_minutes"),
                    "run_minutes": number(op.get("run_minutes", 0), "run_minutes"),
                    "is_subcontract": outside,
                    "subcontract_rate": number(op.get("subcontract_rate", 0), "subcontract_rate"),
                    "qc_required": bool(op.get("qc_required")),
                    "instructions": str(op.get("instructions") or ""),
                })
            self._log(tid, actor, "routing_created", "mfg_routing", rid, {"code": data["code"]})
        return self.get_routing(tid, cid, rid)

    def get_routing(self, tid: str, cid: str, routing_id: str) -> Dict[str, Any]:
        row = self._get("mfg_routings", tid, routing_id, "Routing", cid)
        return {**row, "operations": [present(o) for o in self._ops(tid, routing_id)]}

    def list_routings(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [self.get_routing(tid, cid, r["id"]) for r in self._rows("mfg_routings", tid, "code", company_id=cid)]

    def _ops(self, tid: str, routing_id: Optional[str]) -> List[Dict[str, Any]]:
        return self._rows("mfg_routing_ops", tid, "seq", routing_id=routing_id) if routing_id else []

    # ── Bills of material and recipes ──────────────────────────────────────
    def create_bom(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Create the first draft BOM of an item. Once a version is active, changes go through an ECN."""
        required(data, "item_id", "lines")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            if self._rows("mfg_boms", tid, company_id=cid, item_id=item["id"], status="active"):
                raise ValueError(f"{item['sku']} already has an active BOM. Raise an engineering change note to revise it")
            bom_id = self._insert_bom_header(tid, cid, item, data, actor)
            self._write_bom_body(tid, cid, bom_id, data)
            self._log(tid, actor, "bom_created", "mfg_bom", bom_id, {"item": item["sku"]})
        return self.get_bom(tid, cid, bom_id)

    def update_bom(self, tid: str, cid: str, bom_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Replace the contents of a draft BOM."""
        required(data, "lines")
        with self.db.transaction(tid):
            bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)
            if bom["status"] != "draft":
                raise ValueError("Only a draft BOM can be edited. Raise an engineering change note to revise an active one")
            for ecn in self._rows("mfg_ecns", tid, to_bom_id=bom_id):
                if ecn["status"] != "draft":
                    raise ValueError(f"This revision is locked because {ecn['ecn_no']} is {ecn['status']}")
            merged = {**bom, **{k: data[k] for k in ("bom_type", "is_phantom", "base_qty", "routing_id", "notes") if k in data}}
            self._update("mfg_boms", tid, bom_id, self._bom_header_values(tid, cid, merged))
            for table in ("mfg_bom_lines", "mfg_bom_outputs"):
                self.db.execute(f"DELETE FROM {table} WHERE tenant_id = ? AND bom_id = ?", (tid, bom_id))
            self._write_bom_body(tid, cid, bom_id, data)
            self._log(tid, actor, "bom_updated", "mfg_bom", bom_id)
        return self.get_bom(tid, cid, bom_id)

    def activate_bom(self, tid: str, cid: str, bom_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)
            if bom["status"] != "draft":
                raise ValueError(f"BOM is already {bom['status']}")
            if self._rows("mfg_boms", tid, company_id=cid, item_id=bom["item_id"], status="active"):
                raise ValueError("Another version is active. Use its engineering change note to switch over")
            self._assert_no_cycle(tid, cid, bom)
            self._update("mfg_boms", tid, bom_id, {"status": "active", "effective_from": today_iso()})
            self._log(tid, actor, "bom_activated", "mfg_bom", bom_id)
        return self.get_bom(tid, cid, bom_id)

    def list_boms(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label_items(tid, self._rows("mfg_boms", tid, "bom_no, version", company_id=cid))

    def get_bom(self, tid: str, cid: str, bom_id: str) -> Dict[str, Any]:
        bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)
        return {
            **self._label_items(tid, [bom])[0],
            "lines": self._label_items(tid, self._rows("mfg_bom_lines", tid, "line_no", bom_id=bom_id)),
            "outputs": self._label_items(tid, self._rows("mfg_bom_outputs", tid, bom_id=bom_id)),
        }

    def _insert_bom_header(self, tid: str, cid: str, item: Dict[str, Any], data: Dict[str, Any], actor: str) -> str:
        siblings = self._rows("mfg_boms", tid, "version", company_id=cid, item_id=item["id"])
        bom_id = new_id("bom")
        self._insert("mfg_boms", {
            "id": bom_id, "tenant_id": tid, "company_id": cid, "item_id": item["id"],
            "bom_no": siblings[0]["bom_no"] if siblings else self.numbering.next_number(tid, cid, "BOM"),
            "version": int(siblings[-1]["version"]) + 1 if siblings else 1,
            **self._bom_header_values(tid, cid, data), "created_by": actor, "created_at": self.now(),
        })
        return bom_id

    def _bom_header_values(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        routing_id = data.get("routing_id") or None
        if routing_id:
            self._get("mfg_routings", tid, routing_id, "Routing", cid)
        if data.get("is_phantom") and routing_id:
            raise ValueError("A phantom BOM is never built on its own, so it cannot have a routing")
        return {
            "bom_type": choice(data.get("bom_type", "discrete"), "bom_type", ("discrete", "recipe")),
            "is_phantom": bool(data.get("is_phantom")),
            "base_qty": positive_qty(data.get("base_qty", 1), "base_qty"),
            "routing_id": routing_id,
            "notes": str(data.get("notes") or ""),
        }

    def _write_bom_body(self, tid: str, cid: str, bom_id: str, data: Dict[str, Any]) -> None:
        bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)
        recipe = bom["bom_type"] == "recipe"
        op_seqs = {int(o["seq"]) for o in self._ops(tid, bom["routing_id"])}
        pct_total = ZERO
        for idx, line in enumerate(data["lines"], start=1):
            required(line, "item_id")
            item = self._item(tid, cid, line["item_id"])
            if item["id"] == bom["item_id"]:
                raise ValueError("An item cannot be a component of itself")
            uom = str(line.get("uom") or item["uom"]).upper()
            pct = None
            if recipe and line.get("formula_pct") not in (None, ""):
                pct = positive(line["formula_pct"], "formula_pct")
                pct_total += pct
                entered = to_decimal(bom["base_qty"]) * pct / HUNDRED
            else:
                entered = positive(line.get("qty"), f"Quantity of {item['sku']}")
            stock_qty = entered if uom == item["uom"] else to_decimal(self.inventory.convert_uom(tid, float(entered), uom, item["uom"]))
            method = choice(line.get("issue_method", "manual"), "issue_method", ("manual", "backflush"))
            if method == "backflush" and (item["track_batch"] or item["track_serial"]):
                raise ValueError(f"{item['sku']} is batch or serial-tracked, so it must be issued manually")
            seq = line.get("operation_seq") or None
            if seq is not None and int(seq) not in op_seqs:
                raise ValueError(f"Operation {seq} is not in the BOM's routing")
            self._insert("mfg_bom_lines", {
                "id": new_id("bml"), "tenant_id": tid, "bom_id": bom_id, "line_no": idx, "item_id": item["id"],
                "qty": positive_qty(stock_qty, f"Quantity of {item['sku']}"), "entered_qty": entered, "entered_uom": uom,
                "formula_pct": pct, "scrap_pct": number(line.get("scrap_pct", 0), "scrap_pct"),
                "issue_method": method, "operation_seq": int(seq) if seq else None,
            })
        if pct_total and pct_total != HUNDRED:
            raise ValueError(f"Recipe percentages add up to {pct_total.normalize():f}, not 100")

        outputs = data.get("outputs") or []
        if outputs and bom["is_phantom"]:
            raise ValueError("A phantom BOM cannot have co-products or by-products")
        share_total = ZERO
        for out in outputs:
            item = self._item(tid, cid, out.get("item_id"))
            if item["id"] == bom["item_id"]:
                raise ValueError("The main product cannot also be listed as an extra output")
            kind = choice(out.get("output_type"), "output_type", ("co_product", "by_product", "scrap"))
            share = number(out.get("cost_share_pct", 0), "cost_share_pct") if kind == "co_product" else ZERO
            share_total += share
            self._insert("mfg_bom_outputs", {
                "id": new_id("bmo"), "tenant_id": tid, "bom_id": bom_id, "item_id": item["id"], "output_type": kind,
                "qty": positive_qty(out.get("qty"), f"Quantity of {item['sku']}"), "cost_share_pct": share,
                "unit_value": ZERO if kind == "co_product" else number(out.get("unit_value", 0), "unit_value"),
            })
        if share_total >= HUNDRED:
            raise ValueError("Co-products cannot take 100% or more of the cost")
        self._assert_no_cycle(tid, cid, bom)

    def _active_bom(self, tid: str, cid: str, item_id: str, on_date: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """The version in force on a date. Two versions can be active while a change waits for its date."""
        day = on_date or today_iso()
        for bom in self._rows("mfg_boms", tid, "version DESC", company_id=cid, item_id=item_id, status="active"):
            if (bom["effective_from"] or "") <= day and (not bom["effective_to"] or day < bom["effective_to"]):
                return bom
        return None

    def _assert_no_cycle(self, tid: str, cid: str, bom: Dict[str, Any]) -> None:
        """Every active version counts, so a change that takes effect later cannot create a loop either."""
        done = set()

        def visit(bom_id: str) -> None:
            for line in self._rows("mfg_bom_lines", tid, bom_id=bom_id):
                if line["item_id"] == bom["item_id"]:
                    raise ValueError("This BOM loops: one of its components is made from this same item")
                if line["item_id"] not in done:
                    done.add(line["item_id"])
                    for child in self._rows("mfg_boms", tid, company_id=cid, item_id=line["item_id"], status="active"):
                        visit(child["id"])

        visit(bom["id"])

    # ── Explosion ──────────────────────────────────────────────────────────
    @staticmethod
    def _line_need(bom: Dict[str, Any], line: Dict[str, Any], qty: Decimal) -> Decimal:
        per_unit = to_decimal(line["qty"]) / to_decimal(bom["base_qty"])
        return qty * per_unit * (1 + to_decimal(line["scrap_pct"]) / HUNDRED)

    def explode_bom(self, tid: str, cid: str, bom_id: str, qty: Any = 1) -> Dict[str, Any]:
        """Full multi-level tree, for display."""
        bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)

        def children(parent: Dict[str, Any], parent_qty: Decimal, level: int) -> List[Dict[str, Any]]:
            nodes = []
            for line in self._rows("mfg_bom_lines", tid, "line_no", bom_id=parent["id"]):
                need = self._line_need(parent, line, parent_qty)
                sub = self._active_bom(tid, cid, line["item_id"])
                nodes.append({
                    **self._label_items(tid, [{"item_id": line["item_id"]}])[0],
                    "level": level, "qty": float(round_qty(need)), "issue_method": line["issue_method"],
                    "is_phantom": bool(sub and sub["is_phantom"]),
                    "children": children(sub, need, level + 1) if sub else [],
                })
            return nodes

        total = positive(qty, "qty")
        return {**self._label_items(tid, [bom])[0], "qty": float(total), "children": children(bom, total, 1)}

    def _requirements(self, tid: str, cid: str, bom: Dict[str, Any], qty: Decimal, on_date: Optional[str] = None) -> List[Dict[str, Any]]:
        """Components to issue for a quantity: one level down, passing straight through phantoms."""
        totals: Dict[Tuple[str, str, Optional[int]], Decimal] = {}

        def add(parent: Dict[str, Any], parent_qty: Decimal, inherited_seq: Optional[int]) -> None:
            for line in self._rows("mfg_bom_lines", tid, "line_no", bom_id=parent["id"]):
                need = self._line_need(parent, line, parent_qty)
                seq = inherited_seq or line["operation_seq"]
                sub = self._active_bom(tid, cid, line["item_id"], on_date)
                if sub and sub["is_phantom"]:
                    add(sub, need, seq)
                else:
                    key = (line["item_id"], line["issue_method"], seq)
                    totals[key] = totals.get(key, ZERO) + need

        add(bom, qty, None)
        return [
            {"item_id": item_id, "issue_method": method, "operation_seq": seq, "qty": max(round_qty(need), Decimal("0.0001"))}
            for (item_id, method, seq), need in totals.items()
        ]

    # ── Standard cost ──────────────────────────────────────────────────────
    def _standard_unit_cost(self, tid: str, cid: str, item_id: str, on_date: Optional[str] = None) -> Decimal:
        """The item's standard cost; else its rolled-up BOM cost; else what stock cost on average."""
        item = self._item(tid, cid, item_id)
        if to_decimal(item["standard_cost"]) > 0:
            return to_decimal(item["standard_cost"])
        bom = self._active_bom(tid, cid, item_id, on_date)
        if bom:
            return self._bom_cost(tid, cid, bom, to_decimal(bom["base_qty"]), on_date)["unit_cost"]
        return to_decimal(self.inventory.get_stock_balance(tid, cid, item_id)["avg_unit_cost"])

    def _bom_cost(self, tid: str, cid: str, bom: Dict[str, Any], qty: Decimal, on_date: Optional[str] = None,
                  routing_id: Optional[str] = None) -> Dict[str, Any]:
        """Standard cost of making a quantity, split by bucket and shared out over the outputs."""
        buckets = {b: ZERO for b in COST_BUCKETS}
        for need in self._requirements(tid, cid, bom, qty, on_date):
            buckets["material"] += need["qty"] * self._standard_unit_cost(tid, cid, need["item_id"], on_date)
        for op in self._ops(tid, routing_id or bom["routing_id"]):
            if op["is_subcontract"]:
                buckets["subcontract"] += to_decimal(op["subcontract_rate"]) * qty
                continue
            hours = (to_decimal(op["setup_minutes"]) + to_decimal(op["run_minutes"]) * qty) / 60
            for bucket, amount in self._conversion_cost(tid, op["work_center_id"], hours).items():
                buckets[bucket] += amount
        total = sum(buckets.values(), ZERO)

        scale = qty / to_decimal(bom["base_qty"])
        rows = self._rows("mfg_bom_outputs", tid, bom_id=bom["id"])
        recovery = sum((to_decimal(o["qty"]) * scale * to_decimal(o["unit_value"]) for o in rows), ZERO)
        if recovery > total:
            raise ValueError("By-products and scrap are valued at more than the whole batch costs")
        net = total - recovery
        outputs = []
        shared = ZERO
        for out in rows:
            out_qty = round_qty(to_decimal(out["qty"]) * scale)
            unit_value = to_decimal(out["unit_value"])
            if out["output_type"] == "co_product" and out_qty > 0:
                share = net * to_decimal(out["cost_share_pct"]) / HUNDRED
                shared += share
                unit_value = share / out_qty
            outputs.append({"item_id": out["item_id"], "output_type": out["output_type"], "qty": out_qty, "unit_value": round_cost(unit_value)})
        return {**buckets, "total": total, "recovery": recovery, "outputs": outputs, "unit_cost": round_cost((net - shared) / qty)}

    def _conversion_cost(self, tid: str, work_center_id: str, hours: Decimal) -> Dict[str, Decimal]:
        wc = self._get("mfg_work_centers", tid, work_center_id, "Work center")
        return {b: to_decimal(wc[f"{b}_rate"]) * hours for b in ("labour", "machine", "overhead")}

    def cost_rollup(self, tid: str, cid: str, bom_id: str, qty: Any = None) -> Dict[str, Any]:
        bom = self._get("mfg_boms", tid, bom_id, "BOM", cid)
        lot = positive_qty(qty if qty not in (None, "") else bom["base_qty"], "qty")
        cost = self._bom_cost(tid, cid, bom, lot)
        return {
            "bom_id": bom_id, "qty": float(lot),
            **{k: float(round_money(cost[k])) for k in (*COST_BUCKETS, "total", "recovery")}, "unit_cost": float(cost["unit_cost"]),
            "outputs": self._label_items(tid, [{**o, "qty": float(o["qty"]), "unit_value": float(o["unit_value"])} for o in cost["outputs"]]),
        }

    # ── Engineering change notes ───────────────────────────────────────────
    def create_ecn(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Open a change on the active BOM. This copies it into a new draft version to edit."""
        required(data, "bom_id", "title")
        with self.db.transaction(tid):
            source = self._get("mfg_boms", tid, data["bom_id"], "BOM", cid)
            if source["status"] != "active":
                raise ValueError("A change note starts from an active BOM")
            for ecn in self._rows("mfg_ecns", tid, company_id=cid, item_id=source["item_id"]):
                if ecn["status"] in ("draft", "submitted", "approved"):
                    raise ValueError(f"{ecn['ecn_no']} is still open for this item")
            if source["effective_to"]:
                raise ValueError("A newer version is already scheduled for this item")
            new_bom = self._insert_bom_header(tid, cid, self._item(tid, cid, source["item_id"]), source, actor)
            for table, prefix in (("mfg_bom_lines", "bml"), ("mfg_bom_outputs", "bmo")):
                for row in self._rows(table, tid, bom_id=source["id"]):
                    self._insert(table, {**row, "id": new_id(prefix), "bom_id": new_bom})
            ecn_id, now = new_id("ecn"), self.now()
            self._insert("mfg_ecns", {
                "id": ecn_id, "tenant_id": tid, "company_id": cid, "ecn_no": self.numbering.next_number(tid, cid, "ECN"),
                "title": str(data["title"]).strip(), "reason": str(data.get("reason") or ""), "item_id": source["item_id"],
                "from_bom_id": source["id"], "to_bom_id": new_bom, "requested_by": actor, "created_at": now, "updated_at": now,
            })
            self._log(tid, actor, "ecn_created", "mfg_ecn", ecn_id, {"title": data["title"]})
        return self.get_ecn(tid, cid, ecn_id)

    def get_ecn(self, tid: str, cid: str, ecn_id: str) -> Dict[str, Any]:
        ecn = self._get("mfg_ecns", tid, ecn_id, "Change note", cid)
        old, new = self.get_bom(tid, cid, ecn["from_bom_id"]), self.get_bom(tid, cid, ecn["to_bom_id"])

        def totals(bom: Dict[str, Any]) -> Dict[str, Tuple[str, float]]:
            found: Dict[str, Tuple[str, float]] = {}
            for line in bom["lines"]:
                before = found.get(line["item_id"], ("", 0.0))[1]
                found[line["item_id"]] = (line["sku"], round(before + line["qty"] / bom["base_qty"], 6))
            return found

        was, now = totals(old), totals(new)
        changes = [
            {"sku": (now.get(i) or was[i])[0], "old_qty": was.get(i, ("", 0.0))[1], "new_qty": now.get(i, ("", 0.0))[1]}
            for i in sorted({*was, *now}) if was.get(i) != now.get(i)
        ]
        return {**self._label_items(tid, [ecn])[0], "from_version": old["version"], "to_version": new["version"], "changes": changes}

    def list_ecns(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label_items(tid, self._rows("mfg_ecns", tid, "created_at DESC", company_id=cid))

    def submit_ecn(self, tid: str, cid: str, ecn_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            ecn = self._ecn_in(tid, cid, ecn_id, "draft")
            request = self.approvals.request_approval(tid, "mfg_ecn", ecn_id, actor, summary=f"{ecn['ecn_no']}: {ecn['title']}")
            self._update("mfg_ecns", tid, ecn_id, {"status": "submitted", "approval_request_id": request["id"], "updated_at": self.now()})
        return self.get_ecn(tid, cid, ecn_id)

    def decide_ecn(self, tid: str, cid: str, ecn_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Approve or reject. The approval engine refuses the person who submitted it."""
        with self.db.transaction(tid):
            ecn = self._ecn_in(tid, cid, ecn_id, "submitted")
            result = self.approvals.decide(tid, ecn["approval_request_id"], actor, str(data.get("decision", "")), str(data.get("comment") or ""))
            self._apply_ecn_decision(tid, ecn_id, result["status"])
        return self.get_ecn(tid, cid, ecn_id)

    def on_approval_decided(self, envelope: Dict[str, Any]) -> None:
        """Keeps change notes in step when they are decided on the central approvals screen."""
        request = envelope["payload"]
        if request.get("entity_type") == "mfg_ecn":
            self._apply_ecn_decision(envelope["tenant_id"], request["entity_id"], request["status"])

    def _apply_ecn_decision(self, tid: str, ecn_id: str, status: str) -> None:
        if status in ("approved", "rejected") and self._get("mfg_ecns", tid, ecn_id, "Change note")["status"] == "submitted":
            self._update("mfg_ecns", tid, ecn_id, {"status": status, "updated_at": self.now()})

    def implement_ecn(self, tid: str, cid: str, ecn_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Switch over on the effective date. Released work orders keep the version they started with."""
        day = iso_date(data.get("effective_date") or today_iso(), "effective_date")
        if day < today_iso():
            raise ValueError("effective_date cannot be in the past")
        with self.db.transaction(tid):
            ecn = self._ecn_in(tid, cid, ecn_id, "approved")
            self._assert_no_cycle(tid, cid, self._get("mfg_boms", tid, ecn["to_bom_id"], "BOM"))
            retired = "obsolete" if day <= today_iso() else "active"
            self._update("mfg_boms", tid, ecn["from_bom_id"], {"effective_to": day, "status": retired})
            self._update("mfg_boms", tid, ecn["to_bom_id"], {"effective_from": day, "status": "active"})
            self._update("mfg_ecns", tid, ecn_id, {"status": "implemented", "effective_date": day, "updated_at": self.now()})
            self._log(tid, actor, "ecn_implemented", "mfg_ecn", ecn_id, {"effective_date": day})
        return self.get_ecn(tid, cid, ecn_id)

    def _ecn_in(self, tid: str, cid: str, ecn_id: str, status: str) -> Dict[str, Any]:
        ecn = self._get("mfg_ecns", tid, ecn_id, "Change note", cid)
        if ecn["status"] != status:
            raise ValueError(f"{ecn['ecn_no']} is {ecn['status']}, not {status}")
        return ecn
