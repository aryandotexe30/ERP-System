"""Quick expenses, opening balances, and checking and locking the books."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import money_float, new_id, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import day, span

ZERO = Decimal("0")
KEPT_BY_DOCUMENTS = ("1100", "1200", "1210", "2000", "2010")  # these follow invoices, bills and stock, line by line


class ClosingService:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.audit, self.services = services["db"], services["finance"], services["books"], services["audit"], services

    # ── Quick expenses ────────────────────────────────────────────────────
    def expenses(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        """Everything charged to a cost account in the period, however it was entered."""
        start, end = span(start, end)
        accounts = self.books.accounts(tenant_id, company_id)
        kinds: Dict[str, Decimal] = {}
        rows = []
        for ln in self.books.lines(tenant_id, company_id, end, start):
            account = accounts[ln["account_code"]]
            if account["account_type"] != "expense":
                continue
            amount = to_decimal(ln["debit"]) - to_decimal(ln["credit"])
            kinds[account["name"]] = kinds.get(account["name"], ZERO) + amount
            rows.append({"journal_id": ln["journal_id"], "no": ln["journal_no"], "date": ln["entry_date"], "kind": account["name"], "what": ln["description"], "amount": money_float(amount)})
        return {"start": start, "end": end, "rows": rows[::-1], "kinds": [{"name": n, "amount": money_float(a)} for n, a in sorted(kinds.items(), key=lambda kv: -kv[1])], "total": money_float(sum(kinds.values(), ZERO))}

    def add_expense(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        account = self.books.accounts(tenant_id, company_id).get(str(data.get("account_code") or ""))
        if not account or account["account_type"] != "expense":
            raise ValueError("Choose the kind of expense")
        amount, note = round_money(data.get("amount") or 0), str(data.get("note") or "").strip()
        if amount <= 0:
            raise ValueError("Enter an amount above zero")
        if not note:
            raise ValueError("Say what it was for")
        centre = self.services["budgets"].check_centre(tenant_id, company_id, data.get("cost_center_id"))
        paid_from = self.finance.money_account(tenant_id, company_id, "", str(data.get("paid_from") or "1000"))
        return self.finance.post_journal_entry(
            tenant_id, company_id, [{"account_code": account["code"], "debit": float(amount), "credit": 0, "cost_center_id": centre}, {"account_code": paid_from, "debit": 0, "credit": float(amount)}],
            note, ref_type="expense", entry_date=day(data.get("date") or today_iso()), actor_id=actor_id)

    # ── Opening balances ──────────────────────────────────────────────────
    def save_opening(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Balances from the earlier books. What is left between the two sides is the owner's capital."""
        accounts = self.books.accounts(tenant_id, company_id)
        lines, gap = [], ZERO
        for row in data.get("lines") or []:
            code = str(row.get("account_code") or "")
            debit, credit = round_money(row.get("debit") or 0), round_money(row.get("credit") or 0)
            if not (debit or credit):
                continue
            if code not in accounts:
                raise ValueError("Choose an account on each line")
            if code in KEPT_BY_DOCUMENTS:
                raise ValueError(f"{accounts[code]['name']}: bring in stock, unpaid invoices and unpaid bills under Reports, Bring in data")
            if min(debit, credit) < 0 or (debit and credit):
                raise ValueError(f"{accounts[code]['name']}: enter either a debit or a credit")
            lines.append({"account_code": code, "debit": float(debit), "credit": float(credit)})
            gap += debit - credit
        if not lines:
            raise ValueError("Enter at least one balance")
        if gap:
            lines.append({"account_code": "3000", "debit": float(max(-gap, ZERO)), "credit": float(max(gap, ZERO))})
        return self.finance.post_journal_entry(tenant_id, company_id, lines, "Opening balances from the earlier books", ref_type="opening", entry_date=day(data.get("date"), "day before you start"), actor_id=actor_id)

    # ── Checks ────────────────────────────────────────────────────────────
    def checks(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Each total in the ledger against the records behind it."""
        k = (tenant_id, company_id)
        total = lambda sql: sum((to_decimal(r["amount"]) for r in self.db.fetchall(sql, k)), ZERO)
        entries = self.services["reports"]._entries
        out = []

        def add(name: str, ledger: Decimal, records: Decimal, help_text: str) -> None:
            ledger, records = round_money(ledger), round_money(records)
            out.append({"name": name, "ledger": money_float(ledger), "records": money_float(records), "ok": ledger == records, "help": help_text})

        add("Debits and credits", total("SELECT debit AS amount FROM fin_journal_lines WHERE tenant_id = ? AND company_id = ?"), total("SELECT credit AS amount FROM fin_journal_lines WHERE tenant_id = ? AND company_id = ?"), "Every entry has two equal sides")
        add("What customers owe", self.books.balance(*k, "1100"), sum((e["amount"] for e in entries(*k, "customer")), ZERO), "The ledger against the customers' statements")
        add("What you owe suppliers", -self.books.balance(*k, "2000"), sum((e["amount"] for e in entries(*k, "vendor")), ZERO), "The ledger against the suppliers' statements")
        add("Value of stock", self.books.balance(*k, "1200"), total("SELECT total_value AS amount FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ?"), "The ledger against the stock records")
        kept = self.db.fetchall("SELECT purchase_cost, accumulated_depreciation FROM fin_fixed_assets WHERE tenant_id = ? AND company_id = ? AND status = 'active'", k)
        add("Machines and other assets", self.books.balance(*k, "1400"), sum((to_decimal(a["purchase_cost"]) for a in kept), ZERO), "The ledger against the list of assets, at cost")
        add("Depreciation so far", -self.books.balance(*k, "1410"), sum((to_decimal(a["accumulated_depreciation"]) for a in kept), ZERO), "The ledger against the list of assets")
        return out

    # ── Locking ───────────────────────────────────────────────────────────
    def status(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT MAX(lock_until_date) AS d FROM fin_period_locks WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id)) or {}
        history = [
            {"at": h["created_at"], "what": "Locked" if h["action"] == "finance.period_locked" else "Opened again", **{k: v for k, v in json.loads(h["new_values_json"] or "{}").items() if k in ("lock_until_date", "reason")}}
            for h in self.db.fetchall("SELECT action, created_at, new_values_json FROM core_audit_logs WHERE tenant_id = ? AND action IN ('finance.period_locked', 'books.reopened') ORDER BY seq DESC LIMIT 20", (tenant_id,))]
        return {"locked_until": row.get("d") or "", "checks": self.checks(tenant_id, company_id), "waiting": self.waiting(tenant_id, company_id), "history": history}

    def waiting(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        lines = self.db.fetchone("SELECT COUNT(*) AS n FROM books_bank_lines WHERE tenant_id = ? AND company_id = ? AND journal_line_id IS NULL", (tenant_id, company_id)) or {}
        gone = round_money(-self.books.balance(tenant_id, company_id, "2010"))
        return [{"name": "Bank lines not matched yet", "count": int(lines.get("n") or 0), "amount": None}, {"name": "Goods received with no bill entered yet", "count": int(bool(gone)), "amount": money_float(gone)}]

    def lock(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        until = day(data.get("until"), "last day to lock")
        if until >= today_iso():
            raise ValueError("Lock up to a day that has passed")
        now = self.status(tenant_id, company_id)
        if now["locked_until"] and until <= now["locked_until"]:
            raise ValueError("That period is locked already")
        if not now["checks"][0]["ok"]:
            raise ValueError("Debits and credits differ. Find the reason before you lock the books")
        self.finance.lock_period(tenant_id, company_id, until, str(data.get("note") or ""), actor_id=actor_id)
        return self.status(tenant_id, company_id)

    def reopen(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Open the books again after a day, or in full when no day is given. The reason is kept."""
        until, reason = str(data.get("until") or ""), str(data.get("reason") or "").strip()
        if not reason:
            raise ValueError("Say why the books are opened again")
        before = self.status(tenant_id, company_id)["locked_until"]
        if not before:
            raise ValueError("The books are not locked")
        if until and day(until) >= before:
            raise ValueError("Choose a day before the present lock")
        with self.db.transaction(tenant_id):
            self.db.execute("DELETE FROM fin_period_locks WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
            if until:
                self.db.execute("INSERT INTO fin_period_locks (id, tenant_id, company_id, lock_until_date, reason, locked_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (new_id("plock"), tenant_id, company_id, until, reason, actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.reopened", "fin_period_lock", company_id, old_values={"lock_until_date": before}, new_values={"lock_until_date": until, "reason": reason})
        return self.status(tenant_id, company_id)

    def year(self, tenant_id: str, company_id: str, first: str) -> Dict[str, Any]:
        """A financial year in short: its profit, and what goes on into the next year. Nothing is posted: the balance sheet carries profit forward by itself."""
        begins = day(f"{str(first)[:4]}-04-01", "year")
        last = f"{int(begins[:4]) + 1}-03-31"
        sheet = self.books.balance_sheet(tenant_id, company_id, last)
        return {"start": begins, "end": last, "profit": sheet["profit_this_year"], "assets": sheet["assets"], "balanced": sheet["balanced"], "over": last < today_iso()}
