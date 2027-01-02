from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.manufacturing.common import (
    ACC_ABSORBED, ACC_INVENTORY, ACC_VARIANCE, ACC_WIP, ZERO, ManufacturingBase, choice, iso_date, new_id, number,
    positive, positive_qty, present, required, round_money, round_qty, to_decimal, today_iso,
)
from packages.modules.manufacturing.engineering import COST_BUCKETS

OPEN_STATUSES = ("released", "in_progress")
# Asks the quality module to inspect a finished operation. It answers with QMS_INSPECTION_PASSED or
# QMS_INSPECTION_FAILED carrying ref_type="mfg_job_card" and ref_id=<job card id>.
JOB_CARD_QC_REQUESTED = "mfg.job_card.qc_requested"


class ProductionMixin(ManufacturingBase):
    """Work orders, material issue and backflush, job cards, downtime, WIP and production costing.

    Costs flow through Work in Progress: issues and booked time debit it, receipts credit it at
    standard cost, and closing the order moves whatever is left to Manufacturing Variance.
    """

    # ── Work orders ────────────────────────────────────────────────────────
    def create_work_order(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "item_id", "qty")
        start = iso_date(data.get("planned_start") or today_iso(), "planned_start")
        due = iso_date(data.get("due_date") or start, "due_date")
        if due < start:
            raise ValueError("due_date is before planned_start")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            if data.get("bom_id"):
                bom = self._get("mfg_boms", tid, data["bom_id"], "BOM", cid)
                if bom["item_id"] != item["id"] or bom["status"] != "active":
                    raise ValueError(f"That is not an active BOM for {item['sku']}")
            else:
                bom = self._active_bom(tid, cid, item["id"], start)
                if not bom:
                    raise ValueError(f"{item['sku']} has no active BOM on {start}")
            if bom["is_phantom"]:
                raise ValueError(f"{item['sku']} is a phantom assembly, so it is built inside its parent")
            routing_id = data.get("routing_id") or bom["routing_id"]
            if routing_id:
                self._get("mfg_routings", tid, routing_id, "Routing", cid)
            priority = int(number(data.get("priority", 5), "priority"))
            if not 1 <= priority <= 9:
                raise ValueError("priority must be from 1 (most urgent) to 9")
            wo_id = new_id("mwo")
            self._insert("mfg_work_orders", {
                "id": wo_id, "tenant_id": tid, "company_id": cid, "wo_no": self.numbering.next_number(tid, cid, "WO"),
                "item_id": item["id"], "bom_id": bom["id"], "routing_id": routing_id,
                "qty_planned": positive_qty(data["qty"], "qty"), "priority": priority,
                "source_warehouse_id": self._warehouse(tid, cid, data.get("source_warehouse_id")),
                "fg_warehouse_id": self._warehouse(tid, cid, data.get("fg_warehouse_id")),
                "planned_start": start, "due_date": due, "batch_no": data.get("batch_no") or None,
                "sales_order_id": data.get("sales_order_id") or None, "cost_center_id": data.get("cost_center_id") or None,
                "notes": str(data.get("notes") or ""), "created_by": actor, "created_at": self.now(),
            })
            self._log(tid, actor, "work_order_created", "mfg_work_order", wo_id, {"item": item["sku"], "qty": str(data["qty"])})
        return self.get_work_order(tid, cid, wo_id)

    def list_work_orders(self, tid: str, cid: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"company_id": cid, **({"status": status} if status else {})}
        return self._label_items(tid, self._rows("mfg_work_orders", tid, "created_at DESC, wo_no DESC", **where))

    def get_work_order(self, tid: str, cid: str, wo_id: str) -> Dict[str, Any]:
        wo = self._get("mfg_work_orders", tid, wo_id, "Work order", cid)
        if wo["status"] == "draft":
            bom = self._get("mfg_boms", tid, wo["bom_id"], "BOM")
            materials = [
                {**need, "qty_required": need["qty"], "qty_issued": ZERO}
                for need in self._requirements(tid, cid, bom, to_decimal(wo["qty_planned"]), wo["planned_start"])
            ]
        else:
            materials = self._rows("mfg_wo_materials", tid, "operation_seq, id", wo_id=wo_id)
        lines = self._label_items(tid, materials)
        for line in lines:
            line.update({k: float(v) for k, v in line.items() if isinstance(v, Decimal)})
            balance = self.inventory.get_stock_balance(tid, cid, line["item_id"], wo["source_warehouse_id"])
            line["on_hand"] = balance["on_hand"]
            line["shortage"] = max(0.0, round(line["qty_required"] - line["qty_issued"] - balance["on_hand"], 4))
        return {
            **self._label_items(tid, [wo])[0],
            "materials": lines,
            "outputs": self._label_items(tid, self._rows("mfg_wo_outputs", tid, wo_id=wo_id)),
            "job_cards": [present(j) for j in self._rows("mfg_job_cards", tid, "seq", wo_id=wo_id)],
            "stock_txns": self._label_items(tid, self._rows("mfg_stock_txns", tid, "created_at, id", wo_id=wo_id)),
        }

    def release_work_order(self, tid: str, cid: str, wo_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Freeze materials, operations and standard cost, reserve stock and print the job cards."""
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, "draft")
            bom = self._get("mfg_boms", tid, wo["bom_id"], "BOM")
            qty = to_decimal(wo["qty_planned"])
            cost = self._bom_cost(tid, cid, bom, qty, wo["planned_start"], wo["routing_id"])
            short = []
            for need in self._requirements(tid, cid, bom, qty, wo["planned_start"]):
                item = self._item(tid, cid, need["item_id"])
                tracked = item["track_batch"] or item["track_serial"]
                mat_id = new_id("mwm")
                self._insert("mfg_wo_materials", {
                    "id": mat_id, "tenant_id": tid, "wo_id": wo_id, "item_id": item["id"],
                    "operation_seq": need["operation_seq"], "issue_method": "manual" if tracked else need["issue_method"],
                    "qty_required": need["qty"], "std_unit_cost": self._standard_unit_cost(tid, cid, item["id"], wo["planned_start"]),
                })
                missing = self._reserve(tid, cid, wo, mat_id, item["id"], need["qty"], actor)
                if missing > 0:
                    short.append(f"{item['sku']} (short by {missing.normalize():f})")
            if short and not data.get("allow_shortage"):
                raise ValueError("Not enough free stock: " + ", ".join(short))
            for out in cost["outputs"]:
                self._insert("mfg_wo_outputs", {
                    "id": new_id("mwp"), "tenant_id": tid, "wo_id": wo_id, "item_id": out["item_id"],
                    "output_type": out["output_type"], "qty_planned": out["qty"], "unit_value": out["unit_value"],
                })
            for op in self._ops(tid, wo["routing_id"]):
                self._insert("mfg_job_cards", {
                    "id": new_id("mjc"), "tenant_id": tid, "company_id": cid, "jc_no": f"{wo['wo_no']}-{op['seq']}",
                    "wo_id": wo_id, "seq": op["seq"], "name": op["name"], "work_center_id": op["work_center_id"],
                    "std_minutes": to_decimal(op["setup_minutes"]) + to_decimal(op["run_minutes"]) * qty,
                    "run_minutes": op["run_minutes"], "is_subcontract": op["is_subcontract"],
                    "subcontract_rate": op["subcontract_rate"], "qc_status": "pending" if op["qc_required"] else "not_required",
                    "instructions": op["instructions"], "created_at": self.now(),
                })
            self._update("mfg_work_orders", tid, wo_id, {
                "status": "released", "std_unit_cost": cost["unit_cost"], **{f"std_{b}": round_money(cost[b]) for b in COST_BUCKETS},
            })
            self._log(tid, actor, "work_order_released", "mfg_work_order", wo_id, {"shortages": short})
        return self.get_work_order(tid, cid, wo_id)

    def cancel_work_order(self, tid: str, cid: str, wo_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, "draft", *OPEN_STATUSES)
            started = any(to_decimal(wo[f"act_{b}"]) for b in COST_BUCKETS) or to_decimal(wo["qty_received"]) or any(
                j["status"] in ("running", "paused") or to_decimal(j["qty_good"]) or to_decimal(j["qty_rejected"])
                for j in self._rows("mfg_job_cards", tid, wo_id=wo_id)
            ) or any(to_decimal(m["qty_issued"]) for m in self._rows("mfg_wo_materials", tid, wo_id=wo_id))
            if started:
                raise ValueError("Work has already been booked on this order. Return the materials, or complete and close it instead")
            self._release_reservations(tid, wo_id, actor)
            self.db.execute("UPDATE mfg_job_cards SET status = 'cancelled' WHERE tenant_id = ? AND wo_id = ?", (tid, wo_id))
            self._update("mfg_work_orders", tid, wo_id, {"status": "cancelled"})
            self._log(tid, actor, "work_order_cancelled", "mfg_work_order", wo_id)
        return self.get_work_order(tid, cid, wo_id)

    def complete_work_order(self, tid: str, cid: str, wo_id: str, actor: str) -> Dict[str, Any]:
        """Finish an order, including one that ends below its planned quantity."""
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, *OPEN_STATUSES)
            if any(j["status"] == "running" for j in self._rows("mfg_job_cards", tid, wo_id=wo_id)):
                raise ValueError("An operation is still running. Pause or complete it first")
            if self._waiting_to_receive(tid, wo) > 0:
                raise ValueError("Finished goods are waiting to be received into stock")
            self._finish(tid, cid, wo_id, actor)
        return self.get_work_order(tid, cid, wo_id)

    def close_work_order(self, tid: str, cid: str, wo_id: str, actor: str) -> Dict[str, Any]:
        """Final costing: empty WIP into Manufacturing Variance. Nothing can be booked afterwards."""
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, "completed")
            for sc in self._rows("mfg_subcontract_orders", tid, status="open"):
                if sc["job_card_id"] and self._get("mfg_job_cards", tid, sc["job_card_id"], "Job card")["wo_id"] == wo_id:
                    raise ValueError(f"Job work order {sc['sc_no']} is still open")
            left = to_decimal(wo["wip_value"])
            self._journal(tid, cid, [(ACC_VARIANCE, left), (ACC_WIP, -left)], f"Variance on {wo['wo_no']}",
                          ("mfg_work_order", wo_id), actor, wo["cost_center_id"])
            self._update("mfg_work_orders", tid, wo_id, {"status": "closed", "variance_posted": left, "wip_value": ZERO})
            self._log(tid, actor, "work_order_closed", "mfg_work_order", wo_id, {"variance": str(left)})
        return self.get_work_order(tid, cid, wo_id)

    def _wo(self, tid: str, cid: str, wo_id: str, *statuses: str) -> Dict[str, Any]:
        wo = self._get("mfg_work_orders", tid, wo_id, "Work order", cid)
        if statuses and wo["status"] not in statuses:
            raise ValueError(f"{wo['wo_no']} is {wo['status'].replace('_', ' ')}, so this is not possible")
        return wo

    def _finish(self, tid: str, cid: str, wo_id: str, actor: str) -> None:
        self._release_reservations(tid, wo_id, actor)
        self.db.execute(
            "UPDATE mfg_job_cards SET status = 'completed', completed_at = ? WHERE tenant_id = ? AND wo_id = ? AND status <> 'completed'",
            (self.now(), tid, wo_id),
        )
        self._update("mfg_work_orders", tid, wo_id, {"status": "completed", "actual_end": self.now()})
        wo = self._get("mfg_work_orders", tid, wo_id, "Work order")
        self._log(tid, actor, "work_order_completed", "mfg_work_order", wo_id, {"received": wo["qty_received"]})
        self.events.publish(events_schema.MFG_WORK_ORDER_COMPLETED, self._label_items(tid, [wo])[0], tenant_id=tid)

    def _mark_started(self, tid: str, wo: Dict[str, Any]) -> None:
        if wo["status"] == "released":
            self._update("mfg_work_orders", tid, wo["id"], {"status": "in_progress", "actual_start": self.now()})

    def _charge(self, tid: str, wo_id: str, amounts: Dict[str, Decimal]) -> None:
        """Add actual cost to the order. Negative amounts take it back out."""
        wo = self._get("mfg_work_orders", tid, wo_id, "Work order")
        values = {f"act_{b}": to_decimal(wo[f"act_{b}"]) + a for b, a in amounts.items()}
        values["wip_value"] = to_decimal(wo["wip_value"]) + sum(amounts.values(), ZERO)
        self._update("mfg_work_orders", tid, wo_id, values)

    # ── Materials ──────────────────────────────────────────────────────────
    def _reserve(self, tid: str, cid: str, wo: Dict[str, Any], mat_id: str, item_id: str, need: Decimal, actor: str) -> Decimal:
        """Reserve what is free, and return what is missing."""
        free = to_decimal(self.inventory.get_stock_balance(tid, cid, item_id, wo["source_warehouse_id"])["available"])
        take = min(need, max(free, ZERO))
        reservation = None
        if take > 0:
            reservation = self.inventory.reserve_stock(
                tid, cid, item_id, wo["source_warehouse_id"], float(take), "mfg_work_order", wo["id"], actor)["id"]
        self._update("mfg_wo_materials", tid, mat_id, {"reservation_id": reservation})
        return need - take

    def _release_reservations(self, tid: str, wo_id: str, actor: str) -> None:
        for mat in self._rows("mfg_wo_materials", tid, wo_id=wo_id):
            if mat["reservation_id"]:
                self.inventory.release_reservation(tid, mat["reservation_id"], actor)
                self._update("mfg_wo_materials", tid, mat["id"], {"reservation_id": None})

    def issue_materials(self, tid: str, cid: str, wo_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Issue the given lines, or everything still outstanding on manually issued lines.

        A completed order still accepts issues until it is closed, so a forgotten one can be put right.
        """
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, *OPEN_STATUSES, "completed")
            lines = data.get("lines")
            if not lines:
                lines = [
                    {"material_id": m["id"], "qty": to_decimal(m["qty_required"]) - to_decimal(m["qty_issued"])}
                    for m in self._rows("mfg_wo_materials", tid, wo_id=wo_id)
                    if m["issue_method"] == "manual" and to_decimal(m["qty_required"]) > to_decimal(m["qty_issued"])
                ]
                if not lines:
                    raise ValueError("Everything has already been issued")
            for line in lines:
                mat = self._material(tid, wo_id, line.get("material_id"))
                qty = positive_qty(line.get("qty"), "qty")
                left = to_decimal(mat["qty_required"]) - to_decimal(mat["qty_issued"])
                if qty > left and not data.get("allow_excess"):
                    raise ValueError(f"Only {max(left, ZERO).normalize():f} left to issue. Tick 'allow excess' to issue more")
                self._issue(tid, cid, wo, mat, qty, "issue", actor, line.get("batch_no"), line.get("serial_nos"))
        return self.get_work_order(tid, cid, wo_id)

    def return_material(self, tid: str, cid: str, wo_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Bring unused material back at the average cost it was issued at."""
        required(data, "material_id", "qty")
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, *OPEN_STATUSES, "completed")
            mat = self._material(tid, wo_id, data["material_id"])
            qty, issued = positive_qty(data["qty"], "qty"), to_decimal(mat["qty_issued"])
            if qty > issued:
                raise ValueError(f"Only {issued.normalize():f} was issued")
            item = self._item(tid, cid, mat["item_id"])
            value = self._move(tid, cid, item, wo["source_warehouse_id"], qty, "return", ("mfg_work_order", wo_id), actor,
                               to_decimal(mat["act_value"]) / issued, data.get("batch_no"), data.get("serial_nos"))
            self._book_material(tid, cid, wo, mat, item, -qty, -value, "return", data.get("batch_no"), actor)
        return self.get_work_order(tid, cid, wo_id)

    def _material(self, tid: str, wo_id: str, material_id: Any) -> Dict[str, Any]:
        mat = self._get("mfg_wo_materials", tid, material_id, "Material line")
        if mat["wo_id"] != wo_id:
            raise KeyError(f"Material line not found: {material_id}")
        return mat

    def _issue(self, tid: str, cid: str, wo: Dict[str, Any], mat: Dict[str, Any], qty: Decimal, kind: str, actor: str,
               batch_no: Optional[str] = None, serial_nos: Optional[List[str]] = None) -> None:
        item = self._item(tid, cid, mat["item_id"])
        if mat["reservation_id"]:
            self.inventory.release_reservation(tid, mat["reservation_id"], actor)
        free = to_decimal(self.inventory.get_stock_balance(tid, cid, item["id"], wo["source_warehouse_id"])["available"])
        if qty > free:
            raise ValueError(f"Not enough free stock of {item['sku']}: {free.normalize():f} available, {qty.normalize():f} needed")
        value = self._move(tid, cid, item, wo["source_warehouse_id"], -qty, "issue", ("mfg_work_order", wo["id"]), actor,
                           batch_no=batch_no, serial_nos=serial_nos)
        self._book_material(tid, cid, wo, mat, item, qty, value, kind, batch_no, actor)
        left = to_decimal(mat["qty_required"]) - to_decimal(mat["qty_issued"]) - qty
        self._reserve(tid, cid, wo, mat["id"], item["id"], ZERO if wo["status"] == "completed" else max(left, ZERO), actor)
        self._mark_started(tid, wo)

    def _book_material(self, tid: str, cid: str, wo: Dict[str, Any], mat: Dict[str, Any], item: Dict[str, Any], qty: Decimal,
                       value: Decimal, kind: str, batch_no: Optional[str], actor: str) -> None:
        journal = self._journal(tid, cid, [(ACC_WIP, value), (ACC_INVENTORY, -value)], f"{kind.title()} {item['sku']} on {wo['wo_no']}",
                                ("mfg_work_order", wo["id"]), actor, wo["cost_center_id"])
        self._update("mfg_wo_materials", tid, mat["id"], {
            "qty_issued": to_decimal(mat["qty_issued"]) + qty, "act_value": to_decimal(mat["act_value"]) + value,
        })
        self._charge(tid, wo["id"], {"material": value})
        self._stock_txn(tid, wo["id"], mat["id"], item["id"], kind, qty, value, wo["source_warehouse_id"], batch_no, journal, actor)

    def _stock_txn(self, tid: str, wo_id: str, line_id: Optional[str], item_id: str, kind: str, qty: Decimal, value: Decimal,
                   warehouse_id: str, batch_no: Optional[str], journal_id: Optional[str], actor: str) -> None:
        self._insert("mfg_stock_txns", {
            "id": new_id("mtx"), "tenant_id": tid, "wo_id": wo_id, "line_id": line_id, "item_id": item_id, "txn_type": kind,
            "qty": qty, "value": value, "warehouse_id": warehouse_id, "batch_no": batch_no or None, "journal_id": journal_id,
            "actor_id": actor, "created_at": self.now(),
        })

    # ── Receiving finished goods ───────────────────────────────────────────
    def receive_production(self, tid: str, cid: str, wo_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Receive good units at standard cost, with their co-products, by-products and backflushed materials.

        Rejects are booked on job cards; an order without operations takes them here as qty_rejected.
        Refuses if hand-issued materials for these units were never issued, unless allow_unissued is set.
        """
        with self.db.transaction(tid):
            wo = self._wo(tid, cid, wo_id, *OPEN_STATUSES)
            good = round_qty(number(data.get("qty_good", 0), "qty_good"))
            rejected = round_qty(number(data.get("qty_rejected", 0), "qty_rejected"))
            if good + rejected <= 0:
                raise ValueError("Enter a quantity")
            planned = to_decimal(wo["qty_planned"])
            total_good = to_decimal(wo["qty_received"]) + good
            total_rejected = to_decimal(wo["qty_rejected"]) + rejected
            if self._rows("mfg_job_cards", tid, wo_id=wo_id):
                if rejected:
                    raise ValueError("Record rejects on the job card of the operation where they happened")
                ready = self._waiting_to_receive(tid, wo)
                if good > ready:
                    raise ValueError(f"Only {ready.normalize():f} finished the last operation and passed its checks")
            elif total_good + total_rejected > planned:
                raise ValueError(f"That is more than the {planned.normalize():f} planned")

            if rejected:
                self._reject(tid, wo_id, None, rejected, data.get("reject_reason"), actor)
            if not data.get("allow_unissued"):
                self._assert_issued(tid, cid, wo, (total_good + total_rejected) / planned)
            self._backflush(tid, cid, wo, (total_good + total_rejected) / planned, actor)
            batch = data.get("batch_no") or wo["batch_no"]
            if good > 0:
                item = self._item(tid, cid, wo["item_id"])
                self._receive_output(tid, cid, wo, None, item, "receipt", good, to_decimal(wo["std_unit_cost"]),
                                     wo["fg_warehouse_id"], batch, data.get("serial_nos"), data.get("expiry_date"), actor)
            self._update("mfg_work_orders", tid, wo_id, {"qty_received": total_good, "batch_no": batch})
            self._receive_side_outputs(tid, cid, wo, data.get("outputs"), total_good / planned, batch, data.get("expiry_date"), actor)
            self._mark_started(tid, wo)
            if total_good + total_rejected >= planned:
                self._finish(tid, cid, wo_id, actor)
        return self.get_work_order(tid, cid, wo_id)

    def _receive_side_outputs(self, tid: str, cid: str, wo: Dict[str, Any], given: Optional[List[Dict[str, Any]]], progress: Decimal,
                              batch: Optional[str], expiry: Optional[str], actor: str) -> None:
        """Receive the quantities given, or the planned share of what has been produced so far."""
        rows = {o["id"]: o for o in self._rows("mfg_wo_outputs", tid, wo_id=wo["id"])}
        if given is None:
            given = [
                {"output_id": o["id"], "qty": round_qty(to_decimal(o["qty_planned"]) * progress) - to_decimal(o["qty_received"])}
                for o in rows.values()
            ]
        for entry in given:
            out = rows.get(entry.get("output_id"))
            if not out:
                raise KeyError(f"Output not found: {entry.get('output_id')}")
            qty = round_qty(number(entry.get("qty", 0), "qty", None))
            if qty <= 0:
                continue
            item = self._item(tid, cid, out["item_id"])
            place = self._warehouse(tid, cid, None, "SCRAP") if out["output_type"] == "scrap" else wo["fg_warehouse_id"]
            self._receive_output(tid, cid, wo, out["id"], item, out["output_type"], qty, to_decimal(out["unit_value"]), place,
                                 entry.get("batch_no") or batch, entry.get("serial_nos"), expiry, actor)
            self._update("mfg_wo_outputs", tid, out["id"], {"qty_received": to_decimal(out["qty_received"]) + qty})

    def _receive_output(self, tid: str, cid: str, wo: Dict[str, Any], line_id: Optional[str], item: Dict[str, Any], kind: str,
                        qty: Decimal, unit_cost: Decimal, warehouse_id: str, batch: Optional[str], serials: Optional[List[str]],
                        expiry: Optional[str], actor: str) -> None:
        batch = batch if item["track_batch"] else None
        value = self._move(tid, cid, item, warehouse_id, qty, "production", ("mfg_work_order", wo["id"]), actor, unit_cost,
                           batch, serials, expiry)
        journal = self._journal(tid, cid, [(ACC_INVENTORY, value), (ACC_WIP, -value)], f"Received {item['sku']} from {wo['wo_no']}",
                                ("mfg_work_order", wo["id"]), actor, wo["cost_center_id"])
        fresh = self._get("mfg_work_orders", tid, wo["id"], "Work order")
        self._update("mfg_work_orders", tid, wo["id"], {
            "value_received": to_decimal(fresh["value_received"]) + value, "wip_value": to_decimal(fresh["wip_value"]) - value,
        })
        self._stock_txn(tid, wo["id"], line_id, item["id"], kind, qty, value, warehouse_id, batch, journal, actor)

    def _assert_issued(self, tid: str, cid: str, wo: Dict[str, Any], progress: Decimal) -> None:
        """Units made without their materials would leave WIP negative and stock overstated."""
        missing = []
        for mat in self._rows("mfg_wo_materials", tid, wo_id=wo["id"], issue_method="manual"):
            gap = round_qty(to_decimal(mat["qty_required"]) * progress) - to_decimal(mat["qty_issued"])
            if gap > 0:
                item = self._item(tid, cid, mat["item_id"])
                missing.append(f"{gap.normalize():f} {item['uom']} of {item['sku']}")
        if missing:
            raise ValueError(f"Not issued yet for these units: {', '.join(missing)}. Issue it first, or choose to receive without it")

    def _backflush(self, tid: str, cid: str, wo: Dict[str, Any], progress: Decimal, actor: str) -> None:
        for mat in self._rows("mfg_wo_materials", tid, wo_id=wo["id"], issue_method="backflush"):
            qty = round_qty(to_decimal(mat["qty_required"]) * progress) - to_decimal(mat["qty_issued"])
            if qty > 0:
                self._issue(tid, cid, wo, mat, qty, "backflush", actor)

    def _waiting_to_receive(self, tid: str, wo: Dict[str, Any]) -> Decimal:
        cards = self._rows("mfg_job_cards", tid, "seq", wo_id=wo["id"])
        if not cards or cards[-1]["qc_status"] in ("pending", "failed"):
            return ZERO
        return to_decimal(cards[-1]["qty_good"]) - to_decimal(wo["qty_received"])

    def _reject(self, tid: str, wo_id: str, job_card_id: Optional[str], qty: Decimal, reason: Any, actor: str) -> None:
        if not str(reason or "").strip():
            raise ValueError("Give a reason for the rejected quantity")
        self._insert("mfg_rejections", {
            "id": new_id("mrj"), "tenant_id": tid, "job_card_id": job_card_id, "wo_id": wo_id, "qty": qty,
            "reason": str(reason).strip(), "actor_id": actor, "created_at": self.now(),
        })
        wo = self._get("mfg_work_orders", tid, wo_id, "Work order")
        self._update("mfg_work_orders", tid, wo_id, {"qty_rejected": to_decimal(wo["qty_rejected"]) + qty})

    # ── Job cards and the shop-floor kiosk ─────────────────────────────────
    def list_job_cards(self, tid: str, cid: str, work_center_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Open job cards in the order they should be worked on. Carries no costs, so operators can see it."""
        orders = {w["id"]: w for s in OPEN_STATUSES for w in self._rows("mfg_work_orders", tid, company_id=cid, status=s)}
        centers = {w["id"]: w for w in self._rows("mfg_work_centers", tid, company_id=cid)}
        machines = {m["id"]: m for m in self._rows("mfg_machines", tid, company_id=cid)}
        out = []
        for wo in orders.values():
            item = self._item(tid, cid, wo["item_id"])
            for card in self._rows("mfg_job_cards", tid, "seq", wo_id=wo["id"]):
                if card["status"] == "cancelled" or (work_center_id and card["work_center_id"] != work_center_id):
                    continue
                log = self._open_log(tid, card["id"])
                row = {k: v for k, v in present(card).items() if k != "subcontract_rate"}
                out.append({
                    **row, "wo_no": wo["wo_no"], "sku": item["sku"], "item_name": item["name"], "uom": item["uom"],
                    "qty_planned": float(wo["qty_planned"]), "due_date": wo["due_date"], "priority": wo["priority"],
                    "work_center": centers[card["work_center_id"]]["name"] if card["work_center_id"] else "Outside job work",
                    "machine": machines[card["machine_id"]]["name"] if card["machine_id"] else "",
                    "qty_available": float(self._input_left(tid, card, wo)),
                    "running_since": log["started_at"] if log else None,
                })
        out.sort(key=lambda c: (c["priority"], c["due_date"], c["wo_no"], c["seq"]))
        return out

    def kiosk_options(self, tid: str, cid: str) -> Dict[str, Any]:
        return {
            "work_centers": [{"id": w["id"], "code": w["code"], "name": w["name"]} for w in self._rows("mfg_work_centers", tid, "code", company_id=cid)],
            "machines": self._rows("mfg_machines", tid, "code", company_id=cid),
            "open_downtime": [d for d in self._rows("mfg_downtime", tid, "started_at", company_id=cid) if not d["ended_at"]],
        }

    def start_job_card(self, tid: str, cid: str, card_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            card, wo = self._card(tid, cid, card_id)
            if card["is_subcontract"]:
                raise ValueError("This operation is done outside. Raise a job work order for it")
            if card["status"] not in ("pending", "paused"):
                raise ValueError(f"This job card is already {card['status']}")
            if self._input_left(tid, card, wo) <= 0:
                raise ValueError("Nothing to work on yet: the previous operation has not passed on any good units")
            machine_id = data.get("machine_id") or card["machine_id"]
            if machine_id:
                machine = self._machine(tid, cid, machine_id, card["work_center_id"])
                if machine["status"] != "available":
                    raise ValueError(f"{machine['name']} is {machine['status']}")
                self._update("mfg_machines", tid, machine_id, {"status": "running"})
            name = str(data.get("operator_name") or "").strip() or (self.auth.get_user(tid, actor) or {}).get("full_name", actor)
            now = self.now()
            self._insert("mfg_time_logs", {
                "id": new_id("mtl"), "tenant_id": tid, "job_card_id": card_id, "work_center_id": card["work_center_id"],
                "machine_id": machine_id, "operator_id": actor, "operator_name": name, "started_at": now,
            })
            self._update("mfg_job_cards", tid, card_id, {
                "status": "running", "machine_id": machine_id, "operator_id": actor, "operator_name": name,
                "started_at": card["started_at"] or now,
            })
            self._mark_started(tid, wo)
        return self._card_view(tid, cid, card_id)

    def name_operator(self, tid: str, cid: str, card_id: str, name: str) -> None:
        """Say beforehand who will do a job. Whoever starts it can still enter another name."""
        card = self._get("mfg_job_cards", tid, card_id, "Job card", cid)
        if card["status"] == "pending":
            self._update("mfg_job_cards", tid, card_id, {"operator_name": name[:200]})

    def pause_job_card(self, tid: str, cid: str, card_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            card, wo = self._card(tid, cid, card_id)
            if card["status"] != "running":
                raise ValueError("This job card is not running")
            self._stop_clock(tid, cid, wo, card, actor)
            self._update("mfg_job_cards", tid, card_id, {"status": "paused"})
        return self._card_view(tid, cid, card_id)

    def report_job_card(self, tid: str, cid: str, card_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Book good and rejected units. `complete` ends the operation; `minutes` adds time not taken on the clock."""
        with self.db.transaction(tid):
            card, wo = self._card(tid, cid, card_id)
            if card["is_subcontract"]:
                raise ValueError("This operation is done outside. Receive it on its job work order")
            if card["status"] == "completed":
                raise ValueError("This job card is already completed")
            minutes = number(data.get("minutes", 0), "minutes")
            if minutes > 0:
                name = str(data.get("operator_name") or "").strip() or card["operator_name"]
                now = self.now()
                self._insert("mfg_time_logs", {
                    "id": new_id("mtl"), "tenant_id": tid, "job_card_id": card_id, "work_center_id": card["work_center_id"],
                    "machine_id": card["machine_id"], "operator_id": actor, "operator_name": name, "started_at": now,
                    "ended_at": now, "minutes": minutes, "cost": self._book_time(tid, cid, wo, card, minutes, actor),
                })
            self._book_units(tid, card, wo, data, actor)
            if data.get("complete"):
                if card["status"] == "running":
                    self._stop_clock(tid, cid, wo, self._get("mfg_job_cards", tid, card_id, "Job card"), actor)
                self._complete_card(tid, card_id)
            self._mark_started(tid, wo)
        return self._card_view(tid, cid, card_id)

    def _book_units(self, tid: str, card: Dict[str, Any], wo: Dict[str, Any], data: Dict[str, Any], actor: str) -> None:
        good = round_qty(number(data.get("qty_good", 0), "qty_good"))
        rejected = round_qty(number(data.get("qty_rejected", 0), "qty_rejected"))
        left = self._input_left(tid, card, wo)
        if good + rejected > left:
            raise ValueError(f"Only {left.normalize():f} units have reached this operation and are not yet booked")
        if rejected > 0:
            self._reject(tid, wo["id"], card["id"], rejected, data.get("reject_reason"), actor)
        values: Dict[str, Any] = {"qty_good": to_decimal(card["qty_good"]) + good, "qty_rejected": to_decimal(card["qty_rejected"]) + rejected}
        if good > 0 and card["qc_status"] == "passed":
            values["qc_status"] = "pending"  # new units need their own inspection
        if card["status"] == "pending":
            values["status"] = "paused"  # begun, but nobody is on the clock
        self._update("mfg_job_cards", tid, card["id"], values)

    def _complete_card(self, tid: str, card_id: str) -> None:
        self._update("mfg_job_cards", tid, card_id, {"status": "completed", "completed_at": self.now()})
        card = self._get("mfg_job_cards", tid, card_id, "Job card")
        if card["qc_status"] == "pending":
            self.events.publish(JOB_CARD_QC_REQUESTED, present(card), tenant_id=tid)

    def set_job_card_qc(self, tid: str, cid: str, card_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Manual quality gate, for use until the quality module takes over."""
        result = choice(data.get("result"), "result", ("passed", "failed"))
        with self.db.transaction(tid):
            self._card(tid, cid, card_id)
            self._apply_qc(tid, card_id, result)
            self._log(tid, actor, f"job_card_qc_{result}", "mfg_job_card", card_id)
        return self._card_view(tid, cid, card_id)

    def on_inspection(self, envelope: Dict[str, Any]) -> None:
        payload = envelope["payload"]
        if payload.get("ref_type") == "mfg_job_card":
            passed = envelope["event"] == events_schema.QMS_INSPECTION_PASSED
            self._apply_qc(envelope["tenant_id"], payload["ref_id"], "passed" if passed else "failed")

    def _apply_qc(self, tid: str, card_id: str, result: str) -> None:
        if self._get("mfg_job_cards", tid, card_id, "Job card")["qc_status"] == "not_required":
            raise ValueError("This operation has no quality check")
        self._update("mfg_job_cards", tid, card_id, {"qc_status": result})

    def _card(self, tid: str, cid: str, card_id: str) -> Any:
        card = self._get("mfg_job_cards", tid, card_id, "Job card", cid)
        return card, self._wo(tid, cid, card["wo_id"], *OPEN_STATUSES)

    def _card_view(self, tid: str, cid: str, card_id: str) -> Dict[str, Any]:
        card = present(self._get("mfg_job_cards", tid, card_id, "Job card", cid))
        logs = [{k: v for k, v in present(t).items() if k != "cost"} for t in self._rows("mfg_time_logs", tid, "started_at", job_card_id=card_id)]
        return {**{k: v for k, v in card.items() if k != "subcontract_rate"}, "time_logs": logs}

    def _input_left(self, tid: str, card: Dict[str, Any], wo: Dict[str, Any]) -> Decimal:
        """Units that have reached this operation and are not booked yet."""
        arrived = to_decimal(wo["qty_planned"])
        for other in self._rows("mfg_job_cards", tid, "seq", wo_id=wo["id"]):
            if other["seq"] < card["seq"]:
                arrived = ZERO if other["qc_status"] in ("pending", "failed") else to_decimal(other["qty_good"])
        return max(ZERO, arrived - to_decimal(card["qty_good"]) - to_decimal(card["qty_rejected"]))

    def _machine(self, tid: str, cid: str, machine_id: str, work_center_id: Optional[str]) -> Dict[str, Any]:
        machine = self._get("mfg_machines", tid, machine_id, "Machine", cid)
        if machine["work_center_id"] != work_center_id:
            raise ValueError(f"{machine['name']} belongs to another work center")
        return machine

    def _open_log(self, tid: str, card_id: str) -> Optional[Dict[str, Any]]:
        return next((t for t in self._rows("mfg_time_logs", tid, job_card_id=card_id) if not t["ended_at"]), None)

    @staticmethod
    def _minutes_between(start: str, end: str) -> Decimal:
        seconds = (dt.datetime.fromisoformat(end) - dt.datetime.fromisoformat(start)).total_seconds()
        return (Decimal(str(max(seconds, 0))) / 60).quantize(Decimal("0.01"))

    def _stop_clock(self, tid: str, cid: str, wo: Dict[str, Any], card: Dict[str, Any], actor: str) -> None:
        log = self._open_log(tid, card["id"])
        if not log:
            return
        now = self.now()
        minutes = self._minutes_between(log["started_at"], now)
        cost = self._book_time(tid, cid, wo, card, minutes, actor)
        self._update("mfg_time_logs", tid, log["id"], {"ended_at": now, "minutes": minutes, "cost": cost})
        if log["machine_id"] and self._get("mfg_machines", tid, log["machine_id"], "Machine")["status"] == "running":
            self._update("mfg_machines", tid, log["machine_id"], {"status": "available"})

    def _book_time(self, tid: str, cid: str, wo: Dict[str, Any], card: Dict[str, Any], minutes: Decimal, actor: str) -> Decimal:
        """Charge labour, machine and overhead for time worked to WIP."""
        costs = {b: round_money(a) for b, a in self._conversion_cost(tid, card["work_center_id"], minutes / 60).items()}
        total = sum(costs.values(), ZERO)
        self._journal(tid, cid, [(ACC_WIP, total), (ACC_ABSORBED, -total)], f"{card['name']} time on {wo['wo_no']}",
                      ("mfg_job_card", card["id"]), actor, wo["cost_center_id"])
        self._charge(tid, wo["id"], costs)
        fresh = self._get("mfg_job_cards", tid, card["id"], "Job card")
        self._update("mfg_job_cards", tid, card["id"], {
            "actual_minutes": to_decimal(fresh["actual_minutes"]) + minutes, "started_at": fresh["started_at"] or self.now(),
        })
        return total

    # ── Downtime ───────────────────────────────────────────────────────────
    def start_downtime(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Log a stoppage. Any job running on the machine is paused."""
        required(data, "work_center_id", "reason")
        with self.db.transaction(tid):
            self._get("mfg_work_centers", tid, data["work_center_id"], "Work center", cid)
            machine_id, card_id = data.get("machine_id") or None, None
            if machine_id:
                if self._machine(tid, cid, machine_id, data["work_center_id"])["status"] == "down":
                    raise ValueError("This machine is already down")
                for card in self._rows("mfg_job_cards", tid, company_id=cid, machine_id=machine_id, status="running"):
                    card_id = card["id"]
                    self.pause_job_card(tid, cid, card_id, actor)
                self._update("mfg_machines", tid, machine_id, {"status": "down"})
            did = new_id("mdt")
            self._insert("mfg_downtime", {
                "id": did, "tenant_id": tid, "company_id": cid, "work_center_id": data["work_center_id"], "machine_id": machine_id,
                "job_card_id": card_id, "category": choice(data.get("category", "unplanned"), "category", ("planned", "unplanned")),
                "reason": str(data["reason"]).strip(), "started_at": self.now(), "reported_by": actor,
            })
            self._log(tid, actor, "downtime_started", "mfg_downtime", did, {"reason": data["reason"]})
        return present(self._get("mfg_downtime", tid, did, "Downtime"))

    def end_downtime(self, tid: str, cid: str, downtime_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("mfg_downtime", tid, downtime_id, "Downtime", cid)
            if row["ended_at"]:
                raise ValueError("This stoppage has already ended")
            now = self.now()
            self._update("mfg_downtime", tid, downtime_id, {"ended_at": now, "minutes": self._minutes_between(row["started_at"], now)})
            if row["machine_id"]:
                self._update("mfg_machines", tid, row["machine_id"], {"status": "available"})
            self._log(tid, actor, "downtime_ended", "mfg_downtime", downtime_id)
        return present(self._get("mfg_downtime", tid, downtime_id, "Downtime"))

    def list_downtime(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [present(d) for d in self._rows("mfg_downtime", tid, "started_at DESC", company_id=cid)]

    # ── Reports ────────────────────────────────────────────────────────────
    def production_cost(self, tid: str, cid: str, wo_id: str) -> Dict[str, Any]:
        """Standard cost allowed for the good output against actual cost, with material price and usage variances."""
        wo = self._wo(tid, cid, wo_id)
        ratio = to_decimal(wo["qty_received"]) / to_decimal(wo["qty_planned"])
        rows = []
        for bucket in COST_BUCKETS:
            std, act = to_decimal(wo[f"std_{bucket}"]) * ratio, to_decimal(wo[f"act_{bucket}"])
            rows.append({"bucket": bucket, "standard": float(round_money(std)), "actual": float(round_money(act)), "variance": float(round_money(act - std))})
        materials = []
        for mat in self._rows("mfg_wo_materials", tid, wo_id=wo_id):
            price, used = to_decimal(mat["std_unit_cost"]), to_decimal(mat["qty_issued"])
            allowed = to_decimal(mat["qty_required"]) * ratio
            materials.append({
                "item_id": mat["item_id"], "qty_allowed": float(round_qty(allowed)), "qty_used": float(used),
                "usage_variance": float(round_money((used - allowed) * price)),
                "price_variance": float(round_money(to_decimal(mat["act_value"]) - used * price)),
            })
        received = to_decimal(wo["qty_received"])
        actual_total = sum((to_decimal(wo[f"act_{b}"]) for b in COST_BUCKETS), ZERO)
        side_value = to_decimal(wo["value_received"]) - received * to_decimal(wo["std_unit_cost"])
        return {
            "wo_id": wo_id, "wo_no": wo["wo_no"], "status": wo["status"], "qty_received": float(received),
            "buckets": rows, "materials": self._label_items(tid, materials),
            "standard_total": round(sum(r["standard"] for r in rows), 2), "actual_total": float(round_money(actual_total)),
            "standard_unit_cost": float(wo["std_unit_cost"]),
            "actual_unit_cost": float(round_money((actual_total - side_value) / received)) if received else None,
            "value_received": float(wo["value_received"]), "wip_value": float(wo["wip_value"]), "variance_posted": float(wo["variance_posted"]),
        }

    def wip_report(self, tid: str, cid: str) -> Dict[str, Any]:
        """Value held in each unfinished order, checked against the WIP account in the ledger."""
        self.ensure_accounts(tid, cid)
        rows = [w for w in self.list_work_orders(tid, cid) if w["status"] in (*OPEN_STATUSES, "completed")]
        total = round_money(sum((to_decimal(w["wip_value"]) for w in rows), ZERO))
        ledger = round_money(self.finance.get_account_balance(tid, cid, ACC_WIP)["balance"])
        return {"orders": rows, "total": float(total), "ledger_balance": float(ledger), "matches_ledger": total == ledger}

    def efficiency_report(self, tid: str, cid: str, date_from: Optional[str] = None, date_to: Optional[str] = None) -> List[Dict[str, Any]]:
        """Availability x performance x quality (OEE) per work center, for work started in the period."""
        end = iso_date(date_to or today_iso(), "to")
        start = iso_date(date_from or (dt.date.fromisoformat(end) - dt.timedelta(days=30)).isoformat(), "from")
        out = []
        for wc in self._rows("mfg_work_centers", tid, "code", company_id=cid):
            cards = [c for c in self._rows("mfg_job_cards", tid, work_center_id=wc["id"]) if c["started_at"] and start <= c["started_at"][:10] <= end]
            down = [d for d in self._rows("mfg_downtime", tid, work_center_id=wc["id"]) if d["ended_at"] and start <= d["started_at"][:10] <= end]
            run = sum((to_decimal(c["actual_minutes"]) for c in cards), ZERO)
            stopped = sum((to_decimal(d["minutes"]) for d in down if d["category"] == "unplanned"), ZERO)
            good = sum((to_decimal(c["qty_good"]) for c in cards), ZERO)
            made = good + sum((to_decimal(c["qty_rejected"]) for c in cards), ZERO)
            earned = sum((to_decimal(c["run_minutes"]) * (to_decimal(c["qty_good"]) + to_decimal(c["qty_rejected"])) for c in cards), ZERO)
            availability = run / (run + stopped) if run + stopped else None
            performance = earned / run if run else None
            quality = good / made if made else None
            known = None not in (availability, performance, quality)
            out.append({
                "work_center_id": wc["id"], "code": wc["code"], "name": wc["name"],
                "run_minutes": float(run), "unplanned_downtime_minutes": float(stopped),
                **{k: round(float(v) * 100, 1) if v is not None else None
                   for k, v in (("availability_pct", availability), ("performance_pct", performance), ("quality_pct", quality))},
                "oee_pct": round(float(availability * performance * quality) * 100, 1) if known else None,
            })
        return out
