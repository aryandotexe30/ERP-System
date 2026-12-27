from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.projects.common import (
    ACC_ADVANCE, ACC_REVENUE, ACC_UNBILLED, HUNDRED, ZERO, day, iso_date, money, new_id, percent, present, required, round_money, rupees, text, to_decimal,
    today_iso, utc_now_iso,
)
from packages.modules.projects.economics import EconomicsMixin


class BillingMixin(EconomicsMixin):
    """Customer invoices from projects, credit notes, and unfinished work in the ledger."""

    # ── What can be invoiced ───────────────────────────────────────────────
    def _open_items(self, tid: str, cid: str, project: Dict[str, Any]) -> Dict[str, Any]:
        rec = self._records(tid, cid, [project])
        pid, method = project["id"], project["billing_method"]
        money_, plan = self._figures(tid, cid, project, rec)
        allocations = rec["allocations"].get(pid, [])
        hours = [
            {**e, "rate": self._bill_rate(e, rec["people"], allocations), "person_name": rec["names"].get(e["person_id"], "")}
            for e in rec["time"].get(pid, []) if method == "time_materials" and e["status"] == "approved" and e["is_billable"] and not e["billing_id"]]
        return {
            "money": money_, "plan": plan, "hours": hours,
            "costs": [c for c in rec["costs"].get(pid, []) if c["status"] == "posted" and c["is_billable"] and not c["billing_id"]],
            "milestones": [t for t in plan["tasks"] if method == "milestone" and t["kind"] == "milestone" and t["bill_amount"] > 0 and not t["billing_id"]],
        }

    def billing_options(self, tid: str, cid: str, project_id: str) -> Dict[str, Any]:
        project = self._project(tid, cid, project_id)
        items = self._open_items(tid, cid, project)
        by_person: Dict[str, Dict[str, Any]] = {}
        for e in items["hours"]:
            row = by_person.setdefault(e["person_id"], {"person_name": e["person_name"], "rate": float(e["rate"]), "hours": 0.0, "amount": 0.0})
            row["hours"] += float(e["hours"])
            row["amount"] += float(to_decimal(e["hours"]) * e["rate"])
        invoices = {i["id"]: i for i in self.finance.list_ar_invoices(tid, cid)}
        billings = []
        for b in self._rows("proj_billings", tid, "created_at DESC", project_id=project_id):
            inv = invoices.get(b["invoice_id"], {})
            billings.append({**present(b), "amount": float(to_decimal(b["contract_amount"]) + to_decimal(b["extras_amount"])), "due_date": inv.get("due_date"),
                             "grand_total": float(inv.get("grand_total") or 0), "balance_due": inv.get("balance_due", 0), "invoice_status": inv.get("status", "")})
        return {
            "milestones": [{k: t[k] for k in ("id", "name", "status", "end_date", "bill_amount")} for t in items["milestones"]],
            "hours": sorted(by_person.values(), key=lambda r: r["person_name"]),
            "costs": [{**{k: c[k] for k in ("id", "cost_date", "description")}, "qty": float(to_decimal(c["qty"]) - to_decimal(c["returned_qty"])), "rate": float(c["bill_rate"]),
                       "amount": float(round_money((to_decimal(c["qty"]) - to_decimal(c["returned_qty"])) * to_decimal(c["bill_rate"])))} for c in items["costs"]],
            "contract_left": float(to_decimal(project["contract_value"]) - to_decimal(items["money"]["billed_contract"])) if project["billing_method"] in ("fixed", "milestone") else 0,
            "billings": billings, "wip": self._last_wip(tid, project_id),
        }

    def _compose(self, tid: str, cid: str, project: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """Turn the choices on the form into invoice lines. Nothing is saved here."""
        method = project["billing_method"]
        if method == "non_billable":
            raise ValueError("This is an internal project, so there is nobody to invoice")
        items = self._open_items(tid, cid, project)
        gst, sac = float(project["tax_rate"]), project["sac_code"]
        lines: List[Dict[str, Any]] = []
        contract = ZERO

        def add(description: str, qty: Decimal, price: Decimal, tax_rate: float = gst, code: str = sac, item_id: Optional[str] = None) -> Decimal:
            amount = round_money(qty * price)
            lines.append({"description": description, "qty": float(qty), "unit_price": float(price), "tax_rate": tax_rate, "hsn_sac": code, "item_id": item_id,
                          "account_code": ACC_REVENUE, "amount": float(amount), "tax": float(round_money(amount * to_decimal(tax_rate) / HUNDRED))})
            return amount

        # Part of the agreed price
        milestones = [self._pick(items["milestones"], i, "milestone") for i in data.get("milestone_ids") or []]
        for m in milestones:
            if m["status"] != "done":
                raise ValueError(f"\"{m['name']}\" is not done yet")
            contract += add(f"{project['name']}: {m['name']}", Decimal(1), to_decimal(m["bill_amount"]))
        if data.get("contract_percent") or data.get("contract_amount"):
            if method != "fixed":
                raise ValueError("Only fixed-price projects are invoiced by part of the price")
            price = to_decimal(project["contract_value"])
            share = round_money(price * percent(data["contract_percent"], "Share of the price") / HUNDRED) if data.get("contract_percent") else money(data["contract_amount"], "Amount", exclusive=True)
            contract += add(text(data.get("note")) or f"{project['name']}: part payment", Decimal(1), share)
        left = to_decimal(project["contract_value"]) - to_decimal(items["money"]["billed_contract"])
        if contract > left:
            raise ValueError(f"Only {rupees(left, 2)} of the agreed price is left to invoice")

        # Charged as used
        extras = ZERO
        until = iso_date(data["hours_until"], "Hours up to") if data.get("hours_until") else None
        hours = [e for e in items["hours"] if data.get("include_hours") and (not until or e["work_date"] <= until)]
        groups: Dict[Any, Decimal] = {}
        for e in hours:
            if e["rate"] <= 0:
                raise ValueError(f"Set what the customer pays per hour for {e['person_name']}, under Team")
            groups[(e["person_name"], e["rate"])] = groups.get((e["person_name"], e["rate"]), ZERO) + to_decimal(e["hours"])
        for (name, rate), total in sorted(groups.items()):
            extras += add(f"{project['name']}: {name}, hours worked", total, rate)
        costs = items["costs"] if data.get("cost_ids") == "all" else [self._pick(items["costs"], i, "cost") for i in data.get("cost_ids") or []]
        for c in costs:
            item = (self.inventory.get_item(tid, c["item_id"]) if c["item_id"] else None) or {}
            extras += add(c["description"], to_decimal(c["qty"]) - to_decimal(c["returned_qty"]), to_decimal(c["bill_rate"]),
                          float(item.get("tax_rate") or gst), item.get("hsn_sac") or sac, c["item_id"])
        if contract + extras <= 0:
            raise ValueError("Choose what to invoice")
        issue = iso_date(data.get("issue_date") or today_iso(), "Invoice date")
        if issue > today_iso():
            raise ValueError("The invoice date is in the future")
        due = iso_date(data.get("due_date") or (day(issue) + dt.timedelta(days=30)).isoformat(), "Payment due")
        if due < issue:
            raise ValueError("Payment can't be due before the invoice date")
        tax = sum((to_decimal(ln["tax"]) for ln in lines), ZERO)
        return {"lines": lines, "contract": contract, "extras": extras, "tax": tax, "total": contract + extras + tax, "issue_date": issue, "due_date": due,
                "milestones": milestones, "hours": hours, "costs": costs}

    @staticmethod
    def _pick(rows: List[Dict[str, Any]], row_id: str, what: str) -> Dict[str, Any]:
        found = next((r for r in rows if r["id"] == row_id), None)
        if not found:
            raise ValueError(f"That {what} is already invoiced or can't be charged. Refresh and try again.")
        return found

    def _parties(self, tid: str, cid: str, project: Dict[str, Any]) -> Dict[str, Any]:
        state = (self.tenancy.get_company(tid, cid) or {}).get("state_code") or "27"
        customer = next((c for c in self._customers(tid, cid) if c["id"] == project["customer_id"]), {})
        return {"company_state": state, "place_of_supply": customer.get("state_code") or state, "customer_gstin": customer.get("gstin") or None}

    def preview_invoice(self, tid: str, cid: str, project_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        project = self._project(tid, cid, project_id)
        draft = self._compose(tid, cid, project, data)
        parties = self._parties(tid, cid, project)
        return {"customer_name": project["customer_name"], "lines": draft["lines"], "subtotal": float(draft["contract"] + draft["extras"]), "tax_total": float(draft["tax"]),
                "grand_total": float(draft["total"]), "issue_date": draft["issue_date"], "due_date": draft["due_date"],
                "other_state": parties["place_of_supply"] != parties["company_state"]}

    # ── Invoices and credit notes ──────────────────────────────────────────
    def create_invoice(self, tid: str, cid: str, project_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            project = self._project(tid, cid, project_id, lock=True)
            if project["status"] == "cancelled":
                raise ValueError("This project is cancelled")
            draft = self._compose(tid, cid, project, data)
            billing = self._stamp(tid, cid, "pbil", actor)
            lines = [{k: v for k, v in ln.items() if k not in ("amount", "tax")} for ln in draft["lines"]]
            invoice = self.finance.create_ar_invoice(
                tid, cid, project["customer_id"], project["customer_name"], lines, issue_date=draft["issue_date"], due_date=draft["due_date"],
                ref_type="proj_project", ref_id=project_id, actor_id=actor, **self._parties(tid, cid, project))
            billing.update(project_id=project_id, invoice_id=invoice["id"], invoice_no=invoice["invoice_no"], issue_date=draft["issue_date"],
                           contract_amount=draft["contract"], extras_amount=draft["extras"])
            self._insert("proj_billings", billing)
            for m in draft["milestones"]:
                self._update("proj_tasks", tid, m["id"], {"billing_id": billing["id"]})
            for e in draft["hours"]:
                self._update("proj_time", tid, e["id"], {"billing_id": billing["id"], "bill_rate": e["rate"]})
            for c in draft["costs"]:
                self._update("proj_costs", tid, c["id"], {"billing_id": billing["id"]})
            self._follow_wip(tid, cid, project_id, actor)
            self._log(tid, actor, "invoiced", "proj_project", project_id, {"invoice_no": invoice["invoice_no"], "amount": str(draft["contract"] + draft["extras"])})
        self.events.publish(events_schema.PROJ_MILESTONE_BILLED, {
            "company_id": cid, "project_id": project_id, "project_no": project["project_no"], "customer_id": project["customer_id"], "invoice_id": invoice["id"],
            "invoice_no": invoice["invoice_no"], "amount": float(draft["contract"] + draft["extras"]), "milestones": [m["name"] for m in draft["milestones"]]}, tenant_id=tid)
        return {"billing_id": billing["id"], "invoice_id": invoice["id"], "invoice_no": invoice["invoice_no"], "grand_total": float(invoice["grand_total"])}

    def get_invoice(self, tid: str, cid: str, billing_id: str) -> Dict[str, Any]:
        """One invoice, ready to print, without needing rights to all of Accounts."""
        billing = self._get("proj_billings", tid, billing_id, "Invoice", cid)
        invoice = self.finance.get_ar_invoice(tid, billing["invoice_id"])
        company = self.tenancy.get_company(tid, cid) or {}
        return {
            **{k: invoice[k] for k in ("invoice_no", "issue_date", "due_date", "customer_name", "customer_gstin", "place_of_supply")}, "status": billing["status"],
            **{k: float(invoice[k]) for k in ("subtotal", "cgst_total", "sgst_total", "igst_total", "grand_total", "paid_amount")},
            "lines": [{"description": ln["description"], "hsn_sac": ln["hsn_sac"], **{k: float(ln[k]) for k in ("qty", "unit_price", "tax_rate", "line_total")}} for ln in invoice["lines"]],
            "company": {"name": company.get("legal_name") or company.get("name", ""), "gstin": company.get("tax_id", ""), "address": company.get("address") or {}},
        }

    def credit_invoice(self, tid: str, cid: str, billing_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Cancel an unpaid invoice with a credit note, so its milestones, hours and costs can be invoiced again."""
        required(data, reason="Reason")
        with self.db.transaction(tid):
            billing = self._get("proj_billings", tid, billing_id, "Invoice", cid)
            self._project(tid, cid, billing["project_id"], lock=True)
            billing = self._get("proj_billings", tid, billing_id, "Invoice", cid)
            if billing["status"] == "credited":
                raise ValueError("This invoice is already cancelled")
            invoice = self.finance.get_ar_invoice(tid, billing["invoice_id"])
            if to_decimal(invoice["paid_amount"]) > 0:
                raise ValueError("The customer has already paid against this invoice, so it can't be cancelled here")
            note = self.finance.create_ar_invoice(
                tid, cid, invoice["customer_id"], invoice["customer_name"],
                [{**{k: ln[k] for k in ("item_id", "hsn_sac", "qty", "unit_price", "tax_rate", "account_code")}, "description": f"Cancels {invoice['invoice_no']}: {ln['description']}"} for ln in invoice["lines"]],
                ref_type="proj_project", ref_id=billing["project_id"], actor_id=actor, invoice_type="credit_note", place_of_supply=invoice["place_of_supply"],
                company_state=invoice["company_state"], customer_gstin=invoice["customer_gstin"] or None)
            self._update("proj_billings", tid, billing_id, {"status": "credited", "credit_note_id": note["id"], "credit_note_no": note["invoice_no"]})
            for table, free in (("proj_tasks", {"billing_id": None}), ("proj_costs", {"billing_id": None}), ("proj_time", {"billing_id": None, "bill_rate": None})):
                for row in self._rows(table, tid, project_id=billing["project_id"], billing_id=billing_id):
                    self._update(table, tid, row["id"], free)
            self._follow_wip(tid, cid, billing["project_id"], actor)
            self._log(tid, actor, "invoice_cancelled", "proj_project", billing["project_id"], {"invoice_no": invoice["invoice_no"], "credit_note": note["invoice_no"], "reason": text(data["reason"])})
            return {"credit_note_no": note["invoice_no"]}

    # ── Unfinished work in the ledger ──────────────────────────────────────
    def _last_wip(self, tid: str, project_id: str) -> Optional[Dict[str, Any]]:
        rows = self._rows("proj_wip_postings", tid, "seq DESC", project_id=project_id)
        return present(rows[0]) if rows else None

    def post_wip(self, tid: str, cid: str, project_id: Optional[str], actor: str) -> Dict[str, Any]:
        """Bring the ledger in line with work done but not invoiced, and invoices ahead of the work. Safe to repeat."""
        with self.db.transaction(tid):
            projects = [self._project(tid, cid, project_id)] if project_id else [
                p for p in self._rows("proj_projects", tid, "project_no", company_id=cid) if p["billing_method"] != "non_billable"]
            self._ensure_accounts(tid, cid)
            changed = [p["project_no"] for p in projects if self._sync_wip(tid, cid, p, actor)]
            return {"updated": changed, "unbilled": self.finance.get_account_balance(tid, cid, ACC_UNBILLED)["balance"],
                    "advance": self.finance.get_account_balance(tid, cid, ACC_ADVANCE)["balance"]}

    def _follow_wip(self, tid: str, cid: str, project_id: str, actor: str) -> None:
        """An invoice turns unbilled work into a bill, so a project already in the ledger is brought up to date with it."""
        if self._last_wip(tid, project_id):
            self._sync_wip(tid, cid, self._project(tid, cid, project_id), actor)

    def _sync_wip(self, tid: str, cid: str, project: Dict[str, Any], actor: str) -> bool:
        self.db.lock_row("proj_projects", tid, project["id"])
        figures, _ = self._figures(tid, cid, project, self._records(tid, cid, [project]))
        gone = project["status"] == "cancelled"
        unbilled, advance = (ZERO if gone else round_money(figures[k]) for k in ("unbilled", "advance"))
        last = self._last_wip(tid, project["id"])
        d_unbilled = unbilled - round_money((last or {}).get("unbilled", 0))
        d_advance = advance - round_money((last or {}).get("advance", 0))
        if not d_unbilled and not d_advance:
            return False
        row_id = new_id("pwip")
        journal = self._journal(
            tid, cid, [(ACC_UNBILLED, d_unbilled), (ACC_ADVANCE, -d_advance), (ACC_REVENUE, d_advance - d_unbilled)],
            f"Work done but not invoiced on {project['project_no']}", ("proj_wip", row_id), actor)
        self._insert("proj_wip_postings", {
            "id": row_id, "tenant_id": tid, "company_id": cid, "project_id": project["id"], "seq": int((last or {}).get("seq", 0)) + 1, "posted_on": today_iso(),
            "unbilled": unbilled, "advance": advance, "journal_id": journal, "created_by": actor, "created_at": utc_now_iso()})
        return True
