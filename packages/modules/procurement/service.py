from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.contracts.core_contracts import ApprovalContract
from packages.contracts.finance_contract import FinanceContract
from packages.contracts.inventory_contract import InventoryContract
from packages.core.audit import AuditService
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.record_updates import ensure_unique, flag, required_text, text, update_record
from packages.core.utils import money_float, new_id, qty_float, round_money, round_qty, to_decimal, today_iso, utc_now_iso


class ProcurementService:
    """Vendors, KYC, Scorecards, Requisitions, RFQs, POs, GRN, 3-Way Match AP, Returns & Landed Cost."""

    def __init__(
        self,
        db: DatabaseAdapter,
        events: EventBus,
        audit: AuditService,
        custom_fields: CustomFieldService,
        approvals: ApprovalContract,
        finance: FinanceContract,
        inventory: InventoryContract,
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.custom_fields = custom_fields
        self.approvals = approvals
        self.finance = finance
        self.inventory = inventory

    def create_vendor(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        email: str = "",
        phone: str = "",
        gstin_tax_id: str = "",
        msme_reg_no: str = "",
        payment_terms_days: int = 30,
        address: str = "",
        state_code: str = "",
    ) -> Dict[str, Any]:
        vid = new_id("vnd")
        ensure_unique(self.db, "proc_vendors", "Supplier", tenant_id, company_id, "code", code.upper().strip())
        self.db.execute(
            "INSERT INTO proc_vendors (id, tenant_id, company_id, code, name, email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, address, state_code, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tenant_id, company_id, code.upper().strip(), name.strip(), email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, address.strip(), state_code or gstin_tax_id[:2], utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_vendors WHERE id = ?", (vid,))
        assert row is not None
        return row

    def list_vendors(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM proc_vendors WHERE tenant_id = ? AND company_id = ? ORDER BY name ASC", (tenant_id, company_id))

    def update_vendor(self, tenant_id: str, company_id: str, vendor_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        fields = {
            "code": lambda v: required_text("Code")(v).upper(),
            "name": required_text("Name"),
            "payment_terms_days": int,
            "is_active": flag,
            **{f: text for f in ("email", "phone", "gstin_tax_id", "msme_reg_no", "address", "state_code")},
        }
        return update_record(self.db, self.audit, "proc_vendors", "Supplier", tenant_id, company_id, vendor_id, changes, fields, actor_id, unique="code")

    def add_vendor_kyc(self, tenant_id: str, vendor_id: str, doc_type: str, doc_number: str, verified: bool = True, expiry_date: Optional[str] = None) -> Dict[str, Any]:
        kid = new_id("vkyc")
        self.db.execute(
            "INSERT INTO proc_vendor_kyc (id, tenant_id, vendor_id, doc_type, doc_number, verified, expiry_date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (kid, tenant_id, vendor_id, doc_type, doc_number, 1 if verified else 0, expiry_date, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_vendor_kyc WHERE id = ?", (kid,))
        assert row is not None
        return row

    def create_requisition(self, tenant_id: str, company_id: str, items: List[Dict[str, Any]], requested_by: str, department: str = "Procurement", source: str = "manual") -> Dict[str, Any]:
        rid = new_id("preq")
        rno = self.custom_fields.next_number(tenant_id, company_id, "PR")
        self.db.execute(
            "INSERT INTO proc_requisitions (id, tenant_id, company_id, req_no, requested_by, department, items_json, status, source, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (rid, tenant_id, company_id, rno, requested_by, department, json.dumps(items), source, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_requisitions WHERE id = ?", (rid,))
        assert row is not None
        row["items"] = json.loads(row.pop("items_json"))
        return row

    def auto_generate_reorder_requisition(self, tenant_id: str, company_id: str, actor_id: str = "system") -> Optional[Dict[str, Any]]:
        low = self.inventory.get_low_stock_items(tenant_id, company_id)
        if not low:
            return None
        items = [
            {
                "item_id": it["id"],
                "sku": it["sku"],
                "qty": max(1.0, float(it["reorder_level"]) * 2 - float(it["available"])),
                "estimated_cost": float(it["standard_cost"]),
            }
            for it in low
        ]
        return self.create_requisition(tenant_id, company_id, items, requested_by=actor_id, source="auto_reorder")

    def create_rfq(self, tenant_id: str, company_id: str, title: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        rid = new_id("rfq")
        rno = self.custom_fields.next_number(tenant_id, company_id, "RFQ")
        self.db.execute(
            "INSERT INTO proc_rfqs (id, tenant_id, company_id, rfq_no, title, items_json, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
            (rid, tenant_id, company_id, rno, title, json.dumps(items), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_rfqs WHERE id = ?", (rid,))
        assert row is not None
        row["items"] = json.loads(row.pop("items_json"))
        return row

    def submit_rfq_quote(self, tenant_id: str, rfq_id: str, vendor_id: str, unit_price_total: float, freight_cost: float = 0.0, lead_time_days: int = 7, notes: str = "") -> Dict[str, Any]:
        v = self.db.fetchone("SELECT name FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, vendor_id))
        if not v:
            raise KeyError(f"Vendor not found: {vendor_id}")
        qid = new_id("rfqq")
        self.db.execute(
            "INSERT INTO proc_rfq_quotes (id, tenant_id, rfq_id, vendor_id, vendor_name, unit_price_total, freight_cost, lead_time_days, notes, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (qid, tenant_id, rfq_id, vendor_id, v["name"], str(round_money(unit_price_total)), str(round_money(freight_cost)), lead_time_days, notes, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_rfq_quotes WHERE id = ?", (qid,))
        assert row is not None
        return row

    def compare_rfq_quotes(self, tenant_id: str, rfq_id: str) -> List[Dict[str, Any]]:
        quotes = self.db.fetchall("SELECT * FROM proc_rfq_quotes WHERE tenant_id = ? AND rfq_id = ?", (tenant_id, rfq_id))
        ranked = []
        for q in quotes:
            landed = to_decimal(q["unit_price_total"]) + to_decimal(q["freight_cost"])
            vnd = self.db.fetchone("SELECT on_time_rate, quality_score FROM proc_vendors WHERE id = ?", (q["vendor_id"],))
            score = (float(vnd["on_time_rate"]) + float(vnd["quality_score"])) / 2.0 if vnd else 100.0
            ranked.append({**q, "landed_total": money_float(landed), "vendor_score": round(score, 2)})
        ranked.sort(key=lambda x: (x["landed_total"], -x["vendor_score"], x["lead_time_days"]))
        return ranked

    def create_po(
        self,
        tenant_id: str,
        company_id: str,
        vendor_id: str,
        lines: List[Dict[str, Any]],
        expected_date: Optional[str] = None,
        po_type: str = "standard",
        approval_threshold: float = 100000.0,
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        vendor = self.db.fetchone("SELECT * FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, vendor_id))
        if not vendor:
            raise KeyError(f"Vendor not found: {vendor_id}")
        if not int(vendor["is_active"]):
            raise ValueError(f"{vendor['name']} is switched off. Switch the supplier on again to buy from them")
        for ln in lines:
            item = self.inventory.get_item(tenant_id, ln["item_id"])
            if item and not int(item["is_active"]):
                raise ValueError(f"{item['name']} is switched off and can't be ordered")
        odate = today_iso()
        edate = expected_date or (dt.date.today() + dt.timedelta(days=7)).isoformat()
        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            qty = to_decimal(ln["qty"])
            cost = to_decimal(ln["unit_cost"])
            trate = to_decimal(ln.get("tax_rate", 18.0))
            base = round_money(qty * cost)
            tax = round_money(base * trate / Decimal("100"))
            subtotal += base
            tax_total += tax
            parsed.append({"item_id": ln["item_id"], "description": ln.get("description", ln["item_id"]), "qty": str(round_qty(qty)), "unit_cost": str(round_money(cost)), "tax_rate": str(round_money(trate)), "line_total": str(base + tax)})
        grand = subtotal + tax_total

        po_id = new_id("po")
        po_no = self.custom_fields.next_number(tenant_id, company_id, "PO")
        status = "approved"
        apr_id = None
        if float(grand) >= approval_threshold:
            status = "pending_approval"
            apr = self.approvals.request_approval(tenant_id, "purchase_order", po_id, actor_id, amount=float(grand), summary=f"PO {po_no} to {vendor['name']}")
            apr_id = apr["id"]

        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO proc_purchase_orders (id, tenant_id, company_id, po_no, po_type, vendor_id, vendor_name, "
                "order_date, expected_date, subtotal, tax_total, grand_total, status, approval_request_id, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (po_id, tenant_id, company_id, po_no, po_type, vendor_id, vendor["name"], odate, edate, str(subtotal), str(tax_total), str(grand), status, apr_id, actor_id, utc_now_iso()),
            )
            for p in parsed:
                self.db.execute(
                    "INSERT INTO proc_po_lines (id, tenant_id, po_id, item_id, description, qty, received_qty, unit_cost, tax_rate, line_total) "
                    "VALUES (?, ?, ?, ?, ?, ?, '0', ?, ?, ?)",
                    (new_id("pol"), tenant_id, po_id, p["item_id"], p["description"], p["qty"], p["unit_cost"], p["tax_rate"], p["line_total"]),
                )
        po = self.get_po(tenant_id, po_id)
        self.events.publish(events_schema.PROCUREMENT_PO_CREATED, po, tenant_id=tenant_id)
        return po

    def get_po(self, tenant_id: str, po_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM proc_purchase_orders WHERE tenant_id = ? AND id = ?", (tenant_id, po_id))
        if not row:
            raise KeyError(f"PO not found: {po_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM proc_po_lines WHERE tenant_id = ? AND po_id = ?", (tenant_id, po_id))
        return row

    def cancel_po(self, tenant_id: str, company_id: str, po_id: str, reason: str = "", actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            po = self.get_po(tenant_id, po_id)
            if po["company_id"] != company_id:
                raise KeyError("Purchase order not found")
            if po["status"] == "cancelled":
                raise ValueError(f"{po['po_no']} is already cancelled")
            if any(to_decimal(ln["received_qty"]) > 0 for ln in po["lines"]):
                raise ValueError(f"Goods have already come in on {po['po_no']}. Record a return instead")
            self.db.execute("UPDATE proc_purchase_orders SET status = 'cancelled' WHERE tenant_id = ? AND id = ?", (tenant_id, po_id))
            self.audit.log(tenant_id, actor_id, "procurement.po_cancelled", "purchase_order", po_id, old_values={"status": po["status"]}, new_values={"status": "cancelled", "reason": reason})
        return self.get_po(tenant_id, po_id)

    def list_requisitions(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM proc_requisitions WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        for r in rows:
            r["items"] = json.loads(r.pop("items_json"))
        return rows

    def list_pos(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM proc_purchase_orders WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        for r in rows:
            r["lines"] = self.db.fetchall("SELECT * FROM proc_po_lines WHERE tenant_id = ? AND po_id = ?", (tenant_id, r["id"]))
        return rows

    def receive_grn(
        self,
        tenant_id: str,
        company_id: str,
        po_id: str,
        warehouse_id: str,
        lines: List[Dict[str, Any]],
        qc_hold: bool = False,
        tolerance_pct: float = 5.0,
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        po = self.get_po(tenant_id, po_id)
        if po["status"] == "pending_approval":
            raise ValueError("PO is pending approval and cannot be received yet")
        if po["status"] in ("cancelled", "rejected"):
            raise ValueError(f"{po['po_no']} is {po['status']} and cannot be received")
        po_line_map = {ln["item_id"]: ln for ln in po["lines"]}
        grn_id = new_id("grn")
        grn_no = self.custom_fields.next_number(tenant_id, company_id, "GRN")
        rdate = today_iso()
        on_time = 1 if rdate <= po["expected_date"] else 0

        total_received_value = Decimal("0.00")
        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO proc_grns (id, tenant_id, company_id, grn_no, po_id, vendor_id, warehouse_id, qc_hold, receipt_date, on_time, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (grn_id, tenant_id, company_id, grn_no, po_id, po["vendor_id"], warehouse_id, 1 if qc_hold else 0, rdate, on_time, actor_id, utc_now_iso()),
            )
            for ln in lines:
                item_id = ln["item_id"]
                pl = po_line_map.get(item_id)
                if not pl:
                    raise ValueError(f"Item {item_id} not present on PO {po['po_no']}")
                qty_rcv = round_qty(ln["qty_received"])
                max_allowed = to_decimal(pl["qty"]) * (Decimal("1") + to_decimal(tolerance_pct) / Decimal("100"))
                if to_decimal(pl["received_qty"]) + qty_rcv > max_allowed:
                    raise ValueError(f"Over-delivery beyond {tolerance_pct}% tolerance for item {item_id}")
                ucost = to_decimal(ln.get("unit_cost", pl["unit_cost"]))
                total_received_value += round_money(qty_rcv * ucost)
                self.db.execute(
                    "INSERT INTO proc_grn_lines (id, tenant_id, grn_id, item_id, qty_received, unit_cost, batch_no, expiry_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id("grnl"), tenant_id, grn_id, item_id, str(qty_rcv), str(round_money(ucost)), ln.get("batch_no"), ln.get("expiry_date")),
                )
                self.db.execute(
                    "UPDATE proc_po_lines SET received_qty = ? WHERE tenant_id = ? AND id = ?",
                    (str(to_decimal(pl["received_qty"]) + qty_rcv), tenant_id, pl["id"]),
                )
                self.inventory.record_stock_movement(
                    tenant_id, company_id, item_id, warehouse_id, float(qty_rcv),
                    unit_cost=float(ucost), movement_type="grn", batch_no=ln.get("batch_no"),
                    expiry_date=ln.get("expiry_date"), ref_type="grn", ref_id=grn_id, actor_id=actor_id,
                )

            jrn_id = None
            if total_received_value > 0:
                jrn = self.finance.post_journal_entry(
                    tenant_id, company_id,
                    [{"account_code": "1200", "debit": float(total_received_value), "credit": 0}, {"account_code": "2010", "debit": 0, "credit": float(total_received_value)}],
                    description=f"GRN {grn_no} against PO {po['po_no']}",
                    ref_type="grn", ref_id=grn_id, entry_date=rdate, actor_id=actor_id,
                )
                jrn_id = jrn["id"]
                self.db.execute("UPDATE proc_grns SET journal_id = ? WHERE tenant_id = ? AND id = ?", (jrn_id, tenant_id, grn_id))

            updated_lines = self.db.fetchall("SELECT qty, received_qty FROM proc_po_lines WHERE tenant_id = ? AND po_id = ?", (tenant_id, po_id))
            all_done = all(to_decimal(l["received_qty"]) >= to_decimal(l["qty"]) for l in updated_lines)
            self.db.execute(
                "UPDATE proc_purchase_orders SET status = ? WHERE tenant_id = ? AND id = ?",
                ("received" if all_done else "partial_received", tenant_id, po_id),
            )

            grns = self.db.fetchall("SELECT on_time FROM proc_grns WHERE tenant_id = ? AND vendor_id = ?", (tenant_id, po["vendor_id"]))
            if grns:
                otr = round((sum(int(g["on_time"]) for g in grns) / len(grns)) * 100.0, 2)
                self.db.execute("UPDATE proc_vendors SET on_time_rate = ? WHERE tenant_id = ? AND id = ?", (otr, tenant_id, po["vendor_id"]))

            grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
            assert grn is not None
            grn["lines"] = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ?", (tenant_id, grn_id))

        self.events.publish(events_schema.PROCUREMENT_GRN_RECEIVED, grn, tenant_id=tenant_id)
        return grn

    def create_3way_matched_bill(self, tenant_id: str, company_id: str, grn_id: str, vendor_invoice_no: str = "", tds_rate: float = 0.0, actor_id: str = "system") -> Dict[str, Any]:
        grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
        if not grn:
            raise KeyError(f"GRN not found: {grn_id}")
        po = self.get_po(tenant_id, grn["po_id"])
        glines = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE grn_id = ?", (grn_id,))
        po_tax = {l["item_id"]: float(l["tax_rate"]) for l in po["lines"]}
        bill_lines = [
            {
                "item_id": g["item_id"],
                "description": f"GRN {grn['grn_no']} - {g['item_id']}",
                "qty": float(g["qty_received"]),
                "unit_cost": float(g["unit_cost"]),
                "tax_rate": po_tax.get(g["item_id"], 18.0),
                "account_code": "2010",  # Clears GRNI
            }
            for g in glines
        ]
        bill = self.finance.create_ap_bill(
            tenant_id, company_id, po["vendor_id"], po["vendor_name"], bill_lines,
            po_id=po["id"], grn_id=grn_id, vendor_invoice_no=vendor_invoice_no, tds_rate=tds_rate, actor_id=actor_id,
        )
        self.db.execute("UPDATE proc_purchase_orders SET status = 'billed' WHERE id = ?", (po["id"],))
        return bill

    def apply_landed_cost(
        self,
        tenant_id: str,
        company_id: str,
        grn_id: str,
        freight_cost: float = 0.0,
        customs_duty: float = 0.0,
        insurance_cost: float = 0.0,
        other_charges: float = 0.0,
        hs_code: str = "",
        lc_reference: str = "",
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
        if not grn:
            raise KeyError(f"GRN not found: {grn_id}")
        total = round_money(to_decimal(freight_cost) + to_decimal(customs_duty) + to_decimal(insurance_cost) + to_decimal(other_charges))
        if total <= 0:
            raise ValueError("Total landed cost must be positive")
        glines = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE grn_id = ?", (grn_id,))
        base_val = sum((to_decimal(g["qty_received"]) * to_decimal(g["unit_cost"]) for g in glines), Decimal("0")) or Decimal("1")
        allocations = []
        for g in glines:
            share = (to_decimal(g["qty_received"]) * to_decimal(g["unit_cost"])) / base_val
            alloc = round_money(total * share)
            allocations.append({"item_id": g["item_id"], "allocated_cost": money_float(alloc), "per_unit_add": money_float(alloc / to_decimal(g["qty_received"]))})

        with self.db.transaction(tenant_id):
            lcid = new_id("lc")
            self.db.execute(
                "INSERT INTO proc_landed_costs (id, tenant_id, company_id, grn_id, freight_cost, customs_duty, insurance_cost, other_charges, total_landed_cost, hs_code, lc_reference, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (lcid, tenant_id, company_id, grn_id, str(round_money(freight_cost)), str(round_money(customs_duty)), str(round_money(insurance_cost)), str(round_money(other_charges)), str(total), hs_code, lc_reference, utc_now_iso()),
            )
            self.finance.post_journal_entry(
                tenant_id, company_id,
                [{"account_code": "1200", "debit": float(total), "credit": 0}, {"account_code": "2000", "debit": 0, "credit": float(total)}],
                description=f"Landed Cost Allocation for GRN {grn['grn_no']}",
                ref_type="landed_cost", ref_id=lcid, actor_id=actor_id,
            )
            res = {"id": lcid, "grn_id": grn_id, "total_landed_cost": money_float(total), "allocations": allocations, "hs_code": hs_code, "lc_reference": lc_reference}
        self.events.publish(events_schema.PROCUREMENT_LANDED_COST_APPLIED, res, tenant_id=tenant_id)
        return res

    def create_purchase_return(self, tenant_id: str, company_id: str, vendor_id: str, item_id: str, warehouse_id: str, qty: float, unit_cost: float, reason: str = "", grn_id: Optional[str] = None, actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            rid = new_id("pret")
            rno = self.custom_fields.next_number(tenant_id, company_id, "PRET")
            self.inventory.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, -abs(qty), unit_cost=unit_cost,
                movement_type="return", ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
            )
            self.db.execute(
                "INSERT INTO proc_returns (id, tenant_id, company_id, return_no, grn_id, vendor_id, item_id, warehouse_id, qty, unit_cost, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, tenant_id, company_id, rno, grn_id, vendor_id, item_id, warehouse_id, str(round_qty(qty)), str(round_money(unit_cost)), reason, utc_now_iso()),
            )
            amt = float(round_money(to_decimal(qty) * to_decimal(unit_cost)))
            self.finance.post_journal_entry(
                tenant_id, company_id,
                [{"account_code": "2000", "debit": amt, "credit": 0}, {"account_code": "1200", "debit": 0, "credit": amt}],
                description=f"Purchase Return / Debit Note {rno}: {reason}", ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
            )
            row = self.db.fetchone("SELECT * FROM proc_returns WHERE tenant_id = ? AND id = ?", (tenant_id, rid))
            assert row is not None
            return row
