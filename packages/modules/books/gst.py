"""GSTR-1 and GSTR-3B working figures for one month, with a file for the accountant to check and upload.

Rules were checked in December 2026 against tutorial.gst.gov.in: sales to consumers in another state are listed one by one above
Rs 1,00,000 from August 2024; the HSN summary has separate parts for registered and unregistered buyers, and the list of documents is required, from May 2025.
Nothing here is sent to the government.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from decimal import Decimal
from typing import Any, Dict, List, Tuple

from packages.core.utils import money_float, qty_float, round_money, to_decimal, utc_now_iso
from packages.modules.documents.india import state_label, validate_gstin

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst")
TAX_CODES = {"cgst": "2110", "sgst": "2120", "igst": "2130"}
SKIP = ("proforma", "opening_balance")
DEAD = ("draft", "cancelled")
LARGE = (("2024-08-01", Decimal("100000")), ("2017-07-01", Decimal("250000")))  # from this day, above this value
RATES = tuple(Decimal(r) for r in ("0", "0.1", "0.25", "1", "1.5", "3", "5", "6", "7.5", "12", "18", "28", "40"))
UNITS = {
    "PCS": "PCS", "PC": "PCS", "PIECE": "PCS", "PIECES": "PCS", "NOS": "NOS", "NO": "NOS", "UNIT": "UNT", "UNITS": "UNT", "EA": "NOS", "KG": "KGS", "KGS": "KGS", "G": "GMS", "GM": "GMS", "GMS": "GMS",
    "MT": "MTS", "TON": "TON", "TONNE": "MTS", "QTL": "QTL", "MTR": "MTR", "M": "MTR", "METER": "MTR", "CM": "CMS", "KM": "KME", "SQM": "SQM", "SQF": "SQF", "SQFT": "SQF", "CBM": "CBM",
    "L": "LTR", "LTR": "LTR", "LITRE": "LTR", "ML": "MLT", "BOX": "BOX", "BAG": "BAG", "BAGS": "BAG", "BTL": "BTL", "BOTTLE": "BTL", "CAN": "CAN", "CTN": "CTN", "DOZ": "DOZ", "DOZEN": "DOZ",
    "DRM": "DRM", "DRUM": "DRM", "PAC": "PAC", "PACK": "PAC", "PKT": "PAC", "PAIR": "PRS", "PRS": "PRS", "ROL": "ROL", "ROLL": "ROL", "SET": "SET", "SETS": "SET", "TUB": "TUB", "BDL": "BDL", "BUNDLE": "BDL",
}


def month(period: Any) -> Tuple[str, str]:
    m = re.fullmatch(r"(\d{4})-(\d{2})", str(period or ""))
    if not m or not 1 <= int(m[2]) <= 12:
        raise ValueError("Choose a month")
    return f"{period}-01", f"{period}-{calendar.monthrange(int(m[1]), int(m[2]))[1]:02d}"


def _zero() -> Dict[str, Decimal]:
    return {"taxable": ZERO, "igst": ZERO, "cgst": ZERO, "sgst": ZERO}


def _add(into: Dict[str, Any], part: Dict[str, Any], sign: int = 1) -> None:
    for key in ("taxable",) + HEADS:
        into[key] += sign * part[key]


def _money(values: Dict[str, Any]) -> Dict[str, Any]:
    return {k: money_float(v) if isinstance(v, Decimal) else v for k, v in values.items()}


class GstReturns:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.db = services["db"]
        self.books = services["books"]
        self.tenancy = services["tenancy"]
        self.audit = services["audit"]
        self.services = services

    # ── Sales documents, with each line's share of the tax ────────────────
    def _sales(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        docs = [d for d in self.db.fetchall(
            "SELECT * FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND issue_date >= ? AND issue_date <= ? ORDER BY issue_date, invoice_no",
            (tenant_id, company_id, start, end),
        ) if d["invoice_type"] not in SKIP and d["status"] not in DEAD]
        lines: Dict[str, List[Dict[str, Any]]] = {}
        for ln in self.db.fetchall(
            "SELECT l.*, it.uom, it.name AS item_name FROM fin_ar_invoice_lines l JOIN fin_ar_invoices i ON i.tenant_id = l.tenant_id AND i.id = l.invoice_id "
            "LEFT JOIN inv_items it ON it.tenant_id = l.tenant_id AND it.id = l.item_id WHERE i.tenant_id = ? AND i.company_id = ? AND i.issue_date >= ? AND i.issue_date <= ? ORDER BY l.id",
            (tenant_id, company_id, start, end),
        ):
            lines.setdefault(ln["invoice_id"], []).append(ln)
        for d in docs:
            d["gstin"] = str(d["customer_gstin"] or "").strip().upper()
            d["inter"] = d["company_state"] != d["place_of_supply"]
            d["sign"] = -1 if d["invoice_type"] == "credit_note" else 1
            d["lines"], seen = [], ZERO
            for ln in lines.get(d["id"], []):
                tax, total = to_decimal(ln["tax_amount"]), to_decimal(ln["line_total"])
                # The invoice splits its whole tax in two, so lines take their share of that split and add up to it exactly.
                before, seen = seen, seen + tax
                cgst = ZERO if d["inter"] else round_money(seen / 2) - round_money(before / 2)
                d["lines"].append({
                    "rate": to_decimal(ln["tax_rate"]), "taxable": total - tax, "igst": tax if d["inter"] else ZERO, "cgst": cgst, "sgst": ZERO if d["inter"] else tax - cgst,
                    "hsn": re.sub(r"\s", "", str(ln["hsn_sac"] or "")), "uom": str(ln["uom"] or "").upper(), "qty": to_decimal(ln["qty"]), "what": ln["item_name"] or ln["description"],
                })
        return docs

    def _original(self, tenant_id: str, note: Dict[str, Any]) -> Dict[str, Any]:
        row = self.db.fetchone(
            "SELECT i.* FROM sales_rmas r JOIN fin_ar_invoices i ON i.tenant_id = r.tenant_id AND i.id = r.invoice_id WHERE r.tenant_id = ? AND r.credit_note_id = ?", (tenant_id, note["id"]))
        return row or {}

    @staticmethod
    def _is_large(doc: Dict[str, Any]) -> bool:
        limit = next((v for since, v in LARGE if str(doc["issue_date"]) >= since), LARGE[-1][1])
        return doc["company_state"] != doc["place_of_supply"] and to_decimal(doc["grand_total"]) > limit

    # ── GSTR-1 ────────────────────────────────────────────────────────────
    def gstr1(self, tenant_id: str, company_id: str, period: str) -> Dict[str, Any]:
        start, end = month(period)
        company = self.tenancy.get_company(tenant_id, company_id) or {}
        checks: List[Dict[str, str]] = []
        try:
            if not validate_gstin(company.get("tax_id")):
                checks.append({"level": "stop", "text": "Your company has no GSTIN. Add it under Settings"})
        except ValueError as exc:
            checks.append({"level": "stop", "text": f"Your company's GSTIN: {exc}"})

        docs = self._sales(tenant_id, company_id, start, end)
        total, nil = _zero(), {}
        parts: Dict[str, List[Dict[str, Any]]] = {"b2b": [], "b2cl": [], "cdnr": [], "cdnur": []}
        small: Dict[Tuple[str, Decimal], Dict[str, Any]] = {}
        hsn: Dict[str, Dict[Tuple[str, str, Decimal], Dict[str, Any]]] = {"b2b": {}, "b2c": {}}
        bad_codes, bad_units, odd_rates = set(), set(), set()
        for d in docs:
            if d["gstin"]:
                try:
                    validate_gstin(d["gstin"])
                except ValueError as exc:
                    checks.append({"level": "stop", "text": f"{d['invoice_no']}, {d['customer_name']}: {exc}"})
            if len(d["invoice_no"]) > 16:
                checks.append({"level": "stop", "text": f"{d['invoice_no']} is longer than the 16 characters GST allows"})
            if not state_label(d["place_of_supply"]):
                checks.append({"level": "stop", "text": f"{d['invoice_no']} has no place of supply"})
            rates: Dict[Decimal, Dict[str, Decimal]] = {}
            for ln in d["lines"]:
                _add(total, ln, d["sign"])
                if ln["rate"] == 0:
                    key = ("INTR" if d["inter"] else "INTRA") + ("B2B" if d["gstin"] else "B2C")
                    nil[key] = nil.get(key, ZERO) + d["sign"] * ln["taxable"]
                else:
                    _add(rates.setdefault(ln["rate"], _zero()), ln)
                if ln["rate"] not in RATES:
                    odd_rates.add(f"{ln['rate'].normalize():f}%")
                service = ln["hsn"].startswith("99")
                if not re.fullmatch(r"\d{4}|\d{6}|\d{8}", ln["hsn"]):
                    bad_codes.add(ln["what"])
                unit = "NA" if service else UNITS.get(ln["uom"], "OTH")
                if unit == "OTH":
                    bad_units.add(ln["uom"] or "no unit")
                row = hsn["b2b" if d["gstin"] else "b2c"].setdefault((ln["hsn"], unit, ln["rate"]), {"what": ln["what"], "qty": ZERO, **_zero()})
                row["qty"] += ZERO if service else d["sign"] * ln["qty"]
                _add(row, ln, d["sign"])
            if not rates:
                continue
            note = d["invoice_type"] in ("credit_note", "debit_note")
            part = ("cdnr" if note else "b2b") if d["gstin"] else ""
            if not part and note:
                original = self._original(tenant_id, d)
                if original and self._is_large(original):
                    part = "cdnur"
                elif not original and d["inter"]:
                    checks.append({"level": "look", "text": f"{d['invoice_no']} is not linked to an invoice, so it is taken off the state totals. If its invoice was above ₹1 lakh, list it by itself in table 9B"})
            elif not part and self._is_large(d):
                part = "b2cl"
            if part:
                parts[part].append({
                    "id": d["id"], "no": d["invoice_no"], "date": d["issue_date"], "customer": d["customer_name"], "gstin": d["gstin"], "place": d["place_of_supply"], "place_name": state_label(d["place_of_supply"]),
                    "value": to_decimal(d["grand_total"]), "note": "D" if d["invoice_type"] == "debit_note" else "C" if note else "", "rates": [{"rate": r, **v} for r, v in sorted(rates.items())],
                })
            else:
                for rate, amounts in rates.items():
                    group = small.setdefault((d["place_of_supply"], rate), {"place": d["place_of_supply"], "place_name": state_label(d["place_of_supply"]), "inter": d["inter"], "rate": rate, **_zero()})
                    _add(group, amounts, d["sign"])
        if bad_codes:
            checks.append({"level": "stop", "text": f"No usable HSN or SAC code (4, 6 or 8 digits) on: {', '.join(sorted(bad_codes)[:8])}{' and others' if len(bad_codes) > 8 else ''}"})
        if bad_units:
            checks.append({"level": "look", "text": f"These units are sent as OTH (others): {', '.join(sorted(bad_units))}"})
        if odd_rates:
            checks.append({"level": "stop", "text": f"These are not GST rates: {', '.join(sorted(odd_rates))}"})
        if any(v < 0 for g in small.values() for v in (g["taxable"],)):
            checks.append({"level": "look", "text": "Returns are more than sales for a state and rate, so its total is below zero. Ask your accountant how to report it"})
        if nil:
            checks.append({"level": "look", "text": "Sales at 0% are shown as nil-rated. Your accountant should say if any are exempt or outside GST"})

        documents = self._documents(tenant_id, company_id, start, end)
        ledger = self._ledger_tax(tenant_id, company_id, start, end)
        return {
            "period": period, "start": start, "end": end, "gstin": company.get("tax_id", ""), "state": company.get("state_code", ""),
            "parts": {k: [self._shown(r) for r in rows] for k, rows in parts.items()},
            "b2cs": [_money({**g, "rate": float(g["rate"])}) for _, g in sorted(small.items(), key=lambda kv: kv[0])],
            "nil": {k: money_float(v) for k, v in sorted(nil.items())},
            "hsn": {k: [_money({"hsn": c, "unit": u, "rate": float(r), **v, "qty": qty_float(v["qty"])}) for (c, u, r), v in sorted(rows.items())] for k, rows in hsn.items()},
            "documents": documents, "totals": _money(total), "count": len(docs), "checks": checks,
            "agrees": {"file": {h: money_float(total[h]) for h in HEADS}, "ledger": {h: money_float(ledger[h]) for h in HEADS}, "ok": all(total[h] == ledger[h] for h in HEADS)},
            "other_entries": ledger["other"],
        }

    @staticmethod
    def _shown(row: Dict[str, Any]) -> Dict[str, Any]:
        sums = _zero()
        for r in row["rates"]:
            _add(sums, r)
        return {**row, "value": money_float(row["value"]), "rates": [_money({**r, "rate": float(r["rate"])}) for r in row["rates"]], **_money(sums)}

    def _documents(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        """Table 13: each unbroken run of numbers used in the month. Numbers of proformas and of other months break a run, so they are never reported as cancelled."""
        series: Dict[Tuple[int, str], List[Tuple[int, int, str]]] = {}
        for d in self.db.fetchall("SELECT invoice_no, invoice_type, status FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND issue_date >= ? AND issue_date <= ?", (tenant_id, company_id, start, end)):
            m = re.fullmatch(r"(.*?)(\d+)", d["invoice_no"])
            if m and d["invoice_type"] not in SKIP and d["status"] != "draft":
                kind = {"debit_note": 4, "credit_note": 5}.get(d["invoice_type"], 1)
                series.setdefault((kind, m[1]), []).append((int(m[2]), int(d["status"] != "cancelled"), d["invoice_no"]))
        out: List[Dict[str, Any]] = []
        for (kind, _), numbers in sorted(series.items()):
            last = None
            for number, live, text in sorted(numbers):
                if last is None or number != last + 1:
                    out.append({"kind": kind, "name": {1: "Invoices", 4: "Debit notes", 5: "Credit notes"}[kind], "first": text, "last": text, "count": 0, "cancelled": 0, "live": 0})
                out[-1].update(last=text, count=out[-1]["count"] + 1, live=out[-1]["live"] + live, cancelled=out[-1]["cancelled"] + 1 - live)
                last = number
        return out

    def _ledger_tax(self, tenant_id: str, company_id: str, start: str, end: str) -> Dict[str, Any]:
        """GST that invoices posted to the ledger, and anything else that touched those accounts except payments to the government."""
        out: Dict[str, Any] = {h: ZERO for h in HEADS}
        other: Dict[str, Dict[str, Any]] = {}
        for head, code in TAX_CODES.items():
            for ln in self.books.lines(tenant_id, company_id, end, start, code):
                change = to_decimal(ln["credit"]) - to_decimal(ln["debit"])
                if ln["ref_type"] == "ar_invoice":
                    out[head] += change
                elif ln["ref_type"] != "tax_payment":
                    row = other.setdefault(ln["journal_id"], {"journal_id": ln["journal_id"], "no": ln["journal_no"], "date": ln["entry_date"], "what": ln["description"], "amount": ZERO})
                    row["amount"] += change
        out["other"] = [_money(r) for r in other.values()]
        return out

    # ── GSTR-3B ───────────────────────────────────────────────────────────
    def purchases(self, tenant_id: str, company_id: str, start: str, end: str) -> List[Dict[str, Any]]:
        """Bills with the kind of GST on them. A supplier in another state charges IGST."""
        home = str((self.tenancy.get_company(tenant_id, company_id) or {}).get("state_code") or "")
        out = []
        for b in self.db.fetchall(
            "SELECT b.*, v.gstin_tax_id, v.state_code AS vendor_state FROM fin_ap_bills b LEFT JOIN proc_vendors v ON v.tenant_id = b.tenant_id AND v.id = b.vendor_id "
            "WHERE b.tenant_id = ? AND b.company_id = ? AND b.bill_date >= ? AND b.bill_date <= ? ORDER BY b.bill_date, b.bill_no", (tenant_id, company_id, start, end),
        ):
            if b["bill_type"] == "opening_balance" or b["status"] in DEAD:
                continue
            gstin = str(b["gstin_tax_id"] or "").strip().upper()
            try:
                registered = bool(validate_gstin(gstin))
            except ValueError:
                registered = False
            state = gstin[:2] if registered else str(b["vendor_state"] or home)
            tax = to_decimal(b["tax_total"])
            cgst = ZERO if state != home else round_money(tax / 2)
            out.append({
                "id": b["id"], "no": b["bill_no"], "their_no": b["vendor_invoice_no"], "date": b["bill_date"], "supplier": b["vendor_name"], "gstin": gstin, "registered": registered, "other_state": state != home, "sign": -1 if b["bill_type"] == "debit_note" else 1,
                "taxable": to_decimal(b["subtotal"]), "igst": tax if state != home else ZERO, "cgst": cgst, "sgst": ZERO if state != home else tax - cgst,
            })
        return out

    def gstr3b(self, tenant_id: str, company_id: str, period: str) -> Dict[str, Any]:
        start, end = month(period)
        outward, nil = _zero(), ZERO
        consumers: Dict[str, Dict[str, Decimal]] = {}
        for d in self._sales(tenant_id, company_id, start, end):
            for ln in d["lines"]:
                if ln["rate"] == 0:
                    nil += d["sign"] * ln["taxable"]
                    continue
                _add(outward, ln, d["sign"])
                if d["inter"] and not d["gstin"]:
                    _add(consumers.setdefault(d["place_of_supply"], _zero()), ln, d["sign"])
        credit, held = _zero(), _zero()
        held_rows = []
        for b in self.purchases(tenant_id, company_id, start, end):
            tax = b["igst"] + b["cgst"] + b["sgst"]
            if tax and not b["registered"]:
                _add(held, b, b["sign"])
                held_rows.append(_money({"no": b["no"], "date": b["date"], "what": f"{b['supplier']}: no valid GSTIN", "amount": b["sign"] * tax}))
            else:
                _add(credit, b, b["sign"])
        reverse = _zero()
        reverse_rows = self.services["reverse_charge"].bills(tenant_id, company_id, start, end)
        for r in reverse_rows:
            _add(reverse, r)
        reverse_tax = sum((reverse[h] for h in HEADS), ZERO)
        owed_posted = sum((to_decimal(ln["credit"]) - to_decimal(ln["debit"]) for ln in self.books.lines(tenant_id, company_id, end, start, "2140") if ln["ref_type"] != "tax_payment"), ZERO)
        posted, claimed_back, other = ZERO, ZERO, {}
        for ln in self.books.lines(tenant_id, company_id, end, start, "1300"):
            change = to_decimal(ln["debit"]) - to_decimal(ln["credit"])
            if ln["ref_type"] == "ap_bill":
                posted += change
            elif ln["ref_type"] == "reverse_charge":
                claimed_back += change
            elif ln["ref_type"] != "tax_payment":
                row = other.setdefault(ln["journal_id"], {"no": ln["journal_no"], "date": ln["entry_date"], "what": f"{ln['description']}: entered without a supplier bill", "amount": ZERO})
                row["amount"] += change
        held_rows += [_money(r) for r in other.values()]
        ledger = self._ledger_tax(tenant_id, company_id, start, end)
        saved = self.db.fetchone("SELECT * FROM books_gst_periods WHERE tenant_id = ? AND company_id = ? AND period = ?", (tenant_id, company_id, period)) or {}
        brought = {h: to_decimal(saved.get(f"credit_{h}") or 0) for h in HEADS}
        used = self.set_off({h: outward[h] for h in HEADS}, {h: credit[h] + reverse[h] + brought[h] for h in HEADS})
        used["cash_total"] = money_float(to_decimal(used["cash_total"]) + reverse_tax)  # this part is always paid in cash
        claimed = sum((credit[h] + held[h] for h in HEADS), ZERO)
        return {
            "period": period, "start": start, "end": end, "outward": _money(outward), "nil": money_float(nil), "consumers": [{"place": state_label(p), **_money(v)} for p, v in sorted(consumers.items())],
            "credit": _money(credit), "reverse": _money(reverse), "reverse_bills": [_money(r) for r in reverse_rows], "held": held_rows, "brought": _money(brought), "brought_saved": bool(saved), **used,
            "agrees": {"sales": all(outward[h] == ledger[h] for h in HEADS), "purchases": claimed == posted, "reverse": reverse_tax == owed_posted == claimed_back, "ledger_credit": money_float(posted), "bills_credit": money_float(claimed)}, "other_entries": ledger["other"],
        }

    @staticmethod
    def set_off(due: Dict[str, Decimal], credit: Dict[str, Decimal]) -> Dict[str, Any]:
        """Use credit in the order the law allows: IGST credit first and on any head, then CGST and SGST credit each on its own head and then on IGST, never on one another."""
        owed = {h: max(due[h], ZERO) for h in HEADS}
        left = {h: max(credit[h], ZERO) for h in HEADS}
        uses: List[Dict[str, Any]] = []
        for source, target in (("igst", "igst"), ("igst", "cgst"), ("igst", "sgst"), ("cgst", "cgst"), ("cgst", "igst"), ("sgst", "sgst"), ("sgst", "igst")):
            amount = min(owed[target], left[source])
            if amount > 0:
                owed[target] -= amount
                left[source] -= amount
                uses.append({"credit": source, "against": target, "amount": money_float(amount)})
        return {"uses": uses, "cash": {h: money_float(owed[h]) for h in HEADS}, "cash_total": money_float(sum(owed.values(), ZERO)), "left": {h: money_float(left[h]) for h in HEADS}, "left_total": money_float(sum(left.values(), ZERO))}

    def save_credit(self, tenant_id: str, company_id: str, period: str, data: Dict[str, Any], actor_id: str) -> Dict[str, Any]:
        month(period)
        values = {h: round_money(data.get(h) or 0) for h in HEADS}
        if any(v < 0 for v in values.values()):
            raise ValueError("Credit can't be below zero")
        with self.db.transaction(tenant_id):
            self.db.execute("DELETE FROM books_gst_periods WHERE tenant_id = ? AND company_id = ? AND period = ?", (tenant_id, company_id, period))
            self.db.execute(
                "INSERT INTO books_gst_periods (tenant_id, company_id, period, credit_igst, credit_cgst, credit_sgst, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (tenant_id, company_id, period, *(str(values[h]) for h in HEADS), actor_id, utc_now_iso()))
            self.audit.log(tenant_id, actor_id, "books.gst_credit_saved", "books_gst_period", period, new_values={h: str(v) for h, v in values.items()})
        return self.gstr3b(tenant_id, company_id, period)

    # ── The file for the offline tool ─────────────────────────────────────
    def gstr1_file(self, tenant_id: str, company_id: str, period: str) -> Dict[str, Any]:
        """The GSTR-1 figures in the layout of the portal's JSON. It is prepared data, not a filed return, and carries no number from the government."""
        g = self.gstr1(tenant_id, company_id, period)
        stops = [c["text"] for c in g["checks"] if c["level"] == "stop"]
        if stops:
            raise ValueError(f"Fix this first: {stops[0]}")
        if not g["agrees"]["ok"]:
            raise ValueError("The invoices and the ledger differ for this month. Check the entries on the GST accounts first")
        date = lambda iso: dt.date.fromisoformat(iso).strftime("%d-%m-%Y")
        tax = lambda r, inter: {"iamt": r["igst"]} if inter else {"camt": r["cgst"], "samt": r["sgst"]}
        items = lambda row: [{"num": n, "itm_det": {"txval": r["taxable"], "rt": r["rate"], **tax(r, row["place"] != g["state"]), "csamt": 0}} for n, r in enumerate(row["rates"], 1)]
        out: Dict[str, Any] = {"gstin": g["gstin"], "fp": f"{period[5:]}{period[:4]}"}

        def grouped(rows: List[Dict[str, Any]], key: str, name: str, inner: str, shape: Any) -> List[Dict[str, Any]]:
            groups: Dict[str, List[Any]] = {}
            for row in rows:
                groups.setdefault(row[key], []).append(shape(row))
            return [{name: k, inner: v} for k, v in groups.items()]

        p = g["parts"]
        if p["b2b"]:
            out["b2b"] = grouped(p["b2b"], "gstin", "ctin", "inv", lambda r: {"inum": r["no"], "idt": date(r["date"]), "val": r["value"], "pos": r["place"], "rchrg": "N", "inv_typ": "R", "itms": items(r)})
        if p["b2cl"]:
            out["b2cl"] = grouped(p["b2cl"], "place", "pos", "inv", lambda r: {"inum": r["no"], "idt": date(r["date"]), "val": r["value"], "itms": items(r)})
        if g["b2cs"]:
            out["b2cs"] = [{"sply_ty": "INTER" if r["inter"] else "INTRA", "pos": r["place"], "typ": "OE", "rt": r["rate"], "txval": r["taxable"], **tax(r, r["inter"]), "csamt": 0} for r in g["b2cs"]]
        if p["cdnr"]:
            out["cdnr"] = grouped(p["cdnr"], "gstin", "ctin", "nt", lambda r: {"ntty": r["note"], "nt_num": r["no"], "nt_dt": date(r["date"]), "val": r["value"], "pos": r["place"], "rchrg": "N", "inv_typ": "R", "itms": items(r)})
        if p["cdnur"]:
            out["cdnur"] = [{"typ": "B2CL", "ntty": r["note"], "nt_num": r["no"], "nt_dt": date(r["date"]), "val": r["value"], "pos": r["place"], "itms": items(r)} for r in p["cdnur"]]
        if g["nil"]:
            out["nil"] = {"inv": [{"sply_ty": k, "nil_amt": v, "expt_amt": 0, "ngsup_amt": 0} for k, v in g["nil"].items()]}
        rows = lambda part: [{"num": n, "hsn_sc": r["hsn"], "desc": r["what"][:30].strip(), "uqc": r["unit"], "qty": r["qty"], "rt": r["rate"], "txval": r["taxable"], "iamt": r["igst"], "camt": r["cgst"], "samt": r["sgst"], "csamt": 0} for n, r in enumerate(part, 1)]
        hsn = {f"hsn_{k}": rows(v) for k, v in g["hsn"].items() if v}
        if hsn:
            out["hsn"] = hsn
        if g["documents"]:
            kinds_of: Dict[int, List[Dict[str, Any]]] = {}
            for d in g["documents"]:
                docs = kinds_of.setdefault(d["kind"], [])
                docs.append({"num": len(docs) + 1, "from": d["first"], "to": d["last"], "totnum": d["count"], "cancel": d["cancelled"], "net_issue": d["live"]})
            out["doc_issue"] = {"doc_det": [{"doc_num": k, "docs": v} for k, v in sorted(kinds_of.items())]}
        return out
