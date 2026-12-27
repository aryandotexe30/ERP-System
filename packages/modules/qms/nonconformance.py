from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.qms.common import (
    ACC_INVENTORY, ACC_LOSS, ACC_PAYABLE, ZERO, choice, new_id, positive_qty, present, required, round_money, text, to_decimal,
)
from packages.modules.qms.inspections import JOB_CARD, InspectionsMixin

DISPOSITIONS = ("use_as_is", "rework", "return_to_vendor", "scrap")
SEVERITIES = ("minor", "major", "critical")


class NonConformanceMixin(InspectionsMixin):
    """Non-conformance reports and what happens to the rejected units."""

    def list_ncrs(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self._label(tid, self._rows("qms_ncrs", tid, "created_at DESC, ncr_no DESC", company_id=cid))

    def get_ncr(self, tid: str, cid: str, ncr_id: str) -> Dict[str, Any]:
        row = self._label(tid, [self._get("qms_ncrs", tid, ncr_id, "NCR", cid)])[0]
        row["serial_nos"] = json.loads(row["serial_nos"])
        inspection = self.db.fetchone("SELECT insp_no FROM qms_inspections WHERE tenant_id = ? AND id = ?", (tid, row["inspection_id"] or ""))
        return {
            **row, "insp_no": inspection["insp_no"] if inspection else "",
            "created_by_name": self._user_name(tid, row["created_by"]), "decided_by_name": self._user_name(tid, row["decided_by"]),
            "reinspections": [present(r) for r in self._rows("qms_inspections", tid, "created_at", ref_type="qms_ncr", ref_id=ncr_id)],
        }

    def create_ncr(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Report a problem found outside an inspection. Units in stock can be quarantined with it."""
        required(data, "defect")
        with self.db.transaction(tid):
            values: Dict[str, Any] = {
                "source": "manual", "defect": text(data["defect"]), "description": text(data.get("description")),
                "severity": choice(data.get("severity") or "major", "severity", SEVERITIES), "ref_no": text(data.get("ref_no")),
            }
            quarantine_from = None
            if data.get("item_id"):
                item = self._item(tid, cid, data["item_id"])
                values.update(item_id=item["id"], batch_no=text(data.get("batch_no")) or None, qty=positive_qty(data.get("qty"), "Quantity"))
                if data.get("quarantine"):
                    if item["track_batch"] and not values["batch_no"]:
                        raise ValueError(f"{item['sku']} is batch-tracked: enter a batch number")
                    if item["track_serial"]:
                        raise ValueError(f"{item['sku']} is serial-tracked: open an inspection for the serial numbers instead")
                    quarantine_from = self._warehouse(tid, cid, data.get("warehouse_id"))
                    if self._on_hand(tid, cid, item["id"], quarantine_from, values["batch_no"]) < values["qty"]:
                        raise ValueError(f"There is not that much {item['sku']} in this warehouse to quarantine")
                    values.update(warehouse_id=quarantine_from, held_qty=values["qty"])
            ncr_id = self._raise_ncr(tid, cid, values, actor)
            if quarantine_from:
                quarantine = self._warehouse(tid, cid, None, "QUAR")
                if quarantine_from == quarantine:
                    self._update("qms_ncrs", tid, ncr_id, {"warehouse_id": self._warehouse(tid, cid, None)})
                else:
                    self._transfer(tid, cid, values["item_id"], quarantine_from, quarantine, values["qty"], values["batch_no"], [], ("qms_ncr", ncr_id), actor)
        return self.get_ncr(tid, cid, ncr_id)

    def decide_ncr(self, tid: str, cid: str, ncr_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Settle the rejected units: use as is, rework and inspect again, return to the supplier, or scrap."""
        action = choice(data.get("disposition"), "disposition", DISPOSITIONS)
        note = text(data.get("note"))
        concession = False
        with self.db.transaction(tid):
            ncr = self._get("qms_ncrs", tid, ncr_id, "NCR", cid)
            if ncr["status"] != "open":
                raise ValueError(f"{ncr['ncr_no']} is already {'in rework' if ncr['status'] == 'rework' else 'closed'}")
            held, serials, ref = to_decimal(ncr["held_qty"]), json.loads(ncr["serial_nos"]), ("qms_ncr", ncr_id)
            done: Dict[str, Any] = {"disposition": action, "disposition_note": note, "decided_by": actor, "decided_at": self.now()}
            if action == "use_as_is":
                if not note:
                    raise ValueError("Say why the units can be used as they are")
                self._unblock_batch(tid, cid, ncr, actor)
                self._release(tid, cid, ncr, held, serials, ref, actor)
                done.update(held_qty=ZERO, batch_blocked=0)
                concession = ncr["ref_type"] == JOB_CARD
            elif action == "rework":
                self._start_rework(tid, cid, ncr, held, serials, actor)
                done.update(status="rework", held_qty=ZERO)
            else:
                if action == "return_to_vendor" and (ncr["party_type"] != "vendor" or held <= 0):
                    raise ValueError("Only quarantined units from a supplier's delivery can be returned")
                if held > 0:
                    done.update(self._write_off(tid, cid, ncr, held, serials, action, actor))
            self._update("qms_ncrs", tid, ncr_id, done)
            if action != "rework":
                self._close_ncr(tid, ncr_id, {})
            if action == "scrap" and ncr["source"] == "inspection" and ncr["gate"] == "pre_dispatch":
                self._inspect_replacements(tid, cid, ncr, actor)
            self._log(tid, actor, f"ncr_{action}", "qms_ncr", ncr_id, {"held_qty": held, "note": note})
        if concession:
            self.events.publish(events_schema.QMS_INSPECTION_PASSED, {
                "id": ncr["inspection_id"], "company_id": cid, "status": "concession", "item_id": ncr["item_id"], "batch_no": ncr["batch_no"],
                "qty_accepted": float(ncr["qty"]), "qty_rejected": 0.0, "ref_type": ncr["ref_type"], "ref_id": ncr["ref_id"], "ncr_id": ncr_id,
            }, tenant_id=tid)
        return self.get_ncr(tid, cid, ncr_id)

    # ── Internals ──────────────────────────────────────────────────────────
    def _raise_ncr(self, tid: str, cid: str, values: Dict[str, Any], actor: str) -> str:
        ncr_id = new_id("ncr")
        self._insert("qms_ncrs", {
            "id": ncr_id, "tenant_id": tid, "company_id": cid, "ncr_no": self.numbering.next_number(tid, cid, "NCR"),
            "created_by": actor, "created_at": self.now(), **values,
        })
        self._log(tid, actor, "ncr_raised", "qms_ncr", ncr_id, {"defect": values["defect"], "source": values["source"]})
        return ncr_id

    def _close_ncr(self, tid: str, ncr_id: str, values: Dict[str, Any]) -> None:
        self._update("qms_ncrs", tid, ncr_id, {"status": "closed", **values})

    def _start_rework(self, tid: str, cid: str, ncr: Dict[str, Any], held: Decimal, serials: List[str], actor: str) -> None:
        if not ncr["item_id"]:
            raise ValueError("This NCR has no item to rework")
        if ncr["batch_blocked"]:
            self._require_batch_release()  # find out now, not when the reworked units pass
        first = self.db.fetchone("SELECT * FROM qms_inspections WHERE tenant_id = ? AND id = ?", (tid, ncr["inspection_id"] or "")) or {}
        gate = ncr["gate"] or "final"
        item = self._item(tid, cid, ncr["item_id"])
        operation = first.get("operation", "")
        inspection_id = self._open_inspection(tid, cid, gate, item, to_decimal(ncr["qty"]), self._match_template(tid, cid, gate, item, operation), {
            "ref_type": "qms_ncr", "ref_id": ncr["id"], "ref_no": ncr["ncr_no"], "origin_ref_type": ncr["ref_type"], "origin_ref_id": ncr["ref_id"],
            "party_type": ncr["party_type"], "party_id": ncr["party_id"], "party_name": ncr["party_name"], "batch_no": ncr["batch_no"],
            "serial_nos": serials, "warehouse_id": ncr["warehouse_id"], "unit_cost": ncr["unit_cost"], "operation": operation,
        }, actor=actor)
        self._update("qms_inspections", tid, inspection_id, {"held_qty": held})

    def _inspect_replacements(self, tid: str, cid: str, ncr: Dict[str, Any], actor: str) -> None:
        """The order still needs these units, so the ones that replace them go through the gate too."""
        item = self._item(tid, cid, ncr["item_id"])
        self._open_inspection(tid, cid, "pre_dispatch", item, to_decimal(ncr["qty"]), self._match_template(tid, cid, "pre_dispatch", item), {
            **{k: ncr[k] for k in ("ref_type", "ref_id", "party_type", "party_id", "party_name", "warehouse_id")},
            "ref_no": f"{ncr['ref_no']} (replaces {ncr['ncr_no']})",
        }, actor=actor)

    def _write_off(self, tid: str, cid: str, ncr: Dict[str, Any], held: Decimal, serials: List[str], action: str, actor: str) -> Dict[str, Any]:
        """Take the units out of quarantine for good. A return is claimed at the supplier's price; the rest is a loss."""
        ref = ("qms_ncr", ncr["id"])
        cost = self._remove(tid, cid, ncr["item_id"], self._warehouse(tid, cid, None, "QUAR"), held, ncr["batch_no"], serials, ref, actor)
        claim = round_money(held * to_decimal(ncr["unit_cost"])) if action == "return_to_vendor" and ncr["unit_cost"] else ZERO
        label = f"Returned to {ncr['party_name']}" if action == "return_to_vendor" else "Scrapped"
        journal = self._journal(tid, cid, [(ACC_PAYABLE, claim), (ACC_LOSS, cost - claim), (ACC_INVENTORY, -cost)], f"{label}: {ncr['ncr_no']}", ref, actor)
        return {"held_qty": ZERO, "loss_value": cost - claim, "journal_id": journal}

    def _require_batch_release(self) -> Any:
        release = getattr(self.inventory, "release_batch", None)
        if not release:
            raise ValueError("The whole batch is blocked, and Inventory cannot unblock a batch yet. Return or scrap it for now")
        return release

    def _unblock_batch(self, tid: str, cid: str, ncr: Dict[str, Any], actor: str) -> None:
        """Lift the block this NCR put on the batch, unless another open NCR also blocks it."""
        if not ncr["batch_blocked"]:
            return
        others = self._rows("qms_ncrs", tid, item_id=ncr["item_id"], batch_no=ncr["batch_no"], batch_blocked=1)
        if not any(o["id"] != ncr["id"] and o["status"] != "closed" for o in others):
            self._require_batch_release()(tid, cid, ncr["item_id"], ncr["batch_no"], f"Released by {ncr['ncr_no']}", actor)
