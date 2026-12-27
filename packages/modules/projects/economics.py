from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from packages.modules.projects.common import CATEGORIES, HUNDRED, ZERO, day, present, round_money, rupees, to_decimal, today_iso
from packages.modules.projects.costs import CostsMixin

NEAR_BUDGET = Decimal("85")
BUDGET_FOR = {"labour": "team hours", "material": "materials", "expense": "expenses", "subcontract": "contractors"}
SPENT_ON = {"labour": "Team hours are", "material": "Materials are", "expense": "Expenses are", "subcontract": "Contractors are"}


def _group(rows: Iterable[Dict[str, Any]], key: str = "project_id") -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r[key], []).append(r)
    return out


class EconomicsMixin(CostsMixin):
    """What each project earns, costs and still has to invoice, worked out live from its records."""

    def _records(self, tid: str, cid: str, projects: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Everything the figures need, read once for all the projects asked for."""
        one = {"project_id": projects[0]["id"]} if len(projects) == 1 else {}
        people = {p["id"]: p for p in self._rows("proj_people", tid, company_id=cid)}
        return {
            "people": people, "names": {i: p["name"] for i, p in people.items()},
            "time": _group(self._rows("proj_time", tid, "work_date, created_at", company_id=cid, **one)),
            "costs": _group(self._rows("proj_costs", tid, "cost_date, created_at", company_id=cid, **one)),
            "billings": _group(self._rows("proj_billings", tid, "created_at", company_id=cid, **one)),
            "budgets": _group(self._rows("proj_budgets", tid, **one)), "tasks": _group(self._rows("proj_tasks", tid, "seq", **one)),
            "links": _group(self._rows("proj_task_links", tid, **one)), "allocations": _group(self._rows("proj_allocations", tid, company_id=cid, **one)),
            "invoices": {i["id"]: i for i in self.finance.list_ar_invoices(tid, cid)},
        }

    @staticmethod
    def _bill_rate(entry: Dict[str, Any], people: Dict[str, Dict[str, Any]], allocations: List[Dict[str, Any]]) -> Decimal:
        """The rate on the invoice, else the rate agreed for this project, else the person's usual rate."""
        if entry["bill_rate"]:
            return to_decimal(entry["bill_rate"])
        agreed = next((a["bill_rate"] for a in allocations if a["person_id"] == entry["person_id"] and a["bill_rate"]), None)
        return to_decimal(agreed if agreed else people.get(entry["person_id"], {}).get("bill_rate"))

    def _figures(self, tid: str, cid: str, project: Dict[str, Any], rec: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Return the project's money figures and its plan."""
        pid, method = project["id"], project["billing_method"]
        people, allocations = rec["people"], rec["allocations"].get(pid, [])
        time = rec["time"].get(pid, [])
        costs = [c for c in rec["costs"].get(pid, []) if c["status"] == "posted"]
        billings = [b for b in rec["billings"].get(pid, []) if b["status"] == "issued"]
        hours: Dict[str, Decimal] = {}
        for e in time:
            if e["task_id"] and e["status"] in ("submitted", "approved"):
                hours[e["task_id"]] = hours.get(e["task_id"], ZERO) + to_decimal(e["hours"])
        plan = self._build_plan(project, rec["tasks"].get(pid, []), rec["links"].get(pid, []), hours, rec["names"])

        approved = [e for e in time if e["status"] == "approved"]
        cost_rate = lambda e: to_decimal(e["cost_rate"] or people.get(e["person_id"], {}).get("cost_rate"))  # noqa: E731
        spent = dict.fromkeys(CATEGORIES, ZERO)
        spent["labour"] = sum((to_decimal(e["hours"]) * cost_rate(e) for e in approved), ZERO)
        for c in costs:
            spent[c["category"]] += to_decimal(c["amount"])
        spent["expense"] += sum((to_decimal(c["amount"]) for c in self._claims(tid, cid, pid)), ZERO)
        cost = sum(spent.values(), ZERO)

        # Charged as used: hours on time-based projects, and any cost marked as payable by the customer.
        time_value = lambda e: to_decimal(e["hours"]) * self._bill_rate(e, people, allocations)  # noqa: E731
        cost_value = lambda c: (to_decimal(c["qty"]) - to_decimal(c["returned_qty"])) * to_decimal(c["bill_rate"])  # noqa: E731
        open_extras = sum((cost_value(c) for c in costs if c["is_billable"] and not c["billing_id"]), ZERO)
        if method == "time_materials":
            open_extras += sum((time_value(e) for e in approved if e["is_billable"] and not e["billing_id"]), ZERO)
        billed_contract = sum((to_decimal(b["contract_amount"]) for b in billings), ZERO)
        billed_extras = sum((to_decimal(b["extras_amount"]) for b in billings), ZERO)
        billed = billed_contract + billed_extras
        price = to_decimal(project["contract_value"])
        progress = HUNDRED if project["status"] == "completed" else to_decimal(plan["progress_pct"])
        if method in ("fixed", "milestone"):
            # Without a plan there is no measure of progress, so only what is invoiced counts as earned.
            earned_contract = price * progress / HUNDRED if plan["tasks"] or project["status"] == "completed" else billed_contract
        else:
            earned_contract = billed_contract
        unbilled = max(earned_contract - billed_contract, ZERO) + open_extras
        advance = max(billed_contract - earned_contract, ZERO)
        earned = earned_contract + billed_extras + open_extras

        forecast_cost, forecast_income = self._forecast(project, plan, rec, approved, spent, earned, billed_extras + open_extras)
        budgets = {b["category"]: to_decimal(b["amount"]) for b in rec["budgets"].get(pid, [])}
        invoices = [rec["invoices"][b["invoice_id"]] for b in billings if b["invoice_id"] in rec["invoices"]]
        ready = [t for t in plan["tasks"] if t["kind"] == "milestone" and t["status"] == "done" and not t["billing_id"] and t["bill_amount"] > 0] if method == "milestone" else []
        figures = {
            "price": price, "earned": earned, "billed": billed, "billed_contract": billed_contract, "unbilled": unbilled, "advance": advance, "cost": cost, "margin": earned - cost,
            "received": sum((to_decimal(i["paid_amount"]) for i in invoices), ZERO), "owed": sum((to_decimal(i["grand_total"]) - to_decimal(i["paid_amount"]) for i in invoices), ZERO),
            "ready_to_invoice": sum((to_decimal(t["bill_amount"]) for t in ready), ZERO) + open_extras,
            "forecast_cost": forecast_cost, "forecast_income": forecast_income, "forecast_margin": forecast_income - forecast_cost,
            "budget": sum(budgets.values(), ZERO),
        }
        out = {k: float(round_money(v)) for k, v in figures.items()}
        out["margin_pct"] = self._pct(figures["margin"], earned)
        out["forecast_margin_pct"] = self._pct(figures["forecast_margin"], forecast_income)
        out["budgets"] = [{"category": c, "budget": float(budgets.get(c, ZERO)), "spent": float(round_money(spent[c])), "used_pct": self._pct(spent[c], budgets.get(c, ZERO))} for c in CATEGORIES]
        out["hours_approved"] = float(sum((to_decimal(e["hours"]) for e in approved), ZERO))
        out["hours_billable"] = float(sum((to_decimal(e["hours"]) for e in approved if e["is_billable"]), ZERO))
        out["hours_waiting"] = float(sum((to_decimal(e["hours"]) for e in time if e["status"] == "submitted"), ZERO))
        # Hours nobody has priced would quietly count as free.
        out["unpriced_people"] = sorted({people[e["person_id"]]["name"] for e in approved if cost_rate(e) <= 0})
        out["overdue_invoices"] = sum(1 for i in invoices if i["due_date"] < today_iso() and to_decimal(i["grand_total"]) > to_decimal(i["paid_amount"]))
        return out, plan

    @staticmethod
    def _pct(part: Decimal, whole: Decimal) -> Optional[float]:
        return round(float(part * HUNDRED / whole), 1) if whole > 0 else None

    def _forecast(self, project: Dict[str, Any], plan: Dict[str, Any], rec: Dict[str, Any], approved: List[Dict[str, Any]], spent: Dict[str, Decimal],
                  earned: Decimal, extras: Decimal) -> Tuple[Decimal, Decimal]:
        """Cost and income at the end: what is spent, plus the work left at each person's rate, plus budgets not used yet."""
        budgets = {b["category"]: to_decimal(b["amount"]) for b in rec["budgets"].get(project["id"], [])}
        finished = project["status"] in ("completed", "cancelled")
        people, allocations = rec["people"], rec["allocations"].get(project["id"], [])
        worked = sum((to_decimal(e["hours"]) for e in approved), ZERO)
        usual_cost = spent["labour"] / worked if worked else self._average([p["cost_rate"] for p in people.values()])
        labour_left = income_left = ZERO
        estimated = False
        for t in plan["tasks"]:
            if t["is_summary"] or t["est_hours"] <= 0:
                continue
            estimated = True
            left = to_decimal(t["est_hours"]) * (HUNDRED - to_decimal(t["progress_pct"])) / HUNDRED
            person = people.get(t["assignee_id"] or "", {})
            labour_left += left * (to_decimal(person.get("cost_rate")) or usual_cost)
            if t["is_billable"]:
                rate = self._bill_rate({"bill_rate": None, "person_id": t["assignee_id"]}, people, allocations)
                income_left += left * (rate or self._average([p["bill_rate"] for p in people.values()]))
        cost = ZERO
        for category in CATEGORIES:
            if finished:
                cost += spent[category]
            elif category == "labour" and estimated:
                cost += spent[category] + labour_left
            else:
                cost += max(spent[category], budgets.get(category, ZERO))
                if category != "labour":  # by the hour, the customer also pays for the costs still to come
                    income_left += self._with_markup(project, max(budgets.get(category, ZERO) - spent[category], ZERO))
        if project["billing_method"] in ("fixed", "milestone"):
            return cost, to_decimal(project["contract_value"]) + extras
        return cost, earned + (ZERO if finished or project["billing_method"] == "non_billable" else income_left)

    @staticmethod
    def _average(rates: List[Any]) -> Decimal:
        known = [to_decimal(r) for r in rates if to_decimal(r) > 0]
        return sum(known, ZERO) / len(known) if known else ZERO

    def _alerts(self, project: Dict[str, Any], money: Dict[str, Any], plan: Dict[str, Any]) -> List[Dict[str, str]]:
        """What the owner should act on, most urgent first. `kind` money is hidden from people who may not see costs."""
        if project["status"] in ("completed", "cancelled"):
            return [{"kind": "money", "level": "warn", "text": f"{rupees(money['unbilled'])} finished but not invoiced"}] if money["unbilled"] >= 1 and project["status"] == "completed" else []
        out = []
        add = lambda kind, level, text: out.append({"kind": kind, "level": level, "text": text})  # noqa: E731
        plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"  # noqa: E731
        if money["forecast_cost"] > 0 and money["forecast_margin"] < 0 and project["billing_method"] != "non_billable":
            add("money", "danger", f"Heading for a loss of {rupees(money['forecast_margin'])}")
        if project["end_date"] and project["end_date"] < today_iso():
            add("plan", "danger", f"{plural((day(today_iso()) - day(project['end_date'])).days, 'day')} past its end date")
        elif project["end_date"] and plan["end_date"] and plan["end_date"] > project["end_date"]:
            add("plan", "warn", f"The plan runs {plural((day(plan['end_date']) - day(project['end_date'])).days, 'day')} past the end date")
        if plan["tasks_overdue"]:
            add("plan", "danger", f"{plural(plan['tasks_overdue'], 'task')} late")
        for b in money["budgets"]:
            if b["budget"] and b["spent"] > b["budget"]:
                add("money", "danger", f"{SPENT_ON[b['category']]} {rupees(b['spent'] - b['budget'])} over budget")
            elif b["budget"] and b["used_pct"] >= NEAR_BUDGET and plan["progress_pct"] < NEAR_BUDGET:
                add("money", "warn", f"{b['used_pct']:.0f}% of the {BUDGET_FOR[b['category']]} budget is used")
        if money["overdue_invoices"]:
            add("money", "danger", f"{plural(money['overdue_invoices'], 'invoice')} not paid on time")
        if money["ready_to_invoice"] >= 1:
            add("money", "info", f"{rupees(money['ready_to_invoice'])} ready to invoice")
        if money["hours_waiting"]:
            add("plan", "info", f"{money['hours_waiting']:g} hours wait for approval")
        if money["unpriced_people"]:
            add("money", "warn", f"No hourly cost set for {', '.join(money['unpriced_people'])}, so profit looks too high")
        return out

    # ── Lists and details ──────────────────────────────────────────────────
    def list_projects(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        projects = self._rows("proj_projects", tid, "created_at DESC, project_no DESC", company_id=cid)
        if not projects:
            return []
        rec = self._records(tid, cid, projects)
        out = []
        for p in projects:
            money, plan = self._figures(tid, cid, p, rec)
            out.append({**present(p), "manager_name": rec["names"].get(p["manager_id"], ""), "money": money, "alerts": self._alerts(p, money, plan),
                        **{k: plan[k] for k in ("progress_pct", "tasks_total", "tasks_done", "tasks_overdue")}, "plan_end": plan["end_date"]})
        return out

    def get_project(self, tid: str, cid: str, project_id: str) -> Dict[str, Any]:
        project = self._project(tid, cid, project_id)
        rec = self._records(tid, cid, [project])
        money, plan = self._figures(tid, cid, project, rec)
        return {**present(project), "manager_name": rec["names"].get(project["manager_id"], ""), "money": money, "alerts": self._alerts(project, money, plan), "plan": plan,
                "team": self._team(rec, project_id)}

    def _team(self, rec: Dict[str, Any], project_id: str) -> List[Dict[str, Any]]:
        return [{**present(a), "person_name": rec["names"].get(a["person_id"], "")} for a in rec["allocations"].get(project_id, [])]

    def summary(self, tid: str, cid: str) -> Dict[str, Any]:
        """The figures at the top of the projects list, and what other screens may want to show."""
        projects = self.list_projects(tid, cid)
        live = [p for p in projects if p["status"] in ("planned", "active", "on_hold")]
        total = lambda key, rows: round(sum(p["money"][key] for p in rows), 2)  # noqa: E731
        return {
            "projects": projects, "active": sum(p["status"] == "active" for p in projects), "late": sum(any(a["kind"] == "plan" and a["level"] == "danger" for a in p["alerts"]) for p in live),
            "hours_waiting": total("hours_waiting", projects),
            "money": {"ready_to_invoice": total("ready_to_invoice", projects), "unbilled": total("unbilled", projects), "advance": total("advance", projects), "owed": total("owed", projects),
                      "order_value": round(sum(p["contract_value"] for p in live), 2), "forecast_margin": total("forecast_margin", live), "at_loss": sum(p["money"]["forecast_margin"] < 0 for p in live if p["billing_method"] != "non_billable")},
        }
