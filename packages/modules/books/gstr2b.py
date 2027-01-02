"""Checking the purchase bills in the books against GSTR-2B, the government's list of what suppliers reported.

The user downloads the file from the GST portal, as JSON or Excel, and adds it here. `match` is a plain calculation on two lists. It is worked out
afresh from the bills and the files each time, so nothing can go stale when a bill or a file changes.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Set, Tuple

from packages.core.utils import money_float, new_id, round_money, to_decimal, utc_now_iso
from packages.modules.books.gst import HEADS, month
from packages.modules.books.ledger import year_start
from packages.modules.reports.importer import MAX_BYTES, read_sheets
from packages.modules.reports.importer import day as read_day

ZERO = Decimal("0")
CLOSE = Decimal("1")  # rupees that the value and each tax may differ by, because each side rounds in its own way
NEAR = 31  # days between two dates when only the amounts can tell that two documents are the same
AMOUNTS = ("taxable",) + HEADS
COLUMNS = {
    "gstin": r"gstin of (the )?supplier", "supplier": r"trade/?\s*legal name|trade name", "no": r"(invoice|note) number", "type": r"note type", "date": r"(invoice|note) date", "taxable": r"taxable value",
    "igst": r"integrated tax", "cgst": r"central tax", "sgst": r"state/?\s*ut tax", "reverse": r"reverse charge", "available": r"itc availability", "reason": r"reason",
}
NEEDED = ("gstin", "no", "date", "taxable", "igst", "cgst", "sgst")
REASONS = {"P": "The supplier's state and place of supply are the same, but yours is another", "C": "The supplier reported it after the last date for this credit"}


# ── Reading the file ──────────────────────────────────────────────────────
def read_2b(name: str, content: str) -> Dict[str, Any]:
    """The invoices and notes in a GSTR-2B file, with the GSTIN and month it is for where the file says so."""
    try:
        raw = base64.b64decode(content, validate=True)
    except ValueError:
        raise ValueError("The file did not arrive whole. Choose it again")
    if not raw:
        raise ValueError("The file is empty")
    if len(raw) > MAX_BYTES:
        raise ValueError("The file is over 5 MB")
    if raw[:2] == b"PK":
        out = _from_excel(read_sheets(raw))
    else:
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            raise ValueError("Choose the GSTR-2B file from the GST portal, as JSON or Excel. If it came as a ZIP file, open that first")
        out = _from_json(data)
    if not out["docs"] and not out["not_read"]:
        raise ValueError("There are no invoices in this file")
    return out


def _decimal(value: Any) -> Decimal:
    text = re.sub(r"[₹,\s]", "", str(value if value is not None else ""))
    if text in ("", "-"):
        return ZERO
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"'{value}' is not an amount")
    if not number.is_finite():
        raise ValueError(f"'{value}' is not an amount")
    return round_money(number)


def _document(gstin: Any, supplier: Any, kind: str, no: Any, on: Any, amounts: List[Any], available: bool, reason: Any, reverse: bool) -> Dict[str, Any]:
    number = str(no or "").strip()
    try:
        return {
            "gstin": str(gstin or "").strip().upper(), "supplier": str(supplier or "").strip(), "kind": kind, "no": number, "date": read_day(str(on or "").strip()), **{k: _decimal(v) for k, v in zip(AMOUNTS, amounts)},
            "available": available, "reason": str(reason or "").strip(), "reverse": reverse,
        }
    except ValueError as exc:
        raise ValueError(f"{supplier or gstin}, {number}: {exc}")


def _from_json(data: Any) -> Dict[str, Any]:
    while isinstance(data, dict) and "docdata" not in data and isinstance(data.get("data"), dict):
        data = data["data"]
    if not isinstance(data, dict) or not isinstance(data.get("docdata"), dict):
        raise ValueError("This is not a GSTR-2B file. On the GST portal, open GSTR-2B for the month and download it")
    docs, not_read = [], {}
    for part, rows in data["docdata"].items():
        if part not in ("b2b", "cdnr"):
            if rows:
                not_read[part.upper()] = sum(len(r.get("inv") or r.get("nt") or r.get("doclist") or r.get("boe") or [r]) if isinstance(r, dict) else 1 for r in rows)
            continue
        for s in rows or []:
            for d in s.get("inv" if part == "b2b" else "nt") or []:
                items = d.get("items") or [d]
                kind = "invoice" if part == "b2b" else "debit" if d.get("typ") == "D" else "credit"
                docs.append(_document(s.get("ctin"), s.get("trdnm"), kind, d.get("inum") or d.get("ntnum"), d.get("dt"), [sum((_decimal(i.get(k)) for i in items), ZERO) for k in ("txval",) + HEADS], d.get("itcavl", "Y") != "N", REASONS.get(d.get("rsn"), d.get("rsn")), d.get("rev") == "Y"))
    period = str(data.get("rtnprd") or "")
    return {"gstin": str(data.get("gstin") or ""), "period": f"{period[2:]}-{period[:2]}" if re.fullmatch(r"\d{6}", period) else "", "docs": docs, "not_read": not_read}


def _from_excel(sheets: Dict[str, List[List[str]]]) -> Dict[str, Any]:
    docs: Dict[Tuple[str, str, str, str], Dict[str, Any]] = {}
    not_read: Dict[str, int] = {}
    known = False
    about: Dict[str, str] = {}
    for name, rows in sheets.items():
        part = re.sub(r"[^A-Z0-9]", "", name.upper())
        columns, first = _columns(rows)
        if not columns:
            for row in rows[:40]:
                cells = [c for c in row if c]
                for label, value in zip(cells, cells[1:]):
                    about.setdefault(re.sub(r"[^a-z]", "", label.lower()), value)
            continue
        body = [r for r in rows[first:] if len(r) > columns["gstin"] and re.fullmatch(r"\d{2}[A-Z0-9]{13}", r[columns["gstin"]].strip().upper())]
        if part not in ("B2B", "B2BCDNR", "CDNR"):
            if body:
                not_read[name] = len(body)
            continue
        known = True
        for row in body:
            cell = lambda field: row[columns[field]] if columns.get(field, len(row)) < len(row) else ""
            kind = "invoice" if part == "B2B" else "debit" if cell("type").lower().startswith("d") else "credit"
            d = _document(cell("gstin").upper(), cell("supplier"), kind, cell("no"), cell("date"), [cell(k) for k in AMOUNTS], not cell("available").lower().startswith("n"), cell("reason"), cell("reverse").lower().startswith("y"))
            seen = docs.setdefault((d["gstin"], kind, d["no"], d["date"]), d)
            if seen is not d:  # one row for each rate
                for k in AMOUNTS:
                    seen[k] += d[k]
    if not known:
        raise ValueError("Couldn't find the B2B sheet in this file. On the GST portal, open GSTR-2B for the month and download the Excel or JSON file")
    period = ""
    year = re.match(r"(\d{4})", about.get("financialyear", ""))
    try:
        number = dt.datetime.strptime(about.get("taxperiod", "")[:3], "%b").month
        period = f"{int(year[1]) + (number < 4)}-{number:02d}" if year else ""
    except ValueError:
        pass
    return {"gstin": about.get("gstin", ""), "period": period, "docs": list(docs.values()), "not_read": not_read}


def _columns(rows: List[List[str]]) -> Tuple[Dict[str, int], int]:
    """Where each figure stands. The portal's headings run over two rows, with a group name above some of them."""
    for i, row in enumerate(rows[:15]):
        if not any(re.search(COLUMNS["gstin"], c, re.I) for c in row):
            continue
        columns: Dict[str, int] = {}
        for heading in rows[i:i + 3]:
            for n, text in enumerate(heading):
                for field, pattern in COLUMNS.items():
                    if field not in columns and re.search(pattern, text, re.I):
                        columns[field] = n
        if all(f in columns for f in NEEDED):
            return columns, i + 1
    return {}, 0


# ── Matching ──────────────────────────────────────────────────────────────
def plain(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(number or "").upper())


def loose(number: str) -> str:
    """INV/26-27/007 and inv-2627-7 are the same number written in two ways."""
    return "".join(str(int(p)) if p.isdigit() else p for p in re.findall(r"\d+|[A-Z]+", str(number or "").upper()))


def _same(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return all(abs(a[k] - b[k]) <= CLOSE for k in AMOUNTS)


def _days(a: Dict[str, Any], b: Dict[str, Any]) -> int:
    return abs((dt.date.fromisoformat(a["date"]) - dt.date.fromisoformat(b["date"])).days)


def match(docs: List[Dict[str, Any]], bills: List[Dict[str, Any]]) -> List[Tuple[int, int, str]]:
    """Pairs of (document, bill, how they compare), each used once. `how` is one of same, amount, number, gstin.

    The surest signs are tried first. When two could be the same thing, neither is taken.
    """
    left: Set[int] = set(range(len(docs)))
    free: Set[int] = set(range(len(bills)))
    out: List[Tuple[int, int, str]] = []
    year = lambda x: year_start(x["date"])
    side = lambda x: x["kind"] == "credit"

    def step(how: str, key_doc: Callable[..., Any], key_bill: Callable[..., Any], fits: Callable[..., bool]) -> None:
        by_key: Dict[Any, List[int]] = defaultdict(list)
        for b in sorted(free):
            key = key_bill(bills[b])
            if key:
                by_key[key].append(b)
        wanted = {d: [b for b in by_key.get(key_doc(docs[d]), []) if fits(docs[d], bills[b])] for d in sorted(left)}
        asked: Dict[int, int] = defaultdict(int)
        for options in wanted.values():
            for b in options:
                asked[b] += 1
        for d, options in wanted.items():
            if len(options) == 1 and asked[options[0]] == 1:
                out.append((d, options[0], how))
                left.discard(d)
                free.discard(options[0])

    def numbered(shape: Callable[[str], str], no: str) -> Callable[..., Any]:
        return lambda x: (x["gstin"], side(x), year(x), shape(x[no])) if shape(x[no]) else None

    for shape in (plain, loose):
        step("same", numbered(shape, "no"), numbered(shape, "their_no"), _same)
    for shape in (plain, loose):
        step("amount", numbered(shape, "no"), numbered(shape, "their_no"), lambda d, b: True)
    other_state = lambda no: lambda x: (x["gstin"][2:12], side(x), loose(x[no])) if loose(x[no]) else None
    step("gstin", other_state("no"), other_state("their_no"), lambda d, b: _same(d, b) and d["gstin"] != b["gstin"])
    amounts_only = lambda x: (x["gstin"], side(x))
    step("number", amounts_only, amounts_only, lambda d, b: _same(d, b) and _days(d, b) <= NEAR)
    return out


class Gstr2b:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.gst, self.audit, self.documents = services["db"], services["gst_returns"], services["audit"], services["documents"]

    def add_file(self, tenant_id: str, company_id: str, period: str, name: str, content: str, actor_id: str) -> Dict[str, Any]:
        """Take in the file of one month. A newer file for the same month takes the place of the earlier one."""
        month(period)
        found = read_2b(name, content)
        mine = str(self.documents.get_profile(tenant_id, company_id).get("gstin") or "").strip().upper()
        if found["gstin"] and mine and found["gstin"].strip().upper() != mine:
            raise ValueError(f"This file is for GSTIN {found['gstin']}, and yours is {mine}")
        if found["period"] and found["period"] != period:
            raise ValueError(f"This file is for {dt.date.fromisoformat(found['period'] + '-01'):%B %Y}. Choose that month first")
        with self.db.transaction(tenant_id):
            for table in ("books_2b_files", "books_2b_docs"):
                self.db.execute(f"DELETE FROM {table} WHERE tenant_id = ? AND company_id = ? AND period = ?", (tenant_id, company_id, period))
            self.db.execute(
                "INSERT INTO books_2b_files (tenant_id, company_id, period, file_name, not_read, imported_by, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (tenant_id, company_id, period, name[:200], ", ".join(f"{k} ({n})" for k, n in found["not_read"].items()), actor_id, utc_now_iso()))
            for d in found["docs"]:
                self.db.execute(
                    "INSERT INTO books_2b_docs (id, tenant_id, company_id, period, gstin, supplier, kind, doc_no, doc_date, taxable, igst, cgst, sgst, available, reason, reverse_charge) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id("g2b"), tenant_id, company_id, period, d["gstin"], d["supplier"], d["kind"], d["no"], d["date"], *(str(d[k]) for k in AMOUNTS), int(d["available"]), d["reason"], int(d["reverse"])))
            self.audit.log(tenant_id, actor_id, "books.gstr2b_added", "books_2b_file", period, new_values={"file": name[:200], "documents": len(found["docs"])})
        return self.compare(tenant_id, company_id, period)

    def _docs(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return [
            {"id": d["id"], "period": d["period"], "gstin": d["gstin"], "supplier": d["supplier"], "kind": d["kind"], "no": d["doc_no"], "date": d["doc_date"], **{k: to_decimal(d[k]) for k in AMOUNTS}, "available": bool(d["available"]), "reason": d["reason"], "reverse": bool(d["reverse_charge"])}
            for d in self.db.fetchall("SELECT * FROM books_2b_docs WHERE tenant_id = ? AND company_id = ? ORDER BY period, doc_date, gstin, doc_no, id", (tenant_id, company_id))]

    def compare(self, tenant_id: str, company_id: str, period: str) -> Dict[str, Any]:
        """One month's file against the books, and the month's bills against every file so far. Suppliers often report late, so bills and files of other months count too."""
        start, end = month(period)
        file = self.db.fetchone("SELECT * FROM books_2b_files WHERE tenant_id = ? AND company_id = ? AND period = ?", (tenant_id, company_id, period))
        docs = [d for d in self._docs(tenant_id, company_id) if not d["reverse"]]
        bills = []
        for b in self.gst.purchases(tenant_id, company_id, "0001-01-01", "9999-12-31"):
            if b["registered"] and any(b[h] for h in HEADS):
                bills.append({**b, "kind": "credit" if b["sign"] < 0 else "invoice"})
        pairs = match(docs, bills)
        doc_of = {b: (d, how) for d, b, how in pairs}
        bill_of = {d: (b, how) for d, b, how in pairs}
        tax = lambda x: (-1 if x["kind"] == "credit" else 1) * sum((x[h] for h in HEADS), ZERO)
        show = lambda x: None if x is None else {k: money_float(v) if isinstance(v, Decimal) else v for k, v in x.items()}

        rows = []
        credit = {h: ZERO for h in HEADS}
        blocked = in_books = missing = ZERO
        for n, d in enumerate(docs):
            if d["period"] != period:
                continue
            b, how = bill_of.get(n, (None, "missing"))
            if d["available"]:
                for h in HEADS:
                    credit[h] += (-1 if d["kind"] == "credit" else 1) * d[h]
            else:
                blocked += tax(d)
            if b is None:
                missing += tax(d)
            else:
                in_books += tax(d)
            rows.append({"how": how, "doc": show(d), "bill": show(bills[b]) if b is not None else None, "tax": money_float(tax(d)), "difference": money_float(tax(d) - tax(bills[b])) if b is not None else None})
        waiting = []
        month_bills = found_bills = ZERO
        since = min((d["period"] for d in docs), default="")
        for n, b in enumerate(bills):
            if start <= b["date"] <= end:
                month_bills += tax(b)
                found_bills += tax(b) if n in doc_of else ZERO
            if n not in doc_of and since and f"{since}-01" <= b["date"] <= end:
                waiting.append({**show(b), "tax": money_float(tax(b)), "late": b["date"] < start})
        return {
            "period": period, "file": {"name": file["file_name"], "at": file["imported_at"], "not_read": file["not_read"]} if file else None, "rows": rows, "waiting": waiting,
            "credit": {h: money_float(v) for h, v in credit.items()}, "credit_total": money_float(sum(credit.values(), ZERO)), "blocked": money_float(blocked), "in_books": money_float(in_books), "missing": money_float(missing),
            "month_bills": money_float(month_bills), "month_found": money_float(found_bills), "month_waiting": money_float(month_bills - found_bills),
        }
