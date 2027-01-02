from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from packages.modules.qms.common import choice, iso_date, new_id, number, present, required, text, today_iso
from packages.modules.qms.improvement import ImprovementMixin

DUE_SOON_DAYS = 30


class CalibrationMixin(ImprovementMixin):
    """Measuring equipment, when it was last proven right, and what it measured since."""

    def list_equipment(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{**e, "state": self._equipment_state(e)} for e in self._rows("qms_equipment", tid, "code", company_id=cid)]

    def get_equipment(self, tid: str, cid: str, equipment_id: str) -> Dict[str, Any]:
        row = self._get("qms_equipment", tid, equipment_id, "Equipment", cid)
        history = self._rows("qms_calibrations", tid, "calibrated_on DESC, created_at DESC", equipment_id=equipment_id)
        return {**row, "state": self._equipment_state(row), "calibrations": history, "in_doubt": self._in_doubt(tid, equipment_id, history)}

    def create_equipment(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "code", "name", "interval_days")
        code = text(data["code"]).upper()
        days = number(data["interval_days"], "Calibration interval", exclusive=True)
        if days != int(days) or days > 3650:
            raise ValueError("Calibration interval must be a whole number of days, up to 3650")
        with self.db.transaction(tid):
            if self._rows("qms_equipment", tid, company_id=cid, code=code):
                raise ValueError(f"Equipment {code} already exists")
            equipment_id = new_id("qeq")
            self._insert("qms_equipment", {
                "id": equipment_id, "tenant_id": tid, "company_id": cid, "code": code, "name": text(data["name"]), "serial_no": text(data.get("serial_no")),
                "location": text(data.get("location")), "measuring_range": text(data.get("measuring_range")), "interval_days": int(days), "created_at": self.now(),
            })
            self._log(tid, actor, "equipment_added", "qms_equipment", equipment_id, {"code": code})
        return self.get_equipment(tid, cid, equipment_id)

    def record_calibration(self, tid: str, cid: str, equipment_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """`adjusted` means it was found wrong and corrected: it can be used again, but earlier readings are in doubt."""
        required(data, "calibrated_on")
        done_on = iso_date(data["calibrated_on"], "Calibrated on")
        result = choice(data.get("result"), "result", ("passed", "adjusted", "failed"))
        if done_on > today_iso():
            raise ValueError("The calibration date is in the future")
        with self.db.transaction(tid):
            equipment = self._get("qms_equipment", tid, equipment_id, "Equipment", cid)
            if equipment["status"] == "retired":
                raise ValueError(f"{equipment['code']} is retired")
            next_due = None
            if result != "failed":
                usual = (dt.date.fromisoformat(done_on) + dt.timedelta(days=equipment["interval_days"])).isoformat()
                next_due = iso_date(data.get("next_due") or usual, "Next due")
                if next_due <= done_on:
                    raise ValueError("The next due date must be after the calibration")
            newest = max((c["calibrated_on"] for c in self._rows("qms_calibrations", tid, equipment_id=equipment_id)), default="")
            self._insert("qms_calibrations", {
                "id": new_id("qcl"), "tenant_id": tid, "equipment_id": equipment_id, "calibrated_on": done_on, "result": result,
                "error_found": text(data.get("error_found")), "agency": text(data.get("agency")), "certificate_no": text(data.get("certificate_no")),
                "next_due": next_due, "notes": text(data.get("notes")), "actor_id": actor, "created_at": self.now(),
            })
            if done_on >= newest:  # an older record typed in late does not change today's state
                self._update("qms_equipment", tid, equipment_id, {"status": "out_of_service" if result == "failed" else "active", "next_due": next_due})
            self._log(tid, actor, f"calibration_{result}", "qms_equipment", equipment_id, {"calibrated_on": done_on, "certificate_no": text(data.get("certificate_no"))})
        return self.get_equipment(tid, cid, equipment_id)

    def retire_equipment(self, tid: str, cid: str, equipment_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._get("qms_equipment", tid, equipment_id, "Equipment", cid)
            self._update("qms_equipment", tid, equipment_id, {"status": "retired"})
            self._log(tid, actor, "equipment_retired", "qms_equipment", equipment_id)
        return self.get_equipment(tid, cid, equipment_id)

    @staticmethod
    def _equipment_state(equipment: Dict[str, Any]) -> str:
        """retired, out_of_service, not_calibrated, overdue, due_soon or ok. The last two may be used."""
        if equipment["status"] != "active":
            return str(equipment["status"])
        if not equipment["next_due"]:
            return "not_calibrated"
        left = (dt.date.fromisoformat(equipment["next_due"]) - dt.date.fromisoformat(today_iso())).days
        return "overdue" if left < 0 else "due_soon" if left <= DUE_SOON_DAYS else "ok"

    def _usable_equipment(self, tid: str, cid: str, equipment_id: Any) -> str:
        equipment = self._get("qms_equipment", tid, equipment_id, "Equipment", cid)
        state = self._equipment_state(equipment)
        if state not in ("ok", "due_soon"):
            raise ValueError(f"{equipment['code']} cannot be used: {state.replace('_', ' ')}")
        return str(equipment["id"])

    def _in_doubt(self, tid: str, equipment_id: str, history: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Inspections measured between the last good calibration and the newest one that found an error."""
        bad: Optional[int] = next((n for n, c in enumerate(history) if c["result"] != "passed"), None)
        if bad is None:
            return {"since": None, "until": None, "inspections": []}
        until = history[bad]["calibrated_on"]
        since = history[bad + 1]["calibrated_on"] if bad + 1 < len(history) else ""
        used = {c["inspection_id"] for c in self._rows("qms_inspection_checks", tid, equipment_id=equipment_id)}
        rows = [self._get("qms_inspections", tid, i, "Inspection") for i in used]
        doubtful = [present(r) for r in rows if since <= (r["inspected_at"] or r["created_at"])[:10] <= until]
        return {"since": since or None, "until": until, "inspections": self._label(tid, sorted(doubtful, key=lambda r: r["insp_no"]))}
