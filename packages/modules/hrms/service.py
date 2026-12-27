from __future__ import annotations

import datetime as dt
from typing import Any, Dict

from packages.modules.hrms.common import STATES
from packages.modules.hrms.leave import DEFAULT_LEAVE
from packages.modules.hrms.people import EMPLOYMENT_TYPES, PeopleMixin
from packages.modules.hrms.salaries import DEFAULT_STRUCTURE
from packages.modules.hrms.self_service import SelfServiceMixin


class HRService(PeopleMixin, SelfServiceMixin):
    """Human Resources and Payroll. The other modules reach it as services["hrms"]."""

    def ensure_defaults(self, tid: str, cid: str, actor: str) -> None:
        """A shift, leave types and a pay structure to start from. Safe to repeat."""
        with self.db.transaction(tid):
            self.db.lock_row("core_companies", tid, cid)
            if not self._rows("hrms_shifts", tid, company_id=cid):
                self.save_shift(tid, cid, {"name": "General", "start_time": "09:30", "end_time": "18:30", "break_minutes": 60, "grace_minutes": 10, "half_day_hours": 4, "full_day_hours": 7, "weekly_offs": [6]}, actor)
            if not self._rows("hrms_leave_types", tid, company_id=cid):
                for leave in DEFAULT_LEAVE:
                    self.save_leave_type(tid, cid, dict(leave), actor)
            if not self._rows("hrms_structures", tid, company_id=cid):
                self.save_structure(tid, cid, DEFAULT_STRUCTURE, actor)

    def setup(self, tid: str, cid: str, actor: str) -> Dict[str, Any]:
        self.ensure_defaults(tid, cid, actor)
        return {"status": "ready"}

    def options(self, tid: str, cid: str) -> Dict[str, Any]:
        """Choices for the forms."""
        projects = self.services.get("projects")
        listing = getattr(projects, "list_projects", None)
        try:
            open_projects = [{"id": p["id"], "name": p["name"]} for p in listing(tid, cid)] if listing else []
        except (KeyError, TypeError):  # Projects is optional and its list may change
            open_projects = []
        return {
            "people": [{"id": e["id"], "employee_no": e["employee_no"], "full_name": e["full_name"], "status": e["status"]} for e in self.list_employees(tid, cid)],
            "departments": [{"id": d["id"], "name": d["name"]} for d in self._rows("hrms_departments", tid, "name", company_id=cid)],
            "branches": [{"id": b["id"], "name": b["name"]} for b in self.tenancy.list_branches(tid, cid)],
            "shifts": [{"id": s["id"], "name": s["name"], "start_time": s["start_time"], "end_time": s["end_time"]} for s in self.list_shifts(tid, cid)],
            "sites": [{"id": s["id"], "name": s["name"]} for s in self.list_sites(tid, cid)],
            "leave_types": [{"id": t["id"], "code": t["code"], "name": t["name"]} for t in self.list_leave_types(tid, cid) if t["active"]],
            "jobs": [{"id": j["id"], "name": j["title"]} for j in self._rows("hrms_jobs", tid, "title", company_id=cid, status="open")],
            "projects": open_projects, "states": STATES, "employment_types": EMPLOYMENT_TYPES,
        }

    def logins(self, tid: str, cid: str) -> Dict[str, Any]:
        taken = {e["user_id"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return {"logins": [{"id": u["id"], "email": u["email"], "full_name": u["full_name"]} for u in self.auth.list_users(tid) if u["is_active"] and u["id"] not in taken]}

    def overview(self, tid: str, cid: str) -> Dict[str, Any]:
        """What needs attention today."""
        with self.db.transaction(tid):
            self.close_past_exits(tid, cid)
        today = self.today(tid, cid)
        soon = (today + dt.timedelta(days=30)).isoformat()
        people = self._rows("hrms_employees", tid, "full_name", company_id=cid, status="active")
        states: Dict[str, int] = {}
        for e in people:
            state = self.day_records(tid, cid, e, today, today)[0]["state"]
            states[state] = states.get(state, 0) + 1
        dates = [
            {"employee_id": e["id"], "full_name": e["full_name"], "what": what, "date": e[key]}
            for e in people for key, what in (("probation_until", "Probation ends"), ("contract_until", "Contract ends"), ("exit_date", "Last working day")) if e[key] and today.isoformat() <= e[key] <= soon
        ] + self.expiring(tid, cid)
        approvals = self.waiting_approvals(tid, cid)
        return {
            "date": today.isoformat(), "people": sum(1 for e in people if e["joined_on"] <= today.isoformat()), "joined_this_month": sum(1 for e in people if e["joined_on"][:7] == today.isoformat()[:7]), "today": states, "dates": sorted(dates, key=lambda d: d["date"]),
            "waiting": {k: len(v) for k, v in approvals.items()}, "tasks": self.open_tasks(tid, cid), "settings_confirmed": self.get_settings(tid, cid)["confirmed"],
            "holidays": [h for h in self.list_holidays(tid, cid) if today.isoformat() <= h["holiday_date"] <= soon],
            "without_login": sum(1 for e in people if not e["user_id"]),
        }
