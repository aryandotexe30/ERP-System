from __future__ import annotations

from typing import Any, Dict, List

from packages.contracts import events_schema
from packages.contracts.core_contracts import ApprovalContract
from packages.core.audit import AuditService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.utils import new_id, utc_now_iso


class ApprovalService(ApprovalContract):
    """Maker-Checker and multi-level threshold approval workflow engine."""

    def __init__(self, db: DatabaseAdapter, events: EventBus, audit: AuditService) -> None:
        self.db = db
        self.events = events
        self.audit = audit

    def create_rule(
        self,
        tenant_id: str,
        name: str,
        entity_type: str,
        min_amount: float = 0.0,
        min_discount_pct: float = 0.0,
        department: str = "",
        approver_role: str = "Admin",
        levels: int = 1,
    ) -> Dict[str, Any]:
        rid = new_id("aprule")
        self.db.execute(
            "INSERT INTO core_approval_rules (id, tenant_id, name, entity_type, min_amount, min_discount_pct, "
            "department, approver_role, levels, is_active, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (rid, tenant_id, name, entity_type, min_amount, min_discount_pct, department, approver_role, max(1, levels), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_approval_rules WHERE id = ?", (rid,))
        assert row is not None
        return row

    def list_rules(self, tenant_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM core_approval_rules WHERE tenant_id = ? ORDER BY created_at DESC", (tenant_id,))

    def request_approval(
        self,
        tenant_id: str,
        entity_type: str,
        entity_id: str,
        requested_by: str,
        amount: float = 0.0,
        discount_pct: float = 0.0,
        department: str = "",
        summary: str = "",
    ) -> Dict[str, Any]:
        rules = self.db.fetchall(
            "SELECT * FROM core_approval_rules WHERE tenant_id = ? AND entity_type = ? AND is_active = 1 "
            "ORDER BY min_amount DESC, min_discount_pct DESC",
            (tenant_id, entity_type),
        )
        matched = None
        for r in rules:
            if amount >= float(r["min_amount"]) and discount_pct >= float(r["min_discount_pct"]):
                if not r["department"] or r["department"] == department:
                    matched = r
                    break
        req_id = new_id("apr")
        now = utc_now_iso()
        levels = int(matched["levels"]) if matched else 1
        rule_id = matched["id"] if matched else None
        self.db.execute(
            "INSERT INTO core_approval_requests (id, tenant_id, rule_id, entity_type, entity_id, requested_by, "
            "amount, discount_pct, department, summary, status, current_level, required_levels, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 1, ?, ?, ?)",
            (req_id, tenant_id, rule_id, entity_type, entity_id, requested_by, amount, discount_pct, department, summary, levels, now, now),
        )
        req = self.get_request(tenant_id, req_id)
        assert req is not None
        self.audit.log(tenant_id, requested_by, "approval.requested", entity_type, entity_id, new_values=req)
        self.events.publish(events_schema.CORE_APPROVAL_REQUESTED, req, tenant_id=tenant_id)
        return req

    def decide(
        self,
        tenant_id: str,
        request_id: str,
        approver_id: str,
        decision: str,
        comment: str = "",
    ) -> Dict[str, Any]:
        decision_norm = decision.lower().strip()
        if decision_norm not in ("approved", "rejected"):
            raise ValueError("Decision must be 'approved' or 'rejected'")
        req = self.get_request(tenant_id, request_id)
        if not req:
            raise KeyError(f"Approval request not found: {request_id}")
        if req["status"] != "pending":
            raise ValueError(f"Request already finalized with status '{req['status']}'")
        if req["requested_by"] == approver_id:
            raise PermissionError("Maker-checker violation: requester cannot approve their own request")

        if req.get("rule_id"):
            rule = self.db.fetchone(
                "SELECT approver_role FROM core_approval_rules WHERE tenant_id = ? AND id = ?",
                (tenant_id, req["rule_id"]),
            )
            required_role = (rule or {}).get("approver_role") or ""
            if required_role:
                role_rows = self.db.fetchall(
                    "SELECT r.name FROM core_roles r JOIN core_user_roles ur ON ur.role_id = r.id "
                    "WHERE ur.tenant_id = ? AND ur.user_id = ?",
                    (tenant_id, approver_id),
                )
                approver_roles = {str(r["name"]) for r in role_rows}
                if required_role not in approver_roles and "Admin" not in approver_roles and "PlatformAdmin" not in approver_roles:
                    raise PermissionError(f"Approver lacks required role '{required_role}'")

        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_approval_actions (id, tenant_id, request_id, approver_id, decision, level, comment, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (new_id("apact"), tenant_id, request_id, approver_id, decision_norm, req["current_level"], comment, now),
        )
        if decision_norm == "rejected":
            new_status = "rejected"
            new_level = req["current_level"]
        elif int(req["current_level"]) >= int(req["required_levels"]):
            new_status = "approved"
            new_level = req["current_level"]
        else:
            new_status = "pending"
            new_level = int(req["current_level"]) + 1

        self.db.execute(
            "UPDATE core_approval_requests SET status = ?, current_level = ?, updated_at = ? WHERE tenant_id = ? AND id = ?",
            (new_status, new_level, now, tenant_id, request_id),
        )
        updated = self.get_request(tenant_id, request_id)
        assert updated is not None
        self.audit.log(tenant_id, approver_id, f"approval.{decision_norm}", req["entity_type"], req["entity_id"], old_values=req, new_values=updated)
        self.events.publish(events_schema.CORE_APPROVAL_DECIDED, updated, tenant_id=tenant_id)
        return updated

    def get_request(self, tenant_id: str, request_id: str) -> Dict[str, Any]:
        row = self.db.fetchone(
            "SELECT * FROM core_approval_requests WHERE tenant_id = ? AND id = ?",
            (tenant_id, request_id),
        )
        if not row:
            return {}
        row["actions"] = self.db.fetchall(
            "SELECT * FROM core_approval_actions WHERE tenant_id = ? AND request_id = ? ORDER BY created_at ASC",
            (tenant_id, request_id),
        )
        return row

    def list_pending(self, tenant_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall(
            "SELECT * FROM core_approval_requests WHERE tenant_id = ? AND status = 'pending' ORDER BY created_at DESC",
            (tenant_id,),
        )
