from __future__ import annotations

import datetime as dt
import secrets
from typing import Any, Dict, List, Optional

from packages.modules.hrms.common import STATES, HRBase, choice, flag, iso_date, new_id, optional_date, required, text, utc_now_iso

EMPLOYMENT_TYPES = ("permanent", "probation", "fixed_term", "contract", "apprentice", "intern")
GENDERS = ("", "female", "male", "other")
SELF_SERVICE_ROLE = "Employee"

DIRECTORY = ("id", "employee_no", "full_name", "work_email", "work_phone", "designation", "department_id", "branch_id", "manager_id",
             "employment_type", "joined_on", "status", "exit_date")
WORK = ("probation_until", "contract_until", "exit_reason", "user_id", "shift_id", "site_id", "biometric_id", "track_attendance",
        "overtime_eligible", "work_state")
PERSONAL = ("date_of_birth", "gender", "personal_email", "personal_phone", "address", "blood_group", "emergency_name", "emergency_phone")
OWN_EDITS = ("personal_email", "personal_phone", "address", "blood_group", "emergency_name", "emergency_phone")
_TEXT = ("full_name", "work_email", "work_phone", "designation", "biometric_id", *OWN_EDITS)


class PeopleMixin(HRBase):
    """Employees, departments, reporting lines and logins."""

    # ── Departments ────────────────────────────────────────────────────────
    def list_departments(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        counts = {r["department_id"]: r["n"] for r in self.db.fetchall(
            "SELECT department_id, COUNT(*) AS n FROM hrms_employees WHERE tenant_id = ? AND company_id = ? AND status = 'active' GROUP BY department_id", (tid, cid))}
        return [{**d, "people": counts.get(d["id"], 0)} for d in self._rows("hrms_departments", tid, "name", company_id=cid)]

    def save_department(self, tid: str, cid: str, data: Dict[str, Any], actor: str, department_id: Optional[str] = None) -> Dict[str, Any]:
        required(data, name="Department name")
        name = text(data["name"])
        with self.db.transaction(tid):
            clash = self.db.fetchone("SELECT id FROM hrms_departments WHERE tenant_id = ? AND company_id = ? AND name = ?", (tid, cid, name))
            if clash and clash["id"] != department_id:
                raise ValueError(f"There is already a department called {name}")
            values = {"name": name, "cost_center_id": data.get("cost_center_id") or None}
            if values["cost_center_id"] and values["cost_center_id"] not in {c["cost_center_id"] for c in self._cost_centers(tid, cid)}:
                raise ValueError("Choose a cost centre from the list")
            if department_id:
                self._get("hrms_departments", tid, department_id, "Department", cid)
                self._update("hrms_departments", tid, department_id, values)
            else:
                department_id = new_id("dep")
                self._insert("hrms_departments", {"id": department_id, "tenant_id": tid, "company_id": cid, **values, "created_at": utc_now_iso()})
            self._log(tid, actor, "department.saved", "hrms_department", department_id, {"name": name})
        return self._get("hrms_departments", tid, department_id, "Department")

    def _cost_centers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return self.finance.get_cost_center_summary(tid, cid)

    # ── Employees ──────────────────────────────────────────────────────────
    def list_employees(self, tid: str, cid: str, include_exited: bool = True) -> List[Dict[str, Any]]:
        """The directory, without personal or pay details."""
        rows = self._rows("hrms_employees", tid, "full_name", company_id=cid)
        departments = {d["id"]: d["name"] for d in self._rows("hrms_departments", tid, company_id=cid)}
        names = {r["id"]: r["full_name"] for r in rows}
        return [
            {**{k: r[k] for k in DIRECTORY}, "department": departments.get(r["department_id"], ""), "manager_name": names.get(r["manager_id"], "")}
            for r in rows if include_exited or r["status"] == "active"
        ]

    def get_employee(self, tid: str, cid: str, employee_id: str) -> Dict[str, Any]:
        """One employee with work and personal details. Pay details stay in the pay profile."""
        row = self._get("hrms_employees", tid, employee_id, "Employee", cid)
        manager = self._employee(tid, row["manager_id"]) if row["manager_id"] else {}
        department = self._get("hrms_departments", tid, row["department_id"], "Department") if row["department_id"] else {}
        shift = self._get("hrms_shifts", tid, row["shift_id"], "Shift") if row["shift_id"] else {}
        reports = [{"id": r["id"], "full_name": r["full_name"], "designation": r["designation"]} for r in self._rows("hrms_employees", tid, "full_name", manager_id=employee_id, status="active")]
        user = self.auth.get_user(tid, row["user_id"]) if row["user_id"] else None
        return {
            **{k: row[k] for k in (*DIRECTORY, *WORK, *PERSONAL)}, "manager_name": manager.get("full_name", ""), "department": department.get("name", ""),
            "shift_name": shift.get("name", ""), "login_email": (user or {}).get("email", ""), "reports": reports,
        }

    def _employee(self, tid: str, employee_id: Any, cid: Optional[str] = None) -> Dict[str, Any]:
        return self._get("hrms_employees", tid, employee_id, "Employee", cid)

    def _employee_values(self, tid: str, cid: str, data: Dict[str, Any], employee_id: Optional[str]) -> Dict[str, Any]:
        """Check the given fields. Fields that are not sent are left alone."""
        out: Dict[str, Any] = {k: text(data[k]) for k in _TEXT if k in data}
        for key, label in (("joined_on", "Joining date"), ("probation_until", "Probation until"), ("contract_until", "Contract until"), ("date_of_birth", "Date of birth")):
            if key in data:
                out[key] = optional_date(data[key], label)
        for key, table, label in (("department_id", "hrms_departments", "Department"), ("shift_id", "hrms_shifts", "Shift"), ("site_id", "hrms_sites", "Work site"),
                                  ("manager_id", "hrms_employees", "Manager")):
            if key in data:
                out[key] = self._get(table, tid, data[key], label, cid)["id"] if data[key] else None
        if "branch_id" in data:
            if data["branch_id"] and data["branch_id"] not in {b["id"] for b in self.tenancy.list_branches(tid, cid)}:
                raise KeyError("Branch not found")
            out["branch_id"] = data["branch_id"] or None
        if "employment_type" in data:
            out["employment_type"] = choice(data["employment_type"], "Employment type", EMPLOYMENT_TYPES)
        if "gender" in data:
            out["gender"] = choice(text(data["gender"]), "Gender", GENDERS)
        if "work_state" in data:
            out["work_state"] = choice(text(data["work_state"]), "State", ["", *STATES])
        for key in ("track_attendance", "overtime_eligible"):
            if key in data:
                out[key] = flag(data[key])
        if out.get("biometric_id"):
            clash = self._rows("hrms_employees", tid, company_id=cid, biometric_id=out["biometric_id"])
            if any(c["id"] != employee_id for c in clash):
                raise ValueError(f"Device ID {out['biometric_id']} already belongs to {clash[0]['full_name']}")
        boss, seen = out.get("manager_id"), set()
        while boss and boss not in seen:
            if boss == employee_id:
                raise ValueError("This would make someone their own manager, directly or through others")
            seen.add(boss)
            boss = self._employee(tid, boss)["manager_id"]
        return out

    def create_employee(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, full_name="Name", joined_on="Joining date")
        with self.db.transaction(tid):
            values = self._employee_values(tid, cid, data, None)
            if values.get("date_of_birth") and values["date_of_birth"] >= values["joined_on"]:
                raise ValueError("The date of birth must be before the joining date")
            values.setdefault("work_state", "")
            if not values["work_state"]:
                values["work_state"] = (self.tenancy.get_company(tid, cid) or {}).get("state_code", "")
            no = text(data.get("employee_no")) or self.numbering.next_number(tid, cid, "EMP", prefix="EMP-")
            if self._rows("hrms_employees", tid, company_id=cid, employee_no=no):
                raise ValueError(f"Employee number {no} is already used")
            self.ensure_defaults(tid, cid, actor)
            if not values.get("shift_id"):
                values["shift_id"] = self.list_shifts(tid, cid)[0]["id"]
            employee_id, now = new_id("emp"), utc_now_iso()
            self._insert("hrms_employees", {"id": employee_id, "tenant_id": tid, "company_id": cid, "employee_no": no, **values, "created_by": actor, "created_at": now, "updated_at": now})
            self._log(tid, actor, "employee.created", "hrms_employee", employee_id, {"employee_no": no})
        return self.get_employee(tid, cid, employee_id)

    def update_employee(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            before = self._employee(tid, employee_id, cid)
            values = self._employee_values(tid, cid, data, employee_id)
            for key, label in (("full_name", "Name"), ("joined_on", "Joining date")):
                if key in values and not values[key]:
                    raise ValueError(f"Please fill in: {label}")
            changed = {k: v for k, v in values.items() if v != before[k]}
            if "joined_on" in changed and self._rows("hrms_payslips", tid, employee_id=employee_id):
                raise ValueError("The joining date cannot change after the first payslip")
            if changed:
                self._update("hrms_employees", tid, employee_id, {**changed, "updated_at": utc_now_iso()})
                self._log(tid, actor, "employee.updated", "hrms_employee", employee_id, {"fields": sorted(changed)})
        return self.get_employee(tid, cid, employee_id)

    def start_exit(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Set the last working day. The person stays active until it has passed and is paid up to it."""
        required(data, exit_date="Last working day", exit_reason="Reason")
        last = iso_date(data["exit_date"], "Last working day")
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            if last < e["joined_on"]:
                raise ValueError("The last working day is before the joining date")
            if (dt.date.fromisoformat(last) + dt.timedelta(days=1)).day != 1:  # a full month already paid stays right
                self._refuse_locked(tid, cid, employee_id, last)
            self._update("hrms_employees", tid, employee_id, {
                "exit_date": last, "exit_reason": text(data["exit_reason"]), "status": "exited" if last < self.today(tid, cid).isoformat() else "active", "updated_at": utc_now_iso()})
            self._log(tid, actor, "employee.exit_set", "hrms_employee", employee_id, {"exit_date": last})
            self._exit_started(tid, cid, employee_id, last, actor)
        return self.get_employee(tid, cid, employee_id)

    def cancel_exit(self, tid: str, cid: str, employee_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            if not e["exit_date"]:
                raise ValueError("No last working day is set")
            self._refuse_locked(tid, cid, employee_id, e["exit_date"])
            self._update("hrms_employees", tid, employee_id, {"exit_date": None, "exit_reason": "", "status": "active", "updated_at": utc_now_iso()})
            self._log(tid, actor, "employee.exit_cancelled", "hrms_employee", employee_id)
        return self.get_employee(tid, cid, employee_id)

    def close_past_exits(self, tid: str, cid: str) -> None:
        """Mark people as exited once their last working day has passed."""
        self.db.execute("UPDATE hrms_employees SET status = 'exited' WHERE tenant_id = ? AND company_id = ? AND status = 'active' AND exit_date < ?",
                        (tid, cid, self.today(tid, cid).isoformat()))

    def _exit_started(self, tid: str, cid: str, employee_id: str, last: str, actor: str) -> None:
        """Hook for the leaving checklist."""

    # ── Logins ─────────────────────────────────────────────────────────────
    def link_login(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Connect an existing login, or create one that can only use My HR."""
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            password = None
            if data.get("user_id"):
                user = self.auth.get_user(tid, str(data["user_id"]))
                if not user:
                    raise KeyError("Login not found")
                taken = self._rows("hrms_employees", tid, company_id=cid, user_id=user["id"])
                if taken and taken[0]["id"] != employee_id:
                    raise ValueError(f"This login already belongs to {taken[0]['full_name']}")
            else:
                email = text(data.get("email") or e["work_email"]).lower()
                if "@" not in email:
                    raise ValueError("A new login needs an email address")
                if any(u["email"] == email for u in self.auth.list_users(tid)):
                    raise ValueError("A login with this email already exists. Choose it from the list instead")
                if SELF_SERVICE_ROLE not in {r["name"] for r in self.auth.list_roles(tid)}:
                    self.auth.create_role(tid, SELF_SERVICE_ROLE, ["hrms.self"], "Can use My HR for their own records only")
                password = secrets.token_urlsafe(9)
                user = self.auth.create_user(tid, email, e["full_name"], password, roles=[SELF_SERVICE_ROLE], must_change_password=True)
            self._update("hrms_employees", tid, employee_id, {"user_id": user["id"], "updated_at": utc_now_iso()})
            self._log(tid, actor, "employee.login_linked", "hrms_employee", employee_id, {"user_id": user["id"]})
        return {"employee_id": employee_id, "email": user["email"], "temporary_password": password}

    def unlink_login(self, tid: str, cid: str, employee_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._employee(tid, employee_id, cid)
            self._update("hrms_employees", tid, employee_id, {"user_id": None, "updated_at": utc_now_iso()})
            self._log(tid, actor, "employee.login_removed", "hrms_employee", employee_id)
        return self.get_employee(tid, cid, employee_id)

    # ── For other modules ──────────────────────────────────────────────────
    def employee_for_user(self, tid: str, cid: str, user_id: str) -> Optional[Dict[str, Any]]:
        """The directory entry of a login, or None. Projects uses this for timesheets."""
        rows = self._rows("hrms_employees", tid, company_id=cid, user_id=user_id)
        return {k: rows[0][k] for k in (*DIRECTORY, "user_id")} if rows else None

    def list_people(self, tid: str, cid: str, active_only: bool = True) -> List[Dict[str, Any]]:
        """The directory with login ids, for modules that assign work."""
        users = {r["id"]: r["user_id"] for r in self._rows("hrms_employees", tid, company_id=cid)}
        return [{**e, "user_id": users[e["id"]]} for e in self.list_employees(tid, cid, include_exited=not active_only)]
