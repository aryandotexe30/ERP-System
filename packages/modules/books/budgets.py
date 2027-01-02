"""Budgets for a financial year against the ledger, and income and costs by cost centre."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import money_float, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import INCOME, day, span

ZERO = Decimal("0")


class BudgetService:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.audit = services["db"], services["finance"], services["books"], services["audit"]

    def centres(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT id, code, name FROM fin_cost_centers WHERE tenant_id = ? AND company_id = ? ORDER BY code", (tenant_id, company_id))

    def add_centre(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        name = str(data.get("name") or "").strip()
        code = str(data.get("code") or name).strip().upper()[:20]
        if not name:
            raise ValueError("Give the cost centre a name")
        if any(c["code"] == code for c in self.centres(tenant_id, company_id)):
            raise ValueError(f"{code} is in use already")
        made = self.finance.create_cost_center(tenant_id, company_id, code, name)
        self.audit.log(tenant_id, actor_id, "books.cost_centre_added", "fin_cost_center", made["id"], new_values={"code": code})
        return {"id": made["id"]}

    def check_centre(self, tenant_id: str, company_id: str, centre_id: Any) -> Any:
        """The id when it belongs to this company, or None when none was chosen."""
        if not centre_id:
            return None
        if not any(c["id"] == centre_id for c in self.centres(tenant_id, company_id)):
            raise ValueError("Choose a cost centre from the list")
        return centre_id

    # ── Budgets ───────────────────────────────────────────────────────────
    def save(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Set the budget of one account for a financial year, for the whole business or one cost centre. Zero takes it away."""
        year, code = str(data.get("year") or ""), str(data.get("account_code") or "")
        day(f"{year}-04-01", "year")
        account = self.books.accounts(tenant_id, company_id).get(code)
        if not account or account["account_type"] not in INCOME:
            raise ValueError("Choose an income or cost account")
        centre = self.check_centre(tenant_id, company_id, data.get("cost_center_id")) or ""
        amount = round_money(data.get("amount") or 0)
        if amount < 0:
            raise ValueError("The budget can't be below zero")
        with self.db.transaction(tenant_id):
            self.db.execute("DELETE FROM books_budgets WHERE tenant_id = ? AND company_id = ? AND year = ? AND account_code = ? AND cost_center_id = ?", (tenant_id, company_id, year, code, centre))
            if amount:
                self.db.execute(
                    "INSERT INTO books_budgets (tenant_id, company_id, year, account_code, cost_center_id, amount, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (tenant_id, company_id, year, code, centre, str(amount), actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.budget_saved", "books_budget", f"{year}/{code}/{centre}", new_values={"amount": str(amount)})
        return self.compare(tenant_id, company_id, year)

    def compare(self, tenant_id: str, company_id: str, year: str) -> Dict[str, Any]:
        """Each budget against the ledger up to today, or up to the end of a year that is over. The plan so far is the share of the year's days that have passed."""
        first = dt.date.fromisoformat(day(f"{year}-04-01", "year"))
        last = dt.date(first.year + 1, 3, 31)
        on = min(max(dt.date.fromisoformat(today_iso()), first), last)
        accounts = self.books.accounts(tenant_id, company_id)
        names = {c["id"]: c["name"] for c in self.centres(tenant_id, company_id)}
        actual: Dict[Any, Decimal] = {}
        for ln in self.books.lines(tenant_id, company_id, on.isoformat(), first.isoformat()):
            change = to_decimal(ln["debit"]) - to_decimal(ln["credit"])
            for centre in {"", ln["cost_center_id"] or ""}:
                actual[ln["account_code"], centre] = actual.get((ln["account_code"], centre), ZERO) + change
        rows = []
        for b in self.db.fetchall("SELECT * FROM books_budgets WHERE tenant_id = ? AND company_id = ? AND year = ? ORDER BY account_code, cost_center_id", (tenant_id, company_id, year)):
            account, budget = accounts[b["account_code"]], to_decimal(b["amount"])
            income = account["account_type"] == "revenue"
            real = actual.get((b["account_code"], b["cost_center_id"]), ZERO) * (-1 if income else 1)
            plan = round_money(budget * ((on - first).days + 1) / ((last - first).days + 1))
            state = ("good" if real >= plan else "behind") if income else "over" if real > budget else "fast" if real > plan else "good"
            rows.append({
                "code": b["account_code"], "name": account["name"], "income": income, "centre_id": b["cost_center_id"], "centre": names.get(b["cost_center_id"], ""), "budget": money_float(budget), "plan": money_float(plan), "actual": money_float(real),
                "left": money_float(budget - real), "used": round(float(real / budget * 100), 1), "state": state,
            })
        return {"year": year, "start": first.isoformat(), "end": last.isoformat(), "on": on.isoformat(), "rows": rows, "centres": self.centres(tenant_id, company_id)}

    # ── Cost centres ──────────────────────────────────────────────────────
    def by_centre(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        """Income and costs of each cost centre. What carries no cost centre has its own row, so the rows always add up to the profit."""
        start, end = span(start, end)
        accounts = self.books.accounts(tenant_id, company_id)
        names = {c["id"]: c["name"] for c in self.centres(tenant_id, company_id)}
        rows: Dict[str, List[Decimal]] = {}
        for ln in self.books.lines(tenant_id, company_id, end, start):
            kind = accounts[ln["account_code"]]["account_type"]
            if kind in INCOME:
                row = rows.setdefault(ln["cost_center_id"] if ln["cost_center_id"] in names else "", [ZERO, ZERO])
                change = to_decimal(ln["credit"]) - to_decimal(ln["debit"])
                row[0 if kind == "revenue" else 1] += change if kind == "revenue" else -change
        out = [{"name": names.get(c, "No cost centre"), "id": c, "income": money_float(i), "costs": money_float(x), "result": money_float(i - x)} for c, (i, x) in sorted(rows.items(), key=lambda kv: (not kv[0], names.get(kv[0], "")))]
        income, costs = (sum((r[n] for r in rows.values()), ZERO) for n in (0, 1))
        return {"start": start, "end": end, "rows": out, "income": money_float(income), "costs": money_float(costs), "result": money_float(income - costs)}
