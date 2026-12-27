from __future__ import annotations

from typing import Any, Dict, List

from packages.modules.hrms.common import month_range
from packages.modules.hrms.growth import GrowthMixin
from packages.modules.hrms.hiring import HiringMixin
from packages.modules.hrms.salaries import tax_year_of
from packages.modules.hrms.people import OWN_EDITS, PERSONAL


class SelfServiceMixin(HiringMixin, GrowthMixin):
    """What a person can see and do for themselves, and a manager for their own team. Every method starts from the login."""

    def _me(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        rows = self._rows("hrms_employees", tid, company_id=cid, user_id=user_id)
        if not rows:
            raise KeyError("Your login is not connected to an employee record yet. Ask HR to connect it")
        if rows[0]["status"] == "exited" and rows[0]["exit_date"] < self.today(tid, cid).replace(day=1).isoformat() and not self._paid_slips(tid, rows[0]["id"]):
            raise KeyError("Your employee record is closed")
        return rows[0]

    def me(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        e = self._me(tid, cid, user_id)
        today = self.today(tid, cid)
        start, _ = month_range(today.isoformat()[:7])
        profile = self._profile(tid, e["id"])
        full = self.get_employee(tid, cid, e["id"])
        punches = self._rows("hrms_punches", tid, "punched_at", employee_id=e["id"], work_date=self._punch_day(tid, cid, e, self.local_now(tid, cid)))
        hidden = lambda v: f"•••• {v[-4:]}" if v else ""  # noqa: E731
        return {
            "employee": {k: full[k] for k in ("id", "employee_no", "full_name", "designation", "department", "manager_name", "joined_on", "work_email", "work_phone", "shift_name", "status", "track_attendance", *PERSONAL)},
            "bank": {"bank_name": profile["bank_name"], "account_no": hidden(profile["account_no"]), "pan": hidden(profile["pan"]), "uan": profile["uan"]},
            "today": {"date": today.isoformat(), "punches": [p["punched_at"] for p in punches]},
            "attendance": [{k: d[k] for k in ("date", "state", "check_in", "check_out", "hours", "late_minutes", "missing_punch", "holiday", "leave_code")} for d in self.day_records(tid, cid, e, start, today)],
            "leave": self.leave_balances(tid, cid, e["id"]), "leave_requests": self.list_leave_requests(tid, cid, e["id"]), "payslips": self.list_own_slips(tid, cid, e["id"]),
            "claims": self.list_claims(tid, cid, e["id"]), "loans": self.list_loans(tid, cid, e["id"]), "corrections": self._rows("hrms_corrections", tid, "work_date DESC", employee_id=e["id"]),
            "holidays": [h for h in self.list_holidays(tid, cid) if h["holiday_date"] >= today.isoformat() and h["state_code"] in ("", e["work_state"])][:8],
            "tax": self.get_declaration(tid, e["id"], tax_year_of(today.isoformat())), "team": self._team(tid, cid, e["id"]),
        }

    def _team(self, tid: str, cid: str, manager_id: str) -> Dict[str, Any]:
        people = {r["id"]: r for r in self._rows("hrms_employees", tid, "full_name", company_id=cid, manager_id=manager_id, status="active")}
        today = self.today(tid, cid)
        waiting = lambda rows: [r for r in rows if r["employee_id"] in people and r["status"] == "pending"]  # noqa: E731
        return {
            "people": [{"id": p["id"], "full_name": p["full_name"], "designation": p["designation"], "state": self.day_records(tid, cid, p, today, today)[0]["state"]} for p in people.values()],
            "leave": waiting(self.list_leave_requests(tid, cid)) if people else [], "claims": waiting(self.list_claims(tid, cid)) if people else [],
            "corrections": [{**r, "full_name": people[r["employee_id"]]["full_name"]} for r in waiting(self._rows("hrms_corrections", tid, "work_date", company_id=cid))],
        }

    def update_me(self, tid: str, cid: str, user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        e = self._me(tid, cid, user_id)
        self.update_employee(tid, cid, e["id"], {k: v for k, v in data.items() if k in OWN_EDITS}, user_id)
        return {"status": "saved"}

    def team_decide(self, tid: str, cid: str, user_id: str, kind: str, row_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """A manager decides for direct reports only."""
        table, decide = {"leave": ("hrms_leave_requests", self.decide_leave), "claims": ("hrms_claims", self.decide_claim), "corrections": ("hrms_corrections", self.decide_correction)}.get(kind, ("", None))
        if not decide:
            raise KeyError("Nothing to decide here")
        me = self._me(tid, cid, user_id)
        row = self._get(table, tid, row_id, "Request", cid)
        if self._employee(tid, row["employee_id"])["manager_id"] != me["id"]:
            raise PermissionError("You can decide only for people who report to you")
        return decide(tid, cid, row_id, data, user_id)

    def cancel_own_leave(self, tid: str, cid: str, user_id: str, row_id: str) -> Dict[str, Any]:
        me = self._me(tid, cid, user_id)
        if self._get("hrms_leave_requests", tid, row_id, "Leave request", cid)["employee_id"] != me["id"]:
            raise KeyError("Leave request not found")
        return self.cancel_leave(tid, cid, row_id, user_id, own=True)

    def waiting_approvals(self, tid: str, cid: str) -> Dict[str, List[Dict[str, Any]]]:
        """Everything HR can decide."""
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return {
            "leave": [r for r in self.list_leave_requests(tid, cid) if r["status"] == "pending"],
            "corrections": [{**r, "full_name": names[r["employee_id"]]} for r in self._rows("hrms_corrections", tid, "work_date", company_id=cid, status="pending")],
            "claims": [c for c in self.list_claims(tid, cid) if c["status"] == "pending"],
        }
