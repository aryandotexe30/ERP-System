from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.projects.billing import BillingMixin
from packages.modules.projects.common import (
    HUNDRED, ZERO, day, iso_date, monday, money, number, present, required, text, to_decimal, today_iso, workdays,
)

TEAM_WEEK = 6  # people are planned over Monday to Saturday


class ResourcesMixin(BillingMixin):
    """Who is booked on what, who has room, and how much of their time is charged."""

    def save_allocation(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str, allocation_id: Optional[str] = None) -> Dict[str, Any]:
        with self.db.transaction(tid):
            old = None
            if allocation_id:
                old = self._get("proj_allocations", tid, allocation_id, "Booking", cid)
                project_id = old["project_id"]
            project = self._open_project(tid, cid, project_id)
            merged = {"start_date": project["start_date"], "end_date": project["end_date"], **(old or {}), **data}
            required(merged, person_id="Person", start_date="From", end_date="To")
            person = self._person(tid, cid, merged["person_id"], active=True)
            start, end = iso_date(merged["start_date"], "From"), iso_date(merged["end_date"], "To")
            if end < start:
                raise ValueError("The booking ends before it starts")
            values = {
                "project_id": project["id"], "person_id": person["id"], "role": text(merged.get("role")), "start_date": start, "end_date": end,
                "hours_per_week": number(money(merged.get("hours_per_week"), "Hours per week"), "Hours per week", ZERO, to_decimal(100)),
                "bill_rate": money(merged["bill_rate"], "Charge per hour") if merged.get("bill_rate") else None}
            if old:
                self._update("proj_allocations", tid, old["id"], values)
            else:
                values = {**self._stamp(tid, cid, "palc", actor), **values}
                self._insert("proj_allocations", values)
            self._log(tid, actor, "person_booked", "proj_project", project["id"], {"person": person["name"], "from": start, "to": end})
            return present(self._get("proj_allocations", tid, old["id"] if old else values["id"], "Booking"))

    def delete_allocation(self, tid: str, cid: str, allocation_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("proj_allocations", tid, allocation_id, "Booking", cid)
            self._open_project(tid, cid, row["project_id"])
            self._delete("proj_allocations", tid, id=allocation_id)
            self._log(tid, actor, "booking_removed", "proj_project", row["project_id"], {"booking": allocation_id})
            return {"status": "removed"}

    def _leave_days(self, tid: str, cid: str, start: str, end: str) -> List[Dict[str, Any]]:
        hr = self._hr()
        return hr.approved_leave(tid, cid, start, end) if hasattr(hr, "approved_leave") else []

    def capacity(self, tid: str, cid: str, start: Optional[str] = None, weeks: int = 8) -> Dict[str, Any]:
        """Hours planned against hours available, per person and week.

        A person booked on a project counts at the booked hours. Tasks given to someone without a booking there
        spread their remaining hours over the task's days.
        """
        first = monday(iso_date(start or today_iso(), "From"))
        weeks = min(max(weeks, 1), 26)
        spans = [(first + dt.timedelta(weeks=i), first + dt.timedelta(weeks=i, days=6)) for i in range(weeks)]
        people = [p for p in self.list_people(tid, cid) if p["status"] == "active"]
        projects = {p["id"]: p for p in self._rows("proj_projects", tid, company_id=cid) if p["status"] in ("planned", "active")}
        planned: Dict[Tuple[str, int], Dict[str, Decimal]] = {}

        def spread(person_id: str, project_id: str, from_: dt.date, to: dt.date, hours: Decimal, per_week: bool) -> None:
            whole = workdays(from_, to, TEAM_WEEK)
            for i, (a, b) in enumerate(spans):
                days = workdays(max(a, from_), min(b, to), TEAM_WEEK)
                if days and hours:
                    cell = planned.setdefault((person_id, i), {})
                    cell[project_id] = cell.get(project_id, ZERO) + hours * days / (TEAM_WEEK if per_week else whole)

        booked = set()
        for a in self._rows("proj_allocations", tid, company_id=cid):
            if a["project_id"] in projects and to_decimal(a["hours_per_week"]) > 0:
                booked.add((a["person_id"], a["project_id"]))
                spread(a["person_id"], a["project_id"], day(a["start_date"]), day(a["end_date"]), to_decimal(a["hours_per_week"]), True)
        this_week = monday(today_iso())
        for pid in projects:
            tasks = self._rows("proj_tasks", tid, project_id=pid)
            parents = {t["parent_id"] for t in tasks}
            for t in tasks:
                if not t["assignee_id"] or t["id"] in parents or t["status"] == "done" or not t["end_date"] or (t["assignee_id"], pid) in booked:
                    continue
                left = to_decimal(t["est_hours"]) * (HUNDRED - to_decimal(t["progress_pct"])) / HUNDRED
                # Work that should be finished already still has to be done, so it lands in this week.
                late = day(t["end_date"]) < this_week
                spread(t["assignee_id"], pid, max(day(t["start_date"]), this_week), this_week + dt.timedelta(days=5) if late else day(t["end_date"]), left, False)

        away: Dict[Tuple[str, int], Decimal] = {}
        for leave in self._leave_days(tid, cid, spans[0][0].isoformat(), spans[-1][1].isoformat()):
            week = (day(leave["date"]) - first).days // 7
            if day(leave["date"]).weekday() < TEAM_WEEK:
                away[(leave["employee_id"], week)] = away.get((leave["employee_id"], week), ZERO) + to_decimal(leave.get("fraction", 1))
        rows = []
        for p in people:
            cells = []
            for i in range(weeks):
                leave_days = min(away.get((p["hr_employee_id"], i), ZERO), Decimal(TEAM_WEEK))
                room = to_decimal(p["weekly_hours"]) * (TEAM_WEEK - leave_days) / TEAM_WEEK
                parts = planned.get((p["id"], i), {})
                total = sum(parts.values(), ZERO)
                cells.append({
                    "available": round(float(room), 1), "planned": round(float(total), 1), "leave_days": float(leave_days), "over": total > room + Decimal("0.05"),
                    "projects": [{"project_no": projects[k]["project_no"], "name": projects[k]["name"], "hours": round(float(v), 1)} for k, v in parts.items()]})
            rows.append({**{k: p[k] for k in ("id", "name", "designation", "weekly_hours")}, "weeks": cells})
        return {"weeks": [a.isoformat() for a, _ in spans], "people": rows}

    def utilisation(self, tid: str, cid: str, start: Optional[str] = None, end: Optional[str] = None) -> Dict[str, Any]:
        """Hours recorded per person, and the share the customer pays for."""
        last = iso_date(end or today_iso(), "To")
        first = iso_date(start or (day(last) - dt.timedelta(days=29)).isoformat(), "From")
        if last < first:
            raise ValueError("The end date is before the start date")
        entries = [e for e in self._rows("proj_time", tid, company_id=cid) if e["status"] in ("submitted", "approved") and first <= e["work_date"] <= last]
        away: Dict[str, Decimal] = {}
        for leave in self._leave_days(tid, cid, first, last):
            away[leave["employee_id"]] = away.get(leave["employee_id"], ZERO) + to_decimal(leave.get("fraction", 1))
        rows = []
        for p in self.list_people(tid, cid):
            mine = [e for e in entries if e["person_id"] == p["id"]]
            if p["status"] != "active" and not mine:
                continue
            total = sum((to_decimal(e["hours"]) for e in mine), ZERO)
            charged = sum((to_decimal(e["hours"]) for e in mine if e["is_billable"]), ZERO)
            days = max(Decimal(workdays(day(first), day(last), TEAM_WEEK)) - away.get(p["hr_employee_id"], ZERO), ZERO)
            room = to_decimal(p["weekly_hours"]) * days / TEAM_WEEK
            rows.append({"id": p["id"], "name": p["name"], "designation": p["designation"], "available": round(float(room), 1), "hours": float(total), "billable": float(charged),
                         "used_pct": self._pct(total, room), "billable_pct": self._pct(charged, room)})
        return {"from": first, "to": last, "people": rows}
