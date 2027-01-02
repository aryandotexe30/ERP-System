"""Bills of micro and small suppliers, with the last day to pay them.

Checked in December 2026. Section 15 of the MSMED Act, 2006 asks the buyer to pay within the time agreed in writing, 45 days at most, and within 15 days
when nothing is agreed, counted from delivery. Under section 37(2)(g) of the Income-tax Act, 2025, what is paid later than that counts as a cost only in
the year it is paid. This is a reminder: a Udyam number alone does not say whether a supplier is micro, small, medium or a trader, so the user says so.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict

from packages.core.utils import money_float, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import year_start

ZERO = Decimal("0")
WITHOUT_AGREEMENT, LONGEST = 15, 45
SOON = 7
KINDS = {"micro": "Micro", "small": "Small", "other": "Medium, trader or not registered"}


def pay_by(delivered: str, agreed_days: int) -> str:
    """The last day to pay. An agreement for more than 45 days counts as 45, and none at all as 15."""
    return (dt.date.fromisoformat(delivered) + dt.timedelta(days=min(agreed_days, LONGEST) if agreed_days else WITHOUT_AGREEMENT)).isoformat()


class SmallSuppliers:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.audit = services["db"], services["audit"]

    def save(self, tenant_id: str, company_id: str, vendor_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        kind, days = str(data.get("kind") or ""), int(to_decimal(data.get("agreed_days") or 0))
        if kind not in KINDS:
            raise ValueError("Choose what kind of business it is")
        if not 0 <= days <= 365:
            raise ValueError("Enter the days agreed in writing, or leave it empty")
        if not self.db.fetchone("SELECT id FROM proc_vendors WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, vendor_id)):
            raise KeyError("Supplier not found")
        with self.db.transaction(tenant_id):
            self.db.execute("DELETE FROM books_supplier_kinds WHERE tenant_id = ? AND vendor_id = ?", (tenant_id, vendor_id))
            self.db.execute("INSERT INTO books_supplier_kinds (vendor_id, tenant_id, company_id, kind, agreed_days, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (vendor_id, tenant_id, company_id, kind, days, actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.supplier_kind_saved", "proc_vendor", vendor_id, new_values={"kind": kind, "agreed_days": days})
        return self.list(tenant_id, company_id)

    def list(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        today = today_iso()
        year_end = f"{int(year_start(today)[:4]) + 1}-03-31"
        suppliers = self.db.fetchall(
            "SELECT v.id, v.name, v.msme_reg_no, v.payment_terms_days, k.kind, k.agreed_days FROM proc_vendors v LEFT JOIN books_supplier_kinds k ON k.tenant_id = v.tenant_id AND k.vendor_id = v.id WHERE v.tenant_id = ? AND v.company_id = ? ORDER BY v.name",
            (tenant_id, company_id))
        covered = {s["id"]: s for s in suppliers if s["kind"] in ("micro", "small")}
        bills = []
        sums = {"late": ZERO, "soon": ZERO, "open": ZERO, "by_year_end": ZERO}
        for b in self.db.fetchall(
            "SELECT b.*, g.receipt_date FROM fin_ap_bills b LEFT JOIN proc_grns g ON g.tenant_id = b.tenant_id AND g.id = b.grn_id WHERE b.tenant_id = ? AND b.company_id = ? AND b.bill_type <> 'debit_note' AND b.status NOT IN ('draft', 'cancelled', 'paid') ORDER BY b.bill_date, b.bill_no", (tenant_id, company_id),
        ):
            supplier, left = covered.get(b["vendor_id"]), to_decimal(b["grand_total"]) - to_decimal(b["paid_amount"])
            if not supplier or left <= 0:
                continue
            delivered = (b["receipt_date"] or b["bill_date"])[:10]
            last = pay_by(delivered, supplier["agreed_days"])
            days = (dt.date.fromisoformat(last) - dt.date.fromisoformat(today)).days
            state = "late" if days < 0 else "soon" if days <= SOON else "open"
            sums[state] += left
            sums["by_year_end"] += left if last < year_end else ZERO
            bills.append({"id": b["id"], "no": b["bill_no"], "their_no": b["vendor_invoice_no"], "supplier": b["vendor_name"], "delivered": delivered, "pay_by": last, "days": days, "due_date": b["due_date"], "left": money_float(left), "state": state})
        bills.sort(key=lambda b: (b["pay_by"], b["no"]))
        return {
            "bills": bills, "sums": {k: money_float(v) for k, v in sums.items()}, "year_end": year_end, "kinds": [[k, v] for k, v in KINDS.items()],
            "suppliers": [{"id": s["id"], "name": s["name"], "udyam": s["msme_reg_no"] or "", "kind": s["kind"] or "", "kind_name": KINDS.get(s["kind"] or "", ""), "agreed_days": s["agreed_days"] or 0, "terms": s["payment_terms_days"], "ask": bool(s["msme_reg_no"] and not s["kind"])} for s in suppliers],
        }
