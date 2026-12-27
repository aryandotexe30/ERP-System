"""Entries that come back every month, quarter or year, such as rent, a loan instalment or an insurance share.

Nothing runs in the background. What has fallen due is listed, and the user enters or skips it. Each due date can be used once.
"""
from __future__ import annotations

import calendar
import datetime as dt
from typing import Any, Dict, List

from packages.core.utils import money_float, new_id, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.closing import KEPT_BY_DOCUMENTS
from packages.modules.books.ledger import day

EVERY = {1: "Every month", 3: "Every 3 months", 6: "Every 6 months", 12: "Every year"}


def due_dates(first: str, every: int, last: str) -> List[str]:
    """All due dates up to a day. They are counted from the first one, so the 31st goes to 28 February and back to 31 March."""
    start = dt.date.fromisoformat(first)
    out: List[str] = []
    while True:
        months = start.month - 1 + len(out) * every
        year, month = start.year + months // 12, months % 12 + 1
        on = dt.date(year, month, min(start.day, calendar.monthrange(year, month)[1])).isoformat()
        if on > last:
            return out
        out.append(on)


class RegularEntries:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.audit, self.budgets = services["db"], services["finance"], services["books"], services["audit"], services["budgets"]

    def list(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        names = {code: a["name"] for code, a in self.books.accounts(tenant_id, company_id).items()}
        done: Dict[str, set] = {}
        for r in self.db.fetchall("SELECT regular_id, due_on FROM books_regular_runs WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id)):
            done.setdefault(r["regular_id"], set()).add(r["due_on"])
        today = today_iso()
        rows, due = [], []
        for r in self.db.fetchall("SELECT * FROM books_regular WHERE tenant_id = ? AND company_id = ? AND active = 1 ORDER BY name, id", (tenant_id, company_id)):
            last = min(today, r["ends_on"]) if r["ends_on"] else today
            open_dates = [d for d in due_dates(r["first_on"], r["every_months"], last) if d not in done.get(r["id"], set())]
            # The next one after today falls within the coming period, so looking one period ahead always finds it
            ahead = (dt.date.fromisoformat(max(today, r["first_on"])) + dt.timedelta(days=370)).isoformat()
            coming = next((d for d in due_dates(r["first_on"], r["every_months"], ahead) if d > today), "")
            row = {
                "id": r["id"], "name": r["name"], "debit": names[r["debit_code"]], "credit": names[r["credit_code"]], "amount": money_float(r["amount"]), "every": EVERY[r["every_months"]],
                "next": "" if r["ends_on"] and coming > r["ends_on"] else coming, "ends_on": r["ends_on"] or "", "due": len(open_dates),
            }
            rows.append(row)
            due += [{**row, "on": d} for d in open_dates]
        return {"entries": rows, "due": sorted(due, key=lambda d: (d["on"], d["name"]))}

    def add(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        accounts = self.books.accounts(tenant_id, company_id)
        name, debit, credit = str(data.get("name") or "").strip(), str(data.get("debit_code") or ""), str(data.get("credit_code") or "")
        amount, first, every = round_money(data.get("amount") or 0), day(data.get("first_on"), "first day"), int(to_decimal(data.get("every") or 0))
        ends_on = day(data["ends_on"], "last day") if data.get("ends_on") else None
        if not name:
            raise ValueError("Give it a name")
        if debit not in accounts or credit not in accounts or debit == credit:
            raise ValueError("Choose two different accounts")
        for code in (debit, credit):
            if code in KEPT_BY_DOCUMENTS:
                raise ValueError(f"{accounts[code]['name']} is kept from invoices, bills and stock. Choose another account")
        if amount <= 0:
            raise ValueError("Enter an amount above zero")
        if every not in EVERY:
            raise ValueError("Choose how often it comes back")
        if ends_on and ends_on < first:
            raise ValueError("The last day is before the first day")
        if len(due_dates(first, every, today_iso())) > 60:
            raise ValueError("The first day is too far back")
        centre = self.budgets.check_centre(tenant_id, company_id, data.get("cost_center_id"))
        rid = new_id("reg")
        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO books_regular (id, tenant_id, company_id, name, debit_code, credit_code, amount, every_months, first_on, ends_on, cost_center_id, active, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (rid, tenant_id, company_id, name, debit, credit, str(amount), every, first, ends_on, centre, actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.regular_added", "books_regular", rid, new_values={"name": name, "amount": str(amount)})
        return self.list(tenant_id, company_id)

    def _rule(self, tenant_id: str, company_id: str, rule_id: str) -> Dict[str, Any]:
        self.db.lock_row("books_regular", tenant_id, rule_id)
        rule = self.db.fetchone("SELECT * FROM books_regular WHERE tenant_id = ? AND company_id = ? AND id = ? AND active = 1", (tenant_id, company_id, rule_id))
        if not rule:
            raise KeyError("Regular entry not found")
        return rule

    def enter(self, tenant_id: str, company_id: str, rule_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Enter or skip one due date. The amount can differ this once."""
        on = day(data.get("on"), "due date")
        with self.db.transaction(tenant_id):
            rule = self._rule(tenant_id, company_id, rule_id)
            if self.db.fetchone("SELECT due_on FROM books_regular_runs WHERE tenant_id = ? AND regular_id = ? AND due_on = ?", (tenant_id, rule_id, on)):
                raise ValueError("This one is done already")
            if on > today_iso() or on not in due_dates(rule["first_on"], rule["every_months"], rule["ends_on"] or on):
                raise ValueError("It is not due on that day")
            journal = None
            if not data.get("skip"):
                amount = round_money(data.get("amount") or rule["amount"])
                if amount <= 0:
                    raise ValueError("Enter an amount above zero")
                journal = self.finance.post_journal_entry(
                    tenant_id, company_id, [{"account_code": rule["debit_code"], "debit": str(amount), "credit": 0, "cost_center_id": rule["cost_center_id"]}, {"account_code": rule["credit_code"], "debit": 0, "credit": str(amount)}],
                    rule["name"], ref_type="regular", ref_id=rule_id, entry_date=on, actor_id=actor_id)["id"]
            self.db.execute("INSERT INTO books_regular_runs (id, tenant_id, company_id, regular_id, due_on, journal_id) VALUES (?, ?, ?, ?, ?, ?)", (new_id("rrun"), tenant_id, company_id, rule_id, on, journal))
        return self.list(tenant_id, company_id)

    def enter_all(self, tenant_id: str, company_id: str, actor_id: str) -> Dict[str, Any]:
        """Enter everything that is due, all or nothing."""
        with self.db.transaction(tenant_id):
            due = self.list(tenant_id, company_id)["due"]
            for d in due:
                self.enter(tenant_id, company_id, d["id"], {"on": d["on"]}, actor_id)
        return {"entered": len(due), **self.list(tenant_id, company_id)}

    def stop(self, tenant_id: str, company_id: str, rule_id: str, actor_id: str) -> Dict[str, Any]:
        """End a regular entry. What was entered stays in the books."""
        with self.db.transaction(tenant_id):
            rule = self._rule(tenant_id, company_id, rule_id)
            self.db.execute("UPDATE books_regular SET active = 0 WHERE tenant_id = ? AND id = ?", (tenant_id, rule_id))
            self.audit.log(tenant_id, actor_id, "books.regular_stopped", "books_regular", rule_id, new_values={"name": rule["name"]})
        return self.list(tenant_id, company_id)
