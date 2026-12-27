from __future__ import annotations

import datetime as dt
import json
from typing import Any, Dict, List, Optional

from packages.modules.projects.common import (
    BILLING_METHODS, HUNDRED, ZERO, choice, day, money, new_id, number, percent, required, round_money, shift_workdays, text, to_decimal, workdays,
)
from packages.modules.projects.planning import PlanningMixin

# Each line: name, line it belongs under, first working day, working days, hours, lines it waits for, share of the price in percent.
STARTERS = [
    ("Machine supply and installation", "From order to handover at the customer's site", "milestone", 6, [
        ("Design and approval", None, 1, 0, 0, [], 0), ("Site survey", 1, 1, 2, 16, [], 0), ("Drawings", 1, 3, 5, 40, [2], 0),
        ("Drawings approved by customer", 1, 7, 1, 0, [3], 20), ("Supply", None, 8, 0, 0, [], 0), ("Buy bought-out parts", 5, 8, 10, 20, [4], 0),
        ("Fabrication and assembly", 5, 13, 12, 160, [4], 0), ("Material reached site", 5, 24, 1, 0, [6, 7], 40),
        ("Site work", None, 25, 0, 0, [], 0), ("Installation", 9, 25, 6, 96, [8], 0), ("Testing and commissioning", 9, 31, 3, 36, [10], 0),
        ("Operator training", 9, 34, 1, 8, [11], 0), ("Handover signed", 9, 34, 1, 0, [12], 40)]),
    ("Software implementation", "Study, set up, train and go live", "milestone", 5, [
        ("Requirement study", None, 1, 5, 40, [], 0), ("Scope signed", None, 5, 1, 0, [1], 25), ("Setup and customisation", None, 6, 15, 180, [2], 0),
        ("Data migration", None, 16, 5, 40, [2], 0), ("User testing", None, 21, 5, 40, [3, 4], 0), ("Go live", None, 25, 1, 0, [5], 50),
        ("Support after go live", None, 26, 10, 40, [6], 0), ("Final acceptance", None, 35, 1, 0, [7], 25)]),
    ("Consulting by the hour", "Monthly advisory work charged on time spent", "time_materials", 5, [
        ("Study and findings", None, 1, 10, 60, [], 0), ("Recommendations", None, 11, 5, 30, [1], 0), ("Hand-holding", None, 16, 20, 80, [2], 0)]),
]


class TemplatesMixin(PlanningMixin):
    """Reusable project plans. A line's number is its place in the list, starting at 1."""

    def list_templates(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [self._template(r) for r in self._rows("proj_templates", tid, "name", company_id=cid)]

    @staticmethod
    def _template(row: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(row)
        row["lines"] = json.loads(row.pop("lines_json"))
        return row

    def save_template(self, tid: str, cid: str, template_id: Optional[str], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, name="Template name", billing_method="How the customer pays", lines="Tasks")
        values = {
            "name": text(data["name"]), "description": text(data.get("description")), "billing_method": choice(data["billing_method"], "How the customer pays", BILLING_METHODS),
            "work_week": int(choice(str(data.get("work_week") or 6), "Working days", ("5", "6", "7"))), "lines_json": self._template_lines(data["lines"]),
        }
        with self.db.transaction(tid):
            if any(t["name"].lower() == values["name"].lower() and t["id"] != template_id for t in self._rows("proj_templates", tid, company_id=cid)):
                raise ValueError(f"There is already a template called {values['name']}")
            if template_id:
                self._get("proj_templates", tid, template_id, "Template", cid)
                self._update("proj_templates", tid, template_id, values)
            else:
                stamp = self._stamp(tid, cid, "ptpl", actor)
                template_id = stamp["id"]
                self._insert("proj_templates", {**stamp, **values})
            self._log(tid, actor, "template_saved", "proj_template", str(template_id), {"name": values["name"]})
            return self._template(self._get("proj_templates", tid, template_id, "Template"))

    def delete_template(self, tid: str, cid: str, template_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("proj_templates", tid, template_id, "Template", cid)
            self._delete("proj_templates", tid, id=template_id)
            self._log(tid, actor, "template_removed", "proj_template", template_id, {"name": row["name"]})
            return {"status": "removed"}

    @staticmethod
    def _template_lines(lines: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        def line_no(value: Any, at: int, what: str) -> int:
            found = int(number(value, what))
            if not 1 <= found < at:
                raise ValueError(f"Line {at}: \"{what}\" must name a line above it")
            return found

        out = []
        for i, raw in enumerate(lines, 1):
            required(raw, name=f"Name on line {i}")
            after = raw.get("after") or []
            after = [a for a in after.replace(" ", ",").split(",") if a] if isinstance(after, str) else after
            out.append({
                "name": text(raw["name"]), "kind": choice(raw.get("kind") or "task", "Type", ("task", "milestone")),
                "under": line_no(raw["under"], i, "Under line") if raw.get("under") else None,
                "start_day": max(int(number(raw.get("start_day") or 1, "Starts on day")), 1), "days": max(int(number(raw.get("days") or 1, "Working days")), 1),
                "est_hours": float(money(raw.get("est_hours"), "Hours")), "after": sorted({line_no(a, i, "Waits for") for a in after}),
                "bill_percent": float(percent(raw.get("bill_percent"), "Share of price")),
            })
        parents = {ln["under"] for ln in out if ln["under"]}
        for i, ln in enumerate(out, 1):
            if i in parents and (ln["after"] or ln["kind"] == "milestone" or any(i in other["after"] for other in out)):
                raise ValueError(f"Line {i} holds other lines, so it can't be a milestone or wait for others")
        if sum(to_decimal(ln["bill_percent"]) for ln in out) > HUNDRED:
            raise ValueError("The shares of the price add up to more than 100%")
        return out

    def add_starter_templates(self, tid: str, cid: str, actor: str) -> Dict[str, Any]:
        """Add the ready-made templates that are not there yet."""
        with self.db.transaction(tid):
            have = {t["name"] for t in self._rows("proj_templates", tid, company_id=cid)}
            added = 0
            for name, note, method, week, lines in STARTERS:
                if name in have:
                    continue
                keys = ("name", "under", "start_day", "days", "est_hours", "after", "bill_percent")
                rows = [{**dict(zip(keys, ln)), "kind": "milestone" if ln[6] else "task"} for ln in lines]
                self.save_template(tid, cid, None, {"name": name, "description": note, "billing_method": method, "work_week": week, "lines": rows}, actor)
                added += 1
            return {"added": added}

    def _apply_template(self, tid: str, project: Dict[str, Any], template: Dict[str, Any], actor: str) -> None:
        lines = json.loads(template["lines_json"])
        week, start = int(project["work_week"]), day(project["start_date"])
        price = to_decimal(project["contract_value"])
        priced = [i for i, ln in enumerate(lines) if ln["bill_percent"]]
        full = sum(to_decimal(lines[i]["bill_percent"]) for i in priced) == HUNDRED
        ids = [new_id("ptsk") for _ in lines]
        parents = {ln["under"] for ln in lines}
        given = ZERO
        for i, ln in enumerate(lines):
            amount = ZERO
            if project["billing_method"] == "milestone" and ln["bill_percent"]:
                amount = round_money(price * to_decimal(ln["bill_percent"]) / HUNDRED)
                if full and i == priced[-1]:
                    amount = price - given  # the last share takes the rounding
                given += amount
            first = shift_workdays(start, ln["start_day"] - 1, week)
            last = first if ln["kind"] == "milestone" else shift_workdays(first, ln["days"] - 1, week)
            is_parent = i + 1 in parents
            self._insert("proj_tasks", {
                "id": ids[i], "tenant_id": tid, "project_id": project["id"], "parent_id": ids[ln["under"] - 1] if ln["under"] else None, "seq": i + 1,
                "name": ln["name"], "kind": ln["kind"], "start_date": None if is_parent else first.isoformat(), "end_date": None if is_parent else last.isoformat(),
                "est_hours": to_decimal(ln["est_hours"]), "bill_amount": amount, "created_by": actor, "created_at": project["created_at"]})
        for i, ln in enumerate(lines):
            for after in ln["after"]:
                self._link(tid, project["id"], ids[i], ids[after - 1], 0)
        self._push_later(tid, project, ids, include=True)
        if not project["end_date"]:
            ends = [t["end_date"] for t in self._rows("proj_tasks", tid, project_id=project["id"]) if t["end_date"]]
            self._update("proj_projects", tid, project["id"], {"end_date": max(ends, default=None)})

    def template_from_project(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        project = self._project(tid, cid, project_id)
        tasks = self.get_plan(tid, cid, project_id)["tasks"]
        if not tasks:
            raise ValueError("This project has no tasks to copy")
        week, price = int(project["work_week"]), to_decimal(project["contract_value"])
        # A template line may only wait for lines above it, so order by dependency within the outline order.
        order = self._outline_with_waits_first(tasks)
        at = {t["id"]: i for i, t in enumerate(order, 1)}
        start = min((day(t["start_date"]) for t in tasks if t["start_date"]), default=dt.date.today())
        lines = [{
            "name": t["name"], "kind": t["kind"], "under": at.get(t["parent_id"]),
            "start_day": max(workdays(start, day(t["start_date"]), week), 1) if t["start_date"] else 1,
            "days": max(workdays(day(t["start_date"]), day(t["end_date"]), week), 1) if t["start_date"] else 1,
            "est_hours": 0 if t["is_summary"] else t["est_hours"], "after": [at[w["id"]] for w in t["waits_for"]],
            "bill_percent": float(to_decimal(t["bill_amount"]) * HUNDRED / price) if price > 0 else 0,
        } for t in order]
        shares = [round_money(ln["bill_percent"]) for ln in lines]
        if abs(sum(shares, ZERO) - HUNDRED) < 1 and sum((to_decimal(t["bill_amount"]) for t in order), ZERO) == price:
            last = max(i for i, share in enumerate(shares) if share > 0)
            shares[last] += HUNDRED - sum(shares, ZERO)  # thirds and the like leave a rounding difference
        for ln, share in zip(lines, shares):
            ln["bill_percent"] = float(share)
        return self.save_template(tid, cid, None, {
            "name": data.get("name") or project["name"], "description": data.get("description"), "billing_method": project["billing_method"], "work_week": week, "lines": lines}, actor)

    @staticmethod
    def _outline_with_waits_first(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        by_id = {t["id"]: t for t in tasks}
        done: Dict[str, Dict[str, Any]] = {}

        def add(task: Dict[str, Any]) -> None:
            if task["id"] in done:
                return
            if task["parent_id"]:
                add(by_id[task["parent_id"]])
            for w in task["waits_for"]:
                add(by_id[w["id"]])
            done[task["id"]] = task

        for t in tasks:
            add(t)
        return list(done.values())
