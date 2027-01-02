from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.contracts.finance_contract import FinanceContract
from packages.core.audit import AuditService
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.tenancy import TenancyService
from packages.core.utils import money_float, new_id, round_money, round_qty, to_decimal, today_iso, utc_now_iso

DEFAULT_COA = [
    ("1000", "Cash on Hand", "asset"),
    ("1010", "Bank Account - Operating", "asset"),
    ("1100", "Accounts Receivable", "asset"),
    ("1200", "Inventory Asset", "asset"),
    ("1210", "Work in Progress (WIP)", "asset"),
    ("1300", "GST Input Tax Credit", "asset"),
    ("1400", "Fixed Assets - Gross", "asset"),
    ("1410", "Accumulated Depreciation", "asset"),
    ("2000", "Accounts Payable", "liability"),
    ("2010", "GRN / Unbilled Clearing (GRNI)", "liability"),
    ("2100", "GST Output Payable", "liability"),
    ("2110", "CGST Payable", "liability"),
    ("2120", "SGST Payable", "liability"),
    ("2130", "IGST Payable", "liability"),
    ("2200", "TDS Payable", "liability"),
    ("2300", "Payroll & Salaries Payable", "liability"),
    ("3000", "Share Capital / Owner Equity", "equity"),
    ("3100", "Retained Earnings", "equity"),
    ("4000", "Sales Revenue", "revenue"),
    ("4100", "Service & Project Revenue", "revenue"),
    ("4200", "Other Income / Gain on Disposal", "revenue"),
    ("5000", "Cost of Goods Sold", "cogs"),
    ("5100", "Inventory Variance / Shrinkage", "cogs"),
    ("5200", "Manufacturing Direct Labor", "cogs"),
    ("5210", "Manufacturing Overhead", "cogs"),
    ("5220", "Manufacturing Variance", "cogs"),
    ("6000", "Salaries & Wages Expense", "expense"),
    ("6100", "Rent & Utilities Expense", "expense"),
    ("6200", "Depreciation Expense", "expense"),
    ("6300", "Travel, Fleet & Fuel Expense", "expense"),
    ("6400", "General & Admin Expense", "expense"),
    ("6500", "Marketing & Sales Expense", "expense"),
]

DEFAULT_TAX_TEMPLATES = [
    ("GST-0", "Exempt / Zero GST (0%)", "IN", "GST", "0.00"),
    ("GST-5", "GST 5%", "IN", "GST", "5.00"),
    ("GST-12", "GST 12%", "IN", "GST", "12.00"),
    ("GST-18", "GST 18%", "IN", "GST", "18.00"),
    ("GST-28", "GST 28%", "IN", "GST", "28.00"),
    ("TDS-194C", "TDS Contractors 194C (2%)", "IN", "TDS", "2.00"),
    ("TDS-194J", "TDS Professional 194J (10%)", "IN", "TDS", "10.00"),
    ("VAT-10", "Generic VAT 10%", "GLOBAL", "VAT", "10.00"),
]


class FinanceService(FinanceContract):
    """Complete double-entry Finance, Accounting, AR/AP, Bank Rec, Assets, Budgets & Tax/GST Engine."""

    def __init__(
        self,
        db: DatabaseAdapter,
        events: EventBus,
        audit: AuditService,
        tenancy: TenancyService,
        custom_fields: CustomFieldService,
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.tenancy = tenancy
        self.custom_fields = custom_fields

    # ── Chart of Accounts & Period Locking ─────────────────────────────────
    def ensure_default_coa(self, tenant_id: str, company_id: str) -> Dict[str, str]:
        mapping = {str(r["code"]): str(r["id"]) for r in self.db.fetchall("SELECT code, id FROM fin_accounts WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))}
        now = utc_now_iso()
        for code, name, acc_type in DEFAULT_COA:
            if code not in mapping:
                mapping[code] = new_id("acc")
                self.db.execute(
                    "INSERT INTO fin_accounts (id, tenant_id, company_id, code, name, account_type, is_system, is_active, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 1, 1, ?)",
                    (mapping[code], tenant_id, company_id, code, name, acc_type, now),
                )
        taxes = {r["code"] for r in self.db.fetchall("SELECT code FROM fin_tax_templates WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))}
        for tcode, tname, country, ttype, rate in DEFAULT_TAX_TEMPLATES:
            if tcode not in taxes:
                self.db.execute(
                    "INSERT INTO fin_tax_templates (id, tenant_id, company_id, code, name, country, tax_type, rate_pct, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(tenant_id, company_id, code) DO NOTHING",
                    (new_id("tax"), tenant_id, company_id, tcode, tname, country, ttype, rate, now),
                )
        return {code: mapping[code] for code, _, _ in DEFAULT_COA}

    def create_account(self, tenant_id: str, company_id: str, code: str, name: str, account_type: str, parent_code: Optional[str] = None) -> Dict[str, Any]:
        if account_type not in ("asset", "liability", "equity", "revenue", "cogs", "expense"):
            raise ValueError(f"Invalid account_type: {account_type}")
        aid = new_id("acc")
        self.db.execute(
            "INSERT INTO fin_accounts (id, tenant_id, company_id, code, name, account_type, parent_code, is_system, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, ?)",
            (aid, tenant_id, company_id, code, name, account_type, parent_code, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM fin_accounts WHERE id = ?", (aid,))
        assert row is not None
        return row

    def list_accounts(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        self.ensure_default_coa(tenant_id, company_id)
        return self.db.fetchall(
            "SELECT * FROM fin_accounts WHERE tenant_id = ? AND company_id = ? ORDER BY code ASC",
            (tenant_id, company_id),
        )

    def lock_period(self, tenant_id: str, company_id: str, lock_until_date: str, reason: str = "", actor_id: str = "system") -> Dict[str, Any]:
        lid = new_id("plock")
        self.db.execute(
            "INSERT INTO fin_period_locks (id, tenant_id, company_id, lock_until_date, reason, locked_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (lid, tenant_id, company_id, lock_until_date, reason, actor_id, utc_now_iso()),
        )
        self.audit.log(tenant_id, actor_id, "finance.period_locked", "fin_period_lock", lid, new_values={"lock_until_date": lock_until_date, "reason": reason})
        self.events.publish(events_schema.FINANCE_PERIOD_LOCKED, {"company_id": company_id, "lock_until_date": lock_until_date}, tenant_id=tenant_id)
        row = self.db.fetchone("SELECT * FROM fin_period_locks WHERE id = ?", (lid,))
        assert row is not None
        return row

    def _assert_period_open(self, tenant_id: str, company_id: str, entry_date: str) -> None:
        if self.tenancy.is_date_locked(tenant_id, company_id, entry_date):
            raise ValueError(f"Fiscal year containing {entry_date} is closed")
        row = self.db.fetchone(
            "SELECT lock_until_date FROM fin_period_locks WHERE tenant_id = ? AND company_id = ? "
            "ORDER BY lock_until_date DESC LIMIT 1",
            (tenant_id, company_id),
        )
        if row and entry_date <= str(row["lock_until_date"]):
            raise ValueError(f"Accounting period locked through {row['lock_until_date']}; cannot post on {entry_date}")

    # ── General Ledger / Double-Entry Journals ─────────────────────────────
    def post_journal_entry(
        self,
        tenant_id: str,
        company_id: str,
        lines: List[Dict[str, Any]],
        description: str,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        entry_date: Optional[str] = None,
        actor_id: Optional[str] = None,
        auto_reverse_date: Optional[str] = None,
        currency: str = "INR",
        fx_rate: float = 1.0,
    ) -> Dict[str, Any]:
        self.ensure_default_coa(tenant_id, company_id)
        edate = entry_date or today_iso()
        self._assert_period_open(tenant_id, company_id, edate)
        if len(lines) < 2:
            raise ValueError("Journal entry requires at least 2 lines")

        fx = to_decimal(fx_rate)
        normalized: List[Dict[str, Any]] = []
        total_dr = Decimal("0.00")
        total_cr = Decimal("0.00")

        for ln in lines:
            dr = round_money(to_decimal(ln.get("debit", 0)) * fx)
            cr = round_money(to_decimal(ln.get("credit", 0)) * fx)
            if dr < 0 or cr < 0:
                raise ValueError("Debit and credit amounts must be non-negative")
            if dr == 0 and cr == 0:
                continue
            code = str(ln["account_code"])
            acc = self.db.fetchone(
                "SELECT code, name FROM fin_accounts WHERE tenant_id = ? AND company_id = ? AND code = ?",
                (tenant_id, company_id, code),
            )
            if not acc:
                raise ValueError(f"Unknown GL account code: {code}")
            total_dr += dr
            total_cr += cr
            normalized.append(
                {
                    "account_code": code,
                    "account_name": acc["name"],
                    "debit": dr,
                    "credit": cr,
                    "cost_center_id": ln.get("cost_center_id"),
                    "description": ln.get("description") or description,
                }
            )

        if total_dr != total_cr or total_dr <= 0:
            raise ValueError(f"Unbalanced journal entry: debits={total_dr} credits={total_cr}")

        jid = new_id("jrn")
        now = utc_now_iso()
        with self.db.transaction(tenant_id):
            jno = self.custom_fields.next_number(tenant_id, company_id, "JV")
            self.db.execute(
                "INSERT INTO fin_journals (id, tenant_id, company_id, journal_no, entry_date, description, ref_type, ref_id, "
                "currency, fx_rate, total_debit, total_credit, status, auto_reverse_date, posted_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'posted', ?, ?, ?)",
                (
                    jid, tenant_id, company_id, jno, edate, description, ref_type, ref_id,
                    currency, str(fx), str(total_dr), str(total_cr), auto_reverse_date, actor_id or "system", now,
                ),
            )
            for n in normalized:
                self.db.execute(
                    "INSERT INTO fin_journal_lines (id, tenant_id, company_id, journal_id, account_code, account_name, debit, credit, cost_center_id, description) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id("jl"), tenant_id, company_id, jid, n["account_code"], n["account_name"],
                        str(n["debit"]), str(n["credit"]), n["cost_center_id"], n["description"],
                    ),
                )

        result = self.get_journal(tenant_id, jid)
        self.audit.log(tenant_id, actor_id or "system", "finance.journal_posted", "fin_journal", jid, new_values={"journal_no": jno, "total": str(total_dr)})
        self.events.publish(events_schema.FINANCE_JOURNAL_POSTED, result, tenant_id=tenant_id)
        return result

    def get_journal(self, tenant_id: str, journal_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM fin_journals WHERE tenant_id = ? AND id = ?", (tenant_id, journal_id))
        if not row:
            raise KeyError(f"Journal not found: {journal_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM fin_journal_lines WHERE tenant_id = ? AND journal_id = ?", (tenant_id, journal_id))
        return row

    def list_journals(self, tenant_id: str, company_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM fin_journals WHERE tenant_id = ? AND company_id = ? ORDER BY entry_date DESC, created_at DESC LIMIT ?",
            (tenant_id, company_id, limit),
        )
        lines: Dict[str, List[Dict[str, Any]]] = {}
        for at in range(0, len(rows), 500):
            ids = [r["id"] for r in rows[at : at + 500]]
            for ln in self.db.fetchall(f"SELECT * FROM fin_journal_lines WHERE tenant_id = ? AND journal_id IN ({', '.join('?' for _ in ids)})", (tenant_id, *ids)):
                lines.setdefault(ln["journal_id"], []).append(ln)
        for r in rows:
            r["lines"] = lines.get(r["id"], [])
        return rows

    def get_account_balances(self, tenant_id: str, company_id: str) -> Dict[str, Dict[str, Any]]:
        """Every account's totals by code, in the order of the chart of accounts."""
        accounts = self.list_accounts(tenant_id, company_id)
        # Amounts are kept as text with two decimals. Added up in paise, they stay exact in both databases.
        paise = "COALESCE(SUM(CAST(ROUND(CAST({0} AS NUMERIC) * 100) AS BIGINT)), 0) AS {0}"
        sums = {r["account_code"]: r for r in self.db.fetchall(
            f"SELECT account_code, {paise.format('debit')}, {paise.format('credit')} FROM fin_journal_lines "
            "WHERE tenant_id = ? AND company_id = ? GROUP BY account_code",
            (tenant_id, company_id),
        )}
        out: Dict[str, Dict[str, Any]] = {}
        for acc in accounts:
            row = sums.get(acc["code"], {"debit": 0, "credit": 0})
            debit, credit = to_decimal(row["debit"]) / 100, to_decimal(row["credit"]) / 100
            out[acc["code"]] = {
                "account_code": acc["code"],
                "account_name": acc["name"],
                "account_type": acc["account_type"],
                "debit": money_float(debit),
                "credit": money_float(credit),
                "balance": money_float(debit - credit if acc["account_type"] in ("asset", "cogs", "expense") else credit - debit),
            }
        return out

    def get_account_balance(self, tenant_id: str, company_id: str, account_code: str) -> Dict[str, Any]:
        balances = self.get_account_balances(tenant_id, company_id)
        if account_code not in balances:
            raise KeyError(f"Account not found: {account_code}")
        return balances[account_code]

    # ── Accounts Receivable (AR) ───────────────────────────────────────────
    def create_ar_invoice(
        self,
        tenant_id: str,
        company_id: str,
        customer_id: str,
        customer_name: str,
        lines: List[Dict[str, Any]],
        issue_date: Optional[str] = None,
        due_date: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        currency: str = "INR",
        invoice_type: str = "tax_invoice",
        place_of_supply: Optional[str] = None,
        company_state: Optional[str] = None,
        customer_gstin: Optional[str] = None,
        auto_post: bool = True,
    ) -> Dict[str, Any]:
        self.ensure_default_coa(tenant_id, company_id)
        idate = issue_date or today_iso()
        ddate = due_date or (dt.date.fromisoformat(idate) + dt.timedelta(days=30)).isoformat()
        c_state = company_state or str((self.tenancy.get_company(tenant_id, company_id) or {}).get("state_code") or "27")
        pos = place_of_supply or c_state
        inter_state = c_state != pos

        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed_lines: List[Dict[str, Any]] = []
        revenue_buckets: Dict[str, Decimal] = {}

        for ln in lines:
            qty = to_decimal(ln.get("qty", 1))
            price = to_decimal(ln.get("unit_price", 0))
            discount = to_decimal(ln.get("discount_amount", 0))
            tax_rate = to_decimal(ln.get("tax_rate", 0))
            taxable = round_money(qty * price - discount)
            tax_amt = round_money(taxable * tax_rate / Decimal("100"))
            ltotal = taxable + tax_amt
            acc_code = str(ln.get("account_code", "4000"))
            subtotal += taxable
            tax_total += tax_amt
            revenue_buckets[acc_code] = revenue_buckets.get(acc_code, Decimal("0.00")) + taxable
            parsed_lines.append(
                {
                    "item_id": ln.get("item_id"),
                    "description": ln.get("description", "Line Item"),
                    "hsn_sac": ln.get("hsn_sac", ""),
                    "qty": str(qty),
                    "unit_price": str(round_qty(price)),
                    "discount_amount": str(round_money(discount)),
                    "tax_rate": str(round_money(tax_rate)),
                    "tax_amount": str(tax_amt),
                    "line_total": str(ltotal),
                    "account_code": acc_code,
                }
            )

        cgst = Decimal("0.00")
        sgst = Decimal("0.00")
        igst = Decimal("0.00")
        if inter_state:
            igst = tax_total
        else:
            cgst = round_money(tax_total / Decimal("2"))
            sgst = tax_total - cgst
        grand_total = subtotal + tax_total

        inv_id = new_id("inv")
        prefix = {"credit_note": "CN", "opening_balance": "OB"}.get(invoice_type, "INV")
        irn: Optional[str] = None
        irn_status = "pending_irp" if invoice_type in ("tax_invoice", "credit_note", "debit_note") else "not_applicable"
        now = utc_now_iso()

        with self.db.transaction(tenant_id):
            inv_no = self.custom_fields.next_number(tenant_id, company_id, prefix)
            self.db.execute(
                "INSERT INTO fin_ar_invoices (id, tenant_id, company_id, invoice_no, invoice_type, customer_id, customer_name, "
                "customer_gstin, company_state, place_of_supply, issue_date, due_date, currency, subtotal, tax_total, "
                "cgst_total, sgst_total, igst_total, grand_total, paid_amount, status, irn, irn_status, ref_type, ref_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '0.00', 'open', ?, ?, ?, ?, ?)",
                (
                    inv_id, tenant_id, company_id, inv_no, invoice_type, customer_id, customer_name,
                    customer_gstin or "", c_state, pos, idate, ddate, currency,
                    str(subtotal), str(tax_total), str(cgst), str(sgst), str(igst), str(grand_total),
                    irn, irn_status, ref_type, ref_id, now,
                ),
            )
            for pl in parsed_lines:
                self.db.execute(
                    "INSERT INTO fin_ar_invoice_lines (id, tenant_id, invoice_id, item_id, description, hsn_sac, qty, "
                    "unit_price, discount_amount, tax_rate, tax_amount, line_total, account_code) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id("invl"), tenant_id, inv_id, pl["item_id"], pl["description"], pl["hsn_sac"],
                        pl["qty"], pl["unit_price"], pl["discount_amount"], pl["tax_rate"], pl["tax_amount"],
                        pl["line_total"], pl["account_code"],
                    ),
                )

            if auto_post and invoice_type != "proforma" and grand_total > 0:
                is_cn = invoice_type == "credit_note"
                j_lines: List[Dict[str, Any]] = [
                    {"account_code": "1100", "debit": 0 if is_cn else float(grand_total), "credit": float(grand_total) if is_cn else 0}
                ]
                for acode, amt in revenue_buckets.items():
                    j_lines.append({"account_code": acode, "debit": float(amt) if is_cn else 0, "credit": 0 if is_cn else float(amt)})
                if cgst > 0:
                    j_lines.append({"account_code": "2110", "debit": float(cgst) if is_cn else 0, "credit": 0 if is_cn else float(cgst)})
                if sgst > 0:
                    j_lines.append({"account_code": "2120", "debit": float(sgst) if is_cn else 0, "credit": 0 if is_cn else float(sgst)})
                if igst > 0:
                    j_lines.append({"account_code": "2130", "debit": float(igst) if is_cn else 0, "credit": 0 if is_cn else float(igst)})
                jrn = self.post_journal_entry(
                    tenant_id, company_id, j_lines,
                    description=f"{invoice_type.replace('_', ' ').title()} {inv_no} - {customer_name}",
                    ref_type="ar_invoice", ref_id=inv_id, entry_date=idate, actor_id=actor_id, currency=currency,
                )
                self.db.execute("UPDATE fin_ar_invoices SET journal_id = ? WHERE tenant_id = ? AND id = ?", (jrn["id"], tenant_id, inv_id))

            inv = self.get_ar_invoice(tenant_id, inv_id)

        self.events.publish(events_schema.FINANCE_AR_INVOICE_CREATED, inv, tenant_id=tenant_id)
        return inv

    def build_einvoice_irp_payload(self, tenant_id: str, company_id: str, invoice_id: str) -> Dict[str, Any]:
        """Build NIC GST e-Invoice v1.1 JSON payload ready for submission to the government IRP/GSP."""
        inv = self.get_ar_invoice(tenant_id, invoice_id)
        company = self.tenancy.get_company(tenant_id, company_id) or {}
        doc_type = {"tax_invoice": "INV", "credit_note": "CRN", "debit_note": "DBN"}.get(inv["invoice_type"], "INV")
        item_list = []
        for idx, ln in enumerate(inv["lines"], start=1):
            taxable = round_money(to_decimal(ln["qty"]) * to_decimal(ln["unit_price"]) - to_decimal(ln["discount_amount"]))
            is_igst = to_decimal(inv["igst_total"]) > 0
            tax_amt = to_decimal(ln["tax_amount"])
            item_list.append({
                "SlNo": str(idx),
                "PrdDesc": ln["description"],
                "IsServc": "N",
                "HsnCd": ln.get("hsn_sac") or "",
                "Qty": float(ln["qty"]),
                "UnitPrice": float(ln["unit_price"]),
                "TotAmt": float(taxable),
                "AssAmt": float(taxable),
                "GstRt": float(ln["tax_rate"]),
                "IgstAmt": float(tax_amt) if is_igst else 0.0,
                "CgstAmt": 0.0 if is_igst else float(round_money(tax_amt / Decimal("2"))),
                "SgstAmt": 0.0 if is_igst else float(tax_amt - round_money(tax_amt / Decimal("2"))),
                "TotItemVal": float(ln["line_total"]),
            })
        return {
            "Version": "1.1",
            "irn_status": inv.get("irn_status", "pending_irp"),
            "TranDtls": {"TaxSch": "GST", "SupTyp": "B2B" if inv.get("customer_gstin") else "B2C"},
            "DocDtls": {
                "Typ": doc_type,
                "No": inv["invoice_no"],
                "Dt": dt.date.fromisoformat(inv["issue_date"]).strftime("%d/%m/%Y"),
            },
            "SellerDtls": {
                "Gstin": company.get("tax_id", ""),
                "LglNm": company.get("legal_name") or company.get("name", ""),
                "Stcd": company.get("state_code", inv.get("company_state", "27")),
            },
            "BuyerDtls": {
                "Gstin": inv.get("customer_gstin") or "URP",
                "LglNm": inv["customer_name"],
                "Pos": inv.get("place_of_supply", "27"),
                "Stcd": inv.get("place_of_supply", "27"),
            },
            "ItemList": item_list,
            "ValDtls": {
                "AssVal": float(inv["subtotal"]),
                "CgstVal": float(inv["cgst_total"]),
                "SgstVal": float(inv["sgst_total"]),
                "IgstVal": float(inv["igst_total"]),
                "TotInvVal": float(inv["grand_total"]),
            },
        }

    def record_irp_acknowledgement(
        self,
        tenant_id: str,
        invoice_id: str,
        irn: str,
        ack_no: str,
        ack_date: str,
        signed_qr: str = "",
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        """Store a genuine 64-hex SHA-256 IRN & acknowledgement returned by the government IRP/GSP."""
        clean_irn = (irn or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", clean_irn):
            raise ValueError("Invalid IRN: government IRP issues a 64-character hexadecimal SHA-256 IRN")
        if not (ack_no or "").strip():
            raise ValueError("IRP acknowledgement number (ack_no) is required")
        inv = self.get_ar_invoice(tenant_id, invoice_id)
        if inv.get("invoice_type") == "proforma":
            raise ValueError("Proforma invoices are not eligible for IRN registration")
        self.db.execute(
            "UPDATE fin_ar_invoices SET irn = ?, irn_status = 'registered', irp_ack_no = ?, irp_ack_date = ?, irp_signed_qr = ? "
            "WHERE tenant_id = ? AND id = ?",
            (clean_irn, ack_no.strip(), ack_date.strip(), signed_qr, tenant_id, invoice_id),
        )
        updated = self.get_ar_invoice(tenant_id, invoice_id)
        self.audit.log(
            tenant_id, actor_id, "finance.irn_registered", "fin_ar_invoice", invoice_id,
            old_values={"irn": inv.get("irn"), "irn_status": inv.get("irn_status")},
            new_values={"irn": clean_irn, "irn_status": "registered", "irp_ack_no": ack_no.strip()},
        )
        return updated

    def cancel_irn(self, tenant_id: str, invoice_id: str, reason: str, actor_id: str = "system") -> Dict[str, Any]:
        inv = self.get_ar_invoice(tenant_id, invoice_id)
        if inv.get("irn_status") != "registered":
            raise ValueError("Only a registered IRN can be cancelled")
        self.db.execute(
            "UPDATE fin_ar_invoices SET irn_status = 'cancelled' WHERE tenant_id = ? AND id = ?",
            (tenant_id, invoice_id),
        )
        updated = self.get_ar_invoice(tenant_id, invoice_id)
        self.audit.log(
            tenant_id, actor_id, "finance.irn_cancelled", "fin_ar_invoice", invoice_id,
            old_values={"irn_status": "registered"},
            new_values={"irn_status": "cancelled", "reason": reason},
        )
        return updated

    def get_ar_invoice(self, tenant_id: str, invoice_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND id = ?", (tenant_id, invoice_id))
        if not row:
            raise KeyError(f"AR Invoice not found: {invoice_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM fin_ar_invoice_lines WHERE tenant_id = ? AND invoice_id = ?", (tenant_id, invoice_id))
        row["balance_due"] = money_float(to_decimal(row["grand_total"]) - to_decimal(row["paid_amount"]))
        return row

    def list_ar_invoices(self, tenant_id: str, company_id: str, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if status:
            rows = self.db.fetchall(
                "SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND status = ? ORDER BY issue_date DESC, created_at DESC",
                (tenant_id, company_id, status),
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? ORDER BY issue_date DESC, created_at DESC",
                (tenant_id, company_id),
            )
        for r in rows:
            r["balance_due"] = money_float(to_decimal(r["grand_total"]) - to_decimal(r["paid_amount"]))
        return rows

    def get_customer_credit_status(self, tenant_id: str, company_id: str, customer_id: str, credit_limit: float = 0.0) -> Dict[str, Any]:
        rows = self.db.fetchall(
            "SELECT grand_total, paid_amount, due_date, invoice_type FROM fin_ar_invoices "
            "WHERE tenant_id = ? AND company_id = ? AND customer_id = ? AND status IN ('open', 'partial', 'overdue')",
            (tenant_id, company_id, customer_id),
        )
        return self._credit_status(customer_id, credit_limit, rows)

    def get_all_credit_status(self, tenant_id: str, company_id: str, limits: Dict[str, float]) -> Dict[str, Dict[str, Any]]:
        """`get_customer_credit_status` of many customers, given each one's credit limit."""
        owed: Dict[str, List[Dict[str, Any]]] = {}
        for r in self.db.fetchall(
            "SELECT customer_id, grand_total, paid_amount, due_date, invoice_type FROM fin_ar_invoices "
            "WHERE tenant_id = ? AND company_id = ? AND status IN ('open', 'partial', 'overdue')",
            (tenant_id, company_id),
        ):
            owed.setdefault(r["customer_id"], []).append(r)
        return {customer: self._credit_status(customer, limit, owed.get(customer, [])) for customer, limit in limits.items()}

    @staticmethod
    def _credit_status(customer_id: str, credit_limit: float, rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        today = today_iso()
        outstanding = Decimal("0.00")
        overdue = Decimal("0.00")
        for r in rows:
            if r["invoice_type"] == "proforma":
                continue
            bal = to_decimal(r["grand_total"]) - to_decimal(r["paid_amount"])
            if r["invoice_type"] == "credit_note":
                outstanding -= bal
            else:
                outstanding += bal
                if r["due_date"] < today and bal > 0:
                    overdue += bal
        breached = credit_limit > 0 and outstanding > to_decimal(credit_limit)
        return {
            "customer_id": customer_id,
            "outstanding": money_float(outstanding),
            "overdue": money_float(overdue),
            "credit_limit": float(credit_limit),
            "credit_hold": breached,
        }

    # ── Accounts Payable (AP) ──────────────────────────────────────────────
    def create_ap_bill(
        self,
        tenant_id: str,
        company_id: str,
        vendor_id: str,
        vendor_name: str,
        lines: List[Dict[str, Any]],
        bill_date: Optional[str] = None,
        due_date: Optional[str] = None,
        po_id: Optional[str] = None,
        grn_id: Optional[str] = None,
        vendor_invoice_no: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        currency: str = "INR",
        tds_rate: float = 0.0,
        auto_post: bool = True,
        bill_type: str = "bill",
        cost_center_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.ensure_default_coa(tenant_id, company_id)
        bdate = bill_date or today_iso()
        ddate = due_date or (dt.date.fromisoformat(bdate) + dt.timedelta(days=30)).isoformat()

        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed_lines: List[Dict[str, Any]] = []
        debit_buckets: Dict[str, Decimal] = {}

        for ln in lines:
            qty = to_decimal(ln.get("qty", 1))
            cost = to_decimal(ln.get("unit_cost", ln.get("unit_price", 0)))
            tax_rate = to_decimal(ln.get("tax_rate", 0))
            taxable = round_money(qty * cost)
            tax_amt = round_money(taxable * tax_rate / Decimal("100"))
            ltotal = taxable + tax_amt
            acc_code = str(ln.get("account_code", "2010" if grn_id else "5000"))
            subtotal += taxable
            tax_total += tax_amt
            debit_buckets[acc_code] = debit_buckets.get(acc_code, Decimal("0.00")) + taxable
            parsed_lines.append(
                {
                    "item_id": ln.get("item_id"),
                    "description": ln.get("description", "Bill Line"),
                    "hsn_sac": ln.get("hsn_sac", ""),
                    "qty": str(qty),
                    "unit_cost": str(round_money(cost)),
                    "tax_rate": str(round_money(tax_rate)),
                    "tax_amount": str(tax_amt),
                    "line_total": str(ltotal),
                    "account_code": acc_code,
                }
            )

        tds_amt = round_money(subtotal * to_decimal(tds_rate) / Decimal("100"))
        grand_total = subtotal + tax_total - tds_amt
        match_status = "3way_matched" if (po_id and grn_id) else ("2way_matched" if po_id else "direct")

        bill_id = new_id("bill")
        now = utc_now_iso()
        is_dn = bill_type == "debit_note"
        prefix = {"debit_note": "DN", "opening_balance": "OBB"}.get(bill_type, "BILL")

        with self.db.transaction(tenant_id):
            bill_no = self.custom_fields.next_number(tenant_id, company_id, prefix)
            self.db.execute(
                "INSERT INTO fin_ap_bills (id, tenant_id, company_id, bill_no, bill_type, vendor_id, vendor_name, vendor_invoice_no, "
                "po_id, grn_id, match_status, bill_date, due_date, currency, subtotal, tax_total, tds_rate, tds_amount, "
                "grand_total, paid_amount, status, ref_type, ref_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '0.00', 'open', ?, ?, ?)",
                (
                    bill_id, tenant_id, company_id, bill_no, bill_type, vendor_id, vendor_name, vendor_invoice_no or "",
                    po_id, grn_id, match_status, bdate, ddate, currency, str(subtotal), str(tax_total),
                    str(round_money(tds_rate)), str(tds_amt), str(grand_total), ref_type, ref_id, now,
                ),
            )
            for pl in parsed_lines:
                self.db.execute(
                    "INSERT INTO fin_ap_bill_lines (id, tenant_id, bill_id, item_id, description, hsn_sac, qty, "
                    "unit_cost, tax_rate, tax_amount, line_total, account_code) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id("bll"), tenant_id, bill_id, pl["item_id"], pl["description"], pl["hsn_sac"],
                        pl["qty"], pl["unit_cost"], pl["tax_rate"], pl["tax_amount"], pl["line_total"], pl["account_code"],
                    ),
                )

            if auto_post and (subtotal + tax_total) > 0:
                j_lines: List[Dict[str, Any]] = []
                for acode, amt in debit_buckets.items():
                    j_lines.append({"account_code": acode, "debit": 0 if is_dn else float(amt), "credit": float(amt) if is_dn else 0, "cost_center_id": cost_center_id})
                if tax_total > 0:
                    j_lines.append({"account_code": "1300", "debit": 0 if is_dn else float(tax_total), "credit": float(tax_total) if is_dn else 0})
                if tds_amt > 0:
                    j_lines.append({"account_code": "2200", "debit": float(tds_amt) if is_dn else 0, "credit": 0 if is_dn else float(tds_amt)})
                j_lines.append({"account_code": "2000", "debit": float(grand_total) if is_dn else 0, "credit": 0 if is_dn else float(grand_total)})
                jrn = self.post_journal_entry(
                    tenant_id, company_id, j_lines,
                    description=f"{'Vendor Debit Note' if is_dn else 'Vendor Bill'} {bill_no} - {vendor_name}",
                    ref_type="ap_bill", ref_id=bill_id, entry_date=bdate, actor_id=actor_id, currency=currency,
                )
                self.db.execute("UPDATE fin_ap_bills SET journal_id = ? WHERE tenant_id = ? AND id = ?", (jrn["id"], tenant_id, bill_id))

            bill = self.get_ap_bill(tenant_id, bill_id)

        self.events.publish(events_schema.FINANCE_AP_BILL_CREATED, bill, tenant_id=tenant_id)
        return bill

    def get_ap_bill(self, tenant_id: str, bill_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM fin_ap_bills WHERE tenant_id = ? AND id = ?", (tenant_id, bill_id))
        if not row:
            raise KeyError(f"AP Bill not found: {bill_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM fin_ap_bill_lines WHERE tenant_id = ? AND bill_id = ?", (tenant_id, bill_id))
        row["balance_due"] = money_float(to_decimal(row["grand_total"]) - to_decimal(row["paid_amount"]))
        return row

    def list_ap_bills(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ? ORDER BY bill_date DESC, created_at DESC",
            (tenant_id, company_id),
        )
        for r in rows:
            r["balance_due"] = money_float(to_decimal(r["grand_total"]) - to_decimal(r["paid_amount"]))
        return rows

    # ── Payments & Direct Expenses ─────────────────────────────────────────
    def record_payment(
        self,
        tenant_id: str,
        company_id: str,
        direction: str,
        party_type: str,
        party_id: str,
        amount: float,
        invoice_id: Optional[str] = None,
        bill_id: Optional[str] = None,
        payment_mode: str = "bank_transfer",
        payment_date: Optional[str] = None,
        cheque_no: Optional[str] = None,
        pdc_maturity_date: Optional[str] = None,
        reference: str = "",
        bank_account_code: str = "1010",
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        self.ensure_default_coa(tenant_id, company_id)
        amt = round_money(amount)
        if amt <= 0:
            raise ValueError("Payment amount must be positive")
        pdate = payment_date or today_iso()
        status = "pdc_pending" if payment_mode == "pdc" else "cleared"
        pid = new_id("pay")

        with self.db.transaction(tenant_id):
            inv = None
            bill = None
            if invoice_id:
                inv = self.get_ar_invoice(tenant_id, invoice_id)
                if inv.get("invoice_type") == "credit_note":
                    raise ValueError("Cannot apply a payment against a credit note")
                inv_due = round_money(to_decimal(inv["grand_total"]) - to_decimal(inv["paid_amount"]))
                if amt > inv_due:
                    raise ValueError(f"Payment amount {amt} exceeds invoice balance due {inv_due}")
            if bill_id:
                bill = self.get_ap_bill(tenant_id, bill_id)
                if bill.get("bill_type") == "debit_note":
                    raise ValueError("Cannot apply a payment against a vendor debit note")
                bill_due = round_money(to_decimal(bill["grand_total"]) - to_decimal(bill["paid_amount"]))
                if amt > bill_due:
                    raise ValueError(f"Payment amount {amt} exceeds bill balance due {bill_due}")

            pno = self.custom_fields.next_number(tenant_id, company_id, "PAY")
            jrn_id = None
            if status == "cleared":
                if direction == "inbound":
                    j_lines = [
                        {"account_code": bank_account_code, "debit": float(amt), "credit": 0},
                        {"account_code": "1100", "debit": 0, "credit": float(amt)},
                    ]
                else:
                    j_lines = [
                        {"account_code": "2000", "debit": float(amt), "credit": 0},
                        {"account_code": bank_account_code, "debit": 0, "credit": float(amt)},
                    ]
                jrn = self.post_journal_entry(
                    tenant_id, company_id, j_lines,
                    description=f"Payment {pno} ({direction}) {reference}",
                    ref_type="payment", ref_id=pid, entry_date=pdate, actor_id=actor_id,
                )
                jrn_id = jrn["id"]

            self.db.execute(
                "INSERT INTO fin_payments (id, tenant_id, company_id, payment_no, direction, party_type, party_id, invoice_id, bill_id, "
                "payment_mode, cheque_no, pdc_maturity_date, amount, payment_date, status, journal_id, reference, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, tenant_id, company_id, pno, direction, party_type, party_id, invoice_id, bill_id, payment_mode, cheque_no, pdc_maturity_date, str(amt), pdate, status, jrn_id, reference, utc_now_iso()),
            )

            if inv and status == "cleared":
                new_paid = to_decimal(inv["paid_amount"]) + amt
                new_status = "paid" if new_paid >= to_decimal(inv["grand_total"]) else "partial"
                self.db.execute("UPDATE fin_ar_invoices SET paid_amount=?, status=? WHERE tenant_id = ? AND id=?", (str(round_money(new_paid)), new_status, tenant_id, invoice_id))
            if bill and status == "cleared":
                new_paid = to_decimal(bill["paid_amount"]) + amt
                new_status = "paid" if new_paid >= to_decimal(bill["grand_total"]) else "partial"
                self.db.execute("UPDATE fin_ap_bills SET paid_amount=?, status=? WHERE tenant_id = ? AND id=?", (str(round_money(new_paid)), new_status, tenant_id, bill_id))

            pay = self.db.fetchone("SELECT * FROM fin_payments WHERE tenant_id = ? AND id = ?", (tenant_id, pid))
            assert pay is not None
        self.events.publish(events_schema.FINANCE_PAYMENT_RECORDED, pay, tenant_id=tenant_id)
        return pay

    def money_account(self, tenant_id: str, company_id: str, mode: str, chosen: Optional[str] = None) -> str:
        """The cash or bank account a payment goes through. Cash goes to cash in hand, everything else to the main bank account, unless one is chosen."""
        if not chosen:
            return "1000" if mode == "cash" else "1010"
        banks = self.db.fetchall("SELECT gl_account_code FROM fin_bank_accounts WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        if chosen not in {"1000", "1010", *(b["gl_account_code"] for b in banks)}:
            raise ValueError("Choose a cash or bank account")
        return str(chosen)

    def use_credit(self, tenant_id: str, company_id: str, note_id: str, target_id: str, amount: Optional[float] = None, actor_id: str = "system") -> Dict[str, Any]:
        """Set a credit note against an invoice of the same customer, or a debit note against a bill of the same supplier.

        No journal is needed: the note already came off the customer's or supplier's balance when it was made.
        """
        for table, party, kind, note_type, name in (("fin_ar_invoices", "customer_id", "invoice_type", "credit_note", "invoice"), ("fin_ap_bills", "vendor_id", "bill_type", "debit_note", "bill")):
            query = f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND id = ?"
            with self.db.transaction(tenant_id):
                note = self.db.fetchone(query, (tenant_id, company_id, note_id))
                if not note or note[kind] != note_type:
                    continue
                target = self.db.fetchone(query, (tenant_id, company_id, target_id))
                if not target or target[party] != note[party] or target[kind] in (note_type, "proforma"):
                    raise ValueError(f"Choose an {name} of the same customer" if name == "invoice" else "Choose a bill of the same supplier")
                free = round_money(to_decimal(note["grand_total"]) - to_decimal(note["paid_amount"]))
                due = round_money(to_decimal(target["grand_total"]) - to_decimal(target["paid_amount"]))
                used = min(free, due) if amount is None else round_money(amount)
                if used <= 0:
                    raise ValueError("There is nothing left to set off")
                if used > free or used > due:
                    raise ValueError(f"Only {money_float(min(free, due)):.2f} can be set off")
                for row in (note, target):
                    settled = round_money(to_decimal(row["paid_amount"]) + used)
                    self.db.execute(
                        f"UPDATE {table} SET paid_amount = ?, status = ? WHERE tenant_id = ? AND id = ?",
                        (str(settled), "paid" if settled >= round_money(row["grand_total"]) else "partial", tenant_id, row["id"]),
                    )
                self.audit.log(tenant_id, actor_id, "finance.credit_used", table, target_id, new_values={"note": note_id, "amount": money_float(used)})
            return {"note_id": note_id, "target_id": target_id, "amount": money_float(used), "left_on_note": money_float(free - used), "still_due": money_float(due - used)}
        raise KeyError("Credit note not found")

    def record_expense(
        self,
        tenant_id: str,
        company_id: str,
        expense_account_code: str,
        amount: float,
        description: str,
        paid_from_account_code: str = "1010",
        cost_center_id: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.post_journal_entry(
            tenant_id=tenant_id,
            company_id=company_id,
            lines=[
                {"account_code": expense_account_code, "debit": amount, "credit": 0, "cost_center_id": cost_center_id, "description": description},
                {"account_code": paid_from_account_code, "debit": 0, "credit": amount, "description": description},
            ],
            description=description,
            ref_type=ref_type or "expense",
            ref_id=ref_id,
            actor_id=actor_id,
        )

    # ── Bank Management & Auto Reconciliation ──────────────────────────────
    def create_bank_account(self, tenant_id: str, company_id: str, name: str, account_no: str, bank_name: str = "", ifsc_swift: str = "", gl_account_code: str = "1010", opening_balance: float = 0.0) -> Dict[str, Any]:
        bid = new_id("bnk")
        self.db.execute(
            "INSERT INTO fin_bank_accounts (id, tenant_id, company_id, name, account_no, ifsc_swift, bank_name, gl_account_code, opening_balance, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, tenant_id, company_id, name, account_no, ifsc_swift, bank_name, gl_account_code, str(round_money(opening_balance)), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM fin_bank_accounts WHERE id = ?", (bid,))
        assert row is not None
        return row

    def import_and_reconcile_statements(self, tenant_id: str, company_id: str, bank_account_id: str, lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        matched = 0
        unmatched = 0
        for ln in lines:
            amt = round_money(ln["amount"])
            expected_dir = "inbound" if amt > 0 else "outbound"
            abs_amt = abs(amt)
            cand = self.db.fetchone(
                "SELECT id FROM fin_payments WHERE tenant_id = ? AND company_id = ? AND direction = ? "
                "AND CAST(amount AS REAL) = ? AND status = 'cleared' LIMIT 1",
                (tenant_id, company_id, expected_dir, float(abs_amt)),
            )
            reconciled = 1 if cand else 0
            if cand:
                matched += 1
            else:
                unmatched += 1
            self.db.execute(
                "INSERT INTO fin_bank_statements (id, tenant_id, company_id, bank_account_id, txn_date, description, reference, amount, reconciled, matched_payment_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id("bstmt"), tenant_id, company_id, bank_account_id, ln.get("txn_date", today_iso()),
                    ln.get("description", ""), ln.get("reference", ""), str(amt), reconciled,
                    cand["id"] if cand else None, utc_now_iso(),
                ),
            )
        return {"imported": len(lines), "matched": matched, "unmatched": unmatched}

    # ── Cost Centers & Budgets ─────────────────────────────────────────────
    def create_cost_center(self, tenant_id: str, company_id: str, code: str, name: str, department: str = "") -> Dict[str, Any]:
        cid = new_id("cc")
        self.db.execute(
            "INSERT INTO fin_cost_centers (id, tenant_id, company_id, code, name, department, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, tenant_id, company_id, code.upper(), name, department, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM fin_cost_centers WHERE id = ?", (cid,))
        assert row is not None
        return row

    def set_budget(self, tenant_id: str, company_id: str, cost_center_id: str, account_code: str, period_name: str, allocated_amount: float, alert_threshold_pct: float = 80.0) -> Dict[str, Any]:
        bid = new_id("bdg")
        self.db.execute(
            "INSERT INTO fin_budgets (id, tenant_id, company_id, cost_center_id, account_code, period_name, allocated_amount, alert_threshold_pct, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, tenant_id, company_id, cost_center_id, account_code, period_name, str(round_money(allocated_amount)), alert_threshold_pct, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM fin_budgets WHERE id = ?", (bid,))
        assert row is not None
        return row

    def get_cost_center_summary(self, tenant_id: str, company_id: str, cost_center_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if cost_center_id:
            ccs = self.db.fetchall("SELECT * FROM fin_cost_centers WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, cost_center_id))
        else:
            ccs = self.db.fetchall("SELECT * FROM fin_cost_centers WHERE tenant_id = ? AND company_id = ? ORDER BY code ASC", (tenant_id, company_id))
        summary: List[Dict[str, Any]] = []
        for cc in ccs:
            jlines = self.db.fetchall(
                "SELECT debit, credit FROM fin_journal_lines WHERE tenant_id = ? AND company_id = ? AND cost_center_id = ?",
                (tenant_id, company_id, cc["id"]),
            )
            actual = sum((to_decimal(j["debit"]) - to_decimal(j["credit"]) for j in jlines), Decimal("0.00"))
            budgets = self.db.fetchall(
                "SELECT allocated_amount, alert_threshold_pct FROM fin_budgets WHERE tenant_id = ? AND company_id = ? AND cost_center_id = ?",
                (tenant_id, company_id, cc["id"]),
            )
            allocated = sum((to_decimal(b["allocated_amount"]) for b in budgets), Decimal("0.00"))
            util_pct = float((actual / allocated) * Decimal("100")) if allocated > 0 else 0.0
            summary.append(
                {
                    "cost_center_id": cc["id"],
                    "code": cc["code"],
                    "name": cc["name"],
                    "actual_spend": money_float(actual),
                    "budget_allocated": money_float(allocated),
                    "variance": money_float(allocated - actual),
                    "utilization_pct": round(util_pct, 2),
                    "over_budget": allocated > 0 and actual > allocated,
                }
            )
        return summary

    # ── Fixed Assets & Depreciation ────────────────────────────────────────
    def create_fixed_asset(
        self,
        tenant_id: str,
        company_id: str,
        asset_code: str,
        name: str,
        category: str,
        purchase_date: str,
        purchase_cost: float,
        salvage_value: float = 0.0,
        useful_life_years: int = 5,
        depreciation_method: str = "SLM",
        wdv_rate_pct: float = 15.0,
        custodian: str = "",
        location: str = "",
        post_capitalization: bool = False,
    ) -> Dict[str, Any]:
        aid = new_id("ast")
        self.db.execute(
            "INSERT INTO fin_fixed_assets (id, tenant_id, company_id, asset_code, name, category, purchase_date, purchase_cost, "
            "salvage_value, useful_life_years, depreciation_method, wdv_rate_pct, custodian, location, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                aid, tenant_id, company_id, asset_code.upper(), name, category, purchase_date,
                str(round_money(purchase_cost)), str(round_money(salvage_value)), max(1, useful_life_years),
                depreciation_method.upper(), wdv_rate_pct, custodian, location, utc_now_iso(),
            ),
        )
        if post_capitalization and purchase_cost > 0:
            self.post_journal_entry(
                tenant_id, company_id,
                [{"account_code": "1400", "debit": purchase_cost, "credit": 0}, {"account_code": "1010", "debit": 0, "credit": purchase_cost}],
                description=f"Asset Capitalization: {asset_code} - {name}",
                ref_type="fixed_asset", ref_id=aid, entry_date=purchase_date,
            )
        row = self.db.fetchone("SELECT * FROM fin_fixed_assets WHERE id = ?", (aid,))
        assert row is not None
        return row

    def run_depreciation(self, tenant_id: str, company_id: str, asset_id: str, period_date: Optional[str] = None, actor_id: str = "system") -> Dict[str, Any]:
        asset = self.db.fetchone("SELECT * FROM fin_fixed_assets WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, asset_id))
        if not asset:
            raise KeyError(f"Asset not found: {asset_id}")
        cost = to_decimal(asset["purchase_cost"])
        salvage = to_decimal(asset["salvage_value"])
        accum = to_decimal(asset["accumulated_depreciation"])
        book = cost - accum
        if book <= salvage:
            raise ValueError("Asset is already fully depreciated")
        # The charge below is for a whole year, so one asset can take it only once in a financial year (1 April to 31 March).
        pdate = period_date or today_iso()
        year = int(pdate[:4]) - (pdate[5:7] < "04")
        if self.db.fetchone("SELECT id FROM fin_depreciation_entries WHERE tenant_id = ? AND asset_id = ? AND period_date >= ? AND period_date <= ?", (tenant_id, asset_id, f"{year}-04-01", f"{year + 1}-03-31")):
            raise ValueError("Depreciation for this year is in the books already")

        if asset["depreciation_method"] == "WDV":
            dep = round_money(book * to_decimal(asset["wdv_rate_pct"]) / Decimal("100"))
        else:
            dep = round_money((cost - salvage) / Decimal(str(asset["useful_life_years"])))
        if book - dep < salvage:
            dep = round_money(book - salvage)

        with self.db.transaction(tenant_id):
            jrn = self.post_journal_entry(
                tenant_id, company_id,
                [{"account_code": "6200", "debit": float(dep), "credit": 0}, {"account_code": "1410", "debit": 0, "credit": float(dep)}],
                description=f"Depreciation ({asset['depreciation_method']}) - {asset['asset_code']}",
                ref_type="depreciation", ref_id=asset_id, entry_date=pdate, actor_id=actor_id,
            )
            new_accum = round_money(accum + dep)
            new_book = round_money(cost - new_accum)
            self.db.execute("UPDATE fin_fixed_assets SET accumulated_depreciation = ? WHERE tenant_id = ? AND id = ?", (str(new_accum), tenant_id, asset_id))
            de_id = new_id("dep")
            self.db.execute(
                "INSERT INTO fin_depreciation_entries (id, tenant_id, company_id, asset_id, period_date, amount, book_value_after, journal_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (de_id, tenant_id, company_id, asset_id, pdate, str(dep), str(new_book), jrn["id"], utc_now_iso()),
            )
        return {"asset_id": asset_id, "depreciation_amount": money_float(dep), "accumulated_depreciation": money_float(new_accum), "book_value_after": money_float(new_book), "journal_id": jrn["id"]}

    # ── Aging, Tax / GST Compliance & Financial Statements ─────────────────
    def get_aging_report(self, tenant_id: str, company_id: str, side: str = "ar") -> Dict[str, Any]:
        today = dt.date.today()
        table = "fin_ar_invoices" if side == "ar" else "fin_ap_bills"
        rows = self.db.fetchall(
            f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND status IN ('open', 'partial', 'overdue')",
            (tenant_id, company_id),
        )
        buckets = {"current": Decimal("0"), "1_30": Decimal("0"), "31_60": Decimal("0"), "61_90": Decimal("0"), "90_plus": Decimal("0")}
        details: List[Dict[str, Any]] = []
        for r in rows:
            if side == "ar" and r.get("invoice_type") == "proforma":
                continue
            bal = to_decimal(r["grand_total"]) - to_decimal(r["paid_amount"])
            if bal <= 0:
                continue
            is_credit_contra = (side == "ar" and r.get("invoice_type") == "credit_note") or (side == "ap" and r.get("bill_type") == "debit_note")
            if is_credit_contra:
                buckets["current"] -= bal
                details.append({
                    "id": r["id"],
                    "party": r.get("customer_name") or r.get("vendor_name"),
                    "due_date": r["due_date"],
                    "days_overdue": 0,
                    "bucket": "current",
                    "balance": -money_float(bal),
                })
                continue
            due = dt.date.fromisoformat(r["due_date"])
            days_over = (today - due).days
            if days_over <= 0:
                b = "current"
            elif days_over <= 30:
                b = "1_30"
            elif days_over <= 60:
                b = "31_60"
            elif days_over <= 90:
                b = "61_90"
            else:
                b = "90_plus"
            buckets[b] += bal
            details.append({"id": r["id"], "party": r.get("customer_name") or r.get("vendor_name"), "due_date": r["due_date"], "days_overdue": max(0, days_over), "bucket": b, "balance": money_float(bal)})
        return {"side": side, "buckets": {k: money_float(v) for k, v in buckets.items()}, "items": details}

    def get_gst_summary(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        ar = self.db.fetchall("SELECT subtotal, cgst_total, sgst_total, igst_total, tax_total, invoice_type FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        ap = self.db.fetchall("SELECT subtotal, tax_total, tds_amount, bill_type FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))
        out_tax = Decimal("0")
        out_cgst = Decimal("0")
        out_sgst = Decimal("0")
        out_igst = Decimal("0")
        out_taxable = Decimal("0")
        for r in ar:
            if r["invoice_type"] in ("proforma", "opening_balance"):
                continue
            sign = Decimal("-1") if r["invoice_type"] == "credit_note" else Decimal("1")
            out_taxable += sign * to_decimal(r["subtotal"])
            out_tax += sign * to_decimal(r["tax_total"])
            out_cgst += sign * to_decimal(r["cgst_total"])
            out_sgst += sign * to_decimal(r["sgst_total"])
            out_igst += sign * to_decimal(r["igst_total"])
        in_tax = Decimal("0")
        in_taxable = Decimal("0")
        tds_total = Decimal("0")
        for b in ap:
            if b.get("bill_type") == "opening_balance":
                continue
            sign = Decimal("-1") if b.get("bill_type") == "debit_note" else Decimal("1")
            in_tax += sign * to_decimal(b["tax_total"])
            in_taxable += sign * to_decimal(b["subtotal"])
            tds_total += sign * to_decimal(b["tds_amount"])
        return {
            "gstr1_outward_supplies": {"taxable_value": money_float(out_taxable), "cgst": money_float(out_cgst), "sgst": money_float(out_sgst), "igst": money_float(out_igst), "total_output_tax": money_float(out_tax)},
            "gstr2b_itc": {"taxable_purchases": money_float(in_taxable), "eligible_itc": money_float(in_tax)},
            "gstr3b_net_payable": money_float(out_tax - in_tax),
            "tds_payable": money_float(tds_total),
        }

    def trial_balance(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        rows: List[Dict[str, Any]] = []
        tot_dr = Decimal("0")
        tot_cr = Decimal("0")
        for bal in self.get_account_balances(tenant_id, company_id).values():
            if bal["debit"] == 0 and bal["credit"] == 0:
                continue
            tot_dr += to_decimal(bal["debit"])
            tot_cr += to_decimal(bal["credit"])
            rows.append(bal)
        return {
            "accounts": rows,
            "total_debit": money_float(tot_dr),
            "total_credit": money_float(tot_cr),
            "balanced": round_money(tot_dr) == round_money(tot_cr),
        }

    def financial_statements(self, tenant_id: str, company_id: str) -> Dict[str, Any]:
        tb = self.trial_balance(tenant_id, company_id)
        totals: Dict[str, Decimal] = {"asset": Decimal("0"), "liability": Decimal("0"), "equity": Decimal("0"), "revenue": Decimal("0"), "cogs": Decimal("0"), "expense": Decimal("0")}
        current_assets = Decimal("0")
        current_liabilities = Decimal("0")
        for row in tb["accounts"]:
            bal = to_decimal(row["balance"])
            totals[row["account_type"]] += bal
            code = str(row["account_code"])
            name_l = str(row["account_name"]).lower()
            if row["account_type"] == "asset":
                is_non_current = code.startswith(("14", "15", "16", "17", "18", "19")) or any(
                    k in name_l for k in ("fixed asset", "accumulated depreciation", "non-current", "intangible")
                )
                if not is_non_current:
                    current_assets += bal
            elif row["account_type"] == "liability":
                is_non_current = code.startswith(("25", "26", "27", "28", "29")) or any(
                    k in name_l for k in ("long-term", "long term", "non-current")
                )
                if not is_non_current:
                    current_liabilities += bal

        gross_profit = totals["revenue"] - totals["cogs"]
        net_profit = gross_profit - totals["expense"]
        assets = totals["asset"]
        liabilities = totals["liability"]
        equity = totals["equity"] + net_profit

        gross_margin = float((gross_profit / totals["revenue"]) * Decimal("100")) if totals["revenue"] > 0 else 0.0
        net_margin = float((net_profit / totals["revenue"]) * Decimal("100")) if totals["revenue"] > 0 else 0.0
        current_ratio = float(current_assets / current_liabilities) if current_liabilities > 0 else 0.0

        balances = self.get_account_balances(tenant_id, company_id)
        cash_bal = balances["1000"]["balance"] + balances["1010"]["balance"]
        return {
            "profit_and_loss": {
                "revenue": money_float(totals["revenue"]),
                "cogs": money_float(totals["cogs"]),
                "gross_profit": money_float(gross_profit),
                "operating_expenses": money_float(totals["expense"]),
                "net_profit": money_float(net_profit),
            },
            "balance_sheet": {
                "current_assets": money_float(current_assets),
                "current_liabilities": money_float(current_liabilities),
                "total_assets": money_float(assets),
                "total_liabilities": money_float(liabilities),
                "total_equity_including_profit": money_float(equity),
                "balanced": round_money(assets) == round_money(liabilities + equity),
            },
            "cash_position": money_float(cash_bal),
            "ratios": {
                "gross_margin_pct": round(gross_margin, 2),
                "net_margin_pct": round(net_margin, 2),
                "current_ratio": round(current_ratio, 2),
            },
            "trial_balance_balanced": tb["balanced"],
        }
