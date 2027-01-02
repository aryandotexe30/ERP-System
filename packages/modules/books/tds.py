"""TDS taken from suppliers, TDS that customers took from you, and a register that ties to the ledger.

Rates and limits are those of section 393(1) of the Income-tax Act, 2025, in force from 1 April 2026, checked on incometaxindia.gov.in in December 2026.
A new rate is added with the day it starts, so earlier bills keep theirs.
"""
from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import money_float, new_id, round_money, to_decimal, today_iso, utc_now_iso
from packages.modules.books.ledger import day, span, year_start
from packages.modules.documents.india import validate_gstin

ZERO = Decimal("0")
PAYABLE, RECEIVABLE = "2200", "1370"
# kind: name, section before April 2026, limit counted over, rate for individuals and HUFs, rate for others, limit for one bill, limit for the period
KINDS = {
    "contract": ("Contract work, transport, job work", "194C", "year", "1", "2", "30000", "100000"),
    "professional": ("Professional fees", "194J", "year", "10", "10", "0", "50000"),
    "technical": ("Technical services", "194J", "year", "2", "2", "0", "50000"),
    "rent_building": ("Rent of land, building or furniture", "194I", "month", "10", "10", "0", "50000"),
    "rent_machine": ("Rent of machinery or equipment", "194I", "month", "2", "2", "0", "50000"),
    "commission": ("Commission or brokerage", "194H", "year", "2", "2", "0", "20000"),
}
STARTS = "2026-04-01"


def pan_of(gstin: str) -> str:
    """A GSTIN carries the PAN in its third to twelfth characters."""
    try:
        return validate_gstin(gstin)[2:12]
    except ValueError:
        return ""


class TdsService:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db, self.finance, self.books, self.audit, self.services = services["db"], services["finance"], services["books"], services["audit"], services

    # ── Rates ─────────────────────────────────────────────────────────────
    def rates(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        saved = self.db.fetchall("SELECT * FROM books_tds_rates WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        rows = [{"kind": k, "starts_on": STARTS, "rate_person": v[3], "rate_other": v[4], "bill_limit": v[5], "period_limit": v[6]} for k, v in KINDS.items() if not any(s["kind"] == k and s["starts_on"] == STARTS for s in saved)]
        rows += [{key: s[key] for key in ("kind", "starts_on", "rate_person", "rate_other", "bill_limit", "period_limit")} for s in saved]
        return [{**r, "name": KINDS[r["kind"]][0], "old_section": KINDS[r["kind"]][1], "per": KINDS[r["kind"]][2], **{f: float(r[f]) for f in ("rate_person", "rate_other", "bill_limit", "period_limit")}} for r in sorted(rows, key=lambda r: (list(KINDS).index(r["kind"]), r["starts_on"]))]

    def save_rate(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        kind, starts = str(data.get("kind") or ""), day(data.get("starts_on"), "day it starts")
        if kind not in KINDS:
            raise ValueError("Choose the kind of payment")
        values = {f: to_decimal(data.get(f) or 0) for f in ("rate_person", "rate_other", "bill_limit", "period_limit")}
        if any(v < 0 for v in values.values()) or max(values["rate_person"], values["rate_other"]) > 40:
            raise ValueError("Rates should be between 0 and 40%, and limits zero or more")
        with self.db.transaction(tenant_id):
            self.db.execute("DELETE FROM books_tds_rates WHERE tenant_id = ? AND company_id = ? AND kind = ? AND starts_on = ?", (tenant_id, company_id, kind, starts))
            self.db.execute(
                "INSERT INTO books_tds_rates (id, tenant_id, company_id, kind, starts_on, rate_person, rate_other, bill_limit, period_limit, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (new_id("tdsr"), tenant_id, company_id, kind, starts, *(str(v) for v in values.values()), actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.tds_rate_saved", "books_tds_rate", kind, new_values={"starts_on": starts, **{k: str(v) for k, v in values.items()}})
        return {"rates": self.rates(tenant_id, company_id)}

    # ── What to deduct from a bill ────────────────────────────────────────
    def suggest(self, tenant_id: str, company_id: str, vendor_id: str, kind: str, amount: Any, on: str) -> Dict[str, Any]:
        """The rate the law asks for on this bill before GST, and why. The user can change it."""
        if kind not in KINDS:
            raise ValueError("Choose the kind of payment")
        on, value = day(on, "bill date"), round_money(amount or 0)
        vendor = self.db.fetchone("SELECT name, gstin_tax_id FROM proc_vendors WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, vendor_id))
        if not vendor:
            raise KeyError("Supplier not found")
        rule = next((r for r in reversed([r for r in self.rates(tenant_id, company_id) if r["kind"] == kind]) if r["starts_on"] <= on), None)
        if not rule:
            return {"rate": 0, "why": f"There is no rate for {on}. Add one under TDS"}
        first = on[:8] + "01" if rule["per"] == "month" else year_start(on)
        last = f"{on[:8]}{calendar.monthrange(int(on[:4]), int(on[5:7]))[1]:02d}" if rule["per"] == "month" else f"{int(first[:4]) + 1}-03-31"
        earlier = ZERO
        for b in self.db.fetchall(
            "SELECT b.subtotal, b.bill_type FROM fin_ap_bills b JOIN books_tds_bills t ON t.bill_id = b.id WHERE b.tenant_id = ? AND b.company_id = ? AND b.vendor_id = ? AND t.kind = ? AND b.bill_date >= ? AND b.bill_date <= ? AND b.status <> 'cancelled'",
            (tenant_id, company_id, vendor_id, kind, first, last),
        ):
            earlier += (-1 if b["bill_type"] == "debit_note" else 1) * to_decimal(b["subtotal"])
        pan = pan_of(vendor["gstin_tax_id"])
        person = pan[3:4] in ("P", "H")
        rate = rule["rate_person"] if person else rule["rate_other"]
        over_bill = rule["bill_limit"] > 0 and value > to_decimal(rule["bill_limit"])
        over_period = earlier + value > to_decimal(rule["period_limit"])
        per = f"this {rule['per']}"
        if not (over_bill or over_period):
            return {"rate": 0, "why": f"No TDS yet: ₹{earlier + value:,.0f} {per}, and the limit is ₹{rule['period_limit']:,.0f}", "earlier": money_float(earlier)}
        why = f"{rate:g}% on ₹{value:,.0f}: over the limit of ₹{rule['bill_limit'] if over_bill else rule['period_limit']:,.0f}{' for one bill' if over_bill else ' ' + per}"
        if over_period and earlier:
            why += f". Check TDS on the ₹{earlier:,.0f} billed earlier {per} too"
        if not pan:
            why += ". No PAN is known from a GSTIN, and a higher rate applies without one"
        elif kind == "contract":
            why += f". The PAN is that of {'an individual or HUF' if person else 'a firm or company'}"
        return {"rate": rate, "why": why, "earlier": money_float(earlier)}

    def save_bill(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """A supplier's bill for an expense, with the kind of payment kept for the TDS limits and register, and the GST the buyer pays on it (reverse charge)."""
        kind = str(data.get("tds_kind") or "")
        rate = to_decimal(data.get("tds_rate") or 0)
        if kind and kind not in KINDS:
            raise ValueError("Choose the kind of payment")
        if rate and not kind:
            raise ValueError("Choose what the TDS is for")
        if rate < 0 or rate > 40:
            raise ValueError("TDS should be between 0 and 40%")
        vendor = self.db.fetchone("SELECT id, name FROM proc_vendors WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, str(data.get("vendor_id") or "")))
        if not vendor:
            raise ValueError("Choose the supplier")
        number = str(data.get("vendor_invoice_no") or "").strip()
        if number and self.db.fetchone("SELECT id FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ? AND vendor_id = ? AND vendor_invoice_no = ? AND bill_type = 'bill' AND status <> 'cancelled'", (tenant_id, company_id, vendor["id"], number)):
            raise ValueError(f"Bill {number} of {vendor['name']} is already entered")
        lines = [ln for ln in data.get("lines") or [] if to_decimal(ln.get("qty") or 0) > 0 and to_decimal(ln.get("unit_cost") or 0) > 0]
        if not lines:
            raise ValueError("Add at least one line, with quantity and rate above zero")
        centre = self.services["budgets"].check_centre(tenant_id, company_id, data.get("cost_center_id"))
        with self.db.transaction(tenant_id):
            bill = self.finance.create_ap_bill(
                tenant_id, company_id, vendor["id"], vendor["name"], lines, bill_date=day(data.get("bill_date") or today_iso()), due_date=data.get("due_date") or None,
                vendor_invoice_no=number, tds_rate=float(rate), actor_id=actor_id, cost_center_id=centre)
            if kind:
                self.db.execute("INSERT INTO books_tds_bills (bill_id, tenant_id, company_id, kind) VALUES (?, ?, ?, ?)", (bill["id"], tenant_id, company_id, kind))
            if to_decimal(data.get("reverse_rate") or 0):
                self.services["reverse_charge"].record(tenant_id, company_id, bill, data["reverse_rate"], actor_id)
        return bill

    # ── TDS a customer kept back ──────────────────────────────────────────
    def receive(self, tenant_id: str, company_id: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        """Money received against an invoice together with the TDS the customer took off it. Both settle the invoice."""
        amount, tds = round_money(data.get("amount") or 0), round_money(data.get("tds") or 0)
        if amount < 0 or tds < 0 or amount + tds <= 0:
            raise ValueError("Enter an amount above zero")
        with self.db.transaction(tenant_id):
            inv = self.finance.get_ar_invoice(tenant_id, str(data.get("invoice_id") or ""))
            if inv["company_id"] != company_id:
                raise KeyError("Invoice not found")
            if amount + tds > to_decimal(inv["balance_due"]):
                raise ValueError(f"Only ₹{inv['balance_due']:,.2f} is due on {inv['invoice_no']}")
            on, note = day(data.get("payment_date") or today_iso()), str(data.get("reference") or "")
            pay = lambda value, mode, account: self.finance.record_payment(
                tenant_id, company_id, "inbound", "customer", inv["customer_id"], float(value), invoice_id=inv["id"], payment_mode=mode, payment_date=on, reference=note, bank_account_code=account, actor_id=actor_id)
            out: Dict[str, Any] = {}
            if amount:
                mode = str(data.get("payment_mode") or "bank_transfer")
                out["payment"] = pay(amount, mode, self.finance.money_account(tenant_id, company_id, mode, data.get("account_code")))
            if tds:
                if RECEIVABLE not in self.books.accounts(tenant_id, company_id):
                    self.finance.create_account(tenant_id, company_id, RECEIVABLE, "TDS Deducted by Customers", "asset")
                out["tds"] = pay(tds, "tds", RECEIVABLE)
        return out

    # ── Register ──────────────────────────────────────────────────────────
    def register(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        start, end = span(start, end)
        rows, from_bills = [], ZERO
        for b in self.db.fetchall(
            "SELECT b.*, t.kind, v.gstin_tax_id FROM fin_ap_bills b LEFT JOIN books_tds_bills t ON t.bill_id = b.id LEFT JOIN proc_vendors v ON v.tenant_id = b.tenant_id AND v.id = b.vendor_id "
            "WHERE b.tenant_id = ? AND b.company_id = ? AND b.bill_date >= ? AND b.bill_date <= ? ORDER BY b.bill_date, b.bill_no", (tenant_id, company_id, start, end),
        ):
            if b["status"] in ("draft", "cancelled") or not to_decimal(b["tds_amount"]):
                continue
            sign = -1 if b["bill_type"] == "debit_note" else 1
            from_bills += sign * to_decimal(b["tds_amount"])
            rows.append({
                "date": b["bill_date"], "no": b["bill_no"], "their_no": b["vendor_invoice_no"], "supplier": b["vendor_name"], "pan": pan_of(b["gstin_tax_id"]), "kind": KINDS[b["kind"]][0] if b["kind"] else "", "old_section": KINDS[b["kind"]][1] if b["kind"] else "",
                "base": money_float(sign * to_decimal(b["subtotal"])), "rate": float(b["tds_rate"]), "tds": money_float(sign * to_decimal(b["tds_amount"])), "due": self.due_date(b["bill_date"]),
            })
        opening = bills = paid = other = ZERO
        others: Dict[str, Decimal] = {}
        for ln in self.books.lines(tenant_id, company_id, end, code=PAYABLE):
            change = to_decimal(ln["credit"]) - to_decimal(ln["debit"])
            if ln["entry_date"] < start:
                opening += change
            elif ln["ref_type"] == "ap_bill":
                bills += change
            elif change < 0:
                paid -= change
            else:
                other += change
                name = "Salaries" if ln["ref_type"] == "hrms_pay_run" else ln["description"]
                others[name] = others.get(name, ZERO) + change
        customers = [
            {"date": p["payment_date"], "no": p["payment_no"], "customer": p["customer_name"], "invoice": p["invoice_no"], "amount": money_float(p["amount"])}
            for p in self.db.fetchall(
                "SELECT p.*, i.customer_name, i.invoice_no FROM fin_payments p JOIN fin_ar_invoices i ON i.tenant_id = p.tenant_id AND i.id = p.invoice_id WHERE p.tenant_id = ? AND p.company_id = ? AND p.payment_mode = 'tds' AND p.payment_date >= ? AND p.payment_date <= ? ORDER BY p.payment_date, p.payment_no",
                (tenant_id, company_id, start, end))]
        return {
            "start": start, "end": end, "bills": rows, "opening": money_float(opening), "deducted": money_float(bills), "others": [{"name": n, "amount": money_float(a)} for n, a in others.items()],
            "deposited": money_float(paid), "closing": money_float(opening + bills + other - paid), "agrees": bills == from_bills,
            "customers": customers, "customers_total": money_float(sum((to_decimal(c["amount"]) for c in customers), ZERO)), "customers_balance": money_float(self.books.balance(tenant_id, company_id, RECEIVABLE, end)),
        }

    @staticmethod
    def due_date(on: str) -> str:
        """The 7th of the next month, and 30 April for March."""
        d = dt.date.fromisoformat(on)
        return f"{d.year}-04-30" if d.month == 3 else dt.date(d.year + (d.month == 12), d.month % 12 + 1, 7).isoformat()
