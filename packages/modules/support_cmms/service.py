from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.support_cmms.assets import OPEN_JOBS, OPEN_TICKETS
from packages.modules.support_cmms.common import CMMS_ROLES, iso_date, present, text, worktime
from packages.modules.support_cmms.knowledge import KnowledgeMixin

logger = logging.getLogger(__name__)
CHECK_EVERY_SECONDS = 60
REPEAT_DAYS = 30


class SupportService(KnowledgeMixin):
    """Customer support, field service and maintenance."""

    def __init__(self, services: Dict[str, Any]) -> None:
        super().__init__(services)
        self._checked: Dict[Tuple[str, str], float] = {}

    def setup(self, tid: str, cid: str) -> Dict[str, Any]:
        """Create the roles and the standard service promise. Safe to repeat."""
        with self.db.transaction(tid):
            existing = {r["name"] for r in self.auth.list_roles(tid)}
            created: List[str] = [name for name in CMMS_ROLES if name not in existing]
            for name in created:
                self.auth.create_role(tid, name, CMMS_ROLES[name], "Created by Support & Maintenance")
            self.settings(tid, cid)
            self.list_policies(tid, cid)
        return {"roles_created": created}

    def options(self, tid: str, cid: str) -> Dict[str, Any]:
        """Choices for the forms, without costs, so that agents and technicians need no other rights."""
        pick = lambda rows, *keys: [{k: r[k] for k in ("id", *keys)} for r in rows]  # noqa: E731
        users = [u for u in self.auth.list_users(tid) if u["is_active"]]
        may = lambda permission: [{"id": u["id"], "name": u["full_name"]} for u in users if self.auth.has_permission(tid, u["id"], permission)]  # noqa: E731
        return {
            "items": pick(self.inventory.list_items(tid, cid), "sku", "name", "uom", "available", "track_batch", "track_serial", "selling_price"),
            "stores": pick([w for w in self.inventory.list_warehouses(tid, cid) if w["warehouse_type"] == "standard"], "code", "name"),
            "customers": pick(self._customers(tid, cid), "name", "phone", "email"),
            "assets": pick([a for a in self._rows("cmms_assets", tid, "asset_no", company_id=cid) if a["status"] != "retired"], "asset_no", "name", "serial_no", "kind", "customer_id", "customer_name"),
            "policies": pick(self.list_policies(tid, cid), "name"), "technicians": may("cmms.work"), "agents": may("cmms.ticket"), "machines": len(self._machines(tid, cid)),
        }

    # ── What happens by itself ─────────────────────────────────────────────
    def run_checks(self, tid: str, cid: str) -> Dict[str, Any]:
        """Open the maintenance that is due, escalate late tickets and close old ones. Safe to run at any time."""
        with self.db.transaction(tid):
            jobs = self._open_due_jobs(tid, cid)
            fired = self._escalate(tid, cid)
            self._autoclose(tid, cid)
        notices = self.services.get("notifications")
        for f in fired if notices else []:
            to = {"user_ids": [f["user_id"]]} if f["user_id"] else {"permission": "cmms.write"}
            notices.notify(tid, cid, "cmms.ticket.escalated", f["message"], f["subject"], link="#/module/support_cmms/tickets", **to)
        return {"jobs_opened": len(jobs), "escalations": len(fired)}

    def tick(self, tid: str, cid: str) -> None:
        """Run the checks when somebody opens a screen, at most once a minute. A failure must not block the screen."""
        now = time.monotonic()
        if now - self._checked.get((tid, cid), -CHECK_EVERY_SECONDS) < CHECK_EVERY_SECONDS:
            return
        self._checked[(tid, cid)] = now
        try:
            self.run_checks(tid, cid)
        except Exception:
            logger.exception("Support checks failed")

    # ── Today ──────────────────────────────────────────────────────────────
    def summary(self, tid: str, cid: str) -> Dict[str, Any]:
        """Counts for the first screen, and what needs somebody now."""
        today = self.today()
        tickets, jobs = self.list_tickets(tid, cid), self.list_jobs(tid, cid)
        done = self.list_jobs(tid, cid, "done")
        contracts = self.list_contracts(tid, cid)
        bills = [present(b) for b in self._rows("cmms_contract_bills", tid, "due_on", company_id=cid, status="pending") if b["due_on"] <= today]
        numbers = {c["id"]: c for c in contracts}
        late = [t for t in tickets if "late" in t["clocks"].values()]
        return {
            "open_tickets": len(tickets), "late_tickets": late[:5], "late_count": len(late), "unassigned_tickets": sum(1 for t in tickets if not t["assigned_to"]),
            "open_jobs": len(jobs), "overdue_jobs": sum(1 for j in jobs if j["overdue"]), "unassigned_jobs": sum(1 for j in jobs if not j["assigned_to"]),
            "stopped": [{"asset_no": j["asset_no"], "asset_name": j["asset_name"], "job_id": j["id"], "job_no": j["job_no"], "since": j["down_from"], "customer_name": j["customer_name"]} for j in jobs if j["is_stopped"]],
            "to_close": [{"id": j["id"], "job_no": j["job_no"], "title": j["title"], "customer_name": j["customer_name"], "cover": j["cover"]} for j in done if j["status"] == "completed"],
            "renewals": [{k: c[k] for k in ("id", "contract_no", "customer_name", "end_on", "days_left", "value")} for c in contracts if c["needs_renewal"]],
            "bills_due": [{**b, "contract_no": numbers[b["contract_id"]]["contract_no"], "customer_name": numbers[b["contract_id"]]["customer_name"]} for b in bills],
            "active_contracts": sum(1 for c in contracts if c["state"] == "active"), "has_data": bool(self._rows("cmms_assets", tid, company_id=cid) or self._rows("cmms_tickets", tid, company_id=cid)),
            "sla": self._sla(self._rows("cmms_tickets", tid, company_id=cid), worktime.add_days(today, -90)),
        }

    @staticmethod
    def _sla(tickets: List[Dict[str, Any]], since: str) -> Dict[str, Any]:
        """Share of tickets solved, and first answered, within the promised time."""
        solved = [t for t in tickets if t["resolved_at"] and t["resolved_at"][:10] >= since]
        if not solved:
            return {"solved": 0, "resolve_pct": None, "respond_pct": None}
        share = lambda done, due: round(100 * sum(1 for t in solved if t[done] <= t[due]) / len(solved))  # noqa: E731
        return {"solved": len(solved), "resolve_pct": share("resolved_at", "resolve_due"), "respond_pct": share("first_response_at", "respond_due")}

    # ── Reports ────────────────────────────────────────────────────────────
    def reports(self, tid: str, cid: str, date_from: Optional[str] = None) -> Dict[str, Any]:
        """Service quality, machine reliability, people and contract profit since a date (90 days when none is given)."""
        since = iso_date(date_from, "From") if text(date_from) else worktime.add_days(self.today(), -90)
        tickets = [t for t in self._rows("cmms_tickets", tid, company_id=cid) if t["created_at"][:10] >= since]
        jobs = [present(j) for j in self._rows("cmms_jobs", tid, "created_at", company_id=cid)]
        recent = [j for j in jobs if (j["completed_at"] or "")[:10] >= since and j["status"] in ("completed", "closed")]
        count = lambda key: sorted(({"label": k, "value": sum(1 for t in tickets if t[key] == k)} for k in {t[key] for t in tickets}), key=lambda r: -r["value"])  # noqa: E731
        solved = [worktime.clock_minutes(t["created_at"], t["resolved_at"]) / 60 for t in tickets if t["resolved_at"]]
        rated = [t["rating"] for t in tickets if t["rating"]]
        planned = [j for j in recent if j["kind"] == "preventive" and j["due_on"]]
        return {
            "since": since, "sla": self._sla(self._rows("cmms_tickets", tid, company_id=cid), since), "tickets": len(tickets), "by_channel": count("channel"), "by_category": count("category"),
            "hours_to_solve": round(sum(solved) / len(solved), 1) if solved else None, "rating": round(sum(rated) / len(rated), 1) if rated else None,
            "planned_on_time_pct": round(100 * sum(1 for j in planned if j["completed_at"][:10] <= j["due_on"]) / len(planned)) if planned else None,
            "equipment": self._reliability(tid, recent, since), "technicians": self._technicians(tid, recent, jobs, tickets), "contracts": self._contract_profit(tid, cid, jobs),
        }

    def _reliability(self, tid: str, jobs: List[Dict[str, Any]], since: str) -> List[Dict[str, Any]]:
        hours = max(24.0, worktime.clock_minutes(f"{since}T00:00:00", self.now()) / 60)
        out = []
        for asset_id in {j["asset_id"] for j in jobs if j["asset_id"]}:
            asset = self._get("cmms_assets", tid, asset_id, "Equipment")
            mine = [j for j in jobs if j["asset_id"] == asset_id]
            failures = [j for j in mine if j["kind"] == "breakdown"]
            down = sum(j["downtime_minutes"] for j in mine) / 60
            out.append({
                "id": asset_id, "asset_no": asset["asset_no"], "name": asset["name"], "kind": asset["kind"], "customer_name": asset["customer_name"], "failures": len(failures), "down_hours": round(down, 1),
                "hours_to_repair": round(sum(j["downtime_minutes"] for j in failures) / 60 / len(failures), 1) if failures else None,
                "days_between_failures": round(max(0.0, hours - down) / 24 / len(failures), 1) if failures else None, "cost": round(sum(j["parts_cost"] + j["labour_cost"] for j in mine), 2),
            })
        return sorted(out, key=lambda r: (-r["cost"], -r["failures"]))[:20]

    def _technicians(self, tid: str, recent: List[Dict[str, Any]], jobs: List[Dict[str, Any]], tickets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        ratings = {t["id"]: t["rating"] for t in tickets if t["rating"]}
        out = []
        for user_id in {j["assigned_to"] for j in recent if j["assigned_to"]}:
            mine = [j for j in recent if j["assigned_to"] == user_id]
            repairs = [j for j in mine if j["kind"] == "breakdown" and j["asset_id"]]
            # Fixed for good: the same equipment did not break down again within a month.
            again = sum(1 for j in repairs if any(
                k["kind"] == "breakdown" and k["status"] != "cancelled" and k["asset_id"] == j["asset_id"] and j["completed_at"] < k["created_at"] and k["created_at"][:10] <= worktime.add_days(j["completed_at"][:10], REPEAT_DAYS) for k in jobs))
            scores = [ratings[j["ticket_id"]] for j in mine if j["ticket_id"] in ratings]
            out.append({
                "id": user_id, "name": self._user_name(tid, user_id), "jobs": len(mine), "hours": round(sum(j["labour_minutes"] for j in mine) / 60, 1),
                "fixed_pct": round(100 * (len(repairs) - again) / len(repairs)) if repairs else None, "rating": round(sum(scores) / len(scores), 1) if scores else None,
            })
        return sorted(out, key=lambda r: -r["jobs"])

    def _contract_profit(self, tid: str, cid: str, jobs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for c in self.list_contracts(tid, cid):
            if c["state"] in ("active", "expired"):
                spent = sum(j["parts_cost"] + j["labour_cost"] for j in jobs if j["contract_id"] == c["id"])
                billed = sum(present(b)["amount"] for b in self._rows("cmms_contract_bills", tid, contract_id=c["id"], status="billed"))
                out.append({"id": c["id"], "contract_no": c["contract_no"], "customer_name": c["customer_name"], "state": c["state"], "value": c["value"], "billed": billed, "cost": round(spent, 2), "margin": round(c["value"] - spent, 2)})
        return sorted(out, key=lambda r: r["margin"])


__all__ = ["OPEN_JOBS", "OPEN_TICKETS", "SupportService"]
