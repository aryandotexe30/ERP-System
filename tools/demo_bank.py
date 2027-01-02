"""A bank statement for the demo company, made from its own books the way a bank would show them, with a few things left to find."""
from __future__ import annotations

import csv
import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Tuple

from packages.core.utils import to_decimal

HEAD = ["Date", "Narration", "Chq./Ref.No.", "Value Dt", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"]


def period(today: Any) -> Tuple[str, str]:
    """This month up to three days ago, or the whole of last month in the first ten days."""
    first = today.replace(day=1)
    if today.day > 10:
        return first.isoformat(), (today - dt.timedelta(days=3)).isoformat()
    last = first - dt.timedelta(days=1)
    return last.replace(day=1).isoformat(), last.isoformat()


def write_statement(app: Any, tenant_id: str, company_id: str, path: str, today: Any) -> Dict[str, Any]:
    start, end = period(today)
    names = {p["id"]: p["customer_name"] or p["vendor_name"] for p in app.db.fetchall(
        "SELECT p.id, i.customer_name, b.vendor_name FROM fin_payments p LEFT JOIN fin_ar_invoices i ON i.id = p.invoice_id LEFT JOIN fin_ap_bills b ON b.id = p.bill_id WHERE p.tenant_id = ?", (tenant_id,))}
    balance = Decimal("0")
    rows: List[Tuple[str, str, str, Decimal]] = []
    for ln in app.services["books"].lines(tenant_id, company_id, end, code="1010"):
        amount = to_decimal(ln["debit"]) - to_decimal(ln["credit"])
        if ln["entry_date"] < start:
            balance += amount
            continue
        number = re.search(r"(?:UTR|NEFT) (\d+)", ln["description"])
        party = str(names.get(ln["ref_id"]) or "").upper()
        if party:
            text = f"NEFT {'CR' if amount > 0 else 'DR'}-{party}" if number else f"UPI-{party}"
        else:
            text = ln["description"].upper()
        rows.append((ln["entry_date"], text, number[1].zfill(12) if number else "", amount))
    rows = rows[:-1]  # the last entry has not reached the bank yet
    # Two things the bank knows and the books do not: its charges, and an invoice a customer has paid.
    open_invoice = app.db.fetchone(
        "SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND invoice_type = 'tax_invoice' AND status = 'open' AND ref_type = 'sales_order' AND issue_date < ? ORDER BY issue_date, invoice_no LIMIT 1", (tenant_id, company_id, start))
    if open_invoice:
        rows.append((end, f"NEFT CR-{open_invoice['customer_name'].upper()}-{open_invoice['invoice_no']}", "000045871236", to_decimal(open_invoice["grand_total"])))
    rows.append((end, "SMS AND ACCOUNT CHARGES INCL GST", "", Decimal("-118.00")))
    rows.sort(key=lambda r: r[0])
    show = lambda iso: dt.date.fromisoformat(iso).strftime("%d/%m/%y")
    with open(path, "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["SAMPLE BANK (DEMO DATA, NOT A REAL STATEMENT)"])
        out.writerow([f"Statement from {show(start)} to {show(end)}"])
        out.writerow([])
        out.writerow(HEAD)
        for on, text, number, amount in rows:
            balance += amount
            out.writerow([show(on), text, number, show(on), f"{-amount:,.2f}" if amount < 0 else "", f"{amount:,.2f}" if amount > 0 else "", f"{balance:,.2f}"])
    return {"path": path, "lines": len(rows), "invoice": open_invoice["invoice_no"] if open_invoice else ""}
