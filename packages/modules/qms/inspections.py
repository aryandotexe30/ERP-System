from __future__ import annotations

import json
import logging
import math
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.qms.common import (
    ZERO, choice, iso_date, new_id, number, plain, positive_qty, present, required, round_qty, text, text_list, to_decimal,
)
from packages.modules.qms.plans import CHECK_COLUMNS, GATES, PlansMixin

logger = logging.getLogger(__name__)

# Published by Manufacturing when an operation that needs a quality check is finished. It waits for
# QMS_INSPECTION_PASSED or QMS_INSPECTION_FAILED with this ref_type and the job card's id as ref_id.
JOB_CARD_QC_REQUESTED = "mfg.job_card.qc_requested"
JOB_CARD = "mfg_job_card"


class InspectionsMixin(PlansMixin):
    """The inspection gates, stock on hold, readings and accept/reject decisions."""

    # ── Gates: other modules' events ───────────────────────────────────────
    def on_goods_received(self, envelope: Dict[str, Any]) -> None:
        """Incoming gate. A receipt marked for QC hold is inspected even when no template matches."""
        tid, grn = envelope["tenant_id"], envelope["payload"]
        cid = grn["company_id"]
        vendor = self._party_name(tid, cid, "vendor", grn["vendor_id"])
        for line in grn["lines"]:
            try:  # one bad line must not leave the others uninspected
                with self.db.transaction(tid):
                    item = self._item(tid, cid, line["item_id"])
                    template = self._match_template(tid, cid, "incoming", item)
                    if not template and not grn["qc_hold"]:
                        continue
                    self._open_inspection(tid, cid, "incoming", item, to_decimal(line["qty_received"]), template, {
                        "ref_type": "grn", "ref_id": grn["id"], "ref_line_id": line["id"], "ref_no": grn["grn_no"],
                        "party_type": "vendor", "party_id": grn["vendor_id"], "party_name": vendor, "batch_no": line["batch_no"],
                        "warehouse_id": grn["warehouse_id"], "unit_cost": line["unit_cost"],
                        "batch_blocked": bool(grn["qc_hold"] and line["batch_no"]),  # Procurement blocks the batch on a QC hold
                    }, hold=bool(grn["qc_hold"] or template["hold_stock"]), actor=grn["created_by"] or "system")
            except Exception:
                logger.exception("Could not open the incoming inspection for %s line %s", grn["grn_no"], line["id"])

    def on_job_card_ready(self, envelope: Dict[str, Any]) -> None:
        """In-process gate. The operation asked for a check, so it gets one even without a template."""
        tid, card = envelope["tenant_id"], envelope["payload"]
        cid = card["company_id"]
        if to_decimal(card["qty_good"]) <= 0:
            return
        with self.db.transaction(tid):
            if self._rows("qms_inspections", tid, ref_type=JOB_CARD, ref_id=card["id"], status="pending"):
                return
            order = self.services["manufacturing"].get_work_order(tid, cid, card["wo_id"])
            item = self._item(tid, cid, order["item_id"])
            self._open_inspection(tid, cid, "in_process", item, to_decimal(card["qty_good"]),
                                  self._match_template(tid, cid, "in_process", item, card["name"]), {
                "ref_type": JOB_CARD, "ref_id": card["id"], "ref_no": f"{order['wo_no']} · {card['name']}",
                "operation": card["name"], "batch_no": order.get("batch_no"),
            })

    def on_stock_moved(self, envelope: Dict[str, Any]) -> None:
        """Finished-goods gate. Each receipt from production is held as it arrives, before anyone can use it."""
        tid, entry = envelope["tenant_id"], envelope["payload"]
        if entry["movement_type"] != "production" or to_decimal(entry["qty_delta"]) <= 0:
            return
        cid, qty = entry["company_id"], to_decimal(entry["qty_delta"])
        with self.db.transaction(tid):
            item = self._item(tid, cid, entry["item_id"])
            template = self._match_template(tid, cid, "final", item)
            if not template:
                return
            serials = [entry["serial_no"]] if entry["serial_no"] else []
            for row in self._rows("qms_inspections", tid, ref_type=entry["ref_type"], ref_id=entry["ref_id"], item_id=item["id"], gate="final", status="pending"):
                started = any(c["result"] for c in self._rows("qms_inspection_checks", tid, inspection_id=row["id"]))
                if row["batch_no"] == entry["batch_no"] and row["warehouse_id"] == entry["warehouse_id"] and not started:
                    total = to_decimal(row["qty"]) + qty
                    self._update("qms_inspections", tid, row["id"], {
                        "qty": total, "sample_qty": self._sample_size(template, total), "serial_nos": json.loads(row["serial_nos"]) + serials,
                    })
                    if template["hold_stock"]:
                        self._hold(tid, cid, row["id"], qty, serials, "system")
                    return
            maker = self.services.get("manufacturing")
            ref_no = maker.get_work_order(tid, cid, entry["ref_id"])["wo_no"] if maker and entry["ref_type"] == "mfg_work_order" else ""
            self._open_inspection(tid, cid, "final", item, qty, template, {
                "ref_type": entry["ref_type"] or "manual", "ref_id": entry["ref_id"] or "", "ref_no": ref_no,
                "batch_no": entry["batch_no"], "warehouse_id": entry["warehouse_id"], "serial_nos": serials,
            }, hold=bool(template["hold_stock"]))

    def on_order_confirmed(self, envelope: Dict[str, Any]) -> None:
        """Pre-dispatch gate. Inspections open with the order, for items that have a pre-dispatch template."""
        tid, order = envelope["tenant_id"], envelope["payload"]
        cid = order["company_id"]
        with self.db.transaction(tid):
            for line in order["lines"]:
                item = self.inventory.get_item(tid, line["item_id"])
                template = self._match_template(tid, cid, "pre_dispatch", item) if item else None
                if template:
                    self._open_inspection(tid, cid, "pre_dispatch", item, to_decimal(line["qty"]), template, {
                        "ref_type": "sales_order", "ref_id": order["id"], "ref_line_id": line["id"], "ref_no": order["order_no"],
                        "party_type": "customer", "party_id": order["customer_id"], "party_name": order["customer_name"],
                        "warehouse_id": self._warehouse(tid, cid, None),
                    })

    def on_dispatched(self, envelope: Dict[str, Any]) -> None:
        """Sales asks for clearance before it ships. This reports a dispatch that got past it anyway."""
        tid, delivery = envelope["tenant_id"], envelope["payload"]["delivery"]
        with self.db.transaction(tid):
            for row in self._blocking(tid, delivery["order_id"]):
                if row["status"] == "pending":
                    self._update("qms_inspections", tid, row["id"], {"status": "missed", "remarks": f"Shipped on {delivery['challan_no']} before inspection"})
                self._raise_ncr(tid, row["company_id"], {
                    **self._ncr_origin(row), "source": "dispatch", "qty": to_decimal(row["qty"]), "severity": "critical",
                    "defect": "Shipped without quality clearance",
                    "description": f"{row['insp_no']} was {row['status']} when {delivery['challan_no']} left.",
                }, "system")

    def dispatch_clearance(self, tid: str, cid: str, order_id: str) -> Dict[str, Any]:
        """Whether a sales order may ship. Sales calls this before it issues stock."""
        blocking = [r for r in self._blocking(tid, order_id) if r["company_id"] == cid]
        return {"cleared": not blocking, "waiting_for": [{"insp_no": r["insp_no"], "item_id": r["item_id"], "status": r["status"]} for r in blocking]}

    def _blocking(self, tid: str, order_id: str) -> List[Dict[str, Any]]:
        """Inspections of an order that are undecided, or whose rejected units are not settled, however often re-inspected."""
        order = {"ref_type": "sales_order", "ref_id": order_id}
        out = self._rows("qms_inspections", tid, "created_at", status="pending", **order)
        for ncr in self._rows("qms_ncrs", tid, "created_at", source="inspection", **order):
            if ncr["status"] != "closed":
                out.append(self._get("qms_inspections", tid, ncr["inspection_id"], "Inspection"))
        return out

    # ── Reading ────────────────────────────────────────────────────────────
    def list_inspections(self, tid: str, cid: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"status": status} if status else {}
        rows = self._rows("qms_inspections", tid, "created_at DESC, insp_no DESC", company_id=cid, **where)
        return self._label(tid, rows)

    def get_inspection(self, tid: str, cid: str, inspection_id: str) -> Dict[str, Any]:
        row = self._label(tid, [self._get("qms_inspections", tid, inspection_id, "Inspection", cid)])[0]
        row["serial_nos"] = json.loads(row["serial_nos"])
        checks = [present(c) for c in self._rows("qms_inspection_checks", tid, "seq", inspection_id=inspection_id)]
        for check in checks:
            check["readings"] = json.loads(check["readings"])
            tool = self.db.fetchone("SELECT code FROM qms_equipment WHERE tenant_id = ? AND id = ?", (tid, check["equipment_id"] or ""))
            check["equipment"] = tool["code"] if tool else ""
        template = self.db.fetchone("SELECT code, name FROM qms_templates WHERE tenant_id = ? AND id = ?", (tid, row["template_id"] or ""))
        return {
            **row, "checks": checks, "template_name": template["name"] if template else "",
            "inspected_by_name": self._user_name(tid, row["inspected_by"]),
            "ncrs": [present(n) for n in self._rows("qms_ncrs", tid, "created_at", inspection_id=inspection_id)],
        }

    # ── Writing ────────────────────────────────────────────────────────────
    def create_inspection(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Inspect stock on request, outside the automatic gates."""
        required(data, "item_id", "qty", "gate")
        gate = choice(data["gate"], "gate", GATES)
        qty = positive_qty(data["qty"], "Quantity")
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            batch = text(data.get("batch_no")) or None
            if item["track_batch"] and not batch:
                raise ValueError(f"{item['sku']} is batch-tracked: enter a batch number")
            serials = text_list(data.get("serial_nos"))
            if item["track_serial"] and Decimal(len(set(serials))) != qty:
                raise ValueError(f"{item['sku']} is serial-tracked: enter {plain(qty)} different serial numbers")
            warehouse = self._warehouse(tid, cid, data.get("warehouse_id"))
            if warehouse == self._warehouse(tid, cid, None, "QUAR"):
                raise ValueError("Choose the warehouse the stock belongs in, not quarantine")
            hold = bool(data.get("hold_stock"))
            if hold and self._on_hand(tid, cid, item["id"], warehouse, batch) < qty:
                raise ValueError(f"There is not that much {item['sku']} in this warehouse to hold")
            template = (self._get("qms_templates", tid, data["template_id"], "Template", cid) if data.get("template_id")
                        else self._match_template(tid, cid, gate, item, text(data.get("operation"))))
            inspection_id = self._open_inspection(tid, cid, gate, item, qty, template, {
                "batch_no": batch, "serial_nos": serials, "warehouse_id": warehouse, "operation": text(data.get("operation")),
                "ref_no": text(data.get("ref_no")),
            }, hold=hold, actor=actor)
        return self.get_inspection(tid, cid, inspection_id)

    def record_results(self, tid: str, cid: str, inspection_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Save readings. Can be repeated until the inspection is decided."""
        with self.db.transaction(tid):
            inspection = self._pending(tid, cid, inspection_id)
            self._save_results(tid, cid, inspection, data)
        return self.get_inspection(tid, cid, inspection_id)

    def decide_inspection(self, tid: str, cid: str, inspection_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Accept or reject. Accepted stock leaves quarantine; rejected stock stays there under a new NCR."""
        with self.db.transaction(tid):
            inspection = self._pending(tid, cid, inspection_id)
            self._save_results(tid, cid, inspection, data)
            inspection = self._pending(tid, cid, inspection_id)
            checks = self._rows("qms_inspection_checks", tid, "seq", inspection_id=inspection_id)
            missing = [c["name"] for c in checks if not c["result"]]
            if missing:
                raise ValueError(f"Record a result first for: {', '.join(missing)}")
            failed = [c for c in checks if c["result"] == "fail"]
            qty = to_decimal(inspection["qty"])
            if data.get("qty_accepted") in (None, ""):
                if not checks:
                    raise ValueError("Enter how many units are accepted")
                accepted = ZERO if failed else qty
            else:
                accepted = round_qty(number(data["qty_accepted"], "Accepted quantity"))
            rejected = qty - accepted
            if rejected < 0:
                raise ValueError(f"Only {plain(qty)} were up for inspection")
            origin = inspection["origin_ref_type"] or inspection["ref_type"]
            if origin == JOB_CARD and accepted and rejected:
                raise ValueError("An operation passes or fails as a whole. Accept all the units or none")
            remarks = text(data.get("remarks")) or inspection["remarks"]
            if not rejected and any(c["is_critical"] for c in failed):
                raise ValueError(f"{next(c['name'] for c in failed if c['is_critical'])} is critical and failed. Reject the units; the NCR can still allow their use")
            if not rejected and failed and not remarks:
                raise ValueError("Say in the remarks why units with a failed check are accepted")
            serials = json.loads(inspection["serial_nos"])
            bad_serials = text_list(data.get("rejected_serials")) if accepted else serials
            if serials and rejected and (Decimal(len(set(bad_serials))) != rejected or not set(bad_serials) <= set(serials)):
                raise ValueError(f"Enter the {plain(rejected)} serial numbers that are rejected")

            status = "passed" if not rejected else "failed" if not accepted else "partial"
            now = self.now()
            self._update("qms_inspections", tid, inspection_id, {
                "status": status, "qty_accepted": accepted, "qty_rejected": rejected, "held_qty": ZERO, "remarks": remarks,
                "inspected_by": actor, "inspected_at": now,
            })
            good_serials = [s for s in serials if s not in bad_serials] if rejected else serials
            held = to_decimal(inspection["held_qty"])
            ref = ("qms_inspection", inspection_id)
            parent = self._get("qms_ncrs", tid, inspection["ref_id"], "NCR") if inspection["ref_type"] == "qms_ncr" else None
            if parent and accepted:
                self._unblock_batch(tid, cid, parent, parent["ncr_no"], actor)
            if accepted:
                self._unblock_batch(tid, cid, inspection, inspection["insp_no"], actor)
                self._release(tid, cid, inspection, max(ZERO, held - rejected), good_serials, ref, actor)
            ncr_id = None
            if rejected:
                ncr_id = self._reject(tid, cid, inspection, failed, rejected, min(held, rejected), bad_serials, status == "failed", data, actor)
            if parent:
                self._close_ncr(tid, parent["id"], {"batch_blocked": 0})
            self._log(tid, actor, f"inspection_{status}", "qms_inspection", inspection_id, {"accepted": accepted, "rejected": rejected})
        self._announce(tid, inspection_id, passed=not rejected, ncr_id=ncr_id)
        return self.get_inspection(tid, cid, inspection_id)

    def waive_inspection(self, tid: str, cid: str, inspection_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Let units through without inspecting them. Needs approval rights and a reason."""
        required(data, "reason")
        with self.db.transaction(tid):
            inspection = self._pending(tid, cid, inspection_id)
            if inspection["ref_type"] == "qms_ncr":
                raise ValueError("Reworked units must be inspected again")
            self._update("qms_inspections", tid, inspection_id, {
                "status": "waived", "remarks": text(data["reason"]), "qty_accepted": inspection["qty"], "held_qty": ZERO,
                "inspected_by": actor, "inspected_at": self.now(),
            })
            self._unblock_batch(tid, cid, inspection, inspection["insp_no"], actor)
            self._release(tid, cid, inspection, to_decimal(inspection["held_qty"]), json.loads(inspection["serial_nos"]), ("qms_inspection", inspection_id), actor)
            self._log(tid, actor, "inspection_waived", "qms_inspection", inspection_id, {"reason": text(data["reason"])})
        self._announce(tid, inspection_id, passed=True)
        return self.get_inspection(tid, cid, inspection_id)

    # ── Internals ──────────────────────────────────────────────────────────
    def _pending(self, tid: str, cid: str, inspection_id: str) -> Dict[str, Any]:
        row = self._get("qms_inspections", tid, inspection_id, "Inspection", cid)
        if row["status"] != "pending":
            raise ValueError(f"{row['insp_no']} is already {row['status']}")
        return row

    @staticmethod
    def _sample_size(template: Optional[Dict[str, Any]], qty: Decimal) -> Decimal:
        value = to_decimal(template["sample_value"]) if template else ZERO
        if not template or template["sample_method"] == "all":
            return qty
        wanted = value if template["sample_method"] == "fixed" else Decimal(math.ceil(qty * value / 100))
        return min(qty, wanted)

    def _open_inspection(self, tid: str, cid: str, gate: str, item: Dict[str, Any], qty: Decimal, template: Optional[Dict[str, Any]],
                         values: Dict[str, Any], hold: bool = False, actor: str = "system") -> str:
        inspection_id = new_id("qin")
        self._insert("qms_inspections", {
            "id": inspection_id, "tenant_id": tid, "company_id": cid, "insp_no": self.numbering.next_number(tid, cid, "QC"), "gate": gate,
            "template_id": template["id"] if template else None, "template_version": template["version"] if template else None,
            "item_id": item["id"], "qty": qty, "sample_qty": self._sample_size(template, qty), "created_at": self.now(), **values,
        })
        for check in self._rows("qms_template_checks", tid, "seq", template_id=template["id"]) if template else []:
            self._insert("qms_inspection_checks", {
                "id": new_id("qic"), "tenant_id": tid, "inspection_id": inspection_id, **{c: check[c] for c in CHECK_COLUMNS},
            })
        if hold:
            self._hold(tid, cid, inspection_id, qty, values.get("serial_nos") or [], actor)
        return inspection_id

    def _hold(self, tid: str, cid: str, inspection_id: str, qty: Decimal, serials: List[str], actor: str) -> None:
        """Move the units into quarantine. Units that have already left the warehouse cannot be held."""
        row = self._get("qms_inspections", tid, inspection_id, "Inspection")
        quarantine = self._warehouse(tid, cid, None, "QUAR")
        if row["warehouse_id"] in self._quarantine_warehouses(tid, cid):  # received straight into quarantine
            self._transfer(tid, cid, row["item_id"], row["warehouse_id"], quarantine, qty, row["batch_no"], serials, ("qms_inspection", inspection_id), actor)
            self._update("qms_inspections", tid, inspection_id, {"held_qty": to_decimal(row["held_qty"]) + qty, "warehouse_id": self._warehouse(tid, cid, None)})
            return
        found = min(qty, self._on_hand(tid, cid, row["item_id"], row["warehouse_id"], row["batch_no"]))
        self._transfer(tid, cid, row["item_id"], row["warehouse_id"], quarantine, found, row["batch_no"], serials, ("qms_inspection", inspection_id), actor)
        self._update("qms_inspections", tid, inspection_id, {"held_qty": to_decimal(row["held_qty"]) + found})

    def _release(self, tid: str, cid: str, row: Dict[str, Any], qty: Decimal, serials: List[str], ref: Any, actor: str) -> None:
        if qty > 0:
            self._transfer(tid, cid, row["item_id"], self._warehouse(tid, cid, None, "QUAR"), row["warehouse_id"], qty, row["batch_no"], serials, ref, actor)

    def _save_results(self, tid: str, cid: str, inspection: Dict[str, Any], data: Dict[str, Any]) -> None:
        checks = {c["id"]: c for c in self._rows("qms_inspection_checks", tid, inspection_id=inspection["id"])}
        for entry in data.get("checks") or []:
            check = checks.get(entry.get("id"))
            if not check:
                raise KeyError(f"Check not found: {entry.get('id')}")
            values: Dict[str, Any] = {"remark": text(entry.get("remark"))}
            if "equipment_id" in entry and (entry["equipment_id"] or None) != check["equipment_id"]:
                values["equipment_id"] = self._usable_equipment(tid, cid, entry["equipment_id"]) if entry["equipment_id"] else None
            if check["kind"] == "numeric":
                readings = [number(r, check["name"], None) for r in text_list(entry.get("readings"))]
                low, high = check["min_value"], check["max_value"]
                inside = all((low is None or r >= to_decimal(low)) and (high is None or r <= to_decimal(high)) for r in readings)
                values.update(readings=[float(r) for r in readings], result="" if not readings else "pass" if inside else "fail")
            else:
                values["result"] = choice(entry.get("result") or "", check["name"], ("", "pass", "fail"))
            self._update("qms_inspection_checks", tid, check["id"], values)
        if text(data.get("batch_no")) and not inspection["batch_no"]:
            self._update("qms_inspections", tid, inspection["id"], {"batch_no": text(data["batch_no"])})
        if data.get("warehouse_id") and inspection["warehouse_id"] and to_decimal(inspection["held_qty"]) in (ZERO, to_decimal(inspection["qty"])):
            target = self._warehouse(tid, cid, data["warehouse_id"])
            if target in self._quarantine_warehouses(tid, cid):
                raise ValueError("Choose the warehouse the stock belongs in, not quarantine")
            self._update("qms_inspections", tid, inspection["id"], {"warehouse_id": target})

    def _reject(self, tid: str, cid: str, inspection: Dict[str, Any], failed: List[Dict[str, Any]], rejected: Decimal, held: Decimal,
                serials: List[str], whole_lot: bool, data: Dict[str, Any], actor: str) -> str:
        """Quarantine what is not there already, block a wholly failed batch, and raise the NCR."""
        origin = self._ncr_origin(inspection)
        if held < rejected and inspection["warehouse_id"]:
            more = min(rejected - held, self._on_hand(tid, cid, inspection["item_id"], inspection["warehouse_id"], inspection["batch_no"]))
            self._transfer(tid, cid, inspection["item_id"], inspection["warehouse_id"], self._warehouse(tid, cid, None, "QUAR"), more,
                           inspection["batch_no"], serials, ("qms_inspection", inspection["id"]), actor)
            held += more
        defect = text(data.get("defect")) or ", ".join(c["name"] for c in failed) or "Rejected at inspection"
        block = bool(whole_lot and inspection["batch_no"] and inspection["warehouse_id"])
        if block:
            self.inventory.quarantine_batch(tid, cid, inspection["item_id"], inspection["batch_no"], f"{inspection['insp_no']}: {defect}", actor)
        return self._raise_ncr(tid, cid, {
            **origin, "source": "inspection", "qty": rejected, "held_qty": held, "serial_nos": serials, "batch_blocked": block,
            "severity": choice(data.get("severity") or ("critical" if any(c["is_critical"] for c in failed) else "major"), "severity", ("minor", "major", "critical")),
            "defect": defect, "description": text(data.get("remarks")),
        }, actor)

    @staticmethod
    def _ncr_origin(inspection: Dict[str, Any]) -> Dict[str, Any]:
        """What an NCR copies from its inspection. A re-inspection hands on the first inspection's reference."""
        out = {k: inspection[k] for k in ("gate", "ref_no", "party_type", "party_id", "party_name", "item_id", "batch_no", "warehouse_id", "unit_cost")}
        again = inspection["ref_type"] == "qms_ncr"
        return {
            **out, "inspection_id": inspection["id"],
            "ref_type": inspection["origin_ref_type"] if again else inspection["ref_type"],
            "ref_id": inspection["origin_ref_id"] if again else inspection["ref_id"],
        }

    def _announce(self, tid: str, inspection_id: str, passed: bool, ncr_id: Optional[str] = None) -> None:
        row = present(self._get("qms_inspections", tid, inspection_id, "Inspection"))
        origin = self._ncr_origin(row)
        self.events.publish(events_schema.QMS_INSPECTION_PASSED if passed else events_schema.QMS_INSPECTION_FAILED, {
            **{k: row[k] for k in ("id", "company_id", "insp_no", "gate", "status", "item_id", "batch_no", "qty", "qty_accepted", "qty_rejected")},
            "ref_type": origin["ref_type"], "ref_id": origin["ref_id"], "ncr_id": ncr_id,
        }, tenant_id=tid)

    # ── Overview ───────────────────────────────────────────────────────────
    def summary(self, tid: str, cid: str, date_from: Optional[str] = None) -> Dict[str, Any]:
        """Counts for the top of the screen, plus supplier quality and the most common defects."""
        since = iso_date(date_from, "From") if date_from else ""
        rows = [present(r) for r in self._rows("qms_inspections", tid, company_id=cid)]
        decided = [r for r in rows if r["status"] in ("passed", "partial", "failed") and r["inspected_at"][:10] >= since]
        first = [r for r in decided if r["ref_type"] != "qms_ncr"]
        ncrs = [present(n) for n in self._rows("qms_ncrs", tid, company_id=cid)]
        suppliers: Dict[str, Dict[str, Any]] = {}
        for r in first:
            if r["party_type"] == "vendor":
                s = suppliers.setdefault(r["party_id"], {"vendor_id": r["party_id"], "name": r["party_name"], "lots": 0, "lots_passed": 0, "qty": 0.0, "qty_rejected": 0.0})
                s["lots"] += 1
                s["lots_passed"] += r["status"] == "passed"
                s["qty"] += r["qty"]
                s["qty_rejected"] += r["qty_rejected"]
        for s in suppliers.values():
            s["reject_pct"] = round(s["qty_rejected"] / s["qty"] * 100, 2)
        defects: Dict[str, int] = {}
        for n in ncrs:
            if n["created_at"][:10] >= since:
                defects[n["defect"]] = defects.get(n["defect"], 0) + 1
        return {
            "pending": {g: sum(1 for r in rows if r["status"] == "pending" and r["gate"] == g) for g in GATES},
            "open_ncrs": sum(1 for n in ncrs if n["status"] != "closed"),
            "missed_dispatches": sum(1 for r in rows if r["status"] == "missed"),
            "first_pass_pct": round(sum(1 for r in first if r["status"] == "passed") / len(first) * 100, 1) if first else None,
            "suppliers": sorted(suppliers.values(), key=lambda s: -s["reject_pct"]),
            "defects": [{"defect": d, "count": c} for d, c in sorted(defects.items(), key=lambda x: -x[1])[:10]],
        }
