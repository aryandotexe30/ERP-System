from __future__ import annotations

from typing import Any, Dict, List, Optional

from packages.modules.projects.common import ProjectsBase, ZERO, choice, money, number, present, required, text, to_decimal


class PeopleMixin(ProjectsBase):
    """Who works on projects. HR owns the details of its employees. Without HR, people are kept here."""

    def _hr(self) -> Any:
        hr = self.services.get("hrms")
        return hr if hasattr(hr, "list_project_employees") else None

    def list_people(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        self._sync_employees(tid, cid)
        return [present(p) for p in self._rows("proj_people", tid, "name", company_id=cid)]

    def _sync_employees(self, tid: str, cid: str) -> None:
        hr = self._hr()
        if not hr:
            return
        employees = hr.list_project_employees(tid, cid)
        with self.db.transaction(tid):
            people = self._rows("proj_people", tid, company_id=cid)
            linked = {p["hr_employee_id"]: p for p in people if p["hr_employee_id"]}
            own = [p for p in people if not p["hr_employee_id"]]
            for e in employees:
                values = {
                    "name": e["full_name"], "designation": e.get("designation") or "", "user_id": e.get("user_id") or None, "hr_employee_id": e["id"],
                    "weekly_hours": format(to_decimal(e.get("weekly_hours") or 48), "f"), "status": "active" if e.get("status") == "active" else "left",
                }
                if e.get("hourly_cost") is not None:
                    values["cost_rate"] = format(money(e["hourly_cost"], "Hourly cost"), "f")
                # Someone added here before HR was in use becomes the same person, so their hours stay together.
                person = linked.get(e["id"]) or next((p for p in own if (p["user_id"] and p["user_id"] == e.get("user_id"))
                                                      or p["name"].strip().lower() == e["full_name"].strip().lower()), None)
                if person is None:
                    if values["status"] == "active":
                        self._insert("proj_people", {**self._stamp(tid, cid, "pper", "system"), **values})
                elif any(person[k] != v for k, v in values.items()):
                    self._update("proj_people", tid, person["id"], values)
                if person in own:
                    own.remove(person)

    def save_person(self, tid: str, cid: str, person_id: Optional[str], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            old = self._get("proj_people", tid, person_id, "Person", cid) if person_id else None
            merged = {**(old or {}), **data}
            values: Dict[str, Any] = {"bill_rate": money(merged.get("bill_rate"), "Charge per hour")}
            if not (old and old["hr_employee_id"]):
                required(merged, name="Name")
                user_id = merged.get("user_id") or None
                if user_id:
                    if not self.auth.get_user(tid, user_id):
                        raise ValueError("That login does not exist")
                    if any(p["user_id"] == user_id and p["id"] != person_id for p in self._rows("proj_people", tid, company_id=cid)):
                        raise ValueError("That login already belongs to someone else on the list")
                values.update(
                    name=text(merged["name"]), designation=text(merged.get("designation")), user_id=user_id,
                    weekly_hours=number(merged.get("weekly_hours") or 48, "Hours per week", ZERO, to_decimal(100), exclusive=True),
                    cost_rate=money(merged.get("cost_rate"), "Cost per hour"),
                    status=choice(merged.get("status") or "active", "Status", ("active", "left")),
                )
            if old:
                self._update("proj_people", tid, old["id"], values)
            else:
                values = {**self._stamp(tid, cid, "pper", actor), **values}
                self._insert("proj_people", values)
            pid = old["id"] if old else values["id"]
            # Pay-related rates stay out of the audit log, which more people can read.
            self._log(tid, actor, "person_saved", "proj_person", pid, {"name": (old or values)["name"]})
            return present(self._get("proj_people", tid, pid, "Person"))

    def _person(self, tid: str, cid: str, person_id: Any, active: bool = False) -> Dict[str, Any]:
        person = self._get("proj_people", tid, person_id, "Person", cid)
        if active and person["status"] != "active":
            raise ValueError(f"{person['name']} has left")
        return person

    def person_for_user(self, tid: str, cid: str, user_id: str) -> Optional[Dict[str, Any]]:
        self._sync_employees(tid, cid)
        rows = self._rows("proj_people", tid, company_id=cid, user_id=user_id, status="active")
        return rows[0] if rows else None

    def _names(self, tid: str, cid: str) -> Dict[str, str]:
        return {p["id"]: p["name"] for p in self._rows("proj_people", tid, company_id=cid)}
