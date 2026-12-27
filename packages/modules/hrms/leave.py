from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.hrms.attendance import AttendanceMixin
from packages.modules.hrms.common import ZERO, choice, days_between, flag, iso_date, new_id, number, required, text, to_decimal, utc_now_iso

HALF = Decimal("0.5")

DEFAULT_LEAVE = (
    {"code": "EL", "name": "Earned leave", "days_per_year": 18, "accrual": "monthly", "carry_forward": 30, "encashable": True},
    {"code": "CL", "name": "Casual leave", "days_per_year": 8, "accrual": "yearly"},
    {"code": "SL", "name": "Sick leave", "days_per_year": 7, "accrual": "yearly"},
    {"code": "LWP", "name": "Leave without pay", "paid": False, "accrual": "none"},
)


class LeaveMixin(AttendanceMixin):
    """Leave types, entitlement, requests and approvals. Balances are the sum of a ledger."""

    def list_leave_types(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{**t, "days_per_year": float(t["days_per_year"]), "carry_forward": float(t["carry_forward"])} for t in self._rows("hrms_leave_types", tid, "code", company_id=cid)]

    def save_leave_type(self, tid: str, cid: str, data: Dict[str, Any], actor: str, type_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, code="Short code", name="Name")
        values = {
            "code": text(data["code"]).upper()[:10], "name": text(data["name"]), "paid": flag(data.get("paid", True)), "days_per_year": number(data.get("days_per_year"), "Days a year", maximum=366),
            "accrual": choice(data.get("accrual", "yearly"), "Given", ("yearly", "monthly", "none")), "carry_forward": number(data.get("carry_forward"), "Carry forward", maximum=1000),
            "encashable": flag(data.get("encashable")), "allow_negative": flag(data.get("allow_negative")), "active": flag(data.get("active", True)),
        }
        with self.db.transaction(tid):
            clash = self._rows("hrms_leave_types", tid, company_id=cid, code=values["code"])
            if clash and clash[0]["id"] != type_id:
                raise ValueError(f"There is already a leave type {values['code']}")
            if type_id:
                old = self._get("hrms_leave_types", tid, type_id, "Leave type", cid)
                if old["paid"] != values["paid"] and self._rows("hrms_leave_requests", tid, leave_type_id=type_id):
                    raise ValueError("This leave type is in use, so it cannot switch between paid and unpaid. Add a new type instead")
                self._update("hrms_leave_types", tid, type_id, values)
            else:
                type_id = new_id("lvt")
                starts = iso_date(data["starts_on"], "Counts from") if data.get("starts_on") else self._leave_year(tid, cid, self.today(tid, cid)).isoformat()
                self._insert("hrms_leave_types", {"id": type_id, "tenant_id": tid, "company_id": cid, **values, "starts_on": starts, "created_at": utc_now_iso()})
            self._log(tid, actor, "leave_type.saved", "hrms_leave_type", type_id, {"code": values["code"]})
        return self._get("hrms_leave_types", tid, type_id, "Leave type")

    # ── Entitlement ────────────────────────────────────────────────────────
    def _leave_year(self, tid: str, cid: str, day: dt.date) -> dt.date:
        first = self.get_settings(tid, cid)["leave_year_start"]
        return dt.date(day.year if day.month >= first else day.year - 1, first, 1)

    def _credit(self, tid: str, employee_id: str, type_id: str, day: str, kind: str, period: str, days: Decimal, note: str = "") -> None:
        self._insert("hrms_leave_ledger", {"id": new_id("lvl"), "tenant_id": tid, "employee_id": employee_id, "leave_type_id": type_id, "entry_date": day, "kind": kind,
                                           "period": period, "days": days, "note": note, "created_at": utc_now_iso()})

    def _bring_up_to_date(self, tid: str, cid: str, e: Dict[str, Any]) -> None:
        """Add the entitlement that is due by today, and drop what a new year does not carry forward. Each entry happens once."""
        today = min(self.today(tid, cid), dt.date.fromisoformat(e["exit_date"])) if e["exit_date"] else self.today(tid, cid)
        joined = dt.date.fromisoformat(e["joined_on"])
        done = {(r["leave_type_id"], r["kind"], r["period"]) for r in self._rows("hrms_leave_ledger", tid, employee_id=e["id"]) if r["kind"] in ("accrual", "lapse")}
        for t in self._rows("hrms_leave_types", tid, company_id=cid, active=1):
            quota = to_decimal(t["days_per_year"])
            if t["accrual"] == "none" or quota <= 0:
                continue
            begin = max(joined, dt.date.fromisoformat(t["starts_on"]))
            year = self._leave_year(tid, cid, begin)
            while year <= today:
                following = year.replace(year=year.year + 1)
                if year > begin and (t["id"], "lapse", year.isoformat()) not in done:
                    held = sum((to_decimal(r["days"]) for r in self._rows("hrms_leave_ledger", tid, employee_id=e["id"], leave_type_id=t["id"]) if r["entry_date"] < year.isoformat()), ZERO)
                    dropped = max(ZERO, held - to_decimal(t["carry_forward"]))
                    self._credit(tid, e["id"], t["id"], year.isoformat(), "lapse", year.isoformat(), -dropped, "Not carried into the new year")
                months = [m for m in ((year.month - 1 + n) for n in range(12))]
                starts = [dt.date(year.year + m // 12, m % 12 + 1, 1) for m in months]
                # A month counts when the person was there by the 15th.
                counted = [s for s in starts if s.replace(day=15) >= begin]
                if t["accrual"] == "yearly" and counted and max(begin, year) <= today and (t["id"], "accrual", year.isoformat()) not in done:
                    days = (quota * len(counted) / 12 * 2).quantize(Decimal(1)) / 2
                    self._credit(tid, e["id"], t["id"], max(begin, year).isoformat(), "accrual", year.isoformat(), days)
                if t["accrual"] == "monthly":
                    for s in counted:
                        if s <= today and (t["id"], "accrual", s.isoformat()) not in done:
                            self._credit(tid, e["id"], t["id"], max(s, begin).isoformat(), "accrual", s.isoformat(), (quota / 12).quantize(Decimal("0.01")))
                year = following

    def leave_balances(self, tid: str, cid: str, employee_id: str) -> List[Dict[str, Any]]:
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            self._bring_up_to_date(tid, cid, e)
            ledger = self._rows("hrms_leave_ledger", tid, employee_id=employee_id)
            waiting = self._rows("hrms_leave_requests", tid, employee_id=employee_id, status="pending")
            out = []
            for t in self._rows("hrms_leave_types", tid, "code", company_id=cid, active=1):
                mine = [r for r in ledger if r["leave_type_id"] == t["id"]]
                out.append({
                    "leave_type_id": t["id"], "code": t["code"], "name": t["name"], "paid": t["paid"], "limited": t["accrual"] != "none", "encashable": t["encashable"],
                    "balance": float(sum((to_decimal(r["days"]) for r in mine), ZERO)), "taken": float(-sum((to_decimal(r["days"]) for r in mine if r["kind"] in ("taken", "restored")), ZERO)),
                    "pending": float(sum((to_decimal(r["days"]) for r in waiting if r["leave_type_id"] == t["id"]), ZERO)),
                })
        return out

    def adjust_leave(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> List[Dict[str, Any]]:
        """Set a balance, for example the one brought from an earlier system."""
        required(data, leave_type_id="Leave type", balance="Balance", note="Reason")
        target = number(data["balance"], "Balance", -366, maximum=1000)
        with self.db.transaction(tid):
            self._get("hrms_leave_types", tid, data["leave_type_id"], "Leave type", cid)
            now = next((to_decimal(b["balance"]) for b in self.leave_balances(tid, cid, employee_id) if b["leave_type_id"] == data["leave_type_id"]), ZERO)
            if target != now:
                self._credit(tid, employee_id, data["leave_type_id"], self.today(tid, cid).isoformat(), "adjustment", new_id("adj"), target - now, text(data["note"]))
                self._log(tid, actor, "leave.adjusted", "hrms_employee", employee_id)
        return self.leave_balances(tid, cid, employee_id)

    def leave_balance_sheet(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{"id": e["id"], "employee_no": e["employee_no"], "full_name": e["full_name"], "balances": self.leave_balances(tid, cid, e["id"])}
                for e in self._rows("hrms_employees", tid, "full_name", company_id=cid, status="active")]

    # ── Requests ───────────────────────────────────────────────────────────
    def request_leave(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, leave_type_id="Leave type", from_date="From")
        start = iso_date(data["from_date"], "From")
        end = iso_date(data.get("to_date") or start, "To")
        half = flag(data.get("half_day"))
        if end < start:
            raise ValueError("The last day is before the first day")
        if half and start != end:
            raise ValueError("A half day is for one date only")
        first, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        if (last - first).days > 365:
            raise ValueError("Leave can be at most one year at a time")
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            kind = self._get("hrms_leave_types", tid, data["leave_type_id"], "Leave type", cid)
            if not kind["active"]:
                raise ValueError("This leave type is no longer used")
            if start < e["joined_on"] or (e["exit_date"] and end > e["exit_date"]):
                raise ValueError("The leave is outside the time of employment")
            for month_key in sorted({d.isoformat()[:7] for d in days_between(first, last)}):
                self._refuse_locked(tid, cid, employee_id, month_key)
            clash = self.db.fetchone(
                "SELECT request_no FROM hrms_leave_requests WHERE tenant_id = ? AND employee_id = ? AND status IN ('pending', 'approved') AND from_date <= ? AND to_date >= ?",
                (tid, employee_id, end, start))
            if clash:
                raise ValueError(f"These dates overlap with {clash['request_no']}")
            days = sum((Decimal(1) for d in self.day_records(tid, cid, e, first, last) if not d["off"]), ZERO)
            if not days:
                raise ValueError("These dates are already days off")
            days = HALF if half else days
            self._need_balance(tid, cid, e, kind, days, pending=True)
            row_id, no = new_id("lvr"), self.numbering.next_number(tid, cid, "LEAVE")
            self._insert("hrms_leave_requests", {
                "id": row_id, "tenant_id": tid, "company_id": cid, "request_no": no, "employee_id": employee_id, "leave_type_id": kind["id"], "from_date": start, "to_date": end,
                "half_day": half, "days": days, "reason": text(data.get("reason")), "created_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "leave.requested", "hrms_leave_request", row_id, {"request_no": no})
            self._notify_manager(tid, e, "Leave to approve", f"{e['full_name']} asked for leave from {start} to {end}.")
        return self.get_leave_request(tid, cid, row_id)

    def _need_balance(self, tid: str, cid: str, e: Dict[str, Any], kind: Dict[str, Any], days: Decimal, pending: bool) -> None:
        if kind["accrual"] == "none" or kind["allow_negative"]:
            return
        b = next(x for x in self.leave_balances(tid, cid, e["id"]) if x["leave_type_id"] == kind["id"])
        free = to_decimal(b["balance"]) - (to_decimal(b["pending"]) if pending else ZERO)
        if days > free:
            raise ValueError(f"Only {free:g} days of {kind['name'].lower()} are left, and this needs {days:g}")

    def get_leave_request(self, tid: str, cid: str, row_id: str) -> Dict[str, Any]:
        return self._leave_view(tid, [self._get("hrms_leave_requests", tid, row_id, "Leave request", cid)])[0]

    def _leave_view(self, tid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for r in rows:
            e = self._employee(tid, r["employee_id"])
            kind = self._get("hrms_leave_types", tid, r["leave_type_id"], "Leave type")
            out.append({**r, "days": float(r["days"]), "full_name": e["full_name"], "employee_no": e["employee_no"], "leave_type": kind["name"], "leave_code": kind["code"], "paid": kind["paid"],
                        "decided_by_name": self._user_name(tid, r["decided_by"])})
        return out

    def list_leave_requests(self, tid: str, cid: str, employee_id: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"employee_id": employee_id} if employee_id else {}
        return self._leave_view(tid, self._rows("hrms_leave_requests", tid, "from_date DESC", company_id=cid, **where))

    def decide_leave(self, tid: str, cid: str, row_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected"))
        with self.db.transaction(tid):
            r = self._get("hrms_leave_requests", tid, row_id, "Leave request", cid)
            if r["status"] != "pending":
                raise ValueError(f"This request is already {r['status']}")
            e = self._employee(tid, r["employee_id"])
            self._refuse_own(e, actor)
            if decision == "approved":
                for d in (r["from_date"], r["to_date"]):
                    self._refuse_locked(tid, cid, e["id"], d)
                kind = self._get("hrms_leave_types", tid, r["leave_type_id"], "Leave type")
                self._need_balance(tid, cid, e, kind, to_decimal(r["days"]), pending=False)
                self._credit(tid, e["id"], kind["id"], r["from_date"], "taken", row_id, -to_decimal(r["days"]))
            self._update("hrms_leave_requests", tid, row_id, {"status": decision, "decided_by": actor, "decided_at": utc_now_iso(), "decision_note": text(data.get("note"))})
            self._log(tid, actor, f"leave.{decision}", "hrms_leave_request", row_id, {"request_no": r["request_no"]})
            self._notify(tid, e["user_id"], f"Leave {decision}", f"Your leave from {r['from_date']} to {r['to_date']} was {decision}.")
        return self.get_leave_request(tid, cid, row_id)

    def cancel_leave(self, tid: str, cid: str, row_id: str, actor: str, own: bool = False) -> Dict[str, Any]:
        with self.db.transaction(tid):
            r = self._get("hrms_leave_requests", tid, row_id, "Leave request", cid)
            if r["status"] not in ("pending", "approved"):
                raise ValueError(f"This request is already {r['status']}")
            if r["status"] == "approved":
                if own and r["from_date"] <= self.today(tid, cid).isoformat():
                    raise ValueError("This leave has started. Ask HR to cancel it")
                for d in (r["from_date"], r["to_date"]):
                    self._refuse_locked(tid, cid, r["employee_id"], d)
                self._credit(tid, r["employee_id"], r["leave_type_id"], r["from_date"], "restored", row_id, to_decimal(r["days"]))
            self._update("hrms_leave_requests", tid, row_id, {"status": "cancelled", "decided_by": actor, "decided_at": utc_now_iso()})
            self._log(tid, actor, "leave.cancelled", "hrms_leave_request", row_id, {"request_no": r["request_no"]})
        return self.get_leave_request(tid, cid, row_id)

    # ── Used by attendance, payroll and other modules ──────────────────────
    def _leave_days(self, tid: str, employee_id: str, start: str, end: str) -> Dict[str, Tuple[Decimal, bool, str]]:
        """Approved leave by date: the share of the day, whether it is paid, and the leave code."""
        out: Dict[str, Tuple[Decimal, bool, str]] = {}
        for r in self.db.fetchall(
            "SELECT r.*, t.paid, t.code FROM hrms_leave_requests r JOIN hrms_leave_types t ON t.id = r.leave_type_id AND t.tenant_id = r.tenant_id "
            "WHERE r.tenant_id = ? AND r.employee_id = ? AND r.status = 'approved' AND r.from_date <= ? AND r.to_date >= ?", (tid, employee_id, end, start)):
            for d in days_between(dt.date.fromisoformat(max(r["from_date"], start)), dt.date.fromisoformat(min(r["to_date"], end))):
                out[d.isoformat()] = (HALF if r["half_day"] else Decimal(1), bool(r["paid"]), r["code"])
        return out

    def approved_leave(self, tenant_id: str, company_id: str, date_from: str, date_to: str) -> List[Dict[str, Any]]:
        """Working days on approved leave, for capacity planning. Says nothing about the kind of leave or its reason."""
        start, end = iso_date(date_from, "From"), iso_date(date_to, "To")
        out = []
        for e in self._rows("hrms_employees", tenant_id, "full_name", company_id=company_id):
            leave = self._leave_days(tenant_id, e["id"], start, end)
            if not leave:
                continue
            for d in self.day_records(tenant_id, company_id, e, dt.date.fromisoformat(min(leave)), dt.date.fromisoformat(max(leave))):
                if d["date"] in leave and not d["off"]:
                    out.append({"employee_id": e["id"], "date": d["date"], "fraction": float(leave[d["date"]][0])})
        return out
