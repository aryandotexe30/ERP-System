"""Reverse charge: purchases on which the buyer pays the GST in place of the supplier.

The supplier's bill carries no GST. The buyer owes it to the government in cash, never out of credit, and can then claim it as credit.
Which purchases it applies to changes from time to time, so the user says so on the bill and enters the rate.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import round_money, to_decimal

ZERO = Decimal("0")
PAYABLE, CREDIT = "2140", "1300"
HEADS = ("igst", "cgst", "sgst")


def tax_on(taxable: Decimal, rate: Decimal, other_state: bool) -> Dict[str, Decimal]:
    """GST on one bill. CGST and SGST are each half of the rate and rounded on their own, so they are always equal."""
    if other_state:
        return {"igst": round_money(taxable * rate / 100), "cgst": ZERO, "sgst": ZERO}
    half = round_money(taxable * rate / 200)
    return {"igst": ZERO, "cgst": half, "sgst": half}


class ReverseCharge:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.gst = services["db"], services["finance"], services["books"], services["gst_returns"]

    def record(self, tenant_id: str, company_id: str, bill: Dict[str, Any], rate: Any, actor_id: str) -> None:
        """Post the GST that the buyer owes on a bill just entered. Runs inside the bill's own transaction."""
        rate = to_decimal(rate)
        if not 0 < rate <= 40:
            raise ValueError("The GST rate you pay should be above 0 and up to 40%")
        if to_decimal(bill["tax_total"]):
            raise ValueError("The supplier charged GST on this bill, so reverse charge does not apply. Set GST to 0% on the lines, or clear the reverse charge rate")
        place = next(p for p in self.gst.purchases(tenant_id, company_id, bill["bill_date"], bill["bill_date"]) if p["id"] == bill["id"])
        taxable = to_decimal(bill["subtotal"])
        tax = tax_on(taxable, rate, place["other_state"])
        total = sum(tax.values(), ZERO)
        if not total:
            raise ValueError("The GST on this bill comes to nothing. Check the amount and the rate")
        if PAYABLE not in self.books.accounts(tenant_id, company_id):
            self.finance.create_account(tenant_id, company_id, PAYABLE, "GST Payable on Reverse Charge", "liability")
        self.finance.post_journal_entry(
            tenant_id, company_id, [{"account_code": CREDIT, "debit": str(total), "credit": 0}, {"account_code": PAYABLE, "debit": 0, "credit": str(total)}],
            f"GST you pay on {bill['bill_no']} - {bill['vendor_name']} (reverse charge)", ref_type="reverse_charge", ref_id=bill["id"], entry_date=bill["bill_date"], actor_id=actor_id)
        self.db.execute(
            "INSERT INTO books_reverse_bills (bill_id, tenant_id, company_id, rate, taxable, igst, cgst, sgst) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bill["id"], tenant_id, company_id, str(rate), str(taxable), *(str(tax[h]) for h in HEADS)))

    def bills(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        return [
            {"no": r["bill_no"], "their_no": r["vendor_invoice_no"], "date": r["bill_date"], "supplier": r["vendor_name"], "rate": float(r["rate"]), **{k: to_decimal(r[k]) for k in ("taxable",) + HEADS}}
            for r in self.db.fetchall(
                "SELECT r.*, b.bill_no, b.vendor_invoice_no, b.bill_date, b.vendor_name FROM books_reverse_bills r JOIN fin_ap_bills b ON b.tenant_id = r.tenant_id AND b.id = r.bill_id "
                "WHERE r.tenant_id = ? AND r.company_id = ? AND b.bill_date >= ? AND b.bill_date <= ? ORDER BY b.bill_date, b.bill_no", (tenant_id, company_id, start, end))]
