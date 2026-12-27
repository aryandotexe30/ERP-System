from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List

from packages.modules.qms.common import (
    choice, iso_date, new_id, positive_qty, present, required, text, to_decimal, today_iso,
)
from packages.modules.qms.nonconformance import SEVERITIES, NonConformanceMixin

CAUSE_AREAS = ("people", "machine", "method", "material", "measurement", "environment")
ACTION_KINDS = ("containment", "corrective", "preventive")
RESOLUTIONS = ("replaced", "refunded", "repaired", "explained", "not_accepted")
RESPONSE_DAYS = {"critical": 2, "major": 7, "minor": 14}


def _days_from(date: str, days: int) -> str:
    return (dt.date.fromisoformat(date) + dt.timedelta(days=days)).isoformat()


class ImprovementMixin(NonConformanceMixin):
    """Corrective and preventive actions, and customer complaints."""

    # ── CAPA ───────────────────────────────────────────────────────────────
    def list_capas(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._rows("qms_capas", tid, "created_at DESC, capa_no DESC", company_id=cid)
        for row in rows:
            actions = self._rows("qms_capa_actions", tid, capa_id=row["id"])
            row.update(actions_done=sum(1 for a in actions if a["status"] == "done"), actions_total=len(actions),
                       overdue=row["status"] != "closed" and row["due_date"] < today_iso())
        return rows

    def get_capa(self, tid: str, cid: str, capa_id: str) -> Dict[str, Any]:
        row = self._get("qms_capas", tid, capa_id, "Corrective action", cid)
        return {
            **row, "whys": json.loads(row["whys"]), "actions": self._rows("qms_capa_actions", tid, "seq", capa_id=capa_id),
            "created_by_name": self._user_name(tid, row["created_by"]), "verified_by_name": self._user_name(tid, row["verified_by"]),
        }

    def create_capa(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Open a CAPA on its own, or from an NCR or a complaint, whose details it copies."""
        source_type = choice(data.get("source_type") or "manual", "source_type", ("ncr", "complaint", "manual"))
        with self.db.transaction(tid):
            title, problem, source_no = text(data.get("title")), text(data.get("problem")), ""
            if source_type == "ncr":
                source = self._get("qms_ncrs", tid, data.get("source_id"), "NCR", cid)
                title, problem, source_no = title or source["defect"], problem or source["description"] or source["defect"], source["ncr_no"]
            elif source_type == "complaint":
                source = self._get("qms_complaints", tid, data.get("source_id"), "Complaint", cid)
                title, problem, source_no = title or source["subject"], problem or source["description"] or source["subject"], source["complaint_no"]
            required({"title": title, "problem": problem}, "title", "problem")
            capa_id = new_id("cap")
            self._insert("qms_capas", {
                "id": capa_id, "tenant_id": tid, "company_id": cid, "capa_no": self.numbering.next_number(tid, cid, "CAPA"),
                "capa_type": choice(data.get("capa_type") or "corrective", "type", ("corrective", "preventive")),
                "title": title, "problem": problem, "source_type": source_type, "source_id": text(data.get("source_id")) if source_no else "",
                "source_no": source_no, "owner_name": text(data.get("owner_name")),
                "due_date": iso_date(data.get("due_date") or _days_from(today_iso(), 30), "Due date"), "created_by": actor, "created_at": self.now(),
            })
            self._log(tid, actor, "capa_opened", "qms_capa", capa_id, {"title": title, "source": source_no})
        return self.get_capa(tid, cid, capa_id)

    def set_root_cause(self, tid: str, cid: str, capa_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Record the analysis: up to five whys, the area they point to, and the root cause."""
        required(data, "root_cause", "cause_area")
        whys = [text(w) for w in data.get("whys") or [] if text(w)]
        if len(whys) > 5:
            raise ValueError("Enter five whys at most")
        with self.db.transaction(tid):
            self._open_capa(tid, cid, capa_id)
            values = {"whys": whys, "root_cause": text(data["root_cause"]), "cause_area": choice(data["cause_area"], "Area", CAUSE_AREAS)}
            self._update("qms_capas", tid, capa_id, values)
            self._progress(tid, capa_id)
            self._log(tid, actor, "capa_root_cause", "qms_capa", capa_id, values)
        return self.get_capa(tid, cid, capa_id)

    def add_capa_action(self, tid: str, cid: str, capa_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            capa = self._open_capa(tid, cid, capa_id)
            self._insert_action(tid, capa, data)
            self._progress(tid, capa_id)
            self._log(tid, actor, "capa_action_added", "qms_capa", capa_id, {"description": text(data.get("description"))})
        return self.get_capa(tid, cid, capa_id)

    def finish_capa_action(self, tid: str, cid: str, action_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "note")
        with self.db.transaction(tid):
            action = self._get("qms_capa_actions", tid, action_id, "Action")
            self._open_capa(tid, cid, action["capa_id"])
            if action["status"] == "done":
                raise ValueError("This action is already done")
            self._update("qms_capa_actions", tid, action_id, {"status": "done", "done_note": text(data["note"]), "done_by": actor, "done_at": self.now()})
            self._progress(tid, action["capa_id"])
            self._log(tid, actor, "capa_action_done", "qms_capa", action["capa_id"], {"action_id": action_id})
        return self.get_capa(tid, cid, action["capa_id"])

    def verify_capa(self, tid: str, cid: str, capa_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Close the CAPA if it worked. If it did not, the next action keeps it open."""
        required(data, "verification")
        effective = choice(data.get("result"), "result", ("effective", "not_effective")) == "effective"
        with self.db.transaction(tid):
            capa = self._open_capa(tid, cid, capa_id)
            if capa["status"] != "verification":
                raise ValueError("Record the root cause and finish every action first")
            values: Dict[str, Any] = {"verification": text(data["verification"]), "verified_by": actor, "verified_at": self.now()}
            if effective:
                values["status"] = "closed"
            else:
                if not text(data.get("next_action")):
                    raise ValueError("Say what will be tried next")
                self._insert_action(tid, capa, {"description": data["next_action"], "due_date": data.get("next_due")})
            self._update("qms_capas", tid, capa_id, values)
            if not effective:
                self._progress(tid, capa_id)
            self._log(tid, actor, "capa_closed" if effective else "capa_not_effective", "qms_capa", capa_id, {"verification": values["verification"]})
        return self.get_capa(tid, cid, capa_id)

    def _open_capa(self, tid: str, cid: str, capa_id: str) -> Dict[str, Any]:
        row = self._get("qms_capas", tid, capa_id, "Corrective action", cid)
        if row["status"] == "closed":
            raise ValueError(f"{row['capa_no']} is closed")
        return row

    def _insert_action(self, tid: str, capa: Dict[str, Any], data: Dict[str, Any]) -> None:
        required(data, "description")
        self._insert("qms_capa_actions", {
            "id": new_id("qca"), "tenant_id": tid, "capa_id": capa["id"], "seq": len(self._rows("qms_capa_actions", tid, capa_id=capa["id"])) + 1,
            "kind": choice(data.get("kind") or capa["capa_type"], "kind", ACTION_KINDS), "description": text(data["description"]),
            "owner_name": text(data.get("owner_name")) or capa["owner_name"], "due_date": iso_date(data.get("due_date") or max(capa["due_date"], today_iso()), "Due date"),
        })

    def _progress(self, tid: str, capa_id: str) -> None:
        actions = self._rows("qms_capa_actions", tid, capa_id=capa_id)
        if not self._get("qms_capas", tid, capa_id, "Corrective action")["root_cause"]:
            status = "open"
        else:
            status = "verification" if actions and all(a["status"] == "done" for a in actions) else "in_progress"
        self._update("qms_capas", tid, capa_id, {"status": status})

    # ── Complaints ─────────────────────────────────────────────────────────
    def list_complaints(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._label(tid, self._rows("qms_complaints", tid, "received_on DESC, complaint_no DESC", company_id=cid))
        for row in rows:
            row["overdue"] = row["status"] == "open" and row["respond_by"] < today_iso()
        return rows

    def get_complaint(self, tid: str, cid: str, complaint_id: str) -> Dict[str, Any]:
        row = self._label(tid, [self._get("qms_complaints", tid, complaint_id, "Complaint", cid)])[0]
        return {
            **row, "overdue": row["status"] == "open" and row["respond_by"] < today_iso(), "resolved_by_name": self._user_name(tid, row["resolved_by"]),
            "ncrs": [present(n) for n in self._rows("qms_ncrs", tid, "created_at", ref_type="qms_complaint", ref_id=complaint_id)],
            "capas": self._linked_capas(tid, "complaint", complaint_id),
        }

    def _linked_capas(self, tid: str, source_type: str, source_id: str) -> List[Dict[str, Any]]:
        return [{k: c[k] for k in ("id", "capa_no", "status")} for c in self._rows("qms_capas", tid, "created_at", source_type=source_type, source_id=source_id)]

    def get_ncr(self, tid: str, cid: str, ncr_id: str) -> Dict[str, Any]:
        return {**super().get_ncr(tid, cid, ncr_id), "capas": self._linked_capas(tid, "ncr", ncr_id)}

    def create_complaint(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "subject")
        severity = choice(data.get("severity") or "major", "severity", SEVERITIES)
        received = iso_date(data.get("received_on") or today_iso(), "Received on")
        with self.db.transaction(tid):
            customer = text(data.get("customer_name"))
            if data.get("customer_id"):
                customer = self._party_name(tid, cid, "customer", data["customer_id"])
                if not customer:
                    raise KeyError(f"Customer not found: {data['customer_id']}")
            if not customer:
                raise ValueError("Choose the customer or enter a name")
            complaint_id = new_id("cmp")
            self._insert("qms_complaints", {
                "id": complaint_id, "tenant_id": tid, "company_id": cid, "complaint_no": self.numbering.next_number(tid, cid, "CMP"),
                "customer_id": data.get("customer_id") or None, "customer_name": customer,
                "item_id": self._item(tid, cid, data["item_id"])["id"] if data.get("item_id") else None, "batch_no": text(data.get("batch_no")) or None,
                "qty": positive_qty(data["qty"], "Quantity") if data.get("qty") else 0, "ref_no": text(data.get("ref_no")), "subject": text(data["subject"]),
                "description": text(data.get("description")), "severity": severity, "received_on": received,
                "respond_by": iso_date(data.get("respond_by") or _days_from(received, RESPONSE_DAYS[severity]), "Answer by"),
                "created_by": actor, "created_at": self.now(),
            })
            self._log(tid, actor, "complaint_received", "qms_complaint", complaint_id, {"customer": customer, "subject": text(data["subject"])})
        return self.get_complaint(tid, cid, complaint_id)

    def complaint_to_ncr(self, tid: str, cid: str, complaint_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Raise an NCR for a complaint that turns out to be a real defect."""
        with self.db.transaction(tid):
            row = self._get("qms_complaints", tid, complaint_id, "Complaint", cid)
            if self._rows("qms_ncrs", tid, ref_type="qms_complaint", ref_id=complaint_id):
                raise ValueError(f"{row['complaint_no']} already has a non-conformance report")
            ncr_id = self._raise_ncr(tid, cid, {
                "source": "complaint", "ref_type": "qms_complaint", "ref_id": complaint_id, "ref_no": row["complaint_no"], "party_type": "customer",
                "party_id": row["customer_id"], "party_name": row["customer_name"], "item_id": row["item_id"], "batch_no": row["batch_no"],
                "warehouse_id": self._warehouse(tid, cid, None), "qty": to_decimal(row["qty"]) or (1 if row["item_id"] else 0),
                "severity": row["severity"], "defect": row["subject"], "description": row["description"],
            }, actor)
        return self.get_ncr(tid, cid, ncr_id)

    def resolve_complaint(self, tid: str, cid: str, complaint_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, "findings", "resolution")
        with self.db.transaction(tid):
            row = self._get("qms_complaints", tid, complaint_id, "Complaint", cid)
            if row["status"] != "open":
                raise ValueError(f"{row['complaint_no']} is already resolved")
            self._update("qms_complaints", tid, complaint_id, {
                "status": "resolved", "findings": text(data["findings"]), "resolution": choice(data["resolution"], "Resolution", RESOLUTIONS),
                "resolution_note": text(data.get("resolution_note")), "resolved_by": actor, "resolved_at": self.now(),
            })
            self._log(tid, actor, "complaint_resolved", "qms_complaint", complaint_id, {"resolution": data["resolution"]})
        return self.get_complaint(tid, cid, complaint_id)
