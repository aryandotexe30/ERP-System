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
        self.events.subscribe(events_schema.CORE_APPROVAL_DECIDED, self._on_approval_decided)

    def _on_approval_decided(self, envelope: Dict[str, Any]) -> None:
        payload = envelope.get("payload") or {}
        if payload.get("entity_type") != "purchase_order":
            return
        tenant_id = str(envelope.get("tenant_id") or payload.get("tenant_id") or "")
        po_id = str(payload.get("entity_id") or "")
        decision_status = str(payload.get("status") or "")
        if not tenant_id or not po_id:
            return
        if decision_status == "approved":
            self.db.execute(
                "UPDATE proc_purchase_orders SET status = 'approved' "
                "WHERE tenant_id = ? AND id = ? AND status = 'pending_approval'",
                (tenant_id, po_id),
            )
            po = self.db.fetchone(
                "SELECT * FROM proc_purchase_orders WHERE tenant_id = ? AND id = ?",
                (tenant_id, po_id),
            )
            if po:
                self.events.publish(events_schema.PROCUREMENT_PO_APPROVED, po, tenant_id=tenant_id)
        elif decision_status == "rejected":
            self.db.execute(
                "UPDATE proc_purchase_orders SET status = 'cancelled' "
                "WHERE tenant_id = ? AND id = ? AND status = 'pending_approval'",
                (tenant_id, po_id),
            )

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
    ) -> Dict[str, Any]:
        vid = new_id("vnd")
        self.db.execute(
            "INSERT INTO proc_vendors (id, tenant_id, company_id, code, name, email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tenant_id, company_id, code.upper().strip(), name.strip(), email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_vendors WHERE id = ?", (vid,))
        assert row is not None
        return row

    def list_vendors(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM proc_vendors WHERE tenant_id = ? AND company_id = ? ORDER BY name ASC", (tenant_id, company_id))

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
        if not items:
            raise ValueError("Purchase requisition requires at least one item")
        for it in items:
            if to_decimal(it.get("qty", 0)) <= 0:
                raise ValueError("Requisition item quantity must be positive")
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

    def get_requisition(self, tenant_id: str, req_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM proc_requisitions WHERE tenant_id = ? AND id = ?", (tenant_id, req_id))
        if not row:
            raise KeyError(f"Requisition not found: {req_id}")
        row["items"] = json.loads(row.pop("items_json") or "[]")
        return row

    def list_requisitions(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM proc_requisitions WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC",
            (tenant_id, company_id),
        )
        for r in rows:
            r["items"] = json.loads(r.pop("items_json") or "[]")
        return rows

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
        requisition_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        vendor = self.db.fetchone("SELECT * FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, vendor_id))
        if not vendor:
            raise KeyError(f"Vendor not found: {vendor_id}")
        if not lines:
            raise ValueError("Purchase order requires at least one line")
        odate = today_iso()
        edate = expected_date or (dt.date.today() + dt.timedelta(days=7)).isoformat()
        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        linked_reqs = set()
        for ln in lines:
            qty = to_decimal(ln["qty"])
            cost = to_decimal(ln["unit_cost"])
            if qty <= 0:
                raise ValueError("Purchase order line quantity must be positive")
            if cost < 0:
                raise ValueError("Purchase order unit cost cannot be negative")
            trate = to_decimal(ln.get("tax_rate", 18.0))
            base = round_money(qty * cost)
            tax = round_money(base * trate / Decimal("100"))
            subtotal += base
            tax_total += tax
            req_id = ln.get("requisition_id") or requisition_id
            if req_id:
                linked_reqs.add(str(req_id))
            parsed.append({
                "item_id": ln["item_id"],
                "description": ln.get("description", ln["item_id"]),
                "qty": str(round_qty(qty)),
                "unit_cost": str(round_money(cost)),
                "tax_rate": str(round_money(trate)),
                "line_total": str(base + tax),
                "requisition_id": req_id,
            })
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
                    "INSERT INTO proc_po_lines (id, tenant_id, po_id, item_id, description, qty, received_qty, unit_cost, tax_rate, line_total, requisition_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, '0', ?, ?, ?, ?)",
                    (new_id("pol"), tenant_id, po_id, p["item_id"], p["description"], p["qty"], p["unit_cost"], p["tax_rate"], p["line_total"], p["requisition_id"]),
                )
            for req_id in linked_reqs:
                self._refresh_requisition_status(tenant_id, req_id)
        po = self.get_po(tenant_id, po_id)
        self.events.publish(events_schema.PROCUREMENT_PO_CREATED, po, tenant_id=tenant_id)
        return po

    def _refresh_requisition_status(self, tenant_id: str, req_id: str) -> None:
        req_row = self.db.fetchone("SELECT id, items_json, status FROM proc_requisitions WHERE tenant_id = ? AND id = ?", (tenant_id, req_id))
        if not req_row or req_row["status"] == "rejected":
            return
        req_items = json.loads(req_row["items_json"] or "[]")
        if not req_items:
            return
        required: Dict[str, Decimal] = {}
        for it in req_items:
            iid = str(it.get("item_id") or "")
            if iid:
                required[iid] = required.get(iid, Decimal("0")) + to_decimal(it.get("qty", 0))
        ordered_rows = self.db.fetchall(
            "SELECT l.item_id, l.qty FROM proc_po_lines l "
            "JOIN proc_purchase_orders po ON po.id = l.po_id AND po.tenant_id = l.tenant_id "
            "WHERE l.tenant_id = ? AND l.requisition_id = ? AND po.status != 'cancelled'",
            (tenant_id, req_id),
        )
        ordered: Dict[str, Decimal] = {}
        for r in ordered_rows:
            iid = str(r["item_id"])
            ordered[iid] = ordered.get(iid, Decimal("0")) + to_decimal(r["qty"])
        if required and all(ordered.get(iid, Decimal("0")) >= qty for iid, qty in required.items()):
            self.db.execute(
                "UPDATE proc_requisitions SET status = 'converted' WHERE tenant_id = ? AND id = ?",
                (tenant_id, req_id),
            )

    def get_po(self, tenant_id: str, po_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM proc_purchase_orders WHERE tenant_id = ? AND id = ?", (tenant_id, po_id))
        if not row:
            raise KeyError(f"PO not found: {po_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM proc_po_lines WHERE tenant_id = ? AND po_id = ?", (tenant_id, po_id))
        return row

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
        if po["status"] in ("pending_approval", "cancelled", "draft", "billed"):
            raise ValueError(f"PO is in status '{po['status']}' and cannot be received")
        if not lines:
            raise ValueError("GRN requires at least one line")

        # Determine effective receipt warehouse (route to quarantine warehouse if qc_hold is active)
        effective_wh_id = warehouse_id
        if qc_hold:
            wh_row = self.db.fetchone("SELECT id, warehouse_type FROM inv_warehouses WHERE tenant_id = ? AND id = ?", (tenant_id, warehouse_id))
            if not wh_row or wh_row["warehouse_type"] != "quarantine":
                q_wh = self.db.fetchone(
                    "SELECT id FROM inv_warehouses WHERE tenant_id = ? AND company_id = ? AND warehouse_type = 'quarantine' ORDER BY code ASC LIMIT 1",
                    (tenant_id, company_id),
                )
                if not q_wh:
                    q_wh = self.inventory.create_warehouse(tenant_id, company_id, "QUAR", "Quarantine / QC Hold", warehouse_type="quarantine")
                effective_wh_id = str(q_wh["id"])

        po_lines_by_id: Dict[str, Dict[str, Any]] = {}
        po_lines_by_item: Dict[str, List[Dict[str, Any]]] = {}
        for pl in po["lines"]:
            entry = {**pl, "_received": to_decimal(pl["received_qty"]), "_qty": to_decimal(pl["qty"])}
            po_lines_by_id[str(pl["id"])] = entry
            po_lines_by_item.setdefault(str(pl["item_id"]), []).append(entry)

        grn_id = new_id("grn")
        grn_no = self.custom_fields.next_number(tenant_id, company_id, "GRN")
        rdate = today_iso()
        on_time = 1 if rdate <= po["expected_date"] else 0
        tol_factor = Decimal("1") + to_decimal(tolerance_pct) / Decimal("100")

        total_received_value = Decimal("0.00")
        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO proc_grns (id, tenant_id, company_id, grn_no, po_id, vendor_id, warehouse_id, qc_hold, receipt_date, on_time, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (grn_id, tenant_id, company_id, grn_no, po_id, po["vendor_id"], effective_wh_id, 1 if qc_hold else 0, rdate, on_time, actor_id, utc_now_iso()),
            )
            for ln in lines:
                item_id = str(ln["item_id"])
                qty_rcv = round_qty(ln["qty_received"])
                if qty_rcv <= 0:
                    raise ValueError(f"GRN received quantity must be positive for item {item_id}")

                po_line_id = ln.get("po_line_id")
                allocations: List[tuple] = []
                if po_line_id:
                    pl = po_lines_by_id.get(str(po_line_id))
                    if not pl or str(pl["item_id"]) != item_id:
                        raise ValueError(f"PO line {po_line_id} for item {item_id} not found on PO {po['po_no']}")
                    max_allowed = pl["_qty"] * tol_factor
                    if pl["_received"] + qty_rcv > max_allowed:
                        raise ValueError(f"Over-delivery beyond {tolerance_pct}% tolerance for item {item_id}")
                    pl["_received"] += qty_rcv
                    allocations.append((pl, qty_rcv))
                else:
                    candidates = po_lines_by_item.get(item_id)
                    if not candidates:
                        raise ValueError(f"Item {item_id} not present on PO {po['po_no']}")
                    total_po_qty = sum((c["_qty"] for c in candidates), Decimal("0"))
                    total_already = sum((c["_received"] for c in candidates), Decimal("0"))
                    if total_already + qty_rcv > total_po_qty * tol_factor:
                        raise ValueError(f"Over-delivery beyond {tolerance_pct}% tolerance for item {item_id}")
                    rem = qty_rcv
                    for c in candidates:
                        open_cap = max(Decimal("0"), c["_qty"] - c["_received"])
                        if open_cap > 0 and rem > 0:
                            take = min(open_cap, rem)
                            c["_received"] += take
                            allocations.append((c, take))
                            rem -= take
                    if rem > 0:
                        # Within tolerance overage: assign to the last matching PO line
                        last_c = candidates[-1]
                        last_c["_received"] += rem
                        if allocations and allocations[-1][0]["id"] == last_c["id"]:
                            allocations[-1] = (last_c, allocations[-1][1] + rem)
                        else:
                            allocations.append((last_c, rem))

                for pl, alloc_qty in allocations:
                    ucost = to_decimal(ln.get("unit_cost", pl["unit_cost"]))
                    if ucost < 0:
                        raise ValueError("GRN unit cost cannot be negative")
                    total_received_value += round_money(alloc_qty * ucost)
                    self.db.execute(
                        "INSERT INTO proc_grn_lines (id, tenant_id, grn_id, po_line_id, item_id, qty_received, unit_cost, batch_no, expiry_date) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (new_id("grnl"), tenant_id, grn_id, pl["id"], item_id, str(alloc_qty), str(round_money(ucost)), ln.get("batch_no"), ln.get("expiry_date")),
                    )
                    self.db.execute(
                        "UPDATE proc_po_lines SET received_qty = ? WHERE tenant_id = ? AND id = ?",
                        (str(round_qty(pl["_received"])), tenant_id, pl["id"]),
                    )
                    self.inventory.record_stock_movement(
                        tenant_id, company_id, item_id, effective_wh_id, float(alloc_qty),
                        unit_cost=float(ucost), movement_type="grn", batch_no=ln.get("batch_no"),
                        expiry_date=ln.get("expiry_date"), ref_type="grn", ref_id=grn_id, actor_id=actor_id,
                    )
                    if qc_hold and ln.get("batch_no"):
                        self.inventory.quarantine_batch(
                            tenant_id, company_id, item_id, str(ln["batch_no"]),
                            f"QC Hold on GRN {grn_no}", actor_id=actor_id,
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
        with self.db.transaction(tenant_id):
            grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
            if not grn:
                raise KeyError(f"GRN not found: {grn_id}")
            self.db.lock_row("proc_grns", tenant_id, grn_id)
            existing_bill = self.db.fetchone(
                "SELECT id, bill_no FROM fin_ap_bills WHERE tenant_id = ? AND grn_id = ? AND bill_type = 'bill' AND status != 'cancelled'",
                (tenant_id, grn_id),
            )
            if existing_bill:
                raise ValueError(f"GRN {grn['grn_no']} has already been billed ({existing_bill['bill_no']})")

            po = self.get_po(tenant_id, grn["po_id"])
            glines = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ?", (tenant_id, grn_id))
            po_tax_by_line = {l["id"]: float(l["tax_rate"]) for l in po["lines"]}
            po_tax_by_item = {l["item_id"]: float(l["tax_rate"]) for l in po["lines"]}
            bill_lines = [
                {
                    "item_id": g["item_id"],
                    "description": f"GRN {grn['grn_no']} - {g['item_id']}",
                    "qty": float(g["qty_received"]),
                    "unit_cost": float(g["unit_cost"]),
                    "tax_rate": po_tax_by_line.get(g.get("po_line_id"), po_tax_by_item.get(g["item_id"], 18.0)),
                    "account_code": "2010",  # Clears GRNI
                }
                for g in glines
            ]
            bill = self.finance.create_ap_bill(
                tenant_id, company_id, po["vendor_id"], po["vendor_name"], bill_lines,
                po_id=po["id"], grn_id=grn_id, vendor_invoice_no=vendor_invoice_no, tds_rate=tds_rate, actor_id=actor_id,
            )

            all_received = all(to_decimal(l["received_qty"]) >= to_decimal(l["qty"]) for l in po["lines"])
            po_grns = self.db.fetchall("SELECT id FROM proc_grns WHERE tenant_id = ? AND po_id = ?", (tenant_id, po["id"]))
            all_grns_billed = True
            for pg in po_grns:
                b = self.db.fetchone(
                    "SELECT id FROM fin_ap_bills WHERE tenant_id = ? AND grn_id = ? AND bill_type = 'bill' AND status != 'cancelled'",
                    (tenant_id, pg["id"]),
                )
                if not b:
                    all_grns_billed = False
                    break
            new_po_status = "billed" if (all_received and all_grns_billed) else "partially_billed"
            self.db.execute(
                "UPDATE proc_purchase_orders SET status = ? WHERE tenant_id = ? AND id = ?",
                (new_po_status, tenant_id, po["id"]),
            )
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
        vendor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
        if not grn:
            raise KeyError(f"GRN not found: {grn_id}")
        total = round_money(to_decimal(freight_cost) + to_decimal(customs_duty) + to_decimal(insurance_cost) + to_decimal(other_charges))
        if total <= 0:
            raise ValueError("Total landed cost must be positive")
        glines = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ?", (tenant_id, grn_id))
        base_val = sum((to_decimal(g["qty_received"]) * to_decimal(g["unit_cost"]) for g in glines), Decimal("0")) or Decimal("1")
        allocations = []
        allocated_acc = Decimal("0.00")
        for idx, g in enumerate(glines):
            if idx == len(glines) - 1:
                alloc = round_money(total - allocated_acc)
            else:
                share = (to_decimal(g["qty_received"]) * to_decimal(g["unit_cost"])) / base_val
                alloc = round_money(total * share)
                allocated_acc += alloc
            q_rcv = to_decimal(g["qty_received"])
            allocations.append({
                "item_id": g["item_id"],
                "qty_received": qty_float(q_rcv),
                "allocated_cost": money_float(alloc),
                "per_unit_add": money_float(alloc / q_rcv) if q_rcv > 0 else 0.0,
            })

        lc_vendor_id = vendor_id or grn["vendor_id"]
        vnd = self.db.fetchone("SELECT name FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, lc_vendor_id))
        vnd_name = vnd["name"] if vnd else lc_vendor_id

        with self.db.transaction(tenant_id):
            lcid = new_id("lc")
            self.db.execute(
                "INSERT INTO proc_landed_costs (id, tenant_id, company_id, grn_id, freight_cost, customs_duty, insurance_cost, other_charges, total_landed_cost, hs_code, lc_reference, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (lcid, tenant_id, company_id, grn_id, str(round_money(freight_cost)), str(round_money(customs_duty)), str(round_money(insurance_cost)), str(round_money(other_charges)), str(total), hs_code, lc_reference, utc_now_iso()),
            )
            for a in allocations:
                if a["allocated_cost"] > 0 and hasattr(self.inventory, "apply_landed_cost_to_stock"):
                    self.inventory.apply_landed_cost_to_stock(  # type: ignore[attr-defined]
                        tenant_id, company_id, a["item_id"], grn["warehouse_id"],
                        a["allocated_cost"], a["qty_received"], grn_id, lcid, actor_id=actor_id,
                    )
            bill = self.finance.create_ap_bill(
                tenant_id, company_id, lc_vendor_id, vnd_name,
                [{"description": f"Landed Cost Allocation for GRN {grn['grn_no']}", "qty": 1, "unit_cost": float(total), "tax_rate": 0.0, "account_code": "1200"}],
                vendor_invoice_no=lc_reference or f"LC-{grn['grn_no']}",
                ref_type="landed_cost", ref_id=lcid, actor_id=actor_id,
            )
            res = {"id": lcid, "grn_id": grn_id, "bill_id": bill["id"], "total_landed_cost": money_float(total), "allocations": allocations, "hs_code": hs_code, "lc_reference": lc_reference}
        self.events.publish(events_schema.PROCUREMENT_LANDED_COST_APPLIED, res, tenant_id=tenant_id)
        return res

    def create_purchase_return(
        self,
        tenant_id: str,
        company_id: str,
        vendor_id: str,
        item_id: str,
        warehouse_id: str,
        qty: float,
        unit_cost: float,
        reason: str = "",
        grn_id: Optional[str] = None,
        actor_id: str = "system",
        tax_rate: Optional[float] = None,
    ) -> Dict[str, Any]:
        if to_decimal(qty) <= 0:
            raise ValueError("Purchase return quantity must be positive")
        if to_decimal(unit_cost) < 0:
            raise ValueError("Purchase return unit cost cannot be negative")
        with self.db.transaction(tenant_id):
            rid = new_id("pret")
            rno = self.custom_fields.next_number(tenant_id, company_id, "PRET")
            resolved_tax = to_decimal(tax_rate) if tax_rate is not None else None
            if resolved_tax is None and grn_id:
                grn = self.db.fetchone("SELECT po_id FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
                if grn:
                    pl = self.db.fetchone(
                        "SELECT tax_rate FROM proc_po_lines WHERE tenant_id = ? AND po_id = ? AND item_id = ? LIMIT 1",
                        (tenant_id, grn["po_id"], item_id),
                    )
                    if pl:
                        resolved_tax = to_decimal(pl["tax_rate"])
            if resolved_tax is None:
                item = self.inventory.get_item(tenant_id, item_id)
                resolved_tax = to_decimal(item["tax_rate"]) if item else Decimal("0.00")

            vnd = self.db.fetchone("SELECT name FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, vendor_id))
            vnd_name = vnd["name"] if vnd else vendor_id

            self.inventory.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, -abs(qty), unit_cost=unit_cost,
                movement_type="return", ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
            )
            self.db.execute(
                "INSERT INTO proc_returns (id, tenant_id, company_id, return_no, grn_id, vendor_id, item_id, warehouse_id, qty, unit_cost, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, tenant_id, company_id, rno, grn_id, vendor_id, item_id, warehouse_id, str(round_qty(qty)), str(round_money(unit_cost)), reason, utc_now_iso()),
            )
            dn = self.finance.create_ap_bill(
                tenant_id, company_id, vendor_id, vnd_name,
                [{
                    "item_id": item_id,
                    "description": f"Purchase Return / Debit Note {rno}: {reason}",
                    "qty": float(qty),
                    "unit_cost": float(unit_cost),
                    "tax_rate": float(resolved_tax),
                    "account_code": "1200",
                }],
                ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
                bill_type="debit_note",
            )
            row = self.db.fetchone("SELECT * FROM proc_returns WHERE tenant_id = ? AND id = ?", (tenant_id, rid))
            assert row is not None
            row["debit_note_id"] = dn["id"]
            return row
