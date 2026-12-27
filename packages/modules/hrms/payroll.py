from __future__ import annotations

import base64
import csv
import datetime as dt
import io
import json
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.contracts import events_schema
from packages.modules.documents.india import rupees_in_words
from packages.modules.hrms import formulas, statutory
from packages.modules.hrms.common import (
    STATES, ZERO, age_on, choice, decode_file, flag, iso_date, money, month, month_range, new_id, next_month, required, round_money, text, to_decimal, utc_now_iso,
)
from packages.modules.hrms.salaries import SalariesMixin, tax_year_of

ACC_SALARY, ACC_EMPLOYER = "6000", "6010"
ACC_BANK, ACC_LOANS = "1010", "1150"
ACC_NET, ACC_TDS = "2300", "2200"
ACC_PF, ACC_ESI, ACC_PT, ACC_OTHER = "2310", "2320", "2330", "2340"
ACCOUNTS = (
    (ACC_EMPLOYER, "Employer PF & ESI Contributions", "expense"), (ACC_LOANS, "Staff Loans & Advances", "asset"), (ACC_PF, "Provident Fund Payable", "liability"),
    (ACC_ESI, "ESI Payable", "liability"), (ACC_PT, "Professional Tax Payable", "liability"), (ACC_OTHER, "Other Salary Deductions Payable", "liability"),
)
CLAIM_CATEGORIES = {"travel": "6300", "fuel": "6300", "food": "6400", "lodging": "6300", "office": "6400", "phone": "6400", "other": "6400"}
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def _csv(header: List[str], rows: List[List[Any]]) -> str:
    """CSV text in which no cell can run as a spreadsheet formula."""
    out = io.StringIO()
    writer = csv.writer(out)
    safe = lambda v: f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else v  # noqa: E731
    writer.writerows([[safe(v) for v in row] for row in [header, *rows]])
    return out.getvalue()


class PayrollMixin(SalariesMixin):
    """Loans, expense claims, one-off amounts, pay runs, payslips and the files that follow."""

    # ── Loans and advances ─────────────────────────────────────────────────
    def request_loan(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, amount="Amount", instalment="Monthly instalment", recover_from="Recover from")
        amount, instalment = money(data["amount"], "Amount"), money(data["instalment"], "Monthly instalment")
        if instalment > amount:
            raise ValueError("The instalment is larger than the amount")
        with self.db.transaction(tid):
            self._employee(tid, employee_id, cid)
            loan_id, no = new_id("loan"), self.numbering.next_number(tid, cid, "LOAN")
            self._insert("hrms_loans", {
                "id": loan_id, "tenant_id": tid, "company_id": cid, "loan_no": no, "employee_id": employee_id, "kind": choice(data.get("kind", "advance"), "Type", ("loan", "advance")), "amount": amount,
                "instalment": instalment, "balance": ZERO, "recover_from": month(data["recover_from"], "Recover from"), "reason": text(data.get("reason")), "status": "requested", "created_at": utc_now_iso()})
            self._log(tid, actor, "loan.requested", "hrms_loan", loan_id, {"loan_no": no})
        return self._get("hrms_loans", tid, loan_id, "Loan")

    def decide_loan(self, tid: str, cid: str, loan_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Approving pays the money out of the bank."""
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected"))
        with self.db.transaction(tid):
            loan = self._get("hrms_loans", tid, loan_id, "Loan", cid)
            if loan["status"] != "requested":
                raise ValueError("This request has already been decided")
            self._refuse_own(self._employee(tid, loan["employee_id"]), actor)
            if decision == "approved":
                self._journal(tid, cid, [(ACC_LOANS, to_decimal(loan["amount"]), None), (ACC_BANK, -to_decimal(loan["amount"]), None)],
                              f"Staff {loan['kind']} {loan['loan_no']}", ("hrms_loan", loan_id), actor)
            self._update("hrms_loans", tid, loan_id, {"status": "active" if decision == "approved" else "rejected", "balance": loan["amount"] if decision == "approved" else "0", "decided_by": actor})
            self._log(tid, actor, f"loan.{decision}", "hrms_loan", loan_id, {"loan_no": loan["loan_no"]})
        return self._get("hrms_loans", tid, loan_id, "Loan")

    def list_loans(self, tid: str, cid: str, employee_id: Optional[str] = None) -> List[Dict[str, Any]]:
        where = {"employee_id": employee_id} if employee_id else {}
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return [{**r, **{k: float(r[k]) for k in ("amount", "instalment", "balance")}, "full_name": names[r["employee_id"]]} for r in self._rows("hrms_loans", tid, "created_at DESC", company_id=cid, **where)]

    # ── Expense claims ─────────────────────────────────────────────────────
    def submit_claim(self, tid: str, cid: str, employee_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, spent_on="Date", category="Category", description="What it was for", amount="Amount")
        spent = iso_date(data["spent_on"], "Date")
        if spent > self.today(tid, cid).isoformat():
            raise ValueError("The date is in the future")
        claim_id = new_id("clm")
        receipt: Dict[str, Any] = {}
        file = self._read_file(data.get("receipt"))
        if file:
            receipt = {"receipt_key": f"hrms/claims/{claim_id}", "receipt_name": file[1], "receipt_type": file[2]}
        with self.db.transaction(tid):
            e = self._employee(tid, employee_id, cid)
            no = self.numbering.next_number(tid, cid, "CLAIM")
            self._insert("hrms_claims", {
                "id": claim_id, "tenant_id": tid, "company_id": cid, "claim_no": no, "employee_id": employee_id, "project_id": text(data.get("project_id")) or None, "spent_on": spent,
                "category": choice(data["category"], "Category", CLAIM_CATEGORIES), "description": text(data["description"]), "amount": money(data["amount"], "Amount"), **receipt, "created_at": utc_now_iso()})
            if file:
                self.storage.put(tid, receipt["receipt_key"], file[0], file[2])
            self._log(tid, actor, "claim.submitted", "hrms_claim", claim_id, {"claim_no": no})
            self._notify_manager(tid, e, "Expense claim to approve", f"{e['full_name']} sent expense claim {no}.")
        return self._claims(tid, cid, id=claim_id)[0]

    def _read_file(self, data: Any) -> Optional[Tuple[bytes, str, str]]:
        return decode_file(data) if data else None

    def _claims(self, tid: str, cid: str, **where: Any) -> List[Dict[str, Any]]:
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return [{**{k: v for k, v in c.items() if k != "receipt_key"}, "amount": float(c["amount"]), "has_receipt": bool(c["receipt_key"]), "full_name": names[c["employee_id"]]}
                for c in self._rows("hrms_claims", tid, "created_at DESC", company_id=cid, **where)]

    def list_claims(self, tid: str, cid: str, employee_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return self._claims(tid, cid, **({"employee_id": employee_id} if employee_id else {}))

    def decide_claim(self, tid: str, cid: str, claim_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """An approved claim is paid with the next salary and booked to its expense account then."""
        decision = choice(data.get("decision"), "Decision", ("approved", "rejected"))
        with self.db.transaction(tid):
            c = self._get("hrms_claims", tid, claim_id, "Expense claim", cid)
            if c["status"] != "pending":
                raise ValueError("This claim has already been decided")
            e = self._employee(tid, c["employee_id"])
            self._refuse_own(e, actor)
            self._update("hrms_claims", tid, claim_id, {"status": decision, "decided_by": actor, "decision_note": text(data.get("note"))})
            self._log(tid, actor, f"claim.{decision}", "hrms_claim", claim_id, {"claim_no": c["claim_no"]})
            self._notify(tid, e["user_id"], f"Expense claim {decision}", f"Your claim {c['claim_no']} was {decision}.")
        return self._claims(tid, cid, id=claim_id)[0]

    def claim_receipt(self, tid: str, cid: str, claim_id: str) -> Dict[str, Any]:
        c = self._get("hrms_claims", tid, claim_id, "Expense claim", cid)
        if not c["receipt_key"]:
            raise KeyError("This claim has no receipt")
        return {"filename": c["receipt_name"], "content_type": c["receipt_type"], "content": base64.b64encode(self.storage.get(tid, c["receipt_key"])).decode("ascii")}

    def project_claims(self, tenant_id: str, company_id: str, project_id: str) -> List[Dict[str, Any]]:
        """Approved and paid claims of a project. Payroll books them to the ledger, so do not post them again."""
        return [{"employee_name": c["full_name"], **{k: c[k] for k in ("id", "claim_no", "employee_id", "spent_on", "category", "description", "amount", "status")}}
                for c in self._claims(tenant_id, company_id, project_id=project_id) if c["status"] in ("approved", "paid")]

    # ── One-off amounts ────────────────────────────────────────────────────
    def add_input(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, employee_id="Employee", period="Month", name="What it is", kind="Type", amount="Amount")
        period = month(data["period"])
        with self.db.transaction(tid):
            e = self._employee(tid, data["employee_id"], cid)
            self._refuse_own(e, actor)
            self._refuse_locked(tid, cid, e["id"], period)
            row_id = new_id("inp")
            self._insert("hrms_pay_inputs", {
                "id": row_id, "tenant_id": tid, "company_id": cid, "employee_id": e["id"], "period": period, "name": text(data["name"]), "kind": choice(data["kind"], "Type", ("earning", "deduction")),
                "wage": choice(data.get("wage", "excluded"), "Counts as wages", ("wage", "excluded", "none")), "taxable": flag(data.get("taxable", True)), "amount": money(data["amount"], "Amount"), "created_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "pay_input.added", "hrms_employee", e["id"], {"period": period})
        return {**self._get("hrms_pay_inputs", tid, row_id, "Amount"), "amount": float(data["amount"])}

    def list_inputs(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        names = {e["id"]: e["full_name"] for e in self._rows("hrms_employees", tid, company_id=cid)}
        return [{**r, "amount": float(r["amount"]), "full_name": names[r["employee_id"]]} for r in self._rows("hrms_pay_inputs", tid, "created_at DESC", company_id=cid)]

    def remove_input(self, tid: str, cid: str, row_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("hrms_pay_inputs", tid, row_id, "Amount", cid)
            if row["slip_id"]:
                raise ValueError("This amount is on an approved payslip")
            self.db.execute("DELETE FROM hrms_pay_inputs WHERE tenant_id = ? AND id = ?", (tid, row_id))
            self._log(tid, actor, "pay_input.removed", "hrms_employee", row["employee_id"], {"period": row["period"]})
        return {"status": "removed"}

    # ── Working out one payslip ────────────────────────────────────────────
    def _slip(self, tid: str, cid: str, e: Dict[str, Any], period: str, rules: List[Dict[str, Any]], settings: Dict[str, Any], final: bool) -> Dict[str, Any]:
        start, end = month_range(period)
        warnings: List[str] = []
        salary = self.salary_on(tid, e["id"], end.isoformat())
        if not salary:
            raise ValueError("no salary is set")
        profile = self._profile(tid, e["id"])
        days = self.day_summary(tid, cid, e, period)
        if days["unmarked"]:
            warnings.append(f"{self._days(days['unmarked'])} without an attendance record, counted as {settings['unmarked_day']}")
        if days["missing_punches"]:
            warnings.append(f"{self._days(days['missing_punches'])} with a check-in or check-out missing, counted as present")
        if days["overtime_waiting"]:
            warnings.append(f"{days['overtime_waiting']} minutes of overtime are not approved and not paid")

        # Share of the month that is paid
        by_calendar = settings["pay_basis"] == "calendar"
        base_days = Decimal((end - start).days + 1) if by_calendar else Decimal(26)
        unpaid = min(base_days, days["unpaid_days"] + days["late_penalty"] + (days["out_days"] if by_calendar else days["out_working_days"]))
        ratio = (base_days - unpaid) / base_days
        paid_days = base_days - unpaid

        history = self._paid_slips(tid, e["id"], to_period=next_month(period))
        if final and any(s["period"] == period for s in history):
            # The month's salary went out with everyone else's, so only the closing amounts are left.
            ratio, paid_days, days = ZERO, ZERO, {**days, "overtime_approved": 0}

        # Earnings
        earnings: List[Dict[str, Any]] = []
        names = {"GROSS": to_decimal(salary["monthly_gross"]), "CTC": to_decimal(salary["annual_ctc"]) / 12, "PAID_DAYS": paid_days, "UNPAID_DAYS": unpaid, "PRESENT_DAYS": days["present"],
                 "LATE_DAYS": Decimal(days["late_days"]), "OVERTIME_HOURS": Decimal(days["overtime_approved"]) / 60}
        custom_deductions: List[Tuple[str, Decimal]] = []
        for line in salary["lines"]:
            if line["when"] == "fixed":
                full = to_decimal(line["amount"])
                names[line["code"]] = full
                earnings.append({"code": line["code"], "name": line["name"], "full": full, "amount": round_money(full * ratio), "wage": line["wage"], "taxable": True, "recurring": True})
                continue
            if not paid_days:
                continue
            amount = round_money(max(ZERO, formulas.evaluate(line["formula"], names)))
            names[line["code"]] = amount
            if line["kind"] == "deduction":
                custom_deductions.append((line["name"], amount))
            elif amount:
                earnings.append({"code": line["code"], "name": line["name"], "full": ZERO, "amount": amount, "wage": line["wage"], "taxable": True, "recurring": False})
        full_wage_part, full_excluded = self._wage_split(salary["lines"])
        wage_rule = self._rule(rules, "wage", end.isoformat())
        full_wage = statutory.statutory_wage(full_wage_part, full_excluded, wage_rule)
        if names["OVERTIME_HOURS"]:
            rate = full_wage / 26 / 8 * to_decimal(settings["overtime_rate"])
            earnings.append({"code": "OVERTIME", "name": f"Overtime, {names['OVERTIME_HOURS']:.2f} hours", "full": ZERO, "amount": round_money(rate * names["OVERTIME_HOURS"]), "wage": "excluded", "taxable": True, "recurring": False})
        inputs = [r for r in self._rows("hrms_pay_inputs", tid, "created_at", employee_id=e["id"]) if not r["slip_id"] and (r["period"] <= period or final)]
        for r in inputs:
            if r["kind"] == "earning":
                earnings.append({"code": "ONE_OFF", "name": r["name"], "full": ZERO, "amount": to_decimal(r["amount"]), "wage": r["wage"], "taxable": bool(r["taxable"]), "recurring": False})
            else:
                custom_deductions.append((r["name"], to_decimal(r["amount"])))
        if final:
            earnings += self._settlement_lines(tid, cid, e, full_wage, rules, warnings)

        gross = sum((x["amount"] for x in earnings), ZERO)
        split = {w: sum((x["amount"] for x in earnings if x["wage"] == w), ZERO) for w in ("wage", "excluded")}
        earned_wage = statutory.statutory_wage(split["wage"], split["excluded"], wage_rule)

        # Statutory deductions
        pf = {k: ZERO for k in ("wage", "pension_wage", "insurance_wage", "employee", "voluntary", "employer", "pension", "employer_pf", "insurance", "admin")}
        if settings["pf_enabled"]:
            pf = statutory.provident_fund(
                self._segments(rules, "pf", start, end), full_wage, earned_wage, age_on(e["date_of_birth"], end), profile["pf_mode"], bool(profile["pf_on_actual"]), profile["pension_mode"],
                any(to_decimal(s["data"]["pf"]["employee"]) for s in history), any(to_decimal(s["data"]["pf"]["pension"]) for s in history), profile["voluntary_pf_pct"])
            if pf["wage"] and not profile["uan"]:
                warnings.append("The UAN is missing")
        esi = {"wage": ZERO, "employee": ZERO, "employer": ZERO}
        if settings["esi_enabled"] and profile["esi_mode"] != "none":
            half = f"{period[:4]}-04" if "04" <= period[5:] <= "09" else f"{period[:4]}-10" if period[5:] >= "10" else f"{int(period[:4]) - 1}-10"
            covered = profile["esi_mode"] == "covered" or any(s["period"] >= half and to_decimal(s["data"]["esi"]["employer"]) for s in history)
            esi = statutory.state_insurance(self._rule(rules, "esi", start.isoformat()), full_wage, earned_wage, paid_days, bool(profile["disabled"]), covered)
            if esi["wage"] and not profile["esi_no"]:
                warnings.append("The ESI number is missing")
        pt = self._professional_tax(e, profile, period, rules, settings, gross, history, warnings)
        tds, tax = ZERO, {}
        if settings["tds_enabled"]:
            tds, tax = self._income_tax(tid, e, profile, period, rules, earnings, pf, pt, history, final, warnings)

        deductions = [(name, amount) for name, amount in (
            ("Provident fund", pf["employee"]), ("Voluntary provident fund", pf["voluntary"]), ("ESI", esi["employee"]), ("Professional tax", pt), ("Income tax (TDS)", tds)) if amount]
        deductions += [d for d in custom_deductions if d[1]]

        # Loans are recovered only as far as pay and the half-of-pay limit on deductions allow.
        loans = []
        room = gross - sum((d[1] for d in deductions), ZERO)
        if not final:
            room = min(room, gross / 2 - sum((d[1] for d in deductions), ZERO))
        for loan in self._rows("hrms_loans", tid, "created_at", employee_id=e["id"], status="active"):
            if loan["recover_from"] > period and not final:
                continue
            due = to_decimal(loan["balance"]) if final else min(to_decimal(loan["instalment"]), to_decimal(loan["balance"]))
            take = round_money(max(ZERO, min(due, room)))
            if take < due:
                warnings.append(f"Only {take} of the {due} due on {loan['loan_no']} can be recovered")
            if take:
                loans.append({"id": loan["id"], "loan_no": loan["loan_no"], "amount": take, "balance_after": to_decimal(loan["balance"]) - take})
                deductions.append((f"{loan['kind'].title()} {loan['loan_no']}", take))
                room -= take

        claims = [c for c in self._rows("hrms_claims", tid, "created_at", employee_id=e["id"], status="approved") if not c["slip_id"]]
        reimbursed = sum((to_decimal(c["amount"]) for c in claims), ZERO)
        total = sum((d[1] for d in deductions), ZERO)
        if total > gross:
            raise ValueError(f"deductions of {total} are more than the pay of {gross}. Reduce the one-off deductions")
        if not final and total > gross / 2:
            warnings.append("Deductions are more than half of the pay, which the Code on Wages limits")
        net = gross - total + reimbursed
        if net and not (profile["account_no"] and profile["ifsc"]):
            warnings.append("Bank details are missing, so the bank file leaves this person out")
        department = self._get("hrms_departments", tid, e["department_id"], "Department") if e["department_id"] else {}
        return {
            "gross": gross, "deductions": total, "reimbursements": reimbursed, "net": net,
            "data": {
                "employee": {"employee_no": e["employee_no"], "full_name": e["full_name"], "designation": e["designation"], "department": department.get("name", ""), "joined_on": e["joined_on"],
                             "pan": profile["pan"], "uan": profile["uan"], "esi_no": profile["esi_no"], "bank_name": profile["bank_name"], "account_no": profile["account_no"], "ifsc": profile["ifsc"], "work_state": e["work_state"]},
                "cost_center_id": department.get("cost_center_id"), "earnings": earnings, "deductions": [{"name": n, "amount": a} for n, a in deductions],
                "claims": [{"id": c["id"], "claim_no": c["claim_no"], "category": c["category"], "description": c["description"], "amount": to_decimal(c["amount"])} for c in claims],
                "days": {"month": base_days, "paid": paid_days, "unpaid": unpaid, "present": days["present"], "late": days["late_days"], "overtime_hours": round(names["OVERTIME_HOURS"], 2)},
                "paid_ratio": ratio, "full": {"wage": full_wage_part, "excluded": full_excluded}, "earned_wage": earned_wage, "pf": pf, "esi": esi, "pt": pt, "tds": tds, "tax": tax,
                "other_deductions": sum((d[1] for d in custom_deductions), ZERO), "loans": loans, "inputs": [r["id"] for r in inputs], "warnings": warnings,
            },
        }

    def _segments(self, rules: List[Dict[str, Any]], kind: str, start: dt.date, end: dt.date) -> List[Tuple[Dict[str, Any], Decimal]]:
        """The versions of a rule in force during a month, each with its share of the days."""
        length = Decimal((end - start).days + 1)
        cuts = [start] + sorted(d for r in rules if r["kind"] == kind for d in [dt.date.fromisoformat(r["effective_from"])] if start < d <= end)
        out = []
        for i, cut in enumerate(cuts):
            until = cuts[i + 1] if i + 1 < len(cuts) else end + dt.timedelta(days=1)
            rule = self._rule(rules, kind, cut.isoformat())
            if rule:
                out.append((rule, Decimal((until - cut).days) / length))
        return out

    @staticmethod
    def _days(count: Any) -> str:
        return f"{count} day{'' if count == 1 else 's'}"

    def _professional_tax(self, e: Dict[str, Any], profile: Dict[str, Any], period: str, rules: List[Dict[str, Any]], settings: Dict[str, Any], gross: Decimal, history: List[Dict[str, Any]], warnings: List[str]) -> Decimal:
        state = e["work_state"]
        if not settings["pt_enabled"] or profile["pt_exempt"] or state in statutory.NO_PROFESSIONAL_TAX:
            return ZERO
        rule = self._rule(rules, "pt", month_range(period)[1].isoformat(), state)
        if not rule:
            warnings.append(f"There is no professional tax rule for {STATES.get(state, 'this state')}. Add it in Setup if it applies" if state else "The work state is missing, so professional tax is not worked out")
            return ZERO
        mon = int(period[5:])
        if rule["basis"] == "half_year":
            leaving = bool(e["exit_date"] and e["exit_date"][:7] == period)
            if mon not in (3, 9) and not leaving:
                return ZERO
            first = f"{period[:4]}-04" if 4 <= mon <= 9 else f"{period[:4]}-10" if mon >= 10 else f"{int(period[:4]) - 1}-10"
            gross += sum((to_decimal(s["gross"]) for s in history if s["period"] >= first), ZERO)
        return statutory.professional_tax(rule, gross, mon, e["gender"] == "female")

    def _income_tax(self, tid: str, e: Dict[str, Any], profile: Dict[str, Any], period: str, rules: List[Dict[str, Any]], earnings: List[Dict[str, Any]], pf: Dict[str, Decimal], pt: Decimal,
                    history: List[Dict[str, Any]], final: bool, warnings: List[str]) -> Tuple[Decimal, Dict[str, Any]]:
        """Estimate the tax of the whole tax year and spread what is left over the remaining months."""
        year = tax_year_of(period)
        rule = self._rule(rules, "tds", f"{year}-04-01")
        if not rule:
            raise ValueError(f"there is no income tax rule for {year}-{year + 1}")
        past = [s for s in history if tax_year_of(s["period"]) == year]
        months_left = (3 - int(period[5:])) % 12
        if final or e["exit_date"]:
            last = e["exit_date"][:7] if e["exit_date"] else period
            months_left = max(0, min(months_left, (int(last[:4]) - int(period[:4])) * 12 + int(last[5:]) - int(period[5:])))
        declaration = self.get_declaration(tid, e["id"], year)
        old = declaration["regime"] == "old"
        first = min([s["period"] for s in past] + [period])
        if first > max(f"{year}-04", e["joined_on"][:7]) and not to_decimal(declaration["declared"].get("previous_salary")):
            yearly = sum((x["full"] for x in earnings if x["recurring"]), ZERO) * 12 - to_decimal(rule[declaration["regime"]]["standard_deduction"])
            if statutory.annual_tax(rule, declaration["regime"], max(ZERO, yearly)):
                warnings.append(f"Pay before {self._month_name(first)} is not entered, so too little income tax is deducted. Add it under Declaration and proofs")
        use = declaration["declared"]
        if old and int(period[5:]) <= 3:
            use = declaration["verified"] or {k: declaration["declared"].get(k) for k in ("previous_salary", "previous_tax", "other_income")}
            if declaration["verified"] is None and any(v for k, v in declaration["declared"].items() if k not in ("metro", "previous_salary", "previous_tax", "other_income")):
                warnings.append("Tax proofs are not checked yet, so the declared savings are not counted from January")
        now = sum((x["amount"] for x in earnings if x["taxable"]), ZERO)
        monthly = sum((x["full"] for x in earnings if x["recurring"]), ZERO)
        salary = sum((to_decimal(s["data"]["tax"].get("taxable_pay")) for s in past), ZERO) + now + monthly * months_left + to_decimal(use.get("previous_salary"))
        paid_tax = sum((to_decimal(s["data"]["tds"]) for s in past), ZERO) + to_decimal(use.get("previous_tax"))
        income = max(ZERO, salary - to_decimal(rule[declaration["regime"]]["standard_deduction"])) + to_decimal(use.get("other_income"))
        allowed = ZERO
        if old:
            def of_year(code: str) -> Decimal:
                before = sum((to_decimal(x["amount"]) for s in past for x in s["data"]["earnings"] if x["code"] == code), ZERO)
                return before + sum((x["amount"] + x["full"] * months_left for x in earnings if x["code"] == code), ZERO)

            own_pf = sum((to_decimal(s["data"]["pf"]["employee"]) + to_decimal(s["data"]["pf"]["voluntary"]) for s in past), ZERO) + (pf["employee"] + pf["voluntary"]) * (1 + months_left)
            state_tax = sum((to_decimal(s["data"]["pt"]) for s in past), ZERO) + pt * (1 + months_left)
            allowed = min(state_tax, Decimal(2500)) + statutory.old_regime_deductions(rule, use, own_pf)
            allowed += statutory.rent_exemption(of_year("HRA"), of_year("BASIC") + of_year("DA"), to_decimal(use.get("rent_paid")), bool(use.get("metro")))
            income = max(ZERO, income - allowed)
        age = age_on(e["date_of_birth"], dt.date(year + 1, 3, 31))
        annual = statutory.annual_tax(rule, declaration["regime"], income, age)
        if annual and not profile["pan"]:
            annual = max(annual, statutory.rupees(statutory.pct(income, rule["no_pan_pct"])))
            warnings.append(f"The PAN is missing, so tax is at least {rule['no_pan_pct']}%")
        left = max(ZERO, annual - paid_tax)
        available = max(ZERO, sum((x["amount"] for x in earnings), ZERO) - pf["employee"] - pf["voluntary"] - pt)
        due = min(statutory.rupees(left / (1 + months_left)), available)
        return due, {"regime": declaration["regime"], "tax_year": year, "taxable_pay": now, "expected_salary": salary, "exemptions": allowed, "taxable_income": income, "annual_tax": annual, "tax_before": paid_tax, "months_left": months_left}

    def _settlement_lines(self, tid: str, cid: str, e: Dict[str, Any], full_wage: Decimal, rules: List[Dict[str, Any]], warnings: List[str]) -> List[Dict[str, Any]]:
        out = []
        for b in self.leave_balances(tid, cid, e["id"]):
            if b["encashable"] and b["balance"] > 0:
                out.append({"code": "LEAVE_PAID", "name": f"{b['name']}, {b['balance']:g} days paid out", "full": ZERO, "amount": round_money(full_wage / 26 * to_decimal(b["balance"])), "wage": "none", "taxable": False, "recurring": False})
        left, joined = dt.date.fromisoformat(e["exit_date"]), dt.date.fromisoformat(e["joined_on"])
        served = (left.year - joined.year) * 12 + left.month - joined.month - (1 if left.day + 1 < joined.day else 0)
        amount = statutory.gratuity(self._rule(rules, "gratuity", e["exit_date"]), full_wage, served, e["employment_type"] == "fixed_term")
        if amount:
            out.append({"code": "GRATUITY", "name": f"Gratuity, {served // 12} years {served % 12} months", "full": ZERO, "amount": amount, "wage": "none", "taxable": False, "recurring": False})
        held = self.held_assets(tid, e["id"])
        if held:
            warnings.append(f"Not returned yet: {', '.join(a['name'] for a in held)}")
        if out:
            warnings.append("Leave pay-out and gratuity are treated as free of income tax. Check the exemption limits for large amounts")
        return out

    # ── Pay runs ───────────────────────────────────────────────────────────
    def create_run(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Prepare the month for everyone, or the final settlement of one person who is leaving."""
        if not self.get_settings(tid, cid)["confirmed"]:
            raise ValueError("First check and save the payroll settings in Setup, so PF, ESI and tax follow your registrations")
        with self.db.transaction(tid):
            self.db.lock_row("core_companies", tid, cid)
            kind, employee_id = "regular", None
            if data.get("employee_id"):
                e = self._employee(tid, data["employee_id"], cid)
                if not e["exit_date"]:
                    raise ValueError("Set the last working day first")
                if self._rows("hrms_pay_runs", tid, kind="settlement", employee_id=e["id"]):
                    raise ValueError("The final settlement has already been prepared")
                kind, employee_id, period = "settlement", e["id"], e["exit_date"][:7]
            else:
                period = month(data.get("period"))
                if self._rows("hrms_pay_runs", tid, company_id=cid, kind="regular", period=period):
                    raise ValueError(f"The payroll of {period} has already been prepared")
                waiting = self.db.fetchone("SELECT period FROM hrms_pay_runs WHERE tenant_id = ? AND company_id = ? AND kind = 'regular' AND status = 'draft' AND period < ?", (tid, cid, period))
                if waiting:
                    raise ValueError(f"Approve the payroll of {waiting['period']} first")
                if self.db.fetchone("SELECT id FROM hrms_pay_runs WHERE tenant_id = ? AND company_id = ? AND kind = 'regular' AND period > ?", (tid, cid, period)):
                    raise ValueError("A later month has already been prepared")
            if period > self.today(tid, cid).isoformat()[:7]:
                raise ValueError("This month has not started yet")
            run_id, now = new_id("run"), utc_now_iso()
            self._insert("hrms_pay_runs", {"id": run_id, "tenant_id": tid, "company_id": cid, "run_no": self.numbering.next_number(tid, cid, "SALARY"), "period": period, "kind": kind, "employee_id": employee_id,
                                           "prepared_by": actor, "created_at": now, "updated_at": now})
            self._calculate(tid, cid, run_id)
            self._log(tid, actor, "pay_run.prepared", "hrms_pay_run", run_id, {"period": period, "kind": kind})
        return self.get_run(tid, cid, run_id)

    def recalculate_run(self, tid: str, cid: str, run_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            run = self._get("hrms_pay_runs", tid, run_id, "Pay run", cid)
            if run["status"] != "draft":
                raise ValueError("An approved payroll cannot be worked out again")
            self._calculate(tid, cid, run_id)
            self._update("hrms_pay_runs", tid, run_id, {"prepared_by": actor})
        return self.get_run(tid, cid, run_id)

    def _calculate(self, tid: str, cid: str, run_id: str) -> None:
        run = self._get("hrms_pay_runs", tid, run_id, "Pay run")
        self.db.execute("DELETE FROM hrms_payslips WHERE tenant_id = ? AND run_id = ?", (tid, run_id))
        rules, settings = self.list_rules(tid, cid), self.get_settings(tid, cid)
        start, end = (d.isoformat() for d in month_range(run["period"]))
        final = run["kind"] == "settlement"
        settling = {r["employee_id"] for r in self._rows("hrms_pay_runs", tid, company_id=cid, kind="settlement", period=run["period"])}
        skipped, sums = [], {k: ZERO for k in ("gross", "deductions", "reimbursements", "net", "pf_employee", "pension", "employer_pf", "insurance", "admin", "esi_employee", "esi_employer", "pt", "tds", "loans", "other")}
        slips = []
        for e in self._rows("hrms_employees", tid, "employee_no", company_id=cid):
            if final and e["id"] != run["employee_id"]:
                continue
            if not final and (e["id"] in settling or e["joined_on"] > end or (e["exit_date"] and e["exit_date"] < start)):
                continue
            try:
                slip = self._slip(tid, cid, e, run["period"], rules, settings, final)
            except ValueError as exc:
                if final:
                    raise
                skipped.append({"employee_id": e["id"], "full_name": e["full_name"], "reason": str(exc)})
                continue
            slips.append(slip)
            d = slip["data"]
            for key, amount in (("gross", slip["gross"]), ("deductions", slip["deductions"]), ("reimbursements", slip["reimbursements"]), ("net", slip["net"]), ("pf_employee", d["pf"]["employee"] + d["pf"]["voluntary"]),
                                ("pension", d["pf"]["pension"]), ("employer_pf", d["pf"]["employer_pf"]), ("insurance", d["pf"]["insurance"]), ("admin", d["pf"]["admin"]), ("esi_employee", d["esi"]["employee"]),
                                ("esi_employer", d["esi"]["employer"]), ("pt", d["pt"]), ("tds", d["tds"]), ("loans", sum((x["amount"] for x in d["loans"]), ZERO)), ("other", d["other_deductions"])):
                sums[key] += amount
            self._insert("hrms_payslips", {"id": new_id("slip"), "tenant_id": tid, "company_id": cid, "run_id": run_id, "employee_id": e["id"], "period": run["period"], "gross": slip["gross"],
                                           "deductions": slip["deductions"], "reimbursements": slip["reimbursements"], "net": slip["net"], "data_json": d})
        # Insurance and administration charges are paid on the total, in whole rupees.
        sums["insurance"], sums["admin"] = statutory.rupees(sums["insurance"]), statutory.rupees(sums["admin"])
        if sums["pf_employee"] and not final:
            sums["admin"] = max(sums["admin"], to_decimal(self._rule(rules, "pf", end)["admin_minimum"]))
        sums["employer_total"] = sums["pension"] + sums["employer_pf"] + sums["insurance"] + sums["admin"] + sums["esi_employer"]
        self._update("hrms_pay_runs", tid, run_id, {"totals_json": {**sums, "people": len(slips), "skipped": skipped, "with_warnings": sum(1 for s in slips if s["data"]["warnings"])}, "updated_at": utc_now_iso()})

    def approve_run(self, tid: str, cid: str, run_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Lock the payslips and book them in the ledger, in one step."""
        with self.db.transaction(tid):
            run = self._get("hrms_pay_runs", tid, run_id, "Pay run", cid)
            if run["status"] != "draft":
                raise ValueError("This payroll has already been approved")
            if self.get_settings(tid, cid)["second_approver"] and run["prepared_by"] == actor:
                raise PermissionError("Someone other than the person who prepared this payroll has to approve it")
            before = json.loads(run["totals_json"])
            self._calculate(tid, cid, run_id)
            totals = json.loads(self._get("hrms_pay_runs", tid, run_id, "Pay run")["totals_json"])
            if any(to_decimal(before[k]) != to_decimal(totals[k]) for k in ("gross", "deductions", "reimbursements", "employer_total")):
                raise ValueError("Attendance, salaries or claims changed after this payroll was worked out. Work it out again and check it")
            if not totals["people"]:
                raise ValueError("There is nobody to pay in this payroll")
            entries: Dict[Tuple[str, Optional[str]], Decimal] = {}

            def add(account: str, amount: Any, center: Optional[str] = None) -> None:
                entries[(account, center)] = entries.get((account, center), ZERO) + to_decimal(amount)

            for s in self._rows("hrms_payslips", tid, run_id=run_id):
                d = json.loads(s["data_json"])
                add(ACC_SALARY, s["gross"], d["cost_center_id"])
                add(ACC_EMPLOYER, to_decimal(d["pf"]["employer"]) + to_decimal(d["esi"]["employer"]), d["cost_center_id"])
                for c in d["claims"]:
                    add(CLAIM_CATEGORIES[c["category"]], c["amount"], d["cost_center_id"])
                    self._update("hrms_claims", tid, c["id"], {"status": "paid", "slip_id": s["id"]})
                for x in d["loans"]:
                    self._update("hrms_loans", tid, x["id"], {"balance": x["balance_after"], "status": "active" if to_decimal(x["balance_after"]) > 0 else "closed"})
                for input_id in d["inputs"]:
                    self._update("hrms_pay_inputs", tid, input_id, {"slip_id": s["id"]})
                if run["kind"] == "settlement":
                    self._encash(tid, cid, s["employee_id"], run_id)
            add(ACC_EMPLOYER, to_decimal(totals["insurance"]) + to_decimal(totals["admin"]))
            add(ACC_PF, -sum((to_decimal(totals[k]) for k in ("pf_employee", "pension", "employer_pf", "insurance", "admin")), ZERO))
            add(ACC_ESI, -(to_decimal(totals["esi_employee"]) + to_decimal(totals["esi_employer"])))
            for account, key in ((ACC_PT, "pt"), (ACC_TDS, "tds"), (ACC_LOANS, "loans"), (ACC_OTHER, "other"), (ACC_NET, "net")):
                add(account, -to_decimal(totals[key]))
            end = month_range(run["period"])[1].isoformat()
            journal = self._journal(tid, cid, [(a, v, c) for (a, c), v in entries.items()], f"Salaries {self._month_name(run['period'])}, {run['run_no']}", ("hrms_pay_run", run_id), actor,
                                    min(end, self.today(tid, cid).isoformat()))
            self._update("hrms_pay_runs", tid, run_id, {"status": "posted", "journal_id": journal, "approved_by": actor, "updated_at": utc_now_iso()})
            self._log(tid, actor, "pay_run.approved", "hrms_pay_run", run_id, {"period": run["period"], "people": totals["people"]})
        self.events.publish(events_schema.HRMS_PAYROLL_POSTED, {"run_id": run_id, "run_no": run["run_no"], "company_id": cid, "period": run["period"], "people": totals["people"], "journal_id": journal}, tenant_id=tid)
        for s in self._rows("hrms_payslips", tid, run_id=run_id):
            self._notify(tid, self._employee(tid, s["employee_id"])["user_id"], "Your payslip is ready", f"The payslip for {self._month_name(run['period'])} is in My HR.")
        return self.get_run(tid, cid, run_id)

    def _encash(self, tid: str, cid: str, employee_id: str, run_id: str) -> None:
        for b in self.leave_balances(tid, cid, employee_id):
            if b["encashable"] and b["balance"] > 0:
                self._credit(tid, employee_id, b["leave_type_id"], self.today(tid, cid).isoformat(), "encashed", f"{run_id}-{new_id()}", -to_decimal(b["balance"]), "Paid out on leaving")

    def reopen_run(self, tid: str, cid: str, run_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Undo an approval before the money is paid: the ledger entry is reversed and the payslips go back to draft."""
        required(data, reason="Reason")
        with self.db.transaction(tid):
            run = self._get("hrms_pay_runs", tid, run_id, "Pay run", cid)
            if run["status"] != "posted":
                raise ValueError("Only an approved payroll that is not paid yet can be reopened")
            for s in self._rows("hrms_payslips", tid, run_id=run_id):
                later = self.db.fetchone("SELECT id FROM hrms_payslips WHERE tenant_id = ? AND employee_id = ? AND period > ?", (tid, s["employee_id"], run["period"]))
                if later:
                    raise ValueError("A later payroll already builds on this one")
                d = json.loads(s["data_json"])
                for c in d["claims"]:
                    self._update("hrms_claims", tid, c["id"], {"status": "approved", "slip_id": None})
                for x in d["loans"]:
                    loan = self._get("hrms_loans", tid, x["id"], "Loan")
                    self._update("hrms_loans", tid, x["id"], {"balance": to_decimal(loan["balance"]) + to_decimal(x["amount"]), "status": "active"})
                for input_id in d["inputs"]:
                    self._update("hrms_pay_inputs", tid, input_id, {"slip_id": None})
            for r in self.db.fetchall("SELECT * FROM hrms_leave_ledger WHERE tenant_id = ? AND kind = 'encashed' AND period LIKE ?", (tid, f"{run_id}-%")):
                self.db.execute("DELETE FROM hrms_leave_ledger WHERE tenant_id = ? AND id = ?", (tid, r["id"]))
            lines = [{"account_code": x["account_code"], "debit": float(x["credit"]), "credit": float(x["debit"]), "cost_center_id": x["cost_center_id"]} for x in self.finance.get_journal(tid, run["journal_id"])["lines"]]
            self.finance.post_journal_entry(tid, cid, lines, f"Reversal of salaries {self._month_name(run['period'])}, {run['run_no']}", ref_type="hrms_pay_run", ref_id=run_id, actor_id=actor,
                                            entry_date=min(month_range(run["period"])[1].isoformat(), self.today(tid, cid).isoformat()))
            self._update("hrms_pay_runs", tid, run_id, {"status": "draft", "journal_id": None, "approved_by": None, "updated_at": utc_now_iso()})
            self._log(tid, actor, "pay_run.reopened", "hrms_pay_run", run_id, {"reason": text(data["reason"])})
        return self.get_run(tid, cid, run_id)

    def delete_run(self, tid: str, cid: str, run_id: str, actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            run = self._get("hrms_pay_runs", tid, run_id, "Pay run", cid)
            if run["status"] != "draft":
                raise ValueError("Only a draft can be deleted")
            self.db.execute("DELETE FROM hrms_payslips WHERE tenant_id = ? AND run_id = ?", (tid, run_id))
            self.db.execute("DELETE FROM hrms_pay_runs WHERE tenant_id = ? AND id = ?", (tid, run_id))
            self._log(tid, actor, "pay_run.deleted", "hrms_pay_run", run_id, {"period": run["period"]})
        return {"status": "deleted"}

    def pay_run(self, tid: str, cid: str, run_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Record that the salaries have left the bank."""
        paid_on = iso_date(data.get("paid_on") or self.today(tid, cid), "Paid on")
        if paid_on > self.today(tid, cid).isoformat():
            raise ValueError("The payment date is in the future")
        with self.db.transaction(tid):
            run = self._get("hrms_pay_runs", tid, run_id, "Pay run", cid)
            if run["status"] != "posted":
                raise ValueError("Only an approved payroll that is not paid yet can be marked as paid")
            net = to_decimal(json.loads(run["totals_json"])["net"])
            journal = self._journal(tid, cid, [(ACC_NET, net, None), (ACC_BANK, -net, None)], f"Salary payment {self._month_name(run['period'])}, {run['run_no']}", ("hrms_pay_run", run_id), actor, paid_on)
            self._update("hrms_pay_runs", tid, run_id, {"status": "paid", "paid_on": paid_on, "payment_journal_id": journal, "updated_at": utc_now_iso()})
            self._log(tid, actor, "pay_run.paid", "hrms_pay_run", run_id, {"paid_on": paid_on})
        return self.get_run(tid, cid, run_id)

    @staticmethod
    def _month_name(period: str) -> str:
        return f"{MONTH_NAMES[int(period[5:]) - 1]} {period[:4]}"

    def _journal(self, tid: str, cid: str, entries: List[Tuple[str, Decimal, Optional[str]]], description: str, ref: Tuple[str, str], actor: str, on: Optional[str] = None) -> Optional[str]:
        """Post signed amounts, debits positive. Returns None when everything is zero."""
        existing = {a["code"] for a in self.finance.list_accounts(tid, cid)}
        for code, name, kind in ACCOUNTS:
            if code not in existing:
                self.finance.create_account(tid, cid, code, name, kind)
        lines = [{"account_code": code, "debit": float(v) if v > 0 else 0, "credit": float(-v) if v < 0 else 0, "cost_center_id": center} for code, amount, center in entries for v in [round_money(amount)] if v]
        return self.finance.post_journal_entry(tid, cid, lines, description, ref_type=ref[0], ref_id=ref[1], entry_date=on, actor_id=actor)["id"] if lines else None

    # ── Reading runs and payslips ──────────────────────────────────────────
    def _run_view(self, tid: str, run: Dict[str, Any]) -> Dict[str, Any]:
        totals = {k: v if isinstance(v, (int, list)) else float(v) for k, v in json.loads(run["totals_json"]).items()}
        person = self._employee(tid, run["employee_id"])["full_name"] if run["employee_id"] else ""
        return {**{k: v for k, v in run.items() if k != "totals_json"}, "totals": totals, "month_name": self._month_name(run["period"]), "person": person,
                "prepared_by_name": self._user_name(tid, run["prepared_by"]), "approved_by_name": self._user_name(tid, run["approved_by"])}

    def list_runs(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        return [self._run_view(tid, r) for r in self._rows("hrms_pay_runs", tid, "period DESC, created_at DESC", company_id=cid)]

    def get_run(self, tid: str, cid: str, run_id: str) -> Dict[str, Any]:
        run = self._run_view(tid, self._get("hrms_pay_runs", tid, run_id, "Pay run", cid))
        slips = [self._slip_view(s) for s in self._rows("hrms_payslips", tid, run_id=run_id)]
        run["slips"] = sorted(slips, key=lambda s: s["data"]["employee"]["employee_no"])
        return run

    @staticmethod
    def _slip_view(s: Dict[str, Any]) -> Dict[str, Any]:
        numbers = {k: float(s[k]) for k in ("gross", "deductions", "reimbursements", "net")}
        return {"id": s["id"], "run_id": s["run_id"], "employee_id": s["employee_id"], "period": s["period"], "month_name": PayrollMixin._month_name(s["period"]), **numbers, "data": json.loads(s["data_json"])}

    def get_slip(self, tid: str, cid: str, slip_id: str, employee_id: Optional[str] = None) -> Dict[str, Any]:
        """A payslip with the figures for the tax year so far. With employee_id, only that person's approved ones."""
        s = self._get("hrms_payslips", tid, slip_id, "Payslip", cid)
        run = self._get("hrms_pay_runs", tid, s["run_id"], "Pay run")
        if employee_id is not None and (s["employee_id"] != employee_id or run["status"] == "draft"):
            raise KeyError("Payslip not found")
        year = tax_year_of(s["period"])
        others = [x for x in self._paid_slips(tid, s["employee_id"], f"{year}-04", next_month(s["period"])) if x["id"] != s["id"]]
        view = self._slip_view(s)
        so_far = {k: float(sum((to_decimal(x[k]) for x in others), to_decimal(s[k]))) for k in ("gross", "deductions", "net")}
        so_far["tds"] = float(sum((to_decimal(x["data"]["tds"]) for x in others), to_decimal(view["data"]["tds"])))
        if employee_id is not None:
            view["data"].pop("warnings", None)
        return {**view, "status": run["status"], "paid_on": run["paid_on"], **self._letterhead(tid, cid), "year_so_far": so_far,
                "net_in_words": rupees_in_words(s["net"])}

    def list_own_slips(self, tid: str, cid: str, employee_id: str) -> List[Dict[str, Any]]:
        return [{"id": s["id"], "period": s["period"], "month_name": self._month_name(s["period"]), "gross": float(s["gross"]), "deductions": float(s["deductions"]), "net": float(s["net"])}
                for s in reversed(self._paid_slips(tid, employee_id))]

    # ── Files ──────────────────────────────────────────────────────────────
    def run_file(self, tid: str, cid: str, run_id: str, kind: str, actor: str) -> Dict[str, Any]:
        """The bank payment list and the registers for each authority, as CSV text, and the PF return (ECR) as the text EPFO's portal takes."""
        run = self.get_run(tid, cid, run_id)
        rows: List[List[Any]] = []
        left_out: List[str] = []
        if kind == "bank":
            if run["status"] == "draft":
                raise ValueError("Approve the payroll before making the bank file")
            header = ["Beneficiary name", "Account number", "IFSC", "Amount", "Narration"]
            for s in run["slips"]:
                p = s["data"]["employee"]
                if s["net"] and p["account_no"] and p["ifsc"]:
                    rows.append([p["full_name"], p["account_no"], p["ifsc"], f"{s['net']:.2f}", f"SALARY {run['period']} {p['employee_no']}"])
                elif s["net"]:
                    left_out.append(p["full_name"])
        elif kind == "ecr":
            return self._return_file(tid, run, actor)
        elif kind == "pf":
            header = ["UAN", "Name", "Gross wages", "PF wages", "Pension wages", "Insurance wages", "Employee share", "Voluntary share", "Pension share", "Employer PF share", "Unpaid days"]
            rows = [[d["employee"]["uan"], d["employee"]["full_name"], s["gross"], *(d["pf"][k] for k in ("wage", "pension_wage", "insurance_wage", "employee", "voluntary", "pension", "employer_pf")), d["days"]["unpaid"]]
                    for s in run["slips"] for d in [s["data"]] if to_decimal(d["pf"]["wage"])]
            rows = [[f"{to_decimal(v):.2f}" if i in (3, 4, 5) else v for i, v in enumerate(r)] for r in rows]
        elif kind == "esi":
            header = ["ESI number", "Name", "Paid days", "Wages", "Employee share", "Employer share"]
            rows = [[d["employee"]["esi_no"], d["employee"]["full_name"], d["days"]["paid"], f"{to_decimal(d['esi']['wage']):.2f}", d["esi"]["employee"], d["esi"]["employer"]] for s in run["slips"] for d in [s["data"]] if to_decimal(d["esi"]["wage"])]
        elif kind == "pt":
            header = ["State", "Employee number", "Name", "Gross pay", "Professional tax"]
            rows = [[STATES.get(d["employee"]["work_state"], ""), d["employee"]["employee_no"], d["employee"]["full_name"], s["gross"], d["pt"]] for s in run["slips"] for d in [s["data"]] if to_decimal(d["pt"])]
        elif kind == "tds":
            header = ["PAN", "Name", "Regime", "Taxable pay this month", "Tax deducted"]
            rows = [[d["employee"]["pan"], d["employee"]["full_name"], d["tax"]["regime"], d["tax"]["taxable_pay"], d["tds"]] for s in run["slips"] for d in [s["data"]] if to_decimal(d["tds"])]
        elif kind == "register":
            header = ["Employee number", "Name", "Department", "Paid days", "Gross pay", "PF", "ESI", "Professional tax", "TDS", "Other deductions", "Reimbursements", "Net pay"]
            for s in run["slips"]:
                d = s["data"]
                named = [to_decimal(d["pf"]["employee"]) + to_decimal(d["pf"]["voluntary"]), to_decimal(d["esi"]["employee"]), to_decimal(d["pt"]), to_decimal(d["tds"])]
                rows.append([d["employee"]["employee_no"], d["employee"]["full_name"], d["employee"]["department"], d["days"]["paid"], s["gross"], *named, to_decimal(s["deductions"]) - sum(named, ZERO), s["reimbursements"], s["net"]])
        else:
            raise ValueError("Choose bank, pf, ecr, esi, pt, tds or register")
        self._log(tid, actor, f"pay_run.{kind}_file", "hrms_pay_run", run_id, {"rows": len(rows)})
        return {"filename": f"{kind}-{run['period']}-{run['run_no']}.csv", "content": _csv(header, rows), "rows": len(rows), "left_out": left_out}

    def _return_file(self, tid: str, run: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """One line for each member with eleven fields in whole rupees, separated by #~#."""
        lines, left_out = [], []
        for s in run["slips"]:
            d = s["data"]
            pf, e = d["pf"], d["employee"]
            if not to_decimal(pf["wage"]):
                continue
            if not e["uan"]:
                left_out.append(e["full_name"])
                continue
            share = to_decimal(pf["employee"]) + to_decimal(pf["voluntary"])
            amounts = [s["gross"], pf["wage"], pf["pension_wage"], pf["insurance_wage"], share, pf["pension"], to_decimal(pf["employer_pf"])]
            name = " ".join(re.sub(r"[^A-Za-z .]", " ", e["full_name"]).upper().split())
            lines.append("#~#".join([e["uan"], name, *(str(statutory.rupees(to_decimal(a))) for a in amounts), str(int(to_decimal(d["days"]["unpaid"]))), "0"]))
        self._log(tid, actor, "pay_run.ecr_file", "hrms_pay_run", run["id"], {"rows": len(lines)})
        return {"filename": f"ecr-{run['period']}-{run['run_no']}.txt", "content": "\r\n".join(lines), "rows": len(lines), "left_out": left_out}

    def year_statement(self, tid: str, cid: str, employee_id: str, year: int) -> Dict[str, Any]:
        """Pay and tax of a tax year, the figures behind the yearly tax certificate."""
        e = self._employee(tid, employee_id, cid)
        slips = self._paid_slips(tid, employee_id, f"{year}-04", f"{year + 1}-04")
        rows = [{"period": s["period"], "month_name": self._month_name(s["period"]), "gross": float(s["gross"]), "taxable": float(s["data"]["tax"].get("taxable_pay") or 0), "pf": float(to_decimal(s["data"]["pf"]["employee"]) + to_decimal(s["data"]["pf"]["voluntary"])),
                 "pt": float(s["data"]["pt"]), "tds": float(s["data"]["tds"]), "net": float(s["net"])} for s in slips]
        return {"tax_year": year, "full_name": e["full_name"], "months": rows, "totals": {k: round(sum(r[k] for r in rows), 2) for k in ("gross", "taxable", "pf", "pt", "tds", "net")}, "tax": slips[-1]["data"]["tax"] if slips else {}}
