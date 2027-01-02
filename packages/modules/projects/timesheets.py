from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.modules.projects.common import (
    ZERO, choice, day, flag, iso_date, monday, money, number, present, required, text, to_decimal, today_iso, utc_now_iso,
)
from packages.modules.projects.templates import TemplatesMixin

DAY_LIMIT = Decimal("24")


class TimesheetsMixin(TemplatesMixin):
    """Hours worked, entered by day or by week, then approved. `manage` marks a user who may act for everyone."""

    def _time_person(self, tid: str, cid: str, person_id: Optional[str], actor: str, manage: bool) -> Dict[str, Any]:
        own = self.person_for_user(tid, cid, actor)
        if not person_id or (own and own["id"] == person_id):
            if not own:
                raise ValueError("Your login is not linked to anyone on the team list yet. Ask your manager to link it under Team.")
            return own
        if not manage:
            raise ValueError("You can only see and fill in your own hours")
        return self._person(tid, cid, person_id)

    def _time_target(self, tid: str, cid: str, project_id: Any, task_id: Optional[str], cache: Dict[Any, Any]) -> Dict[str, Any]:
        """Check that hours may be recorded here, and return the project."""
        key = (project_id, task_id)
        if key not in cache:
            project = self._open_project(tid, cid, project_id)
            if task_id:
                task = self._task(tid, project["id"], task_id)
                if self._rows("proj_tasks", tid, parent_id=task_id):
                    raise ValueError(f"\"{task['name']}\" sums up other tasks. Record hours on one of those.")
            cache[key] = project
        return cache[key]

    def _check_days(self, tid: str, person_id: str, dates: List[str]) -> None:
        for date in set(dates):
            total = sum((to_decimal(e["hours"]) for e in self._rows("proj_time", tid, person_id=person_id, work_date=date)), ZERO)
            if total > DAY_LIMIT:
                raise ValueError(f"That makes {total} hours on {date}, more than a day has")

    def log_time(self, tid: str, cid: str, data: Dict[str, Any], actor: str, manage: bool) -> Dict[str, Any]:
        """One entry, sent for approval at once."""
        required(data, project_id="Project", work_date="Date", hours="Hours")
        with self.db.transaction(tid):
            person = self._time_person(tid, cid, data.get("person_id"), actor, manage)
            project = self._time_target(tid, cid, data["project_id"], data.get("task_id") or None, {})
            row = {
                **self._stamp(tid, cid, "ptim", actor), "project_id": project["id"], "task_id": data.get("task_id") or None, "person_id": person["id"],
                "work_date": self._work_date(data["work_date"]), "hours": number(money(data["hours"], "Hours"), "Hours", ZERO, DAY_LIMIT, exclusive=True),
                "is_billable": self._billable(project, data.get("is_billable", True)), "note": text(data.get("note")), "status": "submitted"}
            self._insert("proj_time", row)
            self._check_days(tid, person["id"], [row["work_date"]])
            return present(self._get("proj_time", tid, row["id"], "Entry"))

    @staticmethod
    def _work_date(value: Any) -> str:
        date = iso_date(value, "Date")
        if date > (dt.date.today() + dt.timedelta(days=1)).isoformat():
            raise ValueError("Hours can't be recorded for a future date")
        return date

    @staticmethod
    def _billable(project: Dict[str, Any], wanted: Any) -> int:
        return 0 if project["billing_method"] == "non_billable" else flag(wanted)

    def get_week(self, tid: str, cid: str, person_id: Optional[str], week_of: Optional[str], actor: str, manage: bool) -> Dict[str, Any]:
        start = monday(iso_date(week_of or today_iso(), "Week"))
        days = [(start + dt.timedelta(days=i)).isoformat() for i in range(7)]
        if manage and not person_id and not self.person_for_user(tid, cid, actor):
            # An owner or manager who records no hours can still pick someone else's week.
            return {"person": None, "weekly_hours": 0, "days": days, "lines": [], "total": 0, "open": False, "suggested": []}
        person = self._time_person(tid, cid, person_id, actor, manage)
        entries = [e for e in self._rows("proj_time", tid, "work_date, created_at", person_id=person["id"]) if days[0] <= e["work_date"] <= days[6]]
        labels = self._time_labels(tid, cid, entries)
        lines: Dict[Any, Dict[str, Any]] = {}
        for e in entries:
            key = (e["project_id"], e["task_id"], e["is_billable"])
            line = lines.setdefault(key, {
                "project_id": e["project_id"], "task_id": e["task_id"], "is_billable": e["is_billable"], **labels[e["id"]], "cells": [[] for _ in days]})
            line["cells"][days.index(e["work_date"])].append(
                {"hours": float(e["hours"]), "status": e["status"], "note": e["note"], "reject_reason": e["reject_reason"]})
        return {
            "person": {k: person[k] for k in ("id", "name")}, "weekly_hours": float(person["weekly_hours"]), "days": days, "lines": list(lines.values()),
            "total": float(sum((to_decimal(e["hours"]) for e in entries), ZERO)), "open": any(e["status"] in ("draft", "rejected") for e in entries),
            "suggested": self._suggested_tasks(tid, cid, person["id"], days, {k[1] for k in lines})}

    def _suggested_tasks(self, tid: str, cid: str, person_id: str, days: List[str], have: set) -> List[Dict[str, Any]]:
        """This person's tasks planned for the week, so nobody has to look them up."""
        projects = {p["id"]: p for p in self._rows("proj_projects", tid, company_id=cid) if p["status"] == "active"}
        tasks = self._rows("proj_tasks", tid, "start_date", assignee_id=person_id)
        return [
            {"project_id": t["project_id"], "task_id": t["id"], "is_billable": self._billable(projects[t["project_id"]], t["is_billable"]),
             "project_no": projects[t["project_id"]]["project_no"], "project_name": projects[t["project_id"]]["name"], "task_name": t["name"]}
            for t in tasks
            if t["project_id"] in projects and t["id"] not in have and t["status"] != "done" and t["kind"] == "task"
            and (not t["start_date"] or t["start_date"] <= days[6]) and not self._rows("proj_tasks", tid, parent_id=t["id"])]

    def save_week(self, tid: str, cid: str, data: Dict[str, Any], actor: str, manage: bool) -> Dict[str, Any]:
        """Replace this week's open hours. Hours already sent or approved stay as they are."""
        required(data, week="Week")
        start = monday(iso_date(data["week"], "Week"))
        days = [(start + dt.timedelta(days=i)).isoformat() for i in range(7)]
        with self.db.transaction(tid):
            person = self._time_person(tid, cid, data.get("person_id"), actor, manage)
            self.db.lock_row("proj_people", tid, person["id"])
            notes: Dict[Any, str] = {}
            for e in self._rows("proj_time", tid, person_id=person["id"]):
                if e["work_date"] in days and e["status"] in ("draft", "rejected"):
                    notes[(e["project_id"], e["task_id"], e["work_date"])] = e["note"]
                    self._delete("proj_time", tid, id=e["id"])
            cache: Dict[Any, Any] = {}
            status = "submitted" if data.get("submit") else "draft"
            for line in data.get("lines") or []:
                hours = [money(h, "Hours") for h in (line.get("hours") or [])]
                if len(hours) > 7:
                    raise ValueError("A week has seven days")
                if not any(hours):
                    continue
                required(line, project_id="Project")
                task_id = line.get("task_id") or None
                project = self._time_target(tid, cid, line["project_id"], task_id, cache)
                for date, h in zip(days, hours):
                    if h <= 0:
                        continue
                    self._insert("proj_time", {
                        **self._stamp(tid, cid, "ptim", actor), "project_id": project["id"], "task_id": task_id, "person_id": person["id"],
                        "work_date": self._work_date(date), "hours": h, "is_billable": self._billable(project, line.get("is_billable", True)),
                        "note": text(line.get("note")) or notes.get((project["id"], task_id, date), ""), "status": status})
            self._check_days(tid, person["id"], days)
            return self.get_week(tid, cid, person["id"], days[0], actor, manage)

    def _time_labels(self, tid: str, cid: str, entries: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        projects = {p["id"]: p for p in self._rows("proj_projects", tid, company_id=cid)}
        tasks: Dict[str, str] = {}
        for pid in {e["project_id"] for e in entries if e["task_id"]}:
            tasks.update({t["id"]: t["name"] for t in self._rows("proj_tasks", tid, project_id=pid)})
        return {e["id"]: {"project_no": projects[e["project_id"]]["project_no"], "project_name": projects[e["project_id"]]["name"],
                          "task_name": tasks.get(e["task_id"], "")} for e in entries}

    def list_time(self, tid: str, cid: str, actor: str, manage: bool, project_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"company_id": cid, **({"project_id": project_id} if project_id else {}), **({"status": status} if status else {})}
        entries = self._rows("proj_time", tid, "work_date DESC, created_at DESC", **where)
        if not manage:
            own = self.person_for_user(tid, cid, actor)
            entries = [e for e in entries if own and e["person_id"] == own["id"]]
        names, labels = self._names(tid, cid), self._time_labels(tid, cid, entries)
        return [{**present(e), "person_name": names.get(e["person_id"], ""), **labels[e["id"]]} for e in entries]

    def decide_time(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Approve or send back a list of entries."""
        required(data, ids="Hours to decide on")
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected"))
        reason = text(data.get("reason"))
        if decision == "rejected" and not reason:
            raise ValueError("Say what should be corrected")
        with self.db.transaction(tid):
            for entry_id in data["ids"]:
                entry = self._get("proj_time", tid, entry_id, "Entry", cid)
                self._project(tid, cid, entry["project_id"], lock=True)
                entry = self._get("proj_time", tid, entry_id, "Entry", cid)
                if entry["billing_id"]:
                    raise ValueError("Some of these hours are already invoiced")
                if entry["status"] != "submitted" and not (entry["status"] == "approved" and decision == "rejected"):
                    raise ValueError("Some of these hours were already decided. Refresh and try again.")
                person = self._person(tid, cid, entry["person_id"])
                self._update("proj_time", tid, entry_id, {
                    "status": decision, "reject_reason": reason if decision == "rejected" else "", "decided_by": actor, "decided_at": utc_now_iso(),
                    "cost_rate": person["cost_rate"] if decision == "approved" and to_decimal(person["cost_rate"]) > 0 else None})
            self._log(tid, actor, f"time_{decision}", "proj_time", data["ids"][0], {"entries": len(data["ids"]), "reason": reason})
        return {"status": decision, "entries": len(data["ids"])}

    def delete_time(self, tid: str, cid: str, entry_id: str, actor: str, manage: bool) -> Dict[str, Any]:
        with self.db.transaction(tid):
            entry = self._get("proj_time", tid, entry_id, "Entry", cid)
            self._time_person(tid, cid, entry["person_id"], actor, manage)
            if entry["status"] == "approved":
                raise ValueError("These hours are approved. Send them back first.")
            self._delete("proj_time", tid, id=entry_id)
            self._log(tid, actor, "time_removed", "proj_time", entry_id, {"date": entry["work_date"], "hours": entry["hours"]})
            return {"status": "removed"}
