from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Tuple

from packages.core.utils import money_float, qty_float, round_money, to_decimal
from packages.modules.documents.india import state_label

ZERO = Decimal("0")
# Balances brought in from an earlier system are owed money, not sales or purchases of this one.
NOT_SALES = ("proforma", "opening_balance")
DEAD = ("draft", "cancelled")


def _sign(kind: str) -> int:
    return -1 if kind in ("credit_note",) else 1


class ReportsService:
    """Figures for a period, read from the invoices, bills, payments, stock ledger and journals."""

    def __init__(self, db: Any) -> None:
        self.db = db

    @staticmethod
    def period(start: str, end: str) -> Tuple[str, str]:
        try:
            first, last = dt.date.fromisoformat(start), dt.date.fromisoformat(end)
        except ValueError:
            raise ValueError("Choose the first and last day of the period")
        if last < first:
            raise ValueError("The last day is before the first day")
        return first.isoformat(), last.isoformat()

    # ── What was sold and bought ──────────────────────────────────────────
    def _invoices(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND issue_date >= ? AND issue_date <= ? ORDER BY issue_date, invoice_no",
            (tenant_id, company_id, start, end),
        )
        return [r for r in rows if r["invoice_type"] not in NOT_SALES and r["status"] not in DEAD]

    def _bills(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT b.*, v.gstin_tax_id AS vendor_gstin FROM fin_ap_bills b LEFT JOIN proc_vendors v ON v.tenant_id = b.tenant_id AND v.id = b.vendor_id "
            "WHERE b.tenant_id = ? AND b.company_id = ? AND b.bill_date >= ? AND b.bill_date <= ? ORDER BY b.bill_date, b.bill_no",
            (tenant_id, company_id, start, end),
        )
        return [r for r in rows if r["bill_type"] != "opening_balance" and r["status"] not in DEAD]

    def _invoice_lines(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        return self.db.fetchall(
            "SELECT l.*, it.uom, it.name AS item_name, it.sku FROM fin_ar_invoice_lines l "
            "JOIN fin_ar_invoices i ON i.tenant_id = l.tenant_id AND i.id = l.invoice_id "
            "LEFT JOIN inv_items it ON it.tenant_id = l.tenant_id AND it.id = l.item_id "
            "WHERE i.tenant_id = ? AND i.company_id = ? AND i.issue_date >= ? AND i.issue_date <= ?",
            (tenant_id, company_id, start, end),
        )

    @staticmethod
    def _split(invoice: Dict[str, Any], tax: Decimal, seen: Dict[str, Decimal]) -> Tuple[Decimal, Decimal, Decimal]:
        """CGST, SGST and IGST in this part of an invoice. The parts add up to the invoice's own split; `seen` keeps the tax so far."""
        if invoice["company_state"] != invoice["place_of_supply"]:
            return ZERO, ZERO, tax
        before = seen.get(invoice["id"], ZERO)
        seen[invoice["id"]] = before + tax
        half = round_money((before + tax) / 2) - round_money(before / 2)
        return half, tax - half, ZERO

    # ── GST ───────────────────────────────────────────────────────────────
    def gst(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        start, end = self.period(start, end)
        invoices = {i["id"]: i for i in self._invoices(tenant_id, company_id, start, end)}
        by_rate: Dict[Tuple[str, Decimal], List[Decimal]] = {}
        hsn: Dict[Tuple[str, str, Decimal], Dict[str, Any]] = {}
        seen_hsn: Dict[str, Decimal] = {}
        seen_rate: Dict[str, Decimal] = {}
        for line in self._invoice_lines(tenant_id, company_id, start, end):
            inv = invoices.get(line["invoice_id"])
            if not inv:
                continue
            tax, rate = to_decimal(line["tax_amount"]), to_decimal(line["tax_rate"])
            taxable = to_decimal(line["line_total"]) - tax
            sums = by_rate.setdefault((inv["id"], rate), [ZERO, ZERO])
            sums[0] += taxable
            sums[1] += tax
            sign = _sign(inv["invoice_type"])
            row = hsn.setdefault((line["hsn_sac"], line["uom"] or "", rate), {"description": line["item_name"] or line["description"], "qty": ZERO, "taxable": ZERO, "cgst": ZERO, "sgst": ZERO, "igst": ZERO})
            row["qty"] += sign * to_decimal(line["qty"])
            row["taxable"] += sign * taxable
            for key, part in zip(("cgst", "sgst", "igst"), self._split(inv, tax, seen_hsn)):
                row[key] += sign * part

        registered: List[Dict[str, Any]] = []
        credits: List[Dict[str, Any]] = []
        consumers: Dict[Tuple[str, Decimal], Dict[str, Any]] = {}
        for (invoice_id, rate), (taxable, tax) in sorted(by_rate.items(), key=lambda kv: (invoices[kv[0][0]]["issue_date"], invoices[kv[0][0]]["invoice_no"], kv[0][1])):
            inv = invoices[invoice_id]
            cgst, sgst, igst = self._split(inv, tax, seen_rate)
            amounts = {"rate": float(rate), "taxable": money_float(taxable), "cgst": money_float(cgst), "sgst": money_float(sgst), "igst": money_float(igst)}
            row = {
                "id": inv["id"], "gstin": inv["customer_gstin"], "customer": inv["customer_name"], "invoice_no": inv["invoice_no"], "date": inv["issue_date"],
                "place": state_label(inv["place_of_supply"]), "total": money_float(inv["grand_total"]), **amounts,
            }
            if inv["invoice_type"] == "credit_note":
                credits.append(row)
            elif inv["customer_gstin"]:
                registered.append(row)
            else:
                group = consumers.setdefault((row["place"], rate), {"place": row["place"], "rate": float(rate), "taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "igst": 0.0, "count": 0})
                group["count"] += 1
                for key in ("taxable", "cgst", "sgst", "igst"):
                    group[key] = money_float(to_decimal(group[key]) + to_decimal(amounts[key]))

        output = {key: ZERO for key in ("subtotal", "cgst_total", "sgst_total", "igst_total", "tax_total")}
        for inv in invoices.values():
            for key in output:
                output[key] += _sign(inv["invoice_type"]) * to_decimal(inv[key])
        purchases, credit, tds = ZERO, ZERO, ZERO
        for bill in self._bills(tenant_id, company_id, start, end):
            sign = -1 if bill["bill_type"] == "debit_note" else 1
            purchases += sign * to_decimal(bill["subtotal"])
            credit += sign * to_decimal(bill["tax_total"])
            tds += sign * to_decimal(bill["tds_amount"])
        # GST on running costs that reached the accounts without a supplier bill. It can't be claimed until there is one.
        unbilled = sum((to_decimal(r["debit"]) - to_decimal(r["credit"]) for r in self.db.fetchall(
            "SELECT l.debit, l.credit FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id WHERE j.tenant_id = ? AND j.company_id = ? "
            "AND j.status = 'posted' AND l.account_code = '1300' AND j.entry_date >= ? AND j.entry_date <= ? AND j.ref_type NOT IN ('ap_bill', 'tax_payment')", (tenant_id, company_id, start, end))), ZERO)
        return {
            "start": start, "end": end,
            "sales": {k: money_float(v) for k, v in zip(("taxable", "cgst", "sgst", "igst", "tax"), output.values())},
            "purchases": {"taxable": money_float(purchases), "credit": money_float(credit), "unbilled": money_float(unbilled)},
            "net": money_float(output["tax_total"] - credit), "tds": money_float(tds),
            "registered": registered, "consumers": sorted(consumers.values(), key=lambda r: (r["place"], r["rate"])), "credit_notes": credits,
            "hsn": [
                {"hsn": code, "uom": uom, "rate": float(rate), "description": r["description"], "qty": qty_float(r["qty"]), **{k: money_float(r[k]) for k in ("taxable", "cgst", "sgst", "igst")}}
                for (code, uom, rate), r in sorted(hsn.items(), key=lambda kv: kv[0])
            ],
            "no_hsn": sum(1 for code, _, _ in hsn if not code),
        }

    # ── Registers ─────────────────────────────────────────────────────────
    def sales_register(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        start, end = self.period(start, end)
        rows = []
        for i in self._invoices(tenant_id, company_id, start, end):
            sign = _sign(i["invoice_type"])
            rows.append({
                "id": i["id"], "doc": "invoice", "date": i["issue_date"], "no": i["invoice_no"], "kind": i["invoice_type"], "party": i["customer_name"], "gstin": i["customer_gstin"],
                "taxable": sign * money_float(i["subtotal"]), "cgst": sign * money_float(i["cgst_total"]), "sgst": sign * money_float(i["sgst_total"]),
                "igst": sign * money_float(i["igst_total"]), "total": sign * money_float(i["grand_total"]),
            })
        return rows

    def purchase_register(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        start, end = self.period(start, end)
        rows = []
        for b in self._bills(tenant_id, company_id, start, end):
            sign = -1 if b["bill_type"] == "debit_note" else 1
            rows.append({
                "date": b["bill_date"], "no": b["bill_no"], "their_no": b["vendor_invoice_no"], "kind": b["bill_type"], "party": b["vendor_name"], "gstin": b["vendor_gstin"] or "",
                "taxable": sign * money_float(b["subtotal"]), "tax": sign * money_float(b["tax_total"]), "tds": sign * money_float(b["tds_amount"]), "total": sign * money_float(b["grand_total"]),
            })
        return rows

    # ── Statements ────────────────────────────────────────────────────────
    def balances(self, tenant_id: str, company_id: str, side: str) -> List[Dict[str, Any]]:
        """Everyone with an account, and what stands between you. More than zero is owed to you by a customer, or by you to a supplier."""
        parties = self._parties(tenant_id, company_id, side)
        totals: Dict[str, Decimal] = {}
        for e in self._entries(tenant_id, company_id, side):
            totals[e["party_id"]] = totals.get(e["party_id"], ZERO) + e["amount"]
        return sorted(({**p, "balance": money_float(totals.get(p["id"], ZERO))} for p in parties), key=lambda p: (-abs(p["balance"]), p["name"]))

    def statement(self, tenant_id: str, company_id: str, side: str, party_id: str, start: str, end: str) -> Dict[str, Any]:
        start, end = self.period(start, end)
        party = next((p for p in self._parties(tenant_id, company_id, side) if p["id"] == party_id), None)
        if not party:
            raise KeyError("Account not found")
        entries = [e for e in self._entries(tenant_id, company_id, side, party_id) if e["date"] <= end]
        opening = balance = sum((e["amount"] for e in entries if e["date"] < start), ZERO)
        rows = []
        for e in entries:
            if e["date"] < start:
                continue
            balance += e["amount"]
            rows.append({
                "date": e["date"], "no": e["no"], "what": e["what"], "doc": e["doc"], "id": e["id"],
                "added": money_float(max(e["amount"], ZERO)), "settled": money_float(max(-e["amount"], ZERO)), "balance": money_float(balance),
            })
        return {"party": party, "side": side, "start": start, "end": end, "opening": money_float(opening), "closing": money_float(balance), "entries": rows}

    def _parties(self, tenant_id: str, company_id: str, side: str) -> List[Dict[str, Any]]:
        if side == "customer":
            sql = "SELECT id, code, name, phone, gstin FROM sales_customers"
        elif side == "vendor":
            sql = "SELECT id, code, name, phone, gstin_tax_id AS gstin FROM proc_vendors"
        else:
            raise ValueError("Choose customers or suppliers")
        return self.db.fetchall(f"{sql} WHERE tenant_id = ? AND company_id = ? ORDER BY name", (tenant_id, company_id))

    def _entries(self, tenant_id: str, company_id: str, side: str, party_id: str = "") -> List[Dict[str, Any]]:
        """All that changed an account, oldest first. An amount above zero adds to the debt."""
        key = (tenant_id, company_id) + ((party_id,) if party_id else ())
        only = (lambda column: f" AND {column} = ?") if party_id else (lambda column: "")
        out = []
        if side == "customer":
            for i in self.db.fetchall("SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ?" + only("customer_id"), key):
                if i["invoice_type"] == "proforma" or i["status"] in DEAD:
                    continue
                what = {"credit_note": "Credit note", "opening_balance": "Balance brought in"}.get(i["invoice_type"], "Invoice")
                out.append((i["issue_date"], 0, i["created_at"], {"party_id": i["customer_id"], "id": i["id"], "doc": "invoice", "no": i["invoice_no"], "what": what, "amount": _sign(i["invoice_type"]) * to_decimal(i["grand_total"])}))
        else:
            for b in self.db.fetchall("SELECT * FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ?" + only("vendor_id"), key):
                if b["status"] in DEAD:
                    continue
                what = {"debit_note": "Debit note", "opening_balance": "Balance brought in"}.get(b["bill_type"], f"Bill, their no. {b['vendor_invoice_no']}" if b["vendor_invoice_no"] else "Bill")
                sign = -1 if b["bill_type"] == "debit_note" else 1
                out.append((b["bill_date"], 0, b["created_at"], {"party_id": b["vendor_id"], "id": b["id"], "doc": "", "no": b["bill_no"], "what": what, "amount": sign * to_decimal(b["grand_total"])}))
        adds = "outbound" if side == "customer" else "inbound"  # money going the other way, such as a refund
        for p in self.db.fetchall("SELECT * FROM fin_payments WHERE tenant_id = ? AND company_id = ? AND status = 'cleared' AND party_type = '" + side + "'" + only("party_id"), key):
            sign = 1 if p["direction"] == adds else -1
            way = "TDS kept back" if p["payment_mode"] == "tds" else f"{'Received' if p['direction'] == 'inbound' else 'Paid'} by {p['payment_mode'].replace('_', ' ')}"
            what = way + (f", {p['reference']}" if p["reference"] else "")
            out.append((p["payment_date"], 1, p["created_at"], {"party_id": p["party_id"], "id": p["id"], "doc": "receipt", "no": p["payment_no"], "what": what, "amount": sign * to_decimal(p["amount"])}))
        out.sort(key=lambda e: (*e[:3], (e[3]["amount"] < 0) == (e[1] == 0)))  # in the same second, a bill comes before its credit note
        return [{"date": e[0], **e[3]} for e in out]

    # ── Profit ────────────────────────────────────────────────────────────
    def profit(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        start, end = self.period(start, end)
        rows = self.db.fetchall(
            "SELECT l.account_code, a.name, a.account_type, l.debit, l.credit FROM fin_journal_lines l "
            "JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id "
            "JOIN fin_accounts a ON a.tenant_id = l.tenant_id AND a.company_id = l.company_id AND a.code = l.account_code "
            "WHERE l.tenant_id = ? AND l.company_id = ? AND j.entry_date >= ? AND j.entry_date <= ? AND a.account_type IN ('revenue', 'cogs', 'expense')",
            (tenant_id, company_id, start, end),
        )
        accounts: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            acc = accounts.setdefault(r["account_code"], {"code": r["account_code"], "name": r["name"], "type": r["account_type"], "amount": ZERO})
            change = to_decimal(r["credit"]) - to_decimal(r["debit"])
            acc["amount"] += change if r["account_type"] == "revenue" else -change
        total = {kind: sum((a["amount"] for a in accounts.values() if a["type"] == kind), ZERO) for kind in ("revenue", "cogs", "expense")}
        return {
            "start": start, "end": end,
            "accounts": [{**a, "amount": money_float(a["amount"])} for _, a in sorted(accounts.items()) if a["amount"]],
            "revenue": money_float(total["revenue"]), "cost_of_goods": money_float(total["cogs"]), "gross": money_float(total["revenue"] - total["cogs"]),
            "expenses": money_float(total["expense"]), "net": money_float(total["revenue"] - total["cogs"] - total["expense"]),
            "items": self._item_profit(tenant_id, company_id, start, end),
        }

    def _item_profit(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        """Sales of each item before GST, against what the units sold cost."""
        invoices = {i["id"]: i for i in self._invoices(tenant_id, company_id, start, end)}
        items: Dict[str, Dict[str, Any]] = {}
        for line in self._invoice_lines(tenant_id, company_id, start, end):
            inv = invoices.get(line["invoice_id"])
            if not inv or not line["item_id"]:
                continue
            row = items.setdefault(line["item_id"], {"id": line["item_id"], "name": line["item_name"] or line["description"], "sku": line["sku"] or "", "uom": line["uom"] or "", "qty": ZERO, "sales": ZERO, "cost": ZERO})
            sign = _sign(inv["invoice_type"])
            row["qty"] += sign * to_decimal(line["qty"])
            row["sales"] += sign * (to_decimal(line["line_total"]) - to_decimal(line["tax_amount"]))
        for e in self.db.fetchall(
            "SELECT item_id, total_value FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND ref_type IN ('delivery', 'pos', 'rma') AND SUBSTR(created_at, 1, 10) >= ? AND SUBSTR(created_at, 1, 10) <= ?",
            (tenant_id, company_id, start, end),
        ):
            if e["item_id"] in items:
                items[e["item_id"]]["cost"] -= to_decimal(e["total_value"])
        out = []
        for row in items.values():
            gain = row["sales"] - row["cost"]
            out.append({**row, "qty": qty_float(row["qty"]), "sales": money_float(row["sales"]), "cost": money_float(row["cost"]), "profit": money_float(gain), "margin": round(float(gain / row["sales"] * 100), 1) if row["sales"] > 0 else None})
        return sorted(out, key=lambda r: -r["profit"])
