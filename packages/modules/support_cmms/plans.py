from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List, Optional

from packages.modules.support_cmms.assets import OPEN_JOBS
from packages.modules.support_cmms.common import choice, iso_date, lines, new_id, number, present, required, text, to_decimal, whole, worktime
from packages.modules.support_cmms.jobs import JobsMixin

UNITS = ("days", "weeks", "months")


class PlansMixin(JobsMixin):
    """Preventive maintenance by calendar or by meter, and predictive jobs from condition readings."""

    def list_plans(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = [present(p) for p in self._rows("cmms_plans", tid, "next_due_on", company_id=cid)]
        names = self._names(tid, (r["assigned_to"] for r in rows))
        out = []
        for r in rows:
            asset = self._get("cmms_assets", tid, r["asset_id"], "Equipment")
            point = self._get("cmms_points", tid, r["point_id"], "Reading") if r["point_id"] else None
            job = self._open_plan_job(tid, r["id"])
            meter_day = self._meter_due_on(tid, r, point) if point else None
            days = [d for d in (r["next_due_on"], meter_day) if d]
            due = min(days) if days else None
            out.append({
                **r, "asset_no": asset["asset_no"], "asset_name": asset["name"], "kind": asset["kind"], "customer_name": asset["customer_name"], "assigned_name": names[r["assigned_to"]],
                "point_name": point["name"] if point else "", "point_unit": point["unit"] if point else "", "point_value": float(point["last_value"]) if point and point["last_value"] else None,
                "due_on": due, "open_job": {"id": job["id"], "job_no": job["job_no"]} if job else None, "overdue": r["status"] == "active" and bool(due and due < self.today()),
            })
        return sorted(out, key=lambda p: (p["status"] != "active", p["due_on"] or "9999"))

    def create_plan(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, name="Name", asset_id="Equipment")
        every = whole(data.get("every_n") or 0, "Repeat every", 0, 1000)
        with self.db.transaction(tid):
            asset = self._get("cmms_assets", tid, data["asset_id"], "Equipment", cid)
            if asset["status"] == "retired":
                raise ValueError(f"{asset['asset_no']} is retired")
            point = self._get("cmms_points", tid, data["point_id"], "Meter", cid) if text(data.get("point_id")) else None
            if point and (point["asset_id"] != asset["id"] or point["kind"] != "meter"):
                raise ValueError("Choose a meter of the same equipment")
            if not every and not point:
                raise ValueError("Say how often: a number of days, weeks or months, or a meter")
            values: Dict[str, Any] = {
                "name": text(data["name"]), "asset_id": asset["id"], "every_n": every, "every_unit": choice(data.get("every_unit") or "months", "Unit", UNITS),
                "basis": choice(data.get("basis") or "done", "Count from", ("done", "fixed")), "lead_days": whole(data.get("lead_days", 7) or 0, "Open the job days ahead", 0, 90),
                "checklist": lines(data.get("checklist")), "est_minutes": whole(data.get("est_minutes") or 60, "Time needed", 5, 10080), "assigned_to": self._staff(tid, data.get("assigned_to"), "cmms.work"),
            }
            if every:
                values["next_due_on"] = iso_date(data["next_due_on"], "First due on") if text(data.get("next_due_on")) else self._step(self.today(), values)
            if point:
                step = number(data.get("every_reading"), f"Every how many {point['unit'] or 'units'}", exclusive=True)
                values.update(point_id=point["id"], every_reading=step)
                values["next_due_reading"] = number(data["next_due_reading"], "First due at") if text(data.get("next_due_reading")) else to_decimal(point["last_value"]) + step
            plan_id = new_id("cpl")
            self._insert("cmms_plans", {"id": plan_id, "tenant_id": tid, "company_id": cid, **values, "created_at": self.now()})
            self._log(tid, actor, "plan_created", "cmms_plan", plan_id, {"name": values["name"], "asset": asset["asset_no"]})
            self._open_due_jobs(tid, cid)
        return present(self._get("cmms_plans", tid, plan_id, "Schedule"))

    def set_plan_status(self, tid: str, cid: str, plan_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        status = choice(data.get("status"), "Status", ("active", "paused", "ended"))
        with self.db.transaction(tid):
            plan = self._get("cmms_plans", tid, plan_id, "Schedule", cid, lock=True)
            if plan["status"] == "ended":
                raise ValueError("This schedule has ended. Make a new one")
            self._update("cmms_plans", tid, plan_id, {"status": status})
            self._log(tid, actor, f"plan_{status}", "cmms_plan", plan_id)
        return present(self._get("cmms_plans", tid, plan_id, "Schedule"))

    def start_plan_now(self, tid: str, cid: str, plan_id: str, actor: str) -> Dict[str, Any]:
        """Open the job without waiting for its date."""
        with self.db.transaction(tid):
            plan = self._get("cmms_plans", tid, plan_id, "Schedule", cid, lock=True)
            if plan["status"] != "active":
                raise ValueError(f"This schedule is {plan['status']}")
            if self._open_plan_job(tid, plan_id):
                raise ValueError("Its job is already open")
            job_id = self._plan_job(tid, cid, plan, plan["next_due_on"] or self.today(), actor)
        return self.get_job(tid, cid, job_id)

    @staticmethod
    def _step(date: str, plan: Dict[str, Any]) -> str:
        n = int(plan["every_n"])
        return worktime.add_months(date, n) if plan["every_unit"] == "months" else worktime.add_days(date, n * (7 if plan["every_unit"] == "weeks" else 1))

    def _open_plan_job(self, tid: str, plan_id: str) -> Optional[Dict[str, Any]]:
        return next((j for j in self._rows("cmms_jobs", tid, plan_id=plan_id) if j["status"] in OPEN_JOBS), None)

    def _meter_due_on(self, tid: str, plan: Dict[str, Any], point: Dict[str, Any]) -> Optional[str]:
        """The day the meter should reach the next service, at the speed it was running up to the last reading."""
        if point["last_value"] is None:
            return None
        left = float(plan["next_due_reading"]) - float(point["last_value"])
        if left <= 0:
            return self.today()
        rate = self._daily_rate(tid, point)
        read_on = worktime.parse(point["last_read_at"]).astimezone(worktime.IST).date().isoformat()
        return max(self.today(), worktime.add_days(read_on, min(3650, int(left / rate)))) if rate else None

    def _plan_job(self, tid: str, cid: str, plan: Dict[str, Any], due_on: str, actor: str) -> str:
        checklist = [{"text": c, "result": "", "note": ""} for c in json.loads(plan["checklist"])]
        job_id = self._open_job(tid, cid, {
            "asset_id": plan["asset_id"], "kind": "preventive", "title": plan["name"], "due_on": due_on, "est_minutes": plan["est_minutes"],
        }, actor, {"plan_id": plan["id"], "checklist": checklist, **({"contract_id": plan["contract_id"]} if plan["contract_id"] else {})})
        person = plan["assigned_to"]
        if person and self.auth.has_permission(tid, person, "cmms.work"):
            self._update("cmms_jobs", tid, job_id, {"assigned_to": person, "status": "assigned"})
        return job_id

    def _open_due_jobs(self, tid: str, cid: str) -> List[str]:
        """Open a job for each schedule that is due, or will be within its notice."""
        opened, today = [], self.today()
        for row in self._rows("cmms_plans", tid, company_id=cid, status="active"):
            if row["end_on"] and row["next_due_on"] and row["next_due_on"] > row["end_on"] and not self._open_plan_job(tid, row["id"]):
                self._update("cmms_plans", tid, row["id"], {"status": "ended"})
                continue
            days = [row["next_due_on"]] if row["next_due_on"] else []
            if row["point_id"]:
                days.append(self._meter_due_on(tid, row, self._get("cmms_points", tid, row["point_id"], "Meter")))
            days = [d for d in days if d]
            if not days or min(days) > worktime.add_days(today, row["lead_days"]) or self._open_plan_job(tid, row["id"]):
                continue
            plan = self._get("cmms_plans", tid, row["id"], "Schedule", lock=True)
            if plan == row and not self._open_plan_job(tid, row["id"]):
                opened.append(self._plan_job(tid, cid, plan, min(days), "system"))
        return opened

    def _after_job(self, tid: str, job: Dict[str, Any], done: bool) -> None:
        """Move the schedule on, or start the trend afresh, once a job is finished. Skipping a visit moves it on too."""
        if job["point_id"]:
            self._update("cmms_points", tid, job["point_id"], {"trend_from": self.now()})
        if not job["plan_id"]:
            return
        plan, today = self._get("cmms_plans", tid, job["plan_id"], "Schedule", lock=True), self.today()
        values: Dict[str, Any] = {"last_done_on": today} if done else {}
        if plan["every_n"]:
            due = self._step(plan["next_due_on"] if plan["basis"] == "fixed" or not done else today, plan)
            while plan["basis"] == "fixed" and not plan["contract_id"] and due <= today:
                due = self._step(due, plan)
            values["next_due_on"] = due
        if plan["point_id"]:
            last = to_decimal(self._get("cmms_points", tid, plan["point_id"], "Meter")["last_value"])
            start = to_decimal(plan["next_due_reading"]) if plan["basis"] == "fixed" else last
            while start + to_decimal(plan["every_reading"]) <= last:
                start += to_decimal(plan["every_reading"])
            values["next_due_reading"] = start + to_decimal(plan["every_reading"])
        self._update("cmms_plans", tid, plan["id"], values)

    # ── Predictive ─────────────────────────────────────────────────────────
    def _act_on_point(self, tid: str, cid: str, point_id: str) -> List[Dict[str, str]]:
        """Open the job that a new reading calls for, unless one is open."""
        point = self._get("cmms_points", tid, point_id, "Reading")
        if point["kind"] == "meter":
            jobs = self._open_due_jobs(tid, cid)
        else:
            outlook = self._outlook(tid, point)
            if outlook["state"] not in ("limit", "trend") or any(j["status"] in OPEN_JOBS for j in self._rows("cmms_jobs", tid, point_id=point_id)):
                return []
            view = present(point)
            value, unit = f"{view['last_value']:g}", f" {point['unit']}" if point["unit"] else ""
            allowed = " to ".join(f"{view[k]:g}" for k in ("min_value", "max_value") if view[k] is not None)
            if outlook["state"] == "limit":
                title, why, due = f"{point['name']} is outside its limit", f"Read {value}{unit}. Allowed: {allowed}{unit}.", self.today()
            else:
                due = worktime.add_days(self.today(), outlook["days"])
                title, why = f"{point['name']} is heading for its limit", f"Read {value}{unit}. At this pace it passes its limit in about {outlook['days']} days. Allowed: {allowed}{unit}."
            jobs = [self._open_job(tid, cid, {
                "asset_id": point["asset_id"], "kind": "predictive", "title": title, "description": why, "due_on": due, "priority": "high" if outlook["state"] == "limit" else "normal",
            }, "system", {"point_id": point_id})]
        return [{"id": j, "job_no": self._get("cmms_jobs", tid, j, "Job")["job_no"]} for j in jobs]

    def dispatch_board(self, tid: str, cid: str, day: Optional[str] = None) -> Dict[str, Any]:
        """Who does what on one day, and the open jobs nobody is on yet."""
        date = iso_date(day, "Day") if text(day) else self.today()
        jobs = self.list_jobs(tid, cid)
        people = [u for u in self.auth.list_users(tid) if u["is_active"] and self.auth.has_permission(tid, u["id"], "cmms.work")]
        # An administrator can do everything, but belongs on the board only with a job in hand.
        people = [u for u in people if "*" not in u["permissions"] or any(j["assigned_to"] == u["id"] for j in jobs)]
        mine = lambda uid: [j for j in jobs if j["assigned_to"] == uid and ((j["scheduled_on"] or date) == date or (date == self.today() and j["scheduled_on"] < date))]  # noqa: E731
        return {
            "day": date, "weekday": dt.date.fromisoformat(date).isoweekday(), "unassigned": [j for j in jobs if not j["assigned_to"]],
            "people": [{"id": u["id"], "name": u["full_name"], "jobs": mine(u["id"]), "minutes": sum(j["est_minutes"] for j in mine(u["id"]))} for u in people],
        }
