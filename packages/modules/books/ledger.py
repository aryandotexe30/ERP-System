"""Books of account, read straight from the posted journal lines so that every report agrees with the ledger."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

from packages.core.utils import money_float, to_decimal

ZERO = Decimal("0")
CASH_CODES = ("1000", "1010")
LONG_TERM = ("14", "15", "16", "17", "18", "19")
LOANS = ("25", "26", "27", "28", "29")
GST_CODES = ("1300", "2100", "2110", "2120", "2130", "2140")
FLOW_NAMES = {"1100": "Received from customers", "2000": "Paid to suppliers", "2200": "TDS deposited", **{c: "GST paid to the government" for c in GST_CODES}}
PROFIT_BEFORE = ""  # stands for no account of its own
INCOME = ("revenue", "cogs", "expense")

SOURCES = {
    "ar_invoice": "Sales invoice", "ap_bill": "Purchase bill", "payment": "Payment", "expense": "Expense", "delivery": "Goods sent", "grn": "Goods received", "pos": "Counter sale",
    "rma": "Sales return", "tax_payment": "Tax paid", "reverse_charge": "Reverse charge", "deposit": "Cash deposit", "opening": "Opening entry", "regular": "Regular entry", "stock_movement": "Stock change", "depreciation": "Depreciation",
    "fixed_asset": "Asset bought", "asset_sale": "Asset sold", "hrms_pay_run": "Salaries", "hrms_loan": "Staff loan", "mfg_job_card": "Production", "mfg_work_order": "Production", "bank_match": "From the bank statement",
}


def day(value: Any, what: str = "date") -> str:
    try:
        return dt.date.fromisoformat(str(value or "")).isoformat()
    except ValueError:
        raise ValueError(f"Choose the {what}")


def span(start: Any, end: Any) -> Tuple[str, str]:
    first, last = day(start, "first day"), day(end, "last day")
    if last < first:
        raise ValueError("The last day is before the first day")
    return first, last


def year_start(on: str) -> str:
    """The first day of the Indian financial year that holds this date."""
    d = dt.date.fromisoformat(on)
    return f"{d.year - (d.month < 4)}-04-01"


class LedgerReports:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db = services["db"]
        self.finance = services["finance"]

    # ── Reading the ledger ────────────────────────────────────────────────
    def accounts(self, tenant_id: str, company_id: str) -> Dict[str, Dict[str, Any]]:
        return {a["code"]: a for a in self.finance.list_accounts(tenant_id, company_id)}

    def lines(self, tenant_id: str, company_id: str, end: str, start: str = "", code: str = "") -> List[Dict[str, Any]]:
        sql = (
            "SELECT l.id, l.journal_id, l.account_code, l.debit, l.credit, l.description AS line_note, l.cost_center_id, j.journal_no, j.entry_date, j.description, j.ref_type, j.ref_id, j.created_at "
            "FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id "
            "WHERE l.tenant_id = ? AND l.company_id = ? AND j.entry_date <= ?"
        )
        args = [tenant_id, company_id, end]
        if start:
            sql += " AND j.entry_date >= ?"
            args.append(start)
        if code:
            sql += " AND l.account_code = ?"
            args.append(code)
        return self.db.fetchall(sql + " ORDER BY j.entry_date, j.created_at, j.journal_no, l.id", tuple(args))

    def cash_codes(self, tenant_id: str, company_id: str) -> Set[str]:
        """Accounts that hold cash or money in a bank."""
        rows = self.db.fetchall("SELECT gl_account_code FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        return set(CASH_CODES) | {r["gl_account_code"] for r in rows}

    # ── Trial balance ─────────────────────────────────────────────────────
    def trial_balance(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        """Opening balance, movement and closing balance of each account. A balance above zero is a debit."""
        start, end = span(start, end)
        accounts = self.accounts(tenant_id, company_id)
        sums: Dict[str, List[Decimal]] = {}
        first = year_start(start)
        for ln in self.lines(tenant_id, company_id, end):
            if ln["entry_date"] < first and accounts[ln["account_code"]]["account_type"] in INCOME:
                ln["account_code"] = PROFIT_BEFORE  # income and costs start each year at zero
            row = sums.setdefault(ln["account_code"], [ZERO, ZERO, ZERO])
            debit, credit = to_decimal(ln["debit"]), to_decimal(ln["credit"])
            if ln["entry_date"] < start:
                row[0] += debit - credit
            else:
                row[1] += debit
                row[2] += credit
        rows, total = [], [ZERO] * 6
        for code in sorted(sums, key=lambda c: c or "3999"):
            opening, debit, credit = sums[code]
            closing = opening + debit - credit
            if not (opening or debit or credit):
                continue
            parts = (max(opening, ZERO), max(-opening, ZERO), debit, credit, max(closing, ZERO), max(-closing, ZERO))
            total = [t + p for t, p in zip(total, parts)]
            rows.append({
                "code": code, "name": accounts[code]["name"] if code else "Profit of earlier years", "type": accounts[code]["account_type"] if code else "equity",
                "opening": money_float(opening), "debit": money_float(debit), "credit": money_float(credit), "closing": money_float(closing),
            })
        names = ("opening_debit", "opening_credit", "debit", "credit", "closing_debit", "closing_credit")
        return {
            "start": start, "end": end, "accounts": rows, "totals": {n: money_float(t) for n, t in zip(names, total)},
            "balanced": total[0] == total[1] and total[2] == total[3] and total[4] == total[5],
        }

    # ── Balance sheet ─────────────────────────────────────────────────────
    def balance_sheet(self, tenant_id: str, company_id: str, on: str) -> Dict[str, Any]:
        """What the business owns and owes on a day. Profit of earlier years is carried forward by itself, so no closing entry is needed."""
        on = day(on)
        accounts = self.accounts(tenant_id, company_id)
        first = year_start(on)
        balances: Dict[str, Decimal] = {}
        earlier = this_year = ZERO
        for ln in self.lines(tenant_id, company_id, on):
            change = to_decimal(ln["debit"]) - to_decimal(ln["credit"])
            if accounts[ln["account_code"]]["account_type"] in INCOME:
                if ln["entry_date"] < first:
                    earlier -= change
                else:
                    this_year -= change
            else:
                balances[ln["account_code"]] = balances.get(ln["account_code"], ZERO) + change

        groups: Dict[str, List[Dict[str, Any]]] = {"fixed": [], "current": [], "loans": [], "payable": [], "capital": []}
        totals = {g: ZERO for g in groups}
        for code, value in sorted(balances.items()):
            kind = accounts[code]["account_type"]
            if kind == "asset":
                group = "fixed" if code.startswith(LONG_TERM) else "current"
            elif kind == "liability":
                group, value = ("loans" if code.startswith(LOANS) else "payable"), -value
            else:
                group, value = "capital", -value
            if value:
                groups[group].append({"code": code, "name": accounts[code]["name"], "amount": money_float(value)})
                totals[group] += value
        for name, value in (("Profit of earlier years", earlier), ("Profit of this year so far", this_year)):
            if value:
                groups["capital"].append({"code": "", "name": name if value > 0 else name.replace("Profit", "Loss"), "amount": money_float(value)})
                totals["capital"] += value
        assets, others = totals["fixed"] + totals["current"], totals["loans"] + totals["payable"] + totals["capital"]
        return {
            "on": on, "year_start": first, "groups": groups, "totals": {g: money_float(t) for g, t in totals.items()},
            "assets": money_float(assets), "liabilities_and_capital": money_float(others), "profit_this_year": money_float(this_year), "balanced": assets == others,
        }

    # ── Cash flow ─────────────────────────────────────────────────────────
    def cash_flow(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        """Where money came from and went. Each entry that moves cash is put under the accounts on its other side, so the flows add up to the change in cash exactly."""
        start, end = span(start, end)
        accounts, cash = self.accounts(tenant_id, company_id), self.cash_codes(tenant_id, company_id)
        opening = ZERO
        entries: Dict[str, List[Dict[str, Any]]] = {}
        moved: Set[str] = set()
        for ln in self.lines(tenant_id, company_id, end):
            is_cash = ln["account_code"] in cash
            if ln["entry_date"] < start:
                if is_cash:
                    opening += to_decimal(ln["debit"]) - to_decimal(ln["credit"])
                continue
            entries.setdefault(ln["journal_id"], []).append(ln)
            if is_cash:
                moved.add(ln["journal_id"])
        flows: Dict[Tuple[str, str], Decimal] = {}
        for jid in moved:
            for ln in entries[jid]:
                code = ln["account_code"]
                if code in cash:
                    continue
                kind = accounts[code]["account_type"]
                part = "investing" if kind == "asset" and code.startswith(LONG_TERM) else "financing" if kind == "equity" or (kind == "liability" and code.startswith(LOANS)) else "operating"
                key = (part, FLOW_NAMES.get(code, accounts[code]["name"]))
                flows[key] = flows.get(key, ZERO) + to_decimal(ln["credit"]) - to_decimal(ln["debit"])
        parts: Dict[str, Dict[str, Any]] = {}
        net = ZERO
        for part in ("operating", "investing", "financing"):
            rows = sorted(((name, amount) for (p, name), amount in flows.items() if p == part and amount), key=lambda r: -r[1])
            total = sum((a for _, a in rows), ZERO)
            net += total
            parts[part] = {"rows": [{"name": n, "amount": money_float(a)} for n, a in rows], "total": money_float(total)}
        closing = sum((to_decimal(ln["debit"]) - to_decimal(ln["credit"]) for ln in self.lines(tenant_id, company_id, end) if ln["account_code"] in cash), ZERO)
        return {"start": start, "end": end, "opening": money_float(opening), "closing": money_float(closing), "net": money_float(net), "parts": parts, "agrees": opening + net == closing}

    # ── Ledgers and the day book ──────────────────────────────────────────
    def account_ledger(self, tenant_id: str, company_id: str, code: str, start: str, end: str) -> Dict[str, Any]:
        """Every entry in one account with its running balance. A balance above zero is a debit."""
        start, end = span(start, end)
        account = self.accounts(tenant_id, company_id).get(code)
        if not account:
            raise KeyError("Account not found")
        opening = balance = ZERO
        rows = []
        since = year_start(start) if account["account_type"] in INCOME else ""
        for ln in self.lines(tenant_id, company_id, end, since, code):
            debit, credit = to_decimal(ln["debit"]), to_decimal(ln["credit"])
            balance += debit - credit
            if ln["entry_date"] < start:
                opening = balance
                continue
            rows.append({**self._entry(ln), "debit": money_float(debit), "credit": money_float(credit), "balance": money_float(balance)})
        return {"account": {"code": code, "name": account["name"], "type": account["account_type"]}, "start": start, "end": end, "opening": money_float(opening), "closing": money_float(balance), "entries": rows}

    @staticmethod
    def _entry(ln: Dict[str, Any]) -> Dict[str, Any]:
        kind = ln["ref_type"] or ""
        doc = {"ar_invoice": "invoice", "payment": "receipt"}.get(kind, "")
        return {"journal_id": ln["journal_id"], "no": ln["journal_no"], "date": ln["entry_date"], "what": ln["description"], "source": SOURCES.get(kind, kind.split("_", 1)[-1].replace("_", " ").capitalize() or "Entry by hand"), "doc": doc, "doc_id": ln["ref_id"] if doc else ""}

    def day_book(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        start, end = span(start, end)
        accounts = self.accounts(tenant_id, company_id)
        entries: Dict[str, Dict[str, Any]] = {}
        debit = credit = ZERO
        for ln in self.lines(tenant_id, company_id, end, start):
            row = entries.setdefault(ln["journal_id"], {**self._entry(ln), "amount": ZERO, "debits": [], "credits": []})
            dr, cr = to_decimal(ln["debit"]), to_decimal(ln["credit"])
            debit, credit = debit + dr, credit + cr
            row["amount"] += dr
            row["debits" if dr else "credits"].append(accounts[ln["account_code"]]["name"])
        rows = [{**r, "amount": money_float(r["amount"]), "debits": sorted(set(r["debits"])), "credits": sorted(set(r["credits"]))} for r in entries.values()]
        return {"start": start, "end": end, "entries": rows, "debit": money_float(debit), "credit": money_float(credit)}

    def journal(self, tenant_id: str, company_id: str, journal_id: str) -> Dict[str, Any]:
        j = self.finance.get_journal(tenant_id, journal_id)
        if j["company_id"] != company_id:
            raise KeyError("Entry not found")
        return j

    def balance(self, tenant_id: str, company_id: str, code: str, on: Optional[str] = None) -> Decimal:
        return sum((to_decimal(ln["debit"]) - to_decimal(ln["credit"]) for ln in self.lines(tenant_id, company_id, on or "9999-12-31", code=code)), ZERO)
