from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.hrms import formulas, statutory
from packages.modules.hrms.common import ZERO, choice, flag, iso_date, new_id, next_month, number, required, round_money, text, to_decimal, utc_now_iso
from packages.modules.hrms.leave import LeaveMixin

WAGE_KINDS = ("wage", "excluded", "none")
# What a formula can use. The first line is known when the salary is set, the second only in each month's payroll.
FIXED_NAMES = ("CTC", "GROSS")
MONTHLY_NAMES = ("PAID_DAYS", "UNPAID_DAYS", "PRESENT_DAYS", "LATE_DAYS", "OVERTIME_HOURS")

DEFAULT_STRUCTURE = {
    "name": "Standard monthly",
    "components": [
        {"code": "BASIC", "name": "Basic pay", "kind": "earning", "formula": "GROSS * 0.5", "wage": "wage", "when": "fixed"},
        {"code": "HRA", "name": "House rent allowance", "kind": "earning", "formula": "BASIC * 0.4", "wage": "excluded", "when": "fixed"},
        {"code": "SPECIAL", "name": "Special allowance", "kind": "earning", "formula": "GROSS - BASIC - HRA", "wage": "excluded", "when": "fixed"},
    ],
}
PROFILE_TEXT = ("pan", "uan", "esi_no", "bank_name", "account_no", "ifsc")
PATTERNS = {
    "pan": (r"[A-Z]{5}\d{4}[A-Z]", "A PAN has five letters, four digits and a letter, like ABCDE1234F"),
    "uan": (r"\d{12}", "A UAN has 12 digits"),
    "ifsc": (r"[A-Z]{4}0[A-Z0-9]{6}", "An IFSC has four letters, a zero and six characters, like HDFC0001234"),
    "account_no": (r"[A-Z0-9]{6,24}", "An account number has 6 to 24 digits"),
}
DECLARATION_FIELDS = ("rent_paid", "section_80c", "nps_extra", "medical_insurance", "home_loan_interest", "other", "other_income", "previous_salary", "previous_tax")


def tax_year_of(period: str) -> int:
    year, mon = int(period[:4]), int(period[5:7])
    return year if mon >= 4 else year - 1


class SalariesMixin(LeaveMixin):
    """Pay structures, salaries, pay profiles, tax declarations and rules."""

    # ── Structures ─────────────────────────────────────────────────────────
    def list_structures(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [{"id": s["id"], "name": s["name"], "components": json.loads(s["components_json"])} for s in self._rows("hrms_structures", tid, "name", company_id=cid)]

    def save_structure(self, tid: str, cid: str, data: Dict[str, Any], actor: str, structure_id: Optional[str] = None) -> Dict[str, Any]:
        """Components are worked out in order, so a formula can use the ones above it."""
        required(data, name="Name", components="Components")
        parts, known = [], set(FIXED_NAMES)
        monthly_known = known | set(MONTHLY_NAMES)
        for c in data["components"]:
            required(c, code="Code", name="Name", formula="Formula")
            code = text(c["code"]).upper()
            if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,19}", code) or code in monthly_known:
                raise ValueError(f"{code} cannot be used as a code. Use a new word of capital letters and digits")
            part = {"code": code, "name": text(c["name"]), "formula": text(c["formula"]), "kind": choice(c.get("kind", "earning"), "Kind", ("earning", "deduction")),
                    "wage": choice(c.get("wage", "excluded"), "Counts as wages", WAGE_KINDS), "when": choice(c.get("when", "fixed"), "Worked out", ("fixed", "monthly"))}
            if part["kind"] == "deduction" and part["when"] == "fixed":
                part["when"] = "monthly"
            formulas.check(part["formula"], known if part["when"] == "fixed" else monthly_known)
            if part["when"] == "fixed":
                known.add(code)
            monthly_known.add(code)
            parts.append(part)
        if not any(p["when"] == "fixed" and p["wage"] == "wage" for p in parts):
            raise ValueError("At least one fixed earning, such as basic pay, must count as wages")
        with self.db.transaction(tid):
            clash = self._rows("hrms_structures", tid, company_id=cid, name=text(data["name"]))
            if clash and clash[0]["id"] != structure_id:
                raise ValueError(f"There is already a structure called {text(data['name'])}")
            values = {"name": text(data["name"]), "components_json": parts, "updated_at": utc_now_iso()}
            if structure_id:
                self._get("hrms_structures", tid, structure_id, "Pay structure", cid)
                self._update("hrms_structures", tid, structure_id, values)
            else:
                structure_id = new_id("str")
                self._insert("hrms_structures", {"id": structure_id, "tenant_id": tid, "company_id": cid, **values, "created_at": utc_now_iso()})
            self._log(tid, actor, "structure.saved", "hrms_structure", structure_id, {"name": values["name"]})
        return next(s for s in self.list_structures(tid, cid) if s["id"] == structure_id)

    # ── Salaries ───────────────────────────────────────────────────────────
    def _break_down(self, components: List[Dict[str, Any]], gross: Decimal, ctc: Decimal) -> List[Dict[str, Any]]:
        """Full-month amounts of the fixed components, and the formulas of the monthly ones."""
        names, lines = {"GROSS": gross, "CTC": ctc}, []
        for c in components:
            if c["when"] == "monthly":
                lines.append(dict(c))
                continue
            amount = round_money(formulas.evaluate(c["formula"], names))
            if amount < 0:
                raise ValueError(f"{c['name']} comes to less than zero for this salary. Check its formula")
            names[c["code"]] = amount
            lines.append({**c, "amount": format(amount, "f")})
        return lines

    @staticmethod
    def _wage_split(lines: List[Dict[str, Any]]) -> Tuple[Decimal, Decimal]:
        fixed = [x for x in lines if x["when"] == "fixed" and x["kind"] == "earning"]
        return tuple(sum((to_decimal(x["amount"]) for x in fixed if x["wage"] == w), ZERO) for w in ("wage", "excluded"))  # type: ignore[return-value]

    def _employer_cost(self, tid: str, cid: str, e: Dict[str, Any], profile: Dict[str, Any], lines: List[Dict[str, Any]], day: str) -> Dict[str, Decimal]:
        """The employer's PF and ESI for a full month at the rules of one day."""
        rules, settings = self.list_rules(tid, cid), self.get_settings(tid, cid)
        wage = statutory.statutory_wage(*self._wage_split(lines), self._rule(rules, "wage", day))
        pf = esi = ZERO
        if settings["pf_enabled"]:
            pf = statutory.provident_fund([(self._rule(rules, "pf", day), Decimal(1))], wage, wage, None, profile["pf_mode"], bool(profile["pf_on_actual"]), "no")["employer"]
        if settings["esi_enabled"] and profile["esi_mode"] != "none":
            esi = statutory.state_insurance(self._rule(rules, "esi", day), wage, wage, Decimal(30), bool(profile["disabled"]), profile["esi_mode"] == "covered")["employer"]
        return {"pf": pf, "esi": esi, "wage": wage}

    def preview_salary(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        return self._preview(tid, cid, self._employee(tid, employee_id, cid), self._profile(tid, employee_id), data)

    def _preview(self, tid: str, cid: str, e: Dict[str, Any], profile: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """Work out the monthly breakdown. From a yearly cost to company, the employer's PF and ESI come out first."""
        required(data, structure_id="Pay structure", amount="Amount")
        basis = choice(data.get("basis", "ctc"), "Amount is", ("ctc", "gross"))
        start = iso_date(data.get("effective_from") or self.today(tid, cid).replace(day=1), "From")
        amount = number(data["amount"], "Amount", 0, exclusive=True, maximum=10**9)
        structure = self._get("hrms_structures", tid, data["structure_id"], "Pay structure", cid)
        parts = json.loads(structure["components_json"])
        if basis == "gross":
            gross = round_money(amount)
            lines = self._break_down(parts, gross, gross)
            cost = self._employer_cost(tid, cid, e, profile, lines, start)
            ctc = gross + cost["pf"] + cost["esi"]
        else:
            ctc = amount / 12
            low, high = 0, int(ctc)  # the highest whole-rupee gross whose full cost fits
            while low < high:
                middle = (low + high + 1) // 2
                cost = self._employer_cost(tid, cid, e, profile, self._break_down(parts, Decimal(middle), ctc), start)
                low, high = (middle, high) if middle + cost["pf"] + cost["esi"] <= ctc else (low, middle - 1)
            gross = Decimal(low)
            lines = self._break_down(parts, gross, ctc)
            cost = self._employer_cost(tid, cid, e, profile, lines, start)
        total = sum((to_decimal(x["amount"]) for x in lines if x["when"] == "fixed"), ZERO)
        if abs(total - gross) > 1:
            raise ValueError(f"The components add up to {total}, but the gross pay is {gross}. One component should take the balance, like GROSS - BASIC - HRA")
        return {"basis": basis, "effective_from": start, "structure_name": structure["name"], "monthly_gross": float(total), "annual_ctc": float(round_money(amount if basis == "ctc" else ctc * 12)),
                "employer_pf": float(cost["pf"]), "employer_esi": float(cost["esi"]), "statutory_wage": float(cost["wage"]), "lines": lines}

    def set_salary(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            self._refuse_own(e, actor)
            p = self.preview_salary(tid, cid, employee_id, data)
            start = p["effective_from"]
            if not start.endswith("-01") and start != e["joined_on"]:
                raise ValueError("A salary starts on the first of a month, or on the joining date")
            if start < e["joined_on"][:8] + "01":
                raise ValueError("The salary starts before the joining date")
            if start < e["joined_on"]:
                start = e["joined_on"]
            history = self._rows("hrms_salaries", tid, "effective_from", employee_id=employee_id)
            if any(h["effective_from"] > start for h in history):
                raise ValueError("There is already a later salary. Choose a later date")
            paid = self._paid_slips(tid, employee_id, start[:7])
            same = [h for h in history if h["effective_from"][:7] == start[:7]]
            if same and paid:
                raise ValueError("Salary for this month has been approved with another amount. Start the new salary next month")
            for h in same:
                self.db.execute("DELETE FROM hrms_salaries WHERE tenant_id = ? AND id = ?", (tid, h["id"]))
            salary_id = new_id("sal")
            self._insert("hrms_salaries", {
                "id": salary_id, "tenant_id": tid, "employee_id": employee_id, "effective_from": start, "basis": p["basis"], "annual_ctc": to_decimal(p["annual_ctc"]),
                "monthly_gross": to_decimal(p["monthly_gross"]), "structure_name": p["structure_name"], "lines_json": p["lines"], "reason": text(data.get("reason")), "created_by": actor, "created_at": utc_now_iso()})
            self._add_arrears(tid, cid, employee_id, p["lines"], paid, actor)
            self._log(tid, actor, "salary.set", "hrms_employee", employee_id, {"effective_from": start})
        return self.salary_history(tid, cid, employee_id)

    def _paid_slips(self, tid: str, employee_id: str, from_period: str = "", to_period: str = "9999") -> List[Dict[str, Any]]:
        """Approved payslips of one person, oldest first, with their details."""
        return [{**s, "data": json.loads(s["data_json"])} for s in self.db.fetchall(
            "SELECT s.*, r.kind AS run_kind FROM hrms_payslips s JOIN hrms_pay_runs r ON r.id = s.run_id AND r.tenant_id = s.tenant_id "
            "WHERE s.tenant_id = ? AND s.employee_id = ? AND s.period >= ? AND s.period < ? AND r.status <> 'draft' ORDER BY s.period", (tid, employee_id, from_period, to_period))]

    def _add_arrears(self, tid: str, cid: str, employee_id: str, lines: List[Dict[str, Any]], slips: List[Dict[str, Any]], actor: str) -> None:
        """A rise that starts in months already paid: add the difference to the next payroll."""
        if not slips:
            return
        due = {"wage": ZERO, "excluded": ZERO}
        new = dict(zip(due, self._wage_split(lines)))
        for s in slips:
            for kind in due:
                due[kind] += (new[kind] - to_decimal(s["data"]["full"][kind])) * to_decimal(s["data"]["paid_ratio"])
        period = next_month(slips[-1]["period"])
        span = slips[0]["period"] if len(slips) == 1 else f"{slips[0]['period']} to {slips[-1]['period']}"
        for kind, label in (("wage", "Arrears of basic pay"), ("excluded", "Arrears of allowances")):
            amount = round_money(due[kind])
            if amount:
                self._insert("hrms_pay_inputs", {
                    "id": new_id("inp"), "tenant_id": tid, "company_id": cid, "employee_id": employee_id, "period": period, "name": f"{label}, {span}", "kind": "earning" if amount > 0 else "deduction",
                    "wage": kind, "taxable": 1, "amount": abs(amount), "created_by": actor, "created_at": utc_now_iso()})

    def salary_on(self, tid: str, employee_id: str, day: str) -> Optional[Dict[str, Any]]:
        rows = [r for r in self._rows("hrms_salaries", tid, "effective_from", employee_id=employee_id) if r["effective_from"] <= day]
        return {**rows[-1], "lines": json.loads(rows[-1]["lines_json"])} if rows else None

    def salary_history(self, tid: str, cid: str, employee_id: str) -> Dict[str, Any]:
        self._employee(tid, employee_id, cid)
        rows = self._rows("hrms_salaries", tid, "effective_from DESC", employee_id=employee_id)
        return {"salaries": [{"id": r["id"], "effective_from": r["effective_from"], "annual_ctc": float(r["annual_ctc"]), "monthly_gross": float(r["monthly_gross"]), "structure_name": r["structure_name"],
                              "reason": r["reason"], "lines": json.loads(r["lines_json"])} for r in rows]}

    # ── Pay profile: bank, statutory numbers and coverage ──────────────────
    def _profile(self, tid: str, employee_id: str) -> Dict[str, Any]:
        rows = self.db.fetchall("SELECT * FROM hrms_pay_profiles WHERE tenant_id = ? AND employee_id = ?", (tid, employee_id))
        return rows[0] if rows else {
            "employee_id": employee_id, **{k: "" for k in PROFILE_TEXT}, "pf_mode": "auto", "pf_on_actual": 0, "pension_mode": "auto", "voluntary_pf_pct": "0", "esi_mode": "auto", "disabled": 0, "pt_exempt": 0}

    def get_profile(self, tid: str, cid: str, employee_id: str) -> Dict[str, Any]:
        self._employee(tid, employee_id, cid)
        p = self._profile(tid, employee_id)
        return {k: float(v) if k == "voluntary_pf_pct" else v for k, v in p.items() if k not in ("tenant_id", "updated_at")}

    def save_profile(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._refuse_own(self._employee(tid, employee_id, cid), actor)
            old = self._profile(tid, employee_id)
            new: Dict[str, Any] = {k: old[k] for k in old if k != "updated_at"}
            for key in PROFILE_TEXT:
                if key in data:
                    value = text(data[key]) if key == "bank_name" else re.sub(r"\s", "", text(data[key])).upper()
                    pattern, message = PATTERNS.get(key, (None, ""))
                    if value and pattern and not re.fullmatch(pattern, value):
                        raise ValueError(message)
                    new[key] = value
            for key, label, options in (("pf_mode", "Provident fund", ("auto", "member", "none")), ("pension_mode", "Pension", ("auto", "yes", "no")), ("esi_mode", "ESI", ("auto", "covered", "none"))):
                if key in data:
                    new[key] = choice(data[key], label, options)
            for key in ("pf_on_actual", "disabled", "pt_exempt"):
                if key in data:
                    new[key] = flag(data[key])
            if "voluntary_pf_pct" in data:
                new["voluntary_pf_pct"] = format(number(data["voluntary_pf_pct"], "Voluntary PF", maximum=88), "f")
            changed = sorted(k for k in new if new[k] != old.get(k))
            if changed:
                self.db.execute("DELETE FROM hrms_pay_profiles WHERE tenant_id = ? AND employee_id = ?", (tid, employee_id))
                self._insert("hrms_pay_profiles", {**new, "tenant_id": tid, "updated_at": utc_now_iso()})
                self._log(tid, actor, "pay_profile.updated", "hrms_employee", employee_id, {"fields": changed})
        return self.get_profile(tid, cid, employee_id)

    # ── Tax declarations ───────────────────────────────────────────────────
    def get_declaration(self, tid: str, employee_id: str, year: int) -> Dict[str, Any]:
        rows = self._rows("hrms_tax_declarations", tid, employee_id=employee_id, tax_year=year)
        if not rows:
            return {"tax_year": year, "regime": "new", "declared": {}, "verified": None}
        return {"tax_year": year, "regime": rows[0]["regime"], "declared": json.loads(rows[0]["declared_json"]), "verified": json.loads(rows[0]["verified_json"]) if rows[0]["verified_json"] else None}

    def save_declaration(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str, verify: bool = False) -> Dict[str, Any]:
        """The employee declares; HR records what the proofs support. A new declaration needs new proofs."""
        year = int(number(data.get("tax_year"), "Tax year", 2020, maximum=2100))
        values: Dict[str, Any] = {k: float(round_money(number(data.get(k), k.replace("_", " "), maximum=10**9))) for k in DECLARATION_FIELDS}
        values["metro"] = bool(flag(data.get("metro")))
        with self.db.transaction(tid):
            self._employee(tid, employee_id, cid)
            old = self.get_declaration(tid, employee_id, year)
            regime = choice(data.get("regime", old["regime"]), "Tax regime", ("new", "old"))
            declared = old["declared"] if verify and old["declared"] else values
            self.db.execute("DELETE FROM hrms_tax_declarations WHERE tenant_id = ? AND employee_id = ? AND tax_year = ?", (tid, employee_id, year))
            self._insert("hrms_tax_declarations", {"id": new_id("tax"), "tenant_id": tid, "employee_id": employee_id, "tax_year": year, "regime": regime, "declared_json": declared,
                                                   "verified_json": values if verify else None, "updated_at": utc_now_iso()})
            self._log(tid, actor, "tax_declaration.verified" if verify else "tax_declaration.saved", "hrms_employee", employee_id, {"tax_year": year})
        return self.get_declaration(tid, employee_id, year)

    # ── Rules ──────────────────────────────────────────────────────────────
    def add_rule(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """A new version of a rate or slab, from a date on. Earlier payslips are not touched."""
        required(data, kind="Rule", effective_from="From", source="Source", values="Values")
        kind = choice(data["kind"], "Rule", statutory.KINDS)
        state = text(data.get("state_code")) if kind == "pt" else ""
        if kind == "pt" and not state:
            raise ValueError("Professional tax needs a state")
        start = iso_date(data["effective_from"], "From")
        statutory.validate(kind, data["values"])
        with self.db.transaction(tid):
            if self.db.fetchone("SELECT id FROM hrms_pay_runs WHERE tenant_id = ? AND company_id = ? AND status <> 'draft' AND period >= ?", (tid, cid, start[:7])):
                raise ValueError("Salaries have already been approved for that time. Choose a later date")
            self.db.execute("DELETE FROM hrms_rules WHERE tenant_id = ? AND company_id = ? AND kind = ? AND state_code = ? AND effective_from = ?", (tid, cid, kind, state, start))
            rule_id = new_id("rul")
            self._insert("hrms_rules", {"id": rule_id, "tenant_id": tid, "company_id": cid, "kind": kind, "state_code": state, "effective_from": start, "source": text(data["source"]),
                                        "values_json": data["values"], "created_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "rule.added", "hrms_rule", rule_id, {"kind": kind, "state": state, "effective_from": start, "values": data["values"]})
        return next(r for r in self.list_rules(tid, cid) if r["id"] == rule_id)

    # ── For Projects ───────────────────────────────────────────────────────
    def list_project_employees(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """People for timesheets. hourly_cost comes from salaries: show it only to those allowed to see costs."""
        today = self.today(tenant_id, company_id).isoformat()
        shifts = {s["id"]: s for s in self.list_shifts(tenant_id, company_id)}
        out = []
        for p in self.list_people(tenant_id, company_id, active_only=False):
            shift = shifts.get(self._employee(tenant_id, p["id"])["shift_id"] or "")
            weekly = shift["hours"] * (7 - len(shift["weekly_offs"])) if shift else 48.0
            salary = self.salary_on(tenant_id, p["id"], today)
            out.append({
                "id": p["id"], "employee_code": p["employee_no"], "full_name": p["full_name"], "user_id": p["user_id"], "department": p["department"], "designation": p["designation"],
                "status": "active" if p["status"] == "active" else "left", "weekly_hours": weekly,
                "hourly_cost": round(float(salary["annual_ctc"]) / 52 / weekly, 2) if salary and weekly else None})
        return out


__all__ = ["DEFAULT_STRUCTURE", "SalariesMixin", "tax_year_of"]
