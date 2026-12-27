"""Bank statements brought in from a file and matched, one to one, with the entries in the books."""
from __future__ import annotations

import datetime as dt
import hashlib
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import money_float, new_id, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import day
from packages.modules.reports.importer import day as read_day
from packages.modules.reports.importer import read_rows

ZERO = Decimal("0")
EARLIER, LATER = 10, 5  # days a book entry may come before or after the bank's own date
HEADINGS = {
    "date": ("date", "txndate", "transactiondate", "trandate", "postdate", "postingdate"),
    "value_date": ("valuedate", "valuedt"),
    "description": ("description", "narration", "particulars", "transactionremarks", "remarks", "details", "transactiondetails"),
    "reference": ("reference", "refno", "chqrefno", "chequeno", "chqno", "refnochequeno", "chequenumber", "utr", "refnochqno", "instrumentid", "transactionid", "referenceno"),
    "out": ("withdrawal", "withdrawalamt", "withdrawalamount", "withdrawalamountinr", "withdrawals", "debit", "debitamount", "dr", "paidout", "withdrawaldr"),
    "in": ("deposit", "depositamt", "depositamount", "depositamountinr", "deposits", "credit", "creditamount", "cr", "paidin", "depositcr"),
    "amount": ("amount", "transactionamount", "amountinr"),
    "sign": ("drcr", "crdr", "type", "transactiontype"),
    "balance": ("balance", "closingbalance", "runningbalance", "balanceinr", "availablebalance", "balanceamt"),
}


def _amount(text: str) -> Decimal:
    raw = re.sub(r"[₹,\s]|INR|Rs\.?", "", text or "", flags=re.I)
    sign = -1 if re.search(r"dr\.?$", raw, re.I) or (raw.startswith("(") and raw.endswith(")")) else 1
    raw = re.sub(r"(cr|dr)\.?$|[()]", "", raw, flags=re.I)
    if raw in ("", "-", "--"):
        return ZERO
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"'{text}' is not an amount")
    if not value.is_finite():
        raise ValueError(f"'{text}' is not an amount")
    return round_money(sign * value)


def _day(text: str) -> str:
    text = text.strip()
    return read_day(text if re.fullmatch(r"\d{1,2} [A-Za-z]{3} \d{4}", text) else text.split(" ")[0])


def read_statement(name: str, content: str) -> List[Dict[str, Any]]:
    """The transactions in a statement downloaded from a bank, in the order of the file. The lines above and below the table are passed over."""
    columns: Dict[str, int] = {}
    out: List[Dict[str, Any]] = []
    for number, row in enumerate(read_rows(name, content), 1):
        if not columns:
            found: Dict[str, int] = {}
            for i, cell in enumerate(row):
                key = re.sub(r"[^a-z]", "", cell.lower())
                for field, names in HEADINGS.items():
                    if key in names and field not in found:
                        found[field] = i
            found.setdefault("date", found.get("value_date", -1))
            if found["date"] >= 0 and ("amount" in found or ("in" in found and "out" in found)):
                columns = found
            continue
        cell = lambda field: row[columns[field]].strip() if columns.get(field, 99999) < len(row) else ""
        try:
            on = _day(cell("date"))
        except ValueError:
            if not cell("date") and out and cell("description") and not (cell("in") or cell("out") or cell("amount")):
                out[-1]["description"] += " " + cell("description")  # a long narration that runs on to the next line
            continue
        try:
            if "amount" in columns and not ("in" in columns and "out" in columns):
                amount = _amount(cell("amount"))
                if "sign" in columns and amount > 0 and cell("sign").lower().startswith(("d", "w")):
                    amount = -amount
            else:
                amount = abs(_amount(cell("in"))) - abs(_amount(cell("out")))
            balance = str(_amount(cell("balance"))) if cell("balance") else ""
        except ValueError as exc:
            raise ValueError(f"Row {number}: {exc}")
        if amount:
            out.append({"date": on, "description": cell("description"), "reference": cell("reference"), "amount": amount, "balance": balance})
    if not columns:
        raise ValueError("Couldn't find the table in this file. It needs a heading row with the date, and either an amount or both withdrawals and deposits")
    if not out:
        raise ValueError("There are no transactions in this file")
    if out[0]["date"] > out[-1]["date"] or (out[0]["date"] == out[-1]["date"] and _breaks(out) > _breaks(out[::-1])):
        out.reverse()  # some banks put the newest first
    return out


def _breaks(rows: List[Dict[str, Any]]) -> int:
    """How often the running balance does not follow from the row before."""
    return sum(1 for a, b in zip(rows, rows[1:]) if a["balance"] and b["balance"] and to_decimal(a["balance"]) + b["amount"] != to_decimal(b["balance"]))


class BankService:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db = services["db"]
        self.finance = services["finance"]
        self.books = services["books"]
        self.audit = services["audit"]

    # ── Bank accounts ─────────────────────────────────────────────────────
    def accounts(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        out = []
        for a in self.db.fetchall("SELECT * FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ? ORDER BY created_at, id", (tenant_id, company_id)):
            waiting = self.db.fetchone("SELECT COUNT(*) AS n, MAX(line_date) AS last FROM books_bank_lines WHERE tenant_id = ? AND bank_account_id = ? AND journal_line_id IS NULL", (tenant_id, a["id"])) or {}
            last = self.db.fetchone("SELECT MAX(line_date) AS last FROM books_bank_lines WHERE tenant_id = ? AND bank_account_id = ?", (tenant_id, a["id"])) or {}
            out.append({
                "id": a["id"], "name": a["name"], "bank": a["bank_name"], "account_no": a["account_no"], "ifsc": a["ifsc_swift"], "code": a["gl_account_code"],
                "balance": money_float(self.books.balance(tenant_id, company_id, a["gl_account_code"])), "to_match": int(waiting.get("n") or 0), "last": last.get("last") or "",
            })
        return out

    def add_account(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """The first bank uses the ledger's own bank account. Each further bank gets a ledger account of its own."""
        name, number = str(data.get("name") or "").strip(), re.sub(r"\s", "", str(data.get("account_no") or ""))
        if not name or not number:
            raise ValueError("Enter a name and the account number")
        with self.db.transaction(tenant_id):
            taken = {a["code"] for a in self.accounts(tenant_id, company_id)}
            if any(a["account_no"] == number for a in self.accounts(tenant_id, company_id)):
                raise ValueError("This account number is already here")
            code = "1010"
            if code in taken:
                known = self.books.accounts(tenant_id, company_id)
                code = next((str(c) for c in range(1011, 1100) if str(c) not in known), "")
                if not code:
                    raise ValueError("There is no room for another bank account")
                self.finance.create_account(tenant_id, company_id, code, f"Bank: {name}", "asset", "1010")
            row = self.finance.create_bank_account(tenant_id, company_id, name, number, str(data.get("bank_name") or ""), str(data.get("ifsc") or "").upper(), code)
            self.audit.log(tenant_id, actor_id, "books.bank_added", "fin_bank_account", row["id"], new_values={"name": name, "ledger": code})
        return row

    def _account(self, tenant_id: str, company_id: str, bank_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, bank_id))
        if not row:
            raise KeyError("Bank account not found")
        return row

    # ── Bringing in a statement ───────────────────────────────────────────
    def import_statement(self, tenant_id: str, company_id: str, bank_id: str, name: str, content: str, actor_id: str) -> Dict[str, Any]:
        self._account(tenant_id, company_id, bank_id)
        rows = read_statement(name, content)
        seen: Dict[str, int] = {}
        added = 0
        with self.db.transaction(tenant_id):
            top = self.db.fetchone("SELECT MAX(position) AS p FROM books_bank_lines WHERE tenant_id = ? AND bank_account_id = ?", (tenant_id, bank_id)) or {}
            position = int(top.get("p") or 0)
            for r in rows:
                key = "|".join((r["date"], str(r["amount"]), r["reference"], re.sub(r"\s+", " ", r["description"]).lower(), r["balance"]))
                seen[key] = seen.get(key, 0) + 1
                mark = hashlib.sha256(f"{key}|{seen[key]}".encode()).hexdigest()
                if self.db.fetchone("SELECT id FROM books_bank_lines WHERE tenant_id = ? AND bank_account_id = ? AND fingerprint = ?", (tenant_id, bank_id, mark)):
                    continue
                position += 1
                added += 1
                self.db.execute(
                    "INSERT INTO books_bank_lines (id, tenant_id, company_id, bank_account_id, line_date, description, reference, amount, balance_after, fingerprint, position, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id("bline"), tenant_id, company_id, bank_id, r["date"], r["description"][:500], r["reference"][:100], str(r["amount"]), r["balance"], mark, position, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.statement_imported", "fin_bank_account", bank_id, new_values={"file": name, "added": added})
            matched = self.auto_match(tenant_id, company_id, bank_id)
        return {"read": len(rows), "added": added, "already_here": len(rows) - added, "matched": matched, "gaps": _breaks(rows)}

    # ── Matching ──────────────────────────────────────────────────────────
    def _lines(self, tenant_id: str, bank_id: str, on: str = "9999-12-31") -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM books_bank_lines WHERE tenant_id = ? AND bank_account_id = ? AND line_date <= ? ORDER BY line_date, position", (tenant_id, bank_id, on))

    def _book_lines(self, tenant_id: str, company_id: str, code: str, end: str = "9999-12-31") -> List[Dict[str, Any]]:
        return [{**ln, "amount": to_decimal(ln["debit"]) - to_decimal(ln["credit"])} for ln in self.books.lines(tenant_id, company_id, end, code=code)]

    @staticmethod
    def _near(line: Dict[str, Any], entry: Dict[str, Any]) -> bool:
        gap = (dt.date.fromisoformat(line["line_date"]) - dt.date.fromisoformat(entry["entry_date"])).days
        return -LATER <= gap <= EARLIER

    @staticmethod
    def _same_reference(line: Dict[str, Any], entry: Dict[str, Any]) -> bool:
        numbers = lambda text: {n.lstrip("0") for n in re.findall(r"\d{6,}", text)}
        return bool(numbers(f"{line['description']} {line['reference']}") & numbers(str(entry["description"])))

    def auto_match(self, tenant_id: str, company_id: str, bank_id: str) -> int:
        """Match only what can't be mistaken: the same amount and reference, or the same amount near the same date with nothing else it could be."""
        account = self._account(tenant_id, company_id, bank_id)
        lines = [ln for ln in self._lines(tenant_id, bank_id) if not ln["journal_line_id"]]
        used = self._used(tenant_id)
        entries = [e for e in self._book_lines(tenant_id, company_id, account["gl_account_code"]) if e["id"] not in used]
        done = 0
        for by, fits in (("reference", lambda ln, e: self._near(ln, e) and self._same_reference(ln, e)), ("amount", self._near)):
            by_amount: Dict[Decimal, List[Dict[str, Any]]] = {}
            for e in entries:
                by_amount.setdefault(e["amount"], []).append(e)
            choices = {ln["id"]: [e["id"] for e in by_amount.get(to_decimal(ln["amount"]), []) if fits(ln, e)] for ln in lines}
            wanted: Dict[str, int] = {}
            for ids in choices.values():
                for i in ids:
                    wanted[i] = wanted.get(i, 0) + 1
            taken = {}
            for line_id, ids in choices.items():
                if len(ids) == 1 and wanted[ids[0]] == 1:
                    self._link(tenant_id, line_id, ids[0], by)
                    taken[line_id] = ids[0]
            done += len(taken)
            lines = [ln for ln in lines if ln["id"] not in taken]
            entries = [e for e in entries if e["id"] not in taken.values()]
        return done

    def match_again(self, tenant_id: str, company_id: str, bank_id: str) -> int:
        with self.db.transaction(tenant_id):
            return self.auto_match(tenant_id, company_id, bank_id)

    def _used(self, tenant_id: str) -> set:
        return {r["journal_line_id"] for r in self.db.fetchall("SELECT journal_line_id FROM books_bank_lines WHERE tenant_id = ? AND journal_line_id IS NOT NULL", (tenant_id,))}

    def _link(self, tenant_id: str, line_id: str, entry_id: Optional[str], by: str) -> None:
        self.db.execute("UPDATE books_bank_lines SET journal_line_id = ?, matched_by = ? WHERE tenant_id = ? AND id = ?", (entry_id, by, tenant_id, line_id))

    def _line(self, tenant_id: str, company_id: str, line_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        row = self.db.fetchone("SELECT * FROM books_bank_lines WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, line_id))
        if not row:
            raise KeyError("Bank line not found")
        return row, self._account(tenant_id, company_id, row["bank_account_id"])

    def choices(self, tenant_id: str, company_id: str, line_id: str) -> List[Dict[str, Any]]:
        """Entries in the books of the same amount that no bank line has taken, nearest date first."""
        line, account = self._line(tenant_id, company_id, line_id)
        used, on = self._used(tenant_id), dt.date.fromisoformat(line["line_date"])
        found = [e for e in self._book_lines(tenant_id, company_id, account["gl_account_code"]) if e["amount"] == to_decimal(line["amount"]) and e["id"] not in used]
        found.sort(key=lambda e: abs((dt.date.fromisoformat(e["entry_date"]) - on).days))
        return [{"id": e["id"], "no": e["journal_no"], "date": e["entry_date"], "what": e["description"]} for e in found[:20]]

    def match(self, tenant_id: str, company_id: str, line_id: str, entry_id: str, actor_id: str) -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            line, account = self._line(tenant_id, company_id, line_id)
            if line["journal_line_id"]:
                raise ValueError("This line is matched already")
            entry = next((e for e in self._book_lines(tenant_id, company_id, account["gl_account_code"]) if e["id"] == entry_id), None)
            if not entry or entry["amount"] != to_decimal(line["amount"]):
                raise ValueError("Choose an entry of this bank account with the same amount")
            if entry_id in self._used(tenant_id):
                raise ValueError("That entry is matched to another bank line")
            self._link(tenant_id, line_id, entry_id, "hand")
            self.audit.log(tenant_id, actor_id, "books.bank_matched", "books_bank_line", line_id, new_values={"entry": entry["journal_no"]})
        return {"id": line_id, "entry": entry["journal_no"]}

    def unmatch(self, tenant_id: str, company_id: str, line_id: str, actor_id: str) -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            self._line(tenant_id, company_id, line_id)
            self._link(tenant_id, line_id, None, "")
            self.audit.log(tenant_id, actor_id, "books.bank_unmatched", "books_bank_line", line_id)
        return {"id": line_id}

    def record(self, tenant_id: str, company_id: str, line_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Put a bank line that is missing from the books into them, and match it."""
        with self.db.transaction(tenant_id):
            line, account = self._line(tenant_id, company_id, line_id)
            if line["journal_line_id"]:
                raise ValueError("This line is matched already")
            amount, code = to_decimal(line["amount"]), account["gl_account_code"]
            note = str(data.get("note") or line["description"] or "From the bank statement").strip()[:200]
            target = str(data.get("against") or "")
            if target:
                inbound = amount > 0
                doc = self.finance.get_ar_invoice(tenant_id, target) if inbound else self.finance.get_ap_bill(tenant_id, target)
                if doc["company_id"] != company_id:
                    raise KeyError("Document not found")
                pay = self.finance.record_payment(
                    tenant_id, company_id, "inbound" if inbound else "outbound", "customer" if inbound else "vendor", doc["customer_id"] if inbound else doc["vendor_id"], float(abs(amount)),
                    payment_date=line["line_date"], reference=(line["reference"] or note)[:80], bank_account_code=code, actor_id=actor_id, **{"invoice_id" if inbound else "bill_id": target})
                journal_id = pay["journal_id"]
            else:
                other = str(data.get("account_code") or "")
                known = self.books.accounts(tenant_id, company_id).get(other)
                if not known or other == code:
                    raise ValueError("Choose what this was for")
                if other in ("1100", "2000", "1200", "1300", "2110", "2120", "2130"):
                    raise ValueError(f"{known['name']} is kept from invoices and bills. Match this to an invoice or bill, or record it under Accounts")
                value = float(abs(amount))
                sides = [{"account_code": code, "debit": value if amount > 0 else 0, "credit": 0 if amount > 0 else value}, {"account_code": other, "debit": 0 if amount > 0 else value, "credit": value if amount > 0 else 0}]
                journal_id = self.finance.post_journal_entry(tenant_id, company_id, sides, note, ref_type="bank_match", ref_id=line_id, entry_date=line["line_date"], actor_id=actor_id)["id"]
            entry = next(e for e in self._book_lines(tenant_id, company_id, code) if e["journal_id"] == journal_id)
            self._link(tenant_id, line_id, entry["id"], "recorded")
        return {"id": line_id, "entry": entry["journal_no"]}

    # ── Reconciliation statement ──────────────────────────────────────────
    def reconciliation(self, tenant_id: str, company_id: str, bank_id: str, on: str = "") -> Dict[str, Any]:
        """Why the balance in the books and the balance at the bank differ on a day."""
        on = day(on or today_iso())
        account = self._account(tenant_id, company_id, bank_id)
        code = account["gl_account_code"]
        lines = self._lines(tenant_id, bank_id, on)
        entries = {e["id"]: e for e in self._book_lines(tenant_id, company_id, code)}
        book = sum((e["amount"] for e in entries.values() if e["entry_date"] <= on), ZERO)
        out = {"account": {"id": account["id"], "name": account["name"], "code": code}, "on": on, "book": money_float(book), "bank": None, "agrees": None, "started": "", "opening_gap": 0.0, "not_at_bank": [], "not_in_books": [], "matched": []}
        if not lines:
            return out
        first = lines[0]
        start = first["line_date"]
        pairs = {ln["journal_line_id"]: ln for ln in lines if ln["journal_line_id"] and entries[ln["journal_line_id"]]["entry_date"] <= on}
        missing = [ln for ln in lines if ln["journal_line_id"] not in pairs]
        waiting = [e for e in entries.values() if start <= e["entry_date"] <= on and e["id"] not in pairs]
        before = sum((e["amount"] for e in entries.values() if e["entry_date"] < start and e["id"] not in pairs), ZERO)
        gap = to_decimal(first["balance_after"]) - to_decimal(first["amount"]) - before if first["balance_after"] else ZERO
        # Entries from before the first statement that the bank has since shown were still on their way at the start.
        expected = book - sum((e["amount"] for e in waiting), ZERO) + sum((to_decimal(ln["amount"]) for ln in missing), ZERO) + gap
        last = lines[-1]["balance_after"]
        out.update({
            "started": start, "opening_gap": money_float(gap), "expected": money_float(expected), "bank": money_float(last) if last else None, "bank_date": lines[-1]["line_date"], "agrees": expected == to_decimal(last) if last else None,
            "not_at_bank": [{"id": e["id"], "journal_id": e["journal_id"], "no": e["journal_no"], "date": e["entry_date"], "what": e["description"], "amount": money_float(e["amount"])} for e in waiting],
            "not_in_books": [self._shown(ln) for ln in missing],
            "matched": [{**self._shown(ln), "no": entries[ln["journal_line_id"]]["journal_no"], "what": entries[ln["journal_line_id"]]["description"], "by": ln["matched_by"]} for ln in reversed(lines) if ln["journal_line_id"] in pairs],
        })
        return out

    @staticmethod
    def _shown(ln: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": ln["id"], "date": ln["line_date"], "description": ln["description"], "reference": ln["reference"], "amount": money_float(ln["amount"])}
