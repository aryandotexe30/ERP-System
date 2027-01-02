from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.manufacturing.common import (
    ACC_INVENTORY, ACC_UNBILLED, ACC_VARIANCE, ACC_WIP, ZERO, ManufacturingBase, iso_date, new_id, number, positive_qty,
    present, required, round_money, round_qty, to_decimal, today_iso,
)

# Section 143 of the CGST Act: inputs not back from a job worker within a year count as supplied to them.
GST_RETURN_DAYS = 365


class SubcontractingMixin(ManufacturingBase):
    """Job work: send components out on a challan, receive finished goods, bill the charges, reconcile.

    Material at a job worker stays our stock, held in a warehouse named after the vendor.
    An order can also cover a single outside operation of a work order.
    """

    def create_subcontract_order(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "vendor_id")
        with self.db.transaction(tid):
            vendor = self._vendor(tid, cid, data["vendor_id"])
            sc_id = new_id("msc")
            row: Dict[str, Any] = {"bom_id": None, "job_card_id": None, "vendor_warehouse_id": None}
            needs: List[Dict[str, Any]] = []
            default_rate: Any = None
            if data.get("job_card_id"):
                card, wo = self._card(tid, cid, data["job_card_id"])
                if not card["is_subcontract"]:
                    raise ValueError("This operation is done in-house")
                if any(s["status"] == "open" for s in self._rows("mfg_subcontract_orders", tid, job_card_id=card["id"])):
                    raise ValueError("This operation already has an open job work order")
                left = to_decimal(wo["qty_planned"]) - to_decimal(card["qty_good"]) - to_decimal(card["qty_rejected"])
                qty = positive_qty(data.get("qty") or left, "qty")
                if qty > left:
                    raise ValueError(f"Only {left.normalize():f} units are left on this operation")
                default_rate = card["subcontract_rate"]
                row.update(order_type="operation", item_id=wo["item_id"], job_card_id=card["id"])
            else:
                required(data, "item_id", "qty")
                item = self._item(tid, cid, data["item_id"])
                bom = self._active_bom(tid, cid, item["id"])
                if not bom:
                    raise ValueError(f"{item['sku']} needs an active BOM listing what the vendor receives")
                qty = positive_qty(data["qty"], "qty")
                totals: Dict[str, Decimal] = {}
                for need in self._requirements(tid, cid, bom, qty):
                    totals[need["item_id"]] = totals.get(need["item_id"], ZERO) + need["qty"]
                needs = [{"item_id": i, "qty_required": q} for i, q in totals.items()]
                row.update(order_type="item", item_id=item["id"], bom_id=bom["id"], vendor_warehouse_id=self._vendor_warehouse(tid, cid, vendor))
            rate = data.get("rate") if data.get("rate") not in (None, "") else default_rate
            if rate is None:
                raise ValueError("Enter the vendor's rate per unit")
            self._insert("mfg_subcontract_orders", {
                "id": sc_id, "tenant_id": tid, "company_id": cid, "sc_no": self.numbering.next_number(tid, cid, "JW"), **row,
                "vendor_id": vendor["id"], "vendor_name": vendor["name"], "qty": qty, "rate": number(rate, "rate"),
                "tax_rate": number(data.get("tax_rate", 18), "tax_rate"), "tds_rate": number(data.get("tds_rate", 0), "tds_rate"),
                "source_warehouse_id": self._warehouse(tid, cid, data.get("source_warehouse_id")),
                "fg_warehouse_id": self._warehouse(tid, cid, data.get("fg_warehouse_id")),
                "due_date": iso_date(data.get("due_date") or today_iso(), "due_date"), "created_by": actor, "created_at": self.now(),
            })
            for need in needs:
                self._insert("mfg_subcontract_materials", {"id": new_id("msm"), "tenant_id": tid, "sc_id": sc_id, **need})
            self._log(tid, actor, "subcontract_created", "mfg_subcontract_order", sc_id, {"vendor": vendor["name"]})
        return self.get_subcontract_order(tid, cid, sc_id)

    def list_subcontract_orders(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label_items(tid, self._rows("mfg_subcontract_orders", tid, "created_at DESC, sc_no DESC", company_id=cid))

    def get_subcontract_order(self, tid: str, cid: str, sc_id: str) -> Dict[str, Any]:
        sc = self._get("mfg_subcontract_orders", tid, sc_id, "Job work order", cid)
        materials = self._label_items(tid, self._rows("mfg_subcontract_materials", tid, sc_id=sc_id))
        for mat in materials:
            mat["at_vendor"] = round(mat["qty_sent"] - mat["qty_consumed"] - mat["qty_returned"] - mat["qty_lost"], 4)
        challans = self._rows("mfg_challans", tid, "created_at, challan_no", sc_id=sc_id)
        for challan in challans:
            challan["lines"] = self._label_items(tid, self._rows("mfg_challan_lines", tid, challan_id=challan["id"]))
        return {**self._label_items(tid, [sc])[0], "materials": materials, "challans": challans}

    def list_vendors(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{"id": v["id"], "code": v["code"], "name": v["name"]} for v in self.services["procurement"].list_vendors(tid, cid)]

    def list_outside_operations(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Outside operations on open work orders that nobody has been asked to do yet."""
        taken = {s["job_card_id"] for s in self._rows("mfg_subcontract_orders", tid, company_id=cid, status="open")}
        return [c for c in self.list_job_cards(tid, cid) if c["is_subcontract"] and c["status"] != "completed" and c["id"] not in taken]

    # ── Material out, back and lost ────────────────────────────────────────
    def send_materials(self, tid: str, cid: str, sc_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Move components to the vendor on an outward challan. Without lines, sends all that is outstanding."""
        with self.db.transaction(tid):
            sc = self._sc(tid, cid, sc_id, "item")
            lines = data.get("lines") or [
                {"material_id": m["id"], "qty": to_decimal(m["qty_required"]) - to_decimal(m["qty_sent"])}
                for m in self._rows("mfg_subcontract_materials", tid, sc_id=sc_id) if to_decimal(m["qty_required"]) > to_decimal(m["qty_sent"])
            ]
            if not lines:
                raise ValueError("Everything has already been sent")
            challan = self._challan(tid, cid, sc_id, "out", data, actor)
            for line in lines:
                mat, item, qty = self._sc_line(tid, cid, sc_id, line)
                free = to_decimal(self.inventory.get_stock_balance(tid, cid, item["id"], sc["source_warehouse_id"])["available"])
                if qty > free:
                    raise ValueError(f"Not enough free stock of {item['sku']}: {free.normalize():f} available, {qty.normalize():f} needed")
                value = self._shift_stock(tid, cid, sc_id, item, sc["source_warehouse_id"], sc["vendor_warehouse_id"], qty, "issue", line, actor)
                self._challan_line(tid, challan, item["id"], qty, value, line.get("batch_no"))
                self._bump(tid, mat, "qty_sent", qty)
        return self.get_subcontract_order(tid, cid, sc_id)

    def return_from_vendor(self, tid: str, cid: str, sc_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Take unused components back into our own warehouse."""
        with self.db.transaction(tid):
            sc = self._sc(tid, cid, sc_id, "item", "open", "received")
            mat, item, qty = self._sc_line(tid, cid, sc_id, data)
            self._assert_at_vendor(mat, item, qty)
            challan = self._challan(tid, cid, sc_id, "return", data, actor)
            for batch, part in self._vendor_batches(tid, sc_id, item, qty, data.get("batch_no")):
                value = self._shift_stock(tid, cid, sc_id, item, sc["vendor_warehouse_id"], sc["source_warehouse_id"], part, "transfer_out",
                                          {**data, "batch_no": batch}, actor)
                self._challan_line(tid, challan, item["id"], part, value, batch)
            self._bump(tid, mat, "qty_returned", qty)
        return self.get_subcontract_order(tid, cid, sc_id)

    def write_off_at_vendor(self, tid: str, cid: str, sc_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Record components the vendor lost or damaged. The cost goes to Manufacturing Variance."""
        required(data, "reason")
        with self.db.transaction(tid):
            sc = self._sc(tid, cid, sc_id, "item", "open", "received")
            mat, item, qty = self._sc_line(tid, cid, sc_id, data)
            self._assert_at_vendor(mat, item, qty)
            value = ZERO
            challan = self._challan(tid, cid, sc_id, "loss", data, actor)
            for batch, part in self._vendor_batches(tid, sc_id, item, qty, data.get("batch_no")):
                lost = self._move(tid, cid, item, sc["vendor_warehouse_id"], -part, "adjustment", ("mfg_subcontract", sc_id), actor,
                                  batch_no=batch, serial_nos=data.get("serial_nos"))
                self._challan_line(tid, challan, item["id"], part, lost, batch)
                value += lost
            self._journal(tid, cid, [(ACC_VARIANCE, value), (ACC_INVENTORY, -value)], f"{item['sku']} lost at {sc['vendor_name']}: {data['reason']}",
                          ("mfg_subcontract", sc_id), actor)
            self._bump(tid, mat, "qty_lost", qty)
            self._log(tid, actor, "subcontract_loss", "mfg_subcontract_order", sc_id, {"item": item["sku"], "qty": str(qty), "reason": data["reason"]})
        return self.get_subcontract_order(tid, cid, sc_id)

    # ── Receiving ──────────────────────────────────────────────────────────
    def receive_subcontract(self, tid: str, cid: str, sc_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Receive units on an inward challan. The vendor is owed for good units only."""
        with self.db.transaction(tid):
            sc = self._get("mfg_subcontract_orders", tid, sc_id, "Job work order", cid)
            sc = self._sc(tid, cid, sc_id, sc["order_type"])
            good = round_qty(number(data.get("qty_good", 0), "qty_good"))
            rejected = round_qty(number(data.get("qty_rejected", 0), "qty_rejected"))
            done = to_decimal(sc["qty_received"]) + to_decimal(sc["qty_rejected"]) + good + rejected
            if good + rejected <= 0:
                raise ValueError("Enter a quantity")
            if done > to_decimal(sc["qty"]):
                raise ValueError(f"That is more than the {to_decimal(sc['qty']).normalize():f} ordered")
            charge = round_money(good * to_decimal(sc["rate"]))
            challan = self._challan(tid, cid, sc_id, "in", data, actor)
            if sc["order_type"] == "operation":
                self._receive_operation(tid, cid, sc, data, charge, done, actor)
            else:
                self._receive_item(tid, cid, sc, data, good, charge, done, challan, actor)
            self._update("mfg_subcontract_orders", tid, sc_id, {
                "qty_received": to_decimal(sc["qty_received"]) + good, "qty_rejected": to_decimal(sc["qty_rejected"]) + rejected,
                "charges_accrued": to_decimal(sc["charges_accrued"]) + charge, "status": "received" if done >= to_decimal(sc["qty"]) else "open",
            })
            self._log(tid, actor, "subcontract_received", "mfg_subcontract_order", sc_id, {"good": str(good), "rejected": str(rejected)})
        return self.get_subcontract_order(tid, cid, sc_id)

    def _receive_operation(self, tid: str, cid: str, sc: Dict[str, Any], data: Dict[str, Any], charge: Decimal, done: Decimal, actor: str) -> None:
        card, wo = self._card(tid, cid, sc["job_card_id"])
        self._book_units(tid, card, wo, data, actor)
        self._journal(tid, cid, [(ACC_WIP, charge), (ACC_UNBILLED, -charge)], f"{card['name']} by {sc['vendor_name']} on {wo['wo_no']}",
                      ("mfg_subcontract", sc["id"]), actor, wo["cost_center_id"])
        self._charge(tid, wo["id"], {"subcontract": charge})
        self._mark_started(tid, wo)
        fresh = self._get("mfg_job_cards", tid, card["id"], "Job card")
        if to_decimal(fresh["qty_good"]) + to_decimal(fresh["qty_rejected"]) >= to_decimal(wo["qty_planned"]):
            self._complete_card(tid, card["id"])

    def _receive_item(self, tid: str, cid: str, sc: Dict[str, Any], data: Dict[str, Any], good: Decimal, charge: Decimal, done: Decimal,
                      challan: str, actor: str) -> None:
        ref = ("mfg_subcontract", sc["id"])
        used_value = ZERO
        given = {c.get("material_id"): c for c in data.get("consumption") or []}
        for mat in self._rows("mfg_subcontract_materials", tid, sc_id=sc["id"]):
            item = self._item(tid, cid, mat["item_id"])
            entry = given.pop(mat["id"], {})
            if "qty" in entry:
                used = round_qty(number(entry["qty"], "qty"))
            else:
                used = max(ZERO, round_qty(to_decimal(mat["qty_required"]) * done / to_decimal(sc["qty"])) - to_decimal(mat["qty_consumed"]))
            if used == 0:
                continue
            self._assert_at_vendor(mat, item, used)
            for batch, part in self._vendor_batches(tid, sc["id"], item, used, entry.get("batch_no")):
                value = self._move(tid, cid, item, sc["vendor_warehouse_id"], -part, "issue", ref, actor, batch_no=batch, serial_nos=entry.get("serial_nos"))
                self._challan_line(tid, challan, item["id"], part, value, batch)
                used_value += value
            self._bump(tid, mat, "qty_consumed", used)
        if given:
            raise KeyError(f"Material line not found: {next(iter(given))}")
        total, made_value = used_value + charge, ZERO
        if good > 0:
            product = self._item(tid, cid, sc["item_id"])
            made_value = self._move(tid, cid, product, sc["fg_warehouse_id"], good, "production", ref, actor, total / good,
                                    data.get("batch_no"), data.get("serial_nos"), data.get("expiry_date"))
            self._challan_line(tid, challan, product["id"], good, made_value, data.get("batch_no"))
        self._journal(tid, cid, [(ACC_INVENTORY, made_value), (ACC_INVENTORY, -used_value), (ACC_UNBILLED, -charge), (ACC_VARIANCE, total - made_value)],
                      f"Job work {sc['sc_no']} received from {sc['vendor_name']}", ref, actor)

    # ── Billing and closing ────────────────────────────────────────────────
    def bill_subcontract(self, tid: str, cid: str, sc_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Turn received but unbilled charges into a vendor bill with GST and TDS."""
        with self.db.transaction(tid):
            sc = self._get("mfg_subcontract_orders", tid, sc_id, "Job work order", cid)
            due = to_decimal(sc["charges_accrued"]) - to_decimal(sc["charges_billed"])
            if due <= 0:
                raise ValueError("There are no charges to bill")
            bill = self.finance.create_ap_bill(
                tid, cid, sc["vendor_id"], sc["vendor_name"],
                [{"item_id": sc["item_id"], "description": f"Job work charges {sc['sc_no']}", "qty": 1, "unit_cost": float(due),
                  "tax_rate": float(sc["tax_rate"]), "account_code": ACC_UNBILLED}],
                vendor_invoice_no=str(data.get("vendor_invoice_no") or ""), ref_type="mfg_subcontract", ref_id=sc_id, actor_id=actor,
                tds_rate=float(sc["tds_rate"]))
            self._update("mfg_subcontract_orders", tid, sc_id, {"charges_billed": sc["charges_accrued"]})
            self._log(tid, actor, "subcontract_billed", "mfg_subcontract_order", sc_id, {"bill": bill["bill_no"]})
        return {"bill_id": bill["id"], "bill_no": bill["bill_no"], "grand_total": float(bill["grand_total"])}

    def close_subcontract(self, tid: str, cid: str, sc_id: str, actor: str) -> Dict[str, Any]:
        """Close once the vendor holds nothing of ours and is owed nothing unbilled. Can end an order early."""
        with self.db.transaction(tid):
            sc = self._get("mfg_subcontract_orders", tid, sc_id, "Job work order", cid)
            if sc["status"] not in ("open", "received"):
                raise ValueError(f"{sc['sc_no']} is already {sc['status']}")
            held = [m["sku"] for m in self.get_subcontract_order(tid, cid, sc_id)["materials"] if m["at_vendor"] > 0]
            if held:
                raise ValueError(f"The vendor still holds {', '.join(held)}. Return it or write it off first")
            if to_decimal(sc["charges_accrued"]) > to_decimal(sc["charges_billed"]):
                raise ValueError("Bill the job work charges first")
            unused = not self._rows("mfg_challans", tid, sc_id=sc_id)
            self._update("mfg_subcontract_orders", tid, sc_id, {"status": "cancelled" if unused else "closed"})
            self._log(tid, actor, "subcontract_closed", "mfg_subcontract_order", sc_id)
        return self.get_subcontract_order(tid, cid, sc_id)

    # ── Reconciliation ─────────────────────────────────────────────────────
    def job_work_reconciliation(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """What every vendor holds, how long the oldest of it has been out, and the GST return date."""
        out = []
        for sc in self._rows("mfg_subcontract_orders", tid, "vendor_name, sc_no", company_id=cid, order_type="item"):
            for mat in self._rows("mfg_subcontract_materials", tid, sc_id=sc["id"]):
                sent = to_decimal(mat["qty_sent"])
                gone = to_decimal(mat["qty_consumed"]) + to_decimal(mat["qty_returned"]) + to_decimal(mat["qty_lost"])
                if sent <= gone:
                    continue
                oldest, seen, value = "", ZERO, ZERO
                for challan in self._rows("mfg_challans", tid, "challan_date, created_at", sc_id=sc["id"], direction="out"):
                    for line in self._rows("mfg_challan_lines", tid, challan_id=challan["id"], item_id=mat["item_id"]):
                        seen += to_decimal(line["qty"])
                        value += to_decimal(line["value"])
                        if not oldest and seen > gone:  # what went out first is taken as used first
                            oldest = challan["challan_date"]
                days = (dt.date.fromisoformat(today_iso()) - dt.date.fromisoformat(oldest)).days
                out.append({
                    **present(mat), "sc_no": sc["sc_no"], "vendor_name": sc["vendor_name"], "qty_at_vendor": float(sent - gone),
                    "value_at_vendor": float(round_money(value / sent * (sent - gone))), "oldest_date": oldest, "days_out": days,
                    "return_by": (dt.date.fromisoformat(oldest) + dt.timedelta(days=GST_RETURN_DAYS)).isoformat(), "overdue": days > GST_RETURN_DAYS,
                })
        return self._label_items(tid, out)

    # ── Helpers ────────────────────────────────────────────────────────────
    def _sc(self, tid: str, cid: str, sc_id: str, order_type: str, *statuses: str) -> Dict[str, Any]:
        sc = self._get("mfg_subcontract_orders", tid, sc_id, "Job work order", cid)
        if sc["order_type"] != order_type:
            raise ValueError("This order covers an operation only, so no components go with it")
        if sc["status"] not in (statuses or ("open",)):
            raise ValueError(f"{sc['sc_no']} is already {sc['status']}")
        return sc

    def _sc_line(self, tid: str, cid: str, sc_id: str, line: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any], Decimal]:
        mat = self._get("mfg_subcontract_materials", tid, line.get("material_id"), "Material line")
        if mat["sc_id"] != sc_id:
            raise KeyError(f"Material line not found: {line.get('material_id')}")
        return mat, self._item(tid, cid, mat["item_id"]), positive_qty(line.get("qty"), "qty")

    @staticmethod
    def _assert_at_vendor(mat: Dict[str, Any], item: Dict[str, Any], qty: Decimal) -> None:
        held = to_decimal(mat["qty_sent"]) - to_decimal(mat["qty_consumed"]) - to_decimal(mat["qty_returned"]) - to_decimal(mat["qty_lost"])
        if qty > held:
            raise ValueError(f"The vendor holds {held.normalize():f} of {item['sku']}, not {qty.normalize():f}")

    def _bump(self, tid: str, mat: Dict[str, Any], column: str, qty: Decimal) -> None:
        fresh = self._get("mfg_subcontract_materials", tid, mat["id"], "Material line")
        self._update("mfg_subcontract_materials", tid, mat["id"], {column: to_decimal(fresh[column]) + qty})

    def _shift_stock(self, tid: str, cid: str, sc_id: str, item: Dict[str, Any], source: str, target: str, qty: Decimal, kind: str,
                     line: Dict[str, Any], actor: str) -> Decimal:
        """Move stock between two of our warehouses at the same value, so the ledger needs no entry."""
        ref = ("mfg_subcontract", sc_id)
        value = self._move(tid, cid, item, source, -qty, kind, ref, actor, batch_no=line.get("batch_no"), serial_nos=line.get("serial_nos"))
        self._move(tid, cid, item, target, qty, "transfer_in", ref, actor, value / qty, line.get("batch_no"), line.get("serial_nos"))
        return value

    def _vendor_batches(self, tid: str, sc_id: str, item: Dict[str, Any], qty: Decimal, batch_no: Optional[str]) -> List[Tuple[Optional[str], Decimal]]:
        """Split a quantity over the batches the vendor still holds, first sent first used."""
        if not item["track_batch"]:
            return [(None, qty)]
        held: Dict[str, Decimal] = {}
        for challan in self._rows("mfg_challans", tid, "created_at, challan_no", sc_id=sc_id):
            sign = 1 if challan["direction"] == "out" else -1
            for line in self._rows("mfg_challan_lines", tid, challan_id=challan["id"], item_id=item["id"]):
                held[line["batch_no"]] = held.get(line["batch_no"], ZERO) + sign * to_decimal(line["qty"])
        out, left = [], qty
        for batch, amount in held.items():
            take = min(amount, left)
            if take > 0 and batch_no in (None, "", batch):
                out.append((batch, take))
                left -= take
        if left > 0:
            raise ValueError(f"The vendor does not hold enough of {item['sku']}" + (f" batch {batch_no}" if batch_no else ""))
        return out

    def _vendor_warehouse(self, tid: str, cid: str, vendor: Dict[str, Any]) -> str:
        code = f"JW-{vendor['code']}"
        for wh in self.inventory.list_warehouses(tid, cid):
            if wh["code"] == code:
                return str(wh["id"])
        # "transit" keeps this stock out of what is free to sell or use.
        return str(self.inventory.create_warehouse(tid, cid, code, f"Job work: {vendor['name']}", warehouse_type="transit")["id"])

    def _challan(self, tid: str, cid: str, sc_id: str, direction: str, data: Dict[str, Any], actor: str) -> str:
        challan_id = new_id("mch")
        self._insert("mfg_challans", {
            "id": challan_id, "tenant_id": tid, "company_id": cid, "sc_id": sc_id, "direction": direction,
            "challan_no": self.numbering.next_number(tid, cid, "JWC"), "challan_date": iso_date(data.get("challan_date") or today_iso(), "challan_date"),
            **{k: str(data.get(k) or "") for k in ("vendor_challan_no", "vehicle_no", "eway_bill_no")}, "created_by": actor, "created_at": self.now(),
        })
        return challan_id

    def _challan_line(self, tid: str, challan_id: str, item_id: str, qty: Decimal, value: Decimal, batch_no: Optional[str]) -> None:
        self._insert("mfg_challan_lines", {
            "id": new_id("mcl"), "tenant_id": tid, "challan_id": challan_id, "item_id": item_id, "qty": qty, "value": value, "batch_no": batch_no or None})
