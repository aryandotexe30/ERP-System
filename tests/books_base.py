"""What the tests of Books and Tax share."""
from __future__ import annotations

import base64

from packages.modules.documents.india import gstin_check_digit
from tests.test_business_flows import FlowCase

YEAR = ("2026-04-01", "2027-03-31")


def b64(text):
    return base64.b64encode(text.encode()).decode()


def gstin(state):
    first = f"{state}ABCDE1234F1Z"
    return first + gstin_check_digit(first)


class BooksCase(FlowCase):
    def setUp(self) -> None:
        super().setUp()
        s = self.app.services
        self.books, self.gst, self.bank = s["books"], s["gst_returns"], s["bank_matching"]

    def journal(self, on, debit, credit, amount, what="Entry", **kw):
        return self.fin.post_journal_entry(*self.k, [{"account_code": debit, "debit": amount, "credit": 0}, {"account_code": credit, "debit": 0, "credit": amount}], what, entry_date=on, **kw)

    def invoice(self, on, amount, rate=18, customer_gstin="", pos="27", kind="tax_invoice", **line):
        return self.fin.create_ar_invoice(*self.k, self.cust, "Customer", [{"description": "Work", "qty": 1, "unit_price": amount, "tax_rate": rate, "hsn_sac": "9987", **line}], issue_date=on, place_of_supply=pos, company_state="27", customer_gstin=customer_gstin, invoice_type=kind)
