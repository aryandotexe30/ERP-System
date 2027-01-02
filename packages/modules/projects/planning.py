from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

from packages.modules.projects.common import (
    BILLING_METHODS, CATEGORIES, HUNDRED, ZERO, choice, day, flag, iso_date, money, new_id, next_workday, number, optional_date, percent,
    present, required, rupees, shift_workdays, text, to_decimal, today_iso, workdays,
)
from packages.modules.projects.people import PeopleMixin

TASK_STATUSES = ("todo", "in_progress", "review", "done")
PROJECT_STATUSES = ("planned", "active", "on_hold", "completed", "cancelled")
HOURS_PER_DAY = Decimal("8")


class PlanningMixin(PeopleMixin):
    """Projects, the work breakdown, dependencies and the schedule."""

    # ── Projects ───────────────────────────────────────────────────────────
    def _project_values(self, tid: str, cid: str, data: Dict[str, Any], old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        merged = {**(old or {}), **data}
        required(merged, name="Project name", start_date="Start date", billing_method="How the customer pays")
        method = choice(merged["billing_method"], "How the customer pays", BILLING_METHODS)
        start, end = iso_date(merged["start_date"], "Start date"), optional_date(merged.get("end_date"), "End date")
        if end and end < start:
            raise ValueError("The end date is before the start date")
        customer_id, customer_name = text(merged.get("customer_id")), text(merged.get("customer_name"))
        if customer_id:
            customer = next((c for c in self._customers(tid, cid) if c["id"] == customer_id), None)
            if customer:
                customer_name = customer["name"]
            elif not old or old["customer_id"] != customer_id:
                raise ValueError("That customer does not exist")
        if method != "non_billable" and not customer_name:
            raise ValueError("Choose the customer who pays for this project")
        value = money(merged.get("contract_value"), "Agreed price")
        if method in ("fixed", "milestone") and value <= 0:
            raise ValueError("Enter the agreed price, before GST")
        manager = merged.get("manager_id") or None
        if manager:
            self._person(tid, cid, manager)
        return {
            "name": text(merged["name"]), "description": text(merged.get("description")), "customer_id": customer_id, "customer_name": customer_name,
            "manager_id": manager, "billing_method": method, "contract_value": value,
            "tax_rate": percent(merged.get("tax_rate", 18), "GST rate"), "sac_code": text(merged.get("sac_code", "9983")),
            "markup_pct": money(merged.get("markup_pct"), "Markup"), "work_week": int(choice(str(merged.get("work_week") or 6), "Working days", ("5", "6", "7"))),
            "start_date": start, "end_date": end,
        }

    def create_project(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            link, data = self._take_source(tid, cid, data, actor)
            template = self._get("proj_templates", tid, data["template_id"], "Template", cid) if data.get("template_id") else None
            values = self._project_values(tid, cid, data)
            number_ = self.numbering.next_number(tid, cid, "PRJ")
            cost_center = self.finance.create_cost_center(tid, cid, number_, values["name"], "Projects")
            row = {**self._stamp(tid, cid, "proj", actor), "project_no": number_, "status": "planned", "cost_center_id": cost_center["id"], **link, **values}
            self._insert("proj_projects", row)
            self._save_budgets(tid, row["id"], data.get("budgets") or {})
            if template:
                self._apply_template(tid, row, template, actor)
            self._log(tid, actor, "project_created", "proj_project", row["id"], {"project_no": number_, "name": values["name"]})
            return present(self._project(tid, cid, row["id"]))

    def _take_source(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Take over a sales order or quote, so its customer and price carry over and it is billed only here."""
        source_id = data.get("source_id")
        if not source_id:
            return {}, data
        sales = self.services.get("sales")
        if not sales:
            raise ValueError("Orders and quotes need the Sales module")
        if data.get("billing_method") == "non_billable":
            raise ValueError("The customer is paying for this order, so choose how they pay")
        source = sales.hand_to_project(tid, cid, choice(data.get("source_kind"), "Start from", ("order", "quote")), source_id, actor)
        merged = {"contract_value": source["subtotal"], **data, "customer_id": source["customer_id"]}
        if merged.get("tax_rate") is None:
            if source["tax_rate"] is None:
                raise ValueError(f"The items on {source['number']} have different GST rates. Choose the rate for this project")
            merged["tax_rate"] = source["tax_rate"]
        return {"source_kind": source["kind"], "source_id": source["id"], "source_no": source["number"]}, merged

    def sales_source(self, tid: str, cid: str, kind: Any, source_id: Any) -> Dict[str, Any]:
        """Fills in the new project form, or finds the project that already took this order or quote."""
        sales = self.services.get("sales")
        if not sales:
            raise ValueError("Orders and quotes need the Sales module")
        source = sales.project_source(tid, cid, choice(kind, "Start from", ("order", "quote")), source_id)
        taken = [p["id"] for p in self._rows("proj_projects", tid, company_id=cid, source_id=source["id"]) if p["status"] != "cancelled"]
        return {**source, "project_id": taken[0] if taken else None}

    def update_project(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            old = self._open_project(tid, cid, project_id)
            values = self._project_values(tid, cid, data, old)
            billed = [b for b in self._rows("proj_billings", tid, project_id=project_id) if b["status"] == "issued"]
            if old["source_id"] and (values["customer_id"] != old["customer_id"] or values["billing_method"] == "non_billable"):
                raise ValueError(f"This project comes from {old['source_no']}, so its customer stays and must be billed here")
            if billed and values["billing_method"] != old["billing_method"]:
                raise ValueError("This project is already invoiced, so the way it is charged can't change")
            if billed and (values["customer_id"], values["customer_name"]) != (old["customer_id"], old["customer_name"]):
                raise ValueError("This project is already invoiced, so its customer can't change")
            if values["contract_value"] < sum((to_decimal(b["contract_amount"]) for b in billed), ZERO):
                raise ValueError("The agreed price can't be less than what is already invoiced")
            self._update("proj_projects", tid, project_id, values)
            if "budgets" in data:
                self._save_budgets(tid, project_id, data["budgets"] or {})
            self._log(tid, actor, "project_changed", "proj_project", project_id, {k: str(v) for k, v in values.items() if str(old[k]) != str(v)})
            return present(self._project(tid, cid, project_id))

    def _save_budgets(self, tid: str, project_id: str, budgets: Dict[str, Any]) -> None:
        for category, amount in budgets.items():
            choice(category, "Budget", CATEGORIES)
            value = money(amount, f"Budget for {category}")
            self._delete("proj_budgets", tid, project_id=project_id, category=category)
            if value > 0:
                self._insert("proj_budgets", {"id": new_id("pbud"), "tenant_id": tid, "project_id": project_id, "category": category, "amount": value})

    def set_project_status(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        status = choice(data.get("status"), "Status", PROJECT_STATUSES)
        with self.db.transaction(tid):
            project = self._project(tid, cid, project_id, lock=True)
            if status == project["status"]:
                return present(project)
            tasks = self._rows("proj_tasks", tid, project_id=project_id)
            if status == "completed":
                parents = {t["parent_id"] for t in tasks}
                left = [t["name"] for t in tasks if t["id"] not in parents and t["status"] != "done"]
                if left:
                    raise ValueError(f"{len(left)} {'task is' if len(left) == 1 else 'tasks are'} not done yet, for example \"{left[0]}\"")
                waiting = [e for e in self._rows("proj_time", tid, project_id=project_id) if e["status"] in ("draft", "submitted")]
                if waiting:
                    raise ValueError("Some hours on this project are not approved yet")
            if status == "cancelled" and any(b["status"] == "issued" for b in self._rows("proj_billings", tid, project_id=project_id)):
                raise ValueError("This project has invoices. Credit them first, or put it on hold.")
            if status == "active" and not any(t["baseline_end"] for t in tasks):
                for t in tasks:
                    if t["end_date"]:
                        self._update("proj_tasks", tid, t["id"], {"baseline_start": t["start_date"], "baseline_end": t["end_date"]})
            if project["source_id"] and "cancelled" in (status, project["status"]):
                sales = self.services["sales"]
                move = sales.release_from_project if status == "cancelled" else sales.hand_to_project
                move(tid, cid, project["source_kind"], project["source_id"], actor)
            self._update("proj_projects", tid, project_id, {"status": status})
            self._log(tid, actor, "project_status", "proj_project", project_id, {"status": status})
            return present(self._project(tid, cid, project_id))

    # ── Tasks ──────────────────────────────────────────────────────────────
    def _task_values(self, tid: str, project: Dict[str, Any], data: Dict[str, Any], old: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        merged = {"start_date": None, "end_date": None, **(old or {}), **data}
        required(merged, name="Name")
        kind = choice(merged.get("kind") or "task", "Type", ("task", "milestone"))
        start, end = optional_date(merged["start_date"], "Start"), optional_date(merged["end_date"], "Finish")
        if kind == "milestone":
            # A milestone is one day. Take whichever date the caller changed.
            start = end = (end if data.get("end_date") else start) or end or start
        elif start or end:
            start, end = start or end, end or start
        if start and end and end < start:
            raise ValueError("The task finishes before it starts")
        if merged.get("assignee_id"):
            changed = not old or old["assignee_id"] != merged["assignee_id"]
            self._person(tid, project["company_id"], merged["assignee_id"], active=changed)
        progress = percent(merged.get("progress_pct"), "Progress")
        status = choice(merged.get("status") or "todo", "Status", TASK_STATUSES)
        # Progress and status describe the same thing, so changing one moves the other.
        if "status" in data and status != (old or {}).get("status"):
            progress = HUNDRED if status == "done" else ZERO if status == "todo" else (progress if progress < HUNDRED else ZERO)
        elif "progress_pct" in data:
            status = "done" if progress == HUNDRED else "in_progress" if progress > 0 and status in ("todo", "done") else "todo" if progress == 0 and status == "done" else status
        elif status == "done":
            progress = HUNDRED
        return {
            "name": text(merged["name"]), "description": text(merged.get("description")), "kind": kind, "status": status,
            "priority": choice(merged.get("priority") or "normal", "Priority", ("low", "normal", "high")), "assignee_id": merged.get("assignee_id") or None,
            "start_date": start, "end_date": end, "progress_pct": progress,
            "est_hours": ZERO if kind == "milestone" else money(merged.get("est_hours"), "Estimated hours"),
            "is_billable": flag(merged.get("is_billable", 1)), "bill_amount": money(merged.get("bill_amount"), "Amount to invoice") if kind == "milestone" else ZERO,
            "done_on": ((old or {}).get("done_on") or today_iso()) if status == "done" else None,
        }

    def create_task(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            project = self._open_project(tid, cid, project_id)
            parent_id = data.get("parent_id") or None
            tasks = self._rows("proj_tasks", tid, project_id=project_id)
            if parent_id:
                self._check_parent(tid, project_id, parent_id, tasks)
            values = self._task_values(tid, project, data)
            self._check_milestone_total(project, tasks, values, None)
            row = {
                "id": new_id("ptsk"), "tenant_id": tid, "project_id": project_id, "parent_id": parent_id,
                "seq": max([int(t["seq"]) for t in tasks], default=0) + 1, "created_by": actor, "created_at": self._stamp(tid, cid, "x", actor)["created_at"], **values}
            self._insert("proj_tasks", row)
            for after in data.get("after") or []:
                self._link(tid, project_id, row["id"], after, 0)
            self._push_later(tid, project, [row["id"]], include=True)
            self._log(tid, actor, "task_created", "proj_task", row["id"], {"name": row["name"]})
            return present(self._task(tid, project_id, row["id"]))

    def _check_parent(self, tid: str, project_id: str, parent_id: str, tasks: List[Dict[str, Any]]) -> None:
        parent = self._task(tid, project_id, parent_id)
        if parent["kind"] == "milestone":
            raise ValueError("A milestone can't hold other tasks")
        if not any(t["parent_id"] == parent_id for t in tasks):
            if any(parent_id in (k["task_id"], k["after_id"]) for k in self._rows("proj_task_links", tid, project_id=project_id)):
                raise ValueError(f"\"{parent['name']}\" waits for other tasks or others wait for it. Remove those links before splitting it.")

    @staticmethod
    def _check_milestone_total(project: Dict[str, Any], tasks: List[Dict[str, Any]], values: Dict[str, Any], task_id: Optional[str]) -> None:
        if project["billing_method"] != "milestone" or to_decimal(values["bill_amount"]) <= 0:
            return
        total = to_decimal(values["bill_amount"]) + sum((to_decimal(t["bill_amount"]) for t in tasks if t["id"] != task_id), ZERO)
        if total > to_decimal(project["contract_value"]):
            raise ValueError(f"The milestones would add up to {rupees(total, 2)}, more than the agreed price of {rupees(project['contract_value'], 2)}")

    def update_task(self, tid: str, cid: str, task_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            task = self._get("proj_tasks", tid, task_id, "Task")
            project = self._open_project(tid, cid, task["project_id"])
            task = self._get("proj_tasks", tid, task_id, "Task")
            tasks = self._rows("proj_tasks", tid, project_id=project["id"])
            if any(t["parent_id"] == task_id for t in tasks) and any(
                    k in data and str(data[k] or "") != str(task[k] or "") for k in ("status", "progress_pct", "start_date", "end_date", "kind")):
                raise ValueError("This line sums up the tasks under it. Change those instead.")
            values = self._task_values(tid, project, data, task)
            if task["billing_id"] and (values["kind"] != "milestone" or values["status"] != "done" or values["bill_amount"] != to_decimal(task["bill_amount"])):
                raise ValueError("This milestone is already invoiced")
            self._check_milestone_total(project, tasks, values, task_id)
            if "parent_id" in data and (data["parent_id"] or None) != task["parent_id"]:
                values["parent_id"] = self._new_parent(tid, project["id"], task_id, data["parent_id"] or None, tasks)
            self._update("proj_tasks", tid, task_id, values)
            if "after" in data:
                self._delete("proj_task_links", tid, task_id=task_id)
                for after in data["after"] or []:
                    self._link(tid, project["id"], task_id, after, 0)
            moved = self._push_later(tid, project, [task_id], include="after" in data)
            self._log(tid, actor, "task_changed", "proj_task", task_id, {k: str(v) for k, v in values.items() if str(task[k]) != str(v)})
            return {**present(self._get("proj_tasks", tid, task_id, "Task")), "moved": moved}

    def update_own_progress(self, tid: str, cid: str, task_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Let team members move their own tasks. People who plan projects may move any task."""
        task = self._get("proj_tasks", tid, task_id, "Task")
        person = self.person_for_user(tid, cid, actor)
        if not (person and task["assignee_id"] == person["id"]) and not self.auth.has_permission(tid, actor, "projects.write"):
            raise ValueError("This task belongs to someone else")
        return self.update_task(tid, cid, task_id, {k: data[k] for k in ("status", "progress_pct") if k in data}, actor)

    def _new_parent(self, tid: str, project_id: str, task_id: str, parent_id: Optional[str], tasks: List[Dict[str, Any]]) -> Optional[str]:
        if parent_id:
            by_id = {t["id"]: t for t in tasks}
            step: Optional[str] = parent_id
            while step:
                if step == task_id:
                    raise ValueError("A task can't be placed under itself")
                step = by_id.get(step, {}).get("parent_id")
            self._check_parent(tid, project_id, parent_id, tasks)
        return parent_id

    def move_task(self, tid: str, cid: str, task_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Swap a task with the one above or below it under the same parent."""
        with self.db.transaction(tid):
            task = self._get("proj_tasks", tid, task_id, "Task")
            self._open_project(tid, cid, task["project_id"])
            peers = [t for t in self._rows("proj_tasks", tid, "seq", project_id=task["project_id"]) if t["parent_id"] == task["parent_id"]]
            at = next(i for i, t in enumerate(peers) if t["id"] == task_id)
            to = at + (-1 if data.get("direction") == "up" else 1)
            if 0 <= to < len(peers):
                self._update("proj_tasks", tid, task_id, {"seq": peers[to]["seq"]})
                self._update("proj_tasks", tid, peers[to]["id"], {"seq": peers[at]["seq"]})
            return {"status": "ok"}

    def delete_task(self, tid: str, cid: str, task_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            task = self._get("proj_tasks", tid, task_id, "Task")
            self._open_project(tid, cid, task["project_id"])
            if any(t["parent_id"] == task_id for t in self._rows("proj_tasks", tid, project_id=task["project_id"])):
                raise ValueError("Remove the tasks under it first")
            if task["billing_id"]:
                raise ValueError("This milestone is already invoiced")
            if self._rows("proj_time", tid, task_id=task_id) or self._rows("proj_costs", tid, task_id=task_id):
                raise ValueError("Hours or costs are recorded on this task, so it can't be removed")
            self._delete("proj_task_links", tid, task_id=task_id)
            self._delete("proj_task_links", tid, after_id=task_id)
            self._delete("proj_tasks", tid, id=task_id)
            self._log(tid, actor, "task_removed", "proj_task", task_id, {"name": task["name"]})
            return {"status": "removed"}

    # ── Dependencies ───────────────────────────────────────────────────────
    def _link(self, tid: str, project_id: str, task_id: str, after_id: str, lag: int) -> None:
        if task_id == after_id:
            raise ValueError("A task can't wait for itself")
        tasks = self._rows("proj_tasks", tid, project_id=project_id)
        parents = {t["parent_id"] for t in tasks}
        for tid_, task in ((i, self._task(tid, project_id, i)) for i in (task_id, after_id)):
            if tid_ in parents:
                raise ValueError(f"\"{task['name']}\" sums up other tasks. Link one of the tasks under it instead.")
        links = self._rows("proj_task_links", tid, project_id=project_id)
        if any(k["task_id"] == task_id and k["after_id"] == after_id for k in links):
            return
        waits: Dict[str, List[str]] = {}
        for k in links:
            waits.setdefault(k["task_id"], []).append(k["after_id"])
        seen: Set[str] = set()
        queue = [after_id]
        while queue:
            step = queue.pop()
            if step == task_id:
                raise ValueError("Those tasks would wait for each other in a circle")
            if step not in seen:
                seen.add(step)
                queue += waits.get(step, [])
        self._insert("proj_task_links", {"id": new_id("plnk"), "tenant_id": tid, "project_id": project_id, "task_id": task_id, "after_id": after_id, "lag_days": lag})

    @staticmethod
    def _earliest(task: Dict[str, Any], before: Dict[str, Any], lag: int, week: int) -> dt.date:
        """A milestone falls on the day the work before it ends. A task starts on the next working day."""
        return shift_workdays(day(before["end_date"]), lag + (0 if task["kind"] == "milestone" else 1), week)

    def _push_later(self, tid: str, project: Dict[str, Any], start_ids: List[str], include: bool = False) -> int:
        """Move tasks that now start too early, and the tasks behind them. Tasks are never pulled forward."""
        week = int(project["work_week"])
        tasks = {t["id"]: t for t in self._rows("proj_tasks", tid, project_id=project["id"])}
        links = self._rows("proj_task_links", tid, project_id=project["id"])
        queue = list(start_ids) if include else [k["task_id"] for k in links if k["after_id"] in start_ids]
        moved: Set[str] = set()
        while queue:
            task = tasks[queue.pop(0)]
            if not task["start_date"] or task["status"] == "done":
                continue
            limits = [self._earliest(task, tasks[k["after_id"]], int(k["lag_days"]), week)
                      for k in links if k["task_id"] == task["id"] and tasks[k["after_id"]]["end_date"]]
            earliest = max(limits, default=None)
            if earliest and day(task["start_date"]) < earliest:
                length = max(workdays(day(task["start_date"]), day(task["end_date"]), week), 1)
                task["start_date"] = earliest.isoformat()
                task["end_date"] = shift_workdays(earliest, length - 1, week).isoformat()
                self._update("proj_tasks", tid, task["id"], {"start_date": task["start_date"], "end_date": task["end_date"]})
                moved.add(task["id"])
                queue += [k["task_id"] for k in links if k["after_id"] == task["id"]]
            elif include and task["id"] in start_ids:
                queue += [k["task_id"] for k in links if k["after_id"] == task["id"]]
        return len(moved)

    # ── The plan, ready to draw ────────────────────────────────────────────
    def get_plan(self, tid: str, cid: str, project_id: str) -> Dict[str, Any]:
        project = self._project(tid, cid, project_id)
        hours: Dict[str, Decimal] = {}
        for e in self._rows("proj_time", tid, project_id=project_id):
            if e["task_id"] and e["status"] in ("submitted", "approved"):
                hours[e["task_id"]] = hours.get(e["task_id"], ZERO) + to_decimal(e["hours"])
        return self._build_plan(project, self._rows("proj_tasks", tid, "seq", project_id=project_id),
                                self._rows("proj_task_links", tid, project_id=project_id), hours, self._names(tid, cid))

    def _build_plan(self, project: Dict[str, Any], tasks: List[Dict[str, Any]], links: List[Dict[str, Any]],
                    hours: Dict[str, Decimal], names: Dict[str, str]) -> Dict[str, Any]:
        """Tasks in outline order with numbering, sums, lateness and slack."""
        week, today = int(project["work_week"]), today_iso()
        children: Dict[Optional[str], List[Dict[str, Any]]] = {}
        for t in tasks:
            children.setdefault(t["parent_id"], []).append(t)
        out: List[Dict[str, Any]] = []
        by_id: Dict[str, Dict[str, Any]] = {}

        def walk(parent: Optional[str], prefix: str, depth: int) -> List[Dict[str, Any]]:
            level = []
            for i, t in enumerate(children.get(parent, []), 1):
                row = {**present(t), "wbs": f"{prefix}{i}", "depth": depth, "is_summary": t["id"] in children, "assignee_name": names.get(t["assignee_id"], ""),
                       "actual_hours": float(hours.get(t["id"], ZERO)), "waits_for": [], "blocked_by": []}
                out.append(row)
                by_id[t["id"]] = row
                level.append(row)
                under = walk(t["id"], f"{prefix}{i}.", depth + 1)
                if under:
                    self._sum_up(row, under, week)
                row["weight"] = row.get("weight") or self._weight(row, week)
                row["overdue"] = bool(row["end_date"] and row["end_date"] < today and row["status"] != "done")
                row["slip_days"] = max((day(row["end_date"]) - day(row["baseline_end"])).days, 0) if row["end_date"] and row["baseline_end"] else 0
            return level

        top = walk(None, "", 0)
        for k in links:
            task, before = by_id[k["task_id"]], by_id[k["after_id"]]
            task["waits_for"].append({"id": before["id"], "wbs": before["wbs"], "name": before["name"], "lag_days": k["lag_days"]})
            if before["status"] != "done" and task["status"] != "done":
                task["blocked_by"].append(before["name"])
        self._mark_critical(project, out, links, by_id)
        total: Dict[str, Any] = {"est_hours": 0.0, "actual_hours": 0.0, "progress_pct": 0.0, "start_date": None, "end_date": None}
        if top:
            self._sum_up(total, top, week)
        for row in out:
            row.pop("weight")
        leaves = [r for r in out if not r["is_summary"]]
        return {
            "tasks": out, "progress_pct": round(total["progress_pct"], 1), "est_hours": total["est_hours"], "actual_hours": total["actual_hours"],
            "start_date": total["start_date"], "end_date": total["end_date"], "tasks_total": len(leaves),
            "tasks_done": sum(r["status"] == "done" for r in leaves), "tasks_overdue": sum(r["overdue"] for r in leaves),
        }

    @staticmethod
    def _weight(row: Dict[str, Any], week: int) -> float:
        """How much a task counts towards progress: its hours, or its length when nobody estimated them."""
        if row["kind"] == "milestone":
            return 0.0
        if row["est_hours"] > 0:
            return float(row["est_hours"])
        length = workdays(day(row["start_date"]), day(row["end_date"]), week) if row["start_date"] and row["end_date"] else 1
        return float(max(length, 1) * HOURS_PER_DAY)

    @staticmethod
    def _sum_up(row: Dict[str, Any], under: List[Dict[str, Any]], week: int) -> None:
        weight = sum(u["weight"] for u in under)
        row["progress_pct"] = (sum(u["progress_pct"] * u["weight"] for u in under) / weight) if weight else sum(u["progress_pct"] for u in under) / len(under)
        row["weight"] = weight
        row["est_hours"] = sum(u["est_hours"] for u in under)
        row["actual_hours"] += sum(u["actual_hours"] for u in under)
        starts, ends = [u["start_date"] for u in under if u["start_date"]], [u["end_date"] for u in under if u["end_date"]]
        row["start_date"], row["end_date"] = min(starts, default=None), max(ends, default=None)
        states = {u.get("status") for u in under}
        row["status"] = "done" if states == {"done"} else "todo" if states == {"todo"} else "in_progress"

    def _mark_critical(self, project: Dict[str, Any], rows: List[Dict[str, Any]], links: List[Dict[str, Any]], by_id: Dict[str, Dict[str, Any]]) -> None:
        """A task is critical when any delay to it delays the last task."""
        week = int(project["work_week"])
        dated = [r for r in rows if not r["is_summary"] and r["end_date"]]
        behind: Dict[str, List[Dict[str, Any]]] = {}
        for k in links:
            behind.setdefault(k["after_id"], []).append(k)
        finish = max((day(r["end_date"]) for r in dated), default=None)
        memo: Dict[str, int] = {}

        def slack(row: Dict[str, Any]) -> int:
            """Working days this task can slip without moving the project's end."""
            if row["id"] in memo:
                return memo[row["id"]]
            end = next_workday(day(row["end_date"]), week)
            free = max(workdays(end, finish, week) - 1, 0)
            for k in behind.get(row["id"], []):
                after = by_id[k["task_id"]]
                if after["end_date"]:
                    gap = workdays(self._earliest(after, row, int(k["lag_days"]), week), day(after["start_date"]), week) - 1
                    free = min(free, max(gap, 0) + slack(after))
            memo[row["id"]] = free
            return free

        for r in rows:
            r["slack_days"], r["critical"] = None, False
        for r in dated:
            r["slack_days"] = slack(r)
            r["critical"] = r["status"] != "done" and r["slack_days"] == 0 and len(dated) > 1
