from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.contracts.core_contracts import ApprovalContract, AuthContract
from packages.contracts.finance_contract import FinanceContract
from packages.contracts.inventory_contract import InventoryContract
from packages.core.audit import AuditService
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.record_updates import ensure_unique, flag, required_text, text, update_record
from packages.core.utils import money_float, new_id, qty_float, round_money, round_qty, to_decimal, today_iso, utc_now_iso

from packages.modules.procurement.requests import PurchaseRequestsMixin

DEFAULT_APPROVAL_LIMIT = Decimal("100000")


class ProcurementService(PurchaseRequestsMixin):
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
        auth: Optional[AuthContract] = None,
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.custom_fields = custom_fields
        self.approvals = approvals
        self.finance = finance
        self.inventory = inventory
        self.auth = auth
        events.subscribe(events_schema.CORE_APPROVAL_DECIDED, self._on_approval_decided)

    def _on_approval_decided(self, envelope: Dict[str, Any]) -> None:
        request = envelope["payload"]
        if request.get("entity_type") == "purchase_request":
            self._request_decided(envelope["tenant_id"], request)
            return
        if request.get("entity_type") != "purchase_order" or request["status"] not in ("approved", "rejected"):
            return
        self.db.execute(
            "UPDATE proc_purchase_orders SET status = ? WHERE tenant_id = ? AND id = ? AND status = 'pending_approval'",
            (request["status"], envelope["tenant_id"], request["entity_id"]),
        )
        self._refresh_requisitions_of(envelope["tenant_id"], request["entity_id"])
        if request["status"] == "approved" and self.db.fetchone("SELECT id FROM proc_purchase_orders WHERE tenant_id = ? AND id = ?", (envelope["tenant_id"], request["entity_id"])):
            self.events.publish(events_schema.PROCUREMENT_PO_APPROVED, self.get_po(envelope["tenant_id"], request["entity_id"]), tenant_id=envelope["tenant_id"])

    def _approval_limit(self, tenant_id: str) -> Decimal:
        """Orders from this amount need approval. An approval rule for purchase orders replaces the usual limit."""
        limits = [to_decimal(r["min_amount"]) for r in self.db.fetchall(
            "SELECT min_amount FROM core_approval_rules WHERE tenant_id = ? AND entity_type = 'purchase_order' AND is_active = 1", (tenant_id,))]
        return min(limits) if limits else DEFAULT_APPROVAL_LIMIT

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
        advance_pct: Any = 0,
    ) -> Dict[str, Any]:
        vid = new_id("vnd")
        advance = self._share(advance_pct)
        ensure_unique(self.db, "proc_vendors", "Supplier", tenant_id, company_id, "code", code.upper().strip())
        self.db.execute(
            "INSERT INTO proc_vendors (id, tenant_id, company_id, code, name, email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, address, state_code, advance_pct, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vid, tenant_id, company_id, code.upper().strip(), name.strip(), email, phone, gstin_tax_id, msme_reg_no, payment_terms_days, address.strip(), state_code or gstin_tax_id[:2], advance, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM proc_vendors WHERE id = ?", (vid,))
        assert row is not None
        return row

    @staticmethod
    def _share(value: Any) -> str:
        try:
            share = to_decimal(value or 0)
        except ArithmeticError:
            raise ValueError("Enter the advance as a percentage") from None
        if not 0 <= share <= 100:
            raise ValueError("The advance must be between 0 and 100%")
        return str(share)

    def list_vendors(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM proc_vendors WHERE tenant_id = ? AND company_id = ? ORDER BY name ASC", (tenant_id, company_id))

    def update_vendor(self, tenant_id: str, company_id: str, vendor_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        fields = {
            "code": lambda v: required_text("Code")(v).upper(),
            "name": required_text("Name"),
            "payment_terms_days": int,
            "is_active": flag,
            "advance_pct": self._share,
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

    def create_rfq(self, tenant_id: str, company_id: str, title: str, items: List[Dict[str, Any]], requisition_id: Optional[str] = None) -> Dict[str, Any]:
        rid = new_id("rfq")
        rno = self.custom_fields.next_number(tenant_id, company_id, "RFQ")
        self.db.execute(
            "INSERT INTO proc_rfqs (id, tenant_id, company_id, rfq_no, title, items_json, status, created_at, requisition_id) VALUES (?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (rid, tenant_id, company_id, rno, title, json.dumps(items), utc_now_iso(), requisition_id),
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
        approval_threshold: Optional[float] = None,
        actor_id: str = "system",
        requisition_id: Optional[str] = None,
        rfq_id: Optional[str] = None,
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
        if not lines:
            raise ValueError("Add at least one item to the order")
        linked_reqs = set()
        for ln in lines:
            qty = round_qty(ln["qty"])
            cost = to_decimal(ln["unit_cost"])
            if qty <= 0:
                raise ValueError("Quantity must be more than zero")
            if cost < 0:
                raise ValueError("Cost can't be negative")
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
        limit = self._approval_limit(tenant_id) if approval_threshold is None else to_decimal(approval_threshold)
        # Someone who may approve orders does not need a second person for their own.
        approver = self.auth is not None and self.auth.has_permission(tenant_id, actor_id, "approvals.write")
        if grand >= limit and not approver:
            status = "pending_approval"
            apr = self.approvals.request_approval(tenant_id, "purchase_order", po_id, actor_id, amount=float(grand), summary=f"PO {po_no} to {vendor['name']}")
            apr_id = apr["id"]

        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO proc_purchase_orders (id, tenant_id, company_id, po_no, po_type, vendor_id, vendor_name, "
                "order_date, expected_date, subtotal, tax_total, grand_total, status, approval_request_id, created_by, created_at, rfq_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (po_id, tenant_id, company_id, po_no, po_type, vendor_id, vendor["name"], odate, edate, str(subtotal), str(tax_total), str(grand), status, apr_id, actor_id, utc_now_iso(), rfq_id),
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
            "WHERE l.tenant_id = ? AND l.requisition_id = ? AND po.status NOT IN ('cancelled', 'rejected')",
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
        elif req_row["status"] == "converted":  # an order for it was cancelled or refused, so it can be bought again
            self.db.execute(
                "UPDATE proc_requisitions SET status = CASE WHEN decided_at IS NULL THEN 'open' ELSE 'approved' END WHERE tenant_id = ? AND id = ?",
                (tenant_id, req_id),
            )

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
            self._refresh_requisitions_of(tenant_id, po_id)
            self.audit.log(tenant_id, actor_id, "procurement.po_cancelled", "purchase_order", po_id, old_values={"status": po["status"]}, new_values={"status": "cancelled", "reason": reason})
        return self.get_po(tenant_id, po_id)

    def cancel_requisition(self, tenant_id: str, company_id: str, req_id: str, reason: str = "", actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            req = self.get_requisition(tenant_id, req_id)
            if req["company_id"] != company_id:
                raise KeyError("Requisition not found")
            if req["status"] == "rejected":
                raise ValueError(f"{req['req_no']} is already rejected")
            bought = self.db.fetchone(
                "SELECT po.po_no FROM proc_po_lines l JOIN proc_purchase_orders po ON po.id = l.po_id "
                "WHERE l.tenant_id = ? AND l.requisition_id = ? AND po.status NOT IN ('cancelled', 'rejected') LIMIT 1",
                (tenant_id, req_id),
            )
            if bought:
                raise ValueError(f"{req['req_no']} is already ordered on {bought['po_no']}. Cancel that order first")
            self._set_decision(tenant_id, req_id, "rejected", actor_id, reason)
            self._drop_approval(tenant_id, req)
            self.audit.log(tenant_id, actor_id, "procurement.requisition_cancelled", "requisition", req_id, old_values={"status": req["status"]}, new_values={"status": "rejected", "reason": reason})
        return self.get_requisition(tenant_id, req_id)

    def list_requisitions(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM proc_requisitions WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        for r in rows:
            r["items"] = json.loads(r.pop("items_json"))
        return rows

    def list_pos(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM proc_purchase_orders WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        lines: Dict[str, List[Dict[str, Any]]] = {}
        for ln in self.db.fetchall("SELECT * FROM proc_po_lines WHERE tenant_id = ?", (tenant_id,)) if rows else []:
            lines.setdefault(ln["po_id"], []).append(ln)
        for r in rows:
            r["lines"] = lines.get(r["id"], [])
        calls: Dict[str, List[Dict[str, Any]]] = {}
        for call in self.db.fetchall("SELECT c.po_line_id, c.due_date, c.qty FROM proc_po_calls c JOIN proc_purchase_orders p ON p.tenant_id = c.tenant_id AND p.id = c.po_id WHERE c.tenant_id = ? AND p.company_id = ? ORDER BY c.due_date", (tenant_id, company_id)):
            calls.setdefault(call["po_line_id"], []).append(call)
        for r in rows:
            for ln in r["lines"]:
                came = to_decimal(ln["received_qty"])  # what has come counts towards the earliest deliveries
                ln["deliveries"] = []
                for call in calls.get(ln["id"], []):
                    used = min(came, to_decimal(call["qty"]))
                    came -= used
                    ln["deliveries"].append({"due_date": call["due_date"], "qty": call["qty"], "left": str(to_decimal(call["qty"]) - used)})
        return rows

    def plan_deliveries(self, tenant_id: str, company_id: str, po_id: str, data: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        """Split an order into equal deliveries, a day, a week or a month apart, so that less has to be kept in the store."""
        try:
            first, times = dt.date.fromisoformat(str(data.get("first_date") or "")), int(data.get("times") or 0)
        except ValueError:
            raise ValueError("Enter the first delivery date and the number of deliveries") from None
        gap = {"day": 1, "week": 7, "month": 30}.get(str(data.get("every") or "week"))
        if gap is None:
            raise ValueError("Deliveries can come every day, week or month")
        if not 1 <= times <= 366:
            raise ValueError("The number of deliveries must be from 1 to 366")
        with self.db.transaction(tenant_id):
            po = next((p for p in self.list_pos(tenant_id, company_id) if p["id"] == po_id), None)
            if not po:
                raise KeyError("Purchase order not found")
            if po["status"] not in ("draft", "pending_approval", "approved", "partial_received"):
                raise ValueError(f"{po['po_no']} has nothing left to come")
            if first.isoformat() < po["order_date"]:
                raise ValueError("The first delivery can't be before the order")
            self.db.execute("DELETE FROM proc_po_calls WHERE tenant_id = ? AND po_id = ?", (tenant_id, po_id))
            for ln in po["lines"]:
                came = to_decimal(ln["received_qty"])
                rest = to_decimal(ln["qty"]) - came
                if rest <= 0:
                    continue
                each = round_qty(rest / times)
                for n in range(times):
                    qty = each if n < times - 1 else rest - each * (times - 1)
                    if n == 0:
                        qty += came  # so that the deliveries add up to the order
                    if qty > 0:
                        self.db.execute("INSERT INTO proc_po_calls (id, tenant_id, po_id, po_line_id, due_date, qty) VALUES (?, ?, ?, ?, ?, ?)",
                                        (new_id("poc"), tenant_id, po_id, ln["id"], (first + dt.timedelta(days=gap * n)).isoformat(), str(qty)))
            last = (first + dt.timedelta(days=gap * (times - 1))).isoformat()
            self.db.execute("UPDATE proc_purchase_orders SET expected_date = ? WHERE tenant_id = ? AND id = ?", (last, tenant_id, po_id))
            self.audit.log(tenant_id, actor_id, "procurement.deliveries_planned", "purchase_order", po_id, new_values={"first_date": first.isoformat(), "every": data.get("every") or "week", "times": times})
        return next(p for p in self.list_pos(tenant_id, company_id) if p["id"] == po_id)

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
            for ln, pl, qty_rcv in self._match_order_lines(po, lines, to_decimal(tolerance_pct)):
                item_id = pl["item_id"]
                ucost = to_decimal(ln.get("unit_cost", pl["unit_cost"]))
                total_received_value += round_money(qty_rcv * ucost)
                self.db.execute(
                    "INSERT INTO proc_grn_lines (id, tenant_id, grn_id, item_id, qty_received, unit_cost, batch_no, expiry_date, po_line_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (new_id("grnl"), tenant_id, grn_id, item_id, str(qty_rcv), str(round_money(ucost)), ln.get("batch_no"), ln.get("expiry_date"), pl["id"]),
                )
                self.db.execute(
                    "UPDATE proc_po_lines SET received_qty = ? WHERE tenant_id = ? AND id = ?",
                    (str(pl["received_qty"]), tenant_id, pl["id"]),
                )
                self.inventory.record_stock_movement(
                    tenant_id, company_id, item_id, effective_wh_id, float(qty_rcv),
                    unit_cost=float(ucost), movement_type="grn", batch_no=ln.get("batch_no"),
                    expiry_date=ln.get("expiry_date"), ref_type="grn", ref_id=grn_id, actor_id=actor_id,
                )
                if qc_hold and ln.get("batch_no"):
                    self.inventory.quarantine_batch(tenant_id, company_id, item_id, str(ln["batch_no"]), f"Waiting for inspection, {grn_no}", actor_id=actor_id)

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

    def _match_order_lines(self, po: Dict[str, Any], received: List[Dict[str, Any]], tolerance_pct: Decimal) -> List[Any]:
        """Share what came in over the order's lines: (received line, order line, quantity). Updates received_qty on the order lines."""
        if not received:
            raise ValueError("Enter what was received")
        matches = []
        for ln in received:
            qty = round_qty(ln["qty_received"])
            if qty <= 0:
                raise ValueError("Received quantity must be more than zero")
            targets = [pl for pl in po["lines"] if (pl["id"] == ln["po_line_id"] if ln.get("po_line_id") else pl["item_id"] == ln["item_id"])]
            if not targets:
                raise ValueError(f"That item is not on {po['po_no']}")
            for i, pl in enumerate(targets):
                already = to_decimal(pl["received_qty"])
                last = i == len(targets) - 1
                take = qty if last else min(qty, max(Decimal("0"), to_decimal(pl["qty"]) - already))
                if take <= 0:
                    continue
                if already + take > to_decimal(pl["qty"]) * (Decimal("1") + tolerance_pct / Decimal("100")):
                    raise ValueError(f"{pl['description']}: {qty_float(already + take):g} received is more than the {qty_float(pl['qty']):g} ordered allows")
                pl["received_qty"] = already + take
                qty -= take
                matches.append((ln, pl, take))
        return matches

    def create_3way_matched_bill(self, tenant_id: str, company_id: str, grn_id: str, vendor_invoice_no: str = "", tds_rate: float = 0.0, actor_id: str = "system") -> Dict[str, Any]:
        grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
        if not grn:
            raise KeyError(f"GRN not found: {grn_id}")
        po = self.get_po(tenant_id, grn["po_id"])
        glines = self.db.fetchall("SELECT * FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ?", (tenant_id, grn_id))
        by_id = {l["id"]: l for l in po["lines"]}
        by_item = {l["item_id"]: l for l in po["lines"]}
        items = {g["item_id"]: self.inventory.get_item(tenant_id, g["item_id"]) or {} for g in glines}
        bill_lines = []
        for g in glines:
            order_line = by_id.get(g["po_line_id"]) or by_item[g["item_id"]]
            bill_lines.append({
                "item_id": g["item_id"],
                "description": items[g["item_id"]].get("name") or order_line["description"],
                "hsn_sac": items[g["item_id"]].get("hsn_sac", ""),
                "qty": float(g["qty_received"]),
                "unit_cost": float(g["unit_cost"]),
                "tax_rate": float(order_line["tax_rate"]),
                "account_code": "2010",  # Clears GRNI
            })
        invoice_no = vendor_invoice_no.strip()
        vendor = self.db.fetchone("SELECT payment_terms_days FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, po["vendor_id"]))
        due = dt.date.today() + dt.timedelta(days=int(vendor["payment_terms_days"]) if vendor else 30)
        with self.db.transaction(tenant_id):
            self.db.lock_row("proc_purchase_orders", tenant_id, po["id"])
            billed = self.db.fetchone("SELECT bill_no FROM fin_ap_bills WHERE tenant_id = ? AND grn_id = ? AND status != 'cancelled'", (tenant_id, grn_id))
            if billed:
                raise ValueError(f"{grn['grn_no']} is already billed on {billed['bill_no']}")
            if invoice_no:
                repeat = self.db.fetchone(
                    "SELECT bill_no FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ? AND vendor_id = ? AND UPPER(vendor_invoice_no) = ? AND status != 'cancelled'",
                    (tenant_id, company_id, po["vendor_id"], invoice_no.upper()),
                )
                if repeat:
                    raise ValueError(f"{po['vendor_name']}'s invoice {invoice_no} is already entered as {repeat['bill_no']}")
            bill = self.finance.create_ap_bill(
                tenant_id, company_id, po["vendor_id"], po["vendor_name"], bill_lines, due_date=due.isoformat(),
                po_id=po["id"], grn_id=grn_id, vendor_invoice_no=invoice_no, tds_rate=tds_rate, actor_id=actor_id,
            )
            unbilled = self.db.fetchone(
                "SELECT g.id FROM proc_grns g WHERE g.tenant_id = ? AND g.po_id = ? AND NOT EXISTS "
                "(SELECT 1 FROM fin_ap_bills b WHERE b.tenant_id = g.tenant_id AND b.grn_id = g.id AND b.status != 'cancelled') LIMIT 1",
                (tenant_id, po["id"]),
            )
            # An order still waiting for goods or for a bill stays open
            if po["status"] == "received" and not unbilled:
                self.db.execute("UPDATE proc_purchase_orders SET status = 'billed' WHERE tenant_id = ? AND id = ?", (tenant_id, po["id"]))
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
            on_stock = Decimal("0.00")
            for a in allocations:
                if a["allocated_cost"] > 0 and hasattr(self.inventory, "apply_landed_cost_to_stock"):
                    added = self.inventory.apply_landed_cost_to_stock(  # type: ignore[attr-defined]
                        tenant_id, company_id, a["item_id"], grn["warehouse_id"],
                        a["allocated_cost"], a["qty_received"], grn_id, lcid, actor_id=actor_id,
                    )
                    on_stock += to_decimal(added["total_value"])
            # Goods already sold can't carry the cost any more, so their share is a cost of sales
            shares = [("1200", on_stock, ""), ("5000", total - on_stock, ", goods already sold")]
            bill = self.finance.create_ap_bill(
                tenant_id, company_id, lc_vendor_id, vnd_name,
                [{"description": f"Landed Cost Allocation for GRN {grn['grn_no']}{what}", "qty": 1, "unit_cost": float(cost), "tax_rate": 0.0, "account_code": code} for code, cost, what in shares if cost > 0],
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
        unit_cost: Optional[float] = None,
        reason: str = "",
        grn_id: Optional[str] = None,
        actor_id: str = "system",
        tax_rate: Optional[float] = None,
        batch_no: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Send goods back and raise a debit note. With `grn_id`, the price and GST are those of that receipt."""
        if to_decimal(qty) <= 0:
            raise ValueError("Enter how many are going back")
        item = self.inventory.get_item(tenant_id, item_id)
        if not item:
            raise KeyError("Item not found")
        item_id = item["id"]
        if grn_id:
            unit_cost = self._returnable(tenant_id, grn_id, vendor_id, item, round_qty(qty), unit_cost)
        if unit_cost is None:
            raise ValueError("Enter the price paid for each")
        if to_decimal(unit_cost) < 0:
            raise ValueError("Price can't be negative")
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
                resolved_tax = to_decimal(item["tax_rate"])

            vnd = self.db.fetchone("SELECT name FROM proc_vendors WHERE tenant_id = ? AND id = ?", (tenant_id, vendor_id))
            vnd_name = vnd["name"] if vnd else vendor_id

            self.inventory.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, -abs(qty), unit_cost=unit_cost,
                movement_type="return", batch_no=batch_no, ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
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
                    "description": f"{item['name']} sent back on {rno}" + (f": {reason}" if reason else ""),
                    "hsn_sac": item.get("hsn_sac", ""),
                    "qty": float(qty),
                    "unit_cost": float(unit_cost),
                    "tax_rate": float(resolved_tax),
                    "account_code": "1200",
                }],
                ref_type="purchase_return", ref_id=rid, actor_id=actor_id,
                bill_type="debit_note",
            )
            bill = self.db.fetchone("SELECT id, grand_total, paid_amount FROM fin_ap_bills WHERE tenant_id = ? AND grn_id = ? AND status IN ('open', 'partial')", (tenant_id, grn_id)) if grn_id else None
            if bill and to_decimal(bill["grand_total"]) > to_decimal(bill["paid_amount"]):
                self.finance.use_credit(tenant_id, company_id, dn["id"], bill["id"], actor_id=actor_id)
            row = self.db.fetchone("SELECT * FROM proc_returns WHERE tenant_id = ? AND id = ?", (tenant_id, rid))
            assert row is not None
            row["debit_note_id"] = dn["id"]
            return row

    def _returnable(self, tenant_id: str, grn_id: str, vendor_id: str, item: Dict[str, Any], qty: Decimal, unit_cost: Optional[float]) -> float:
        """Check that this receipt still has that many to send back, and give the price paid unless another was agreed."""
        grn = self.db.fetchone("SELECT * FROM proc_grns WHERE tenant_id = ? AND id = ?", (tenant_id, grn_id))
        if not grn or grn["vendor_id"] != vendor_id:
            raise KeyError("Receipt not found for this supplier")
        lines = self.db.fetchall("SELECT qty_received, unit_cost FROM proc_grn_lines WHERE tenant_id = ? AND grn_id = ? AND item_id = ?", (tenant_id, grn_id, item["id"]))
        sent = self.db.fetchall("SELECT qty FROM proc_returns WHERE tenant_id = ? AND grn_id = ? AND item_id = ?", (tenant_id, grn_id, item["id"]))
        came = sum((to_decimal(ln["qty_received"]) for ln in lines), Decimal("0"))
        left = came - sum((to_decimal(r["qty"]) for r in sent), Decimal("0"))
        if qty > left:
            raise ValueError(f"Only {qty_float(left):g} {item['uom']} of {item['name']} from {grn['grn_no']} can still go back")
        if unit_cost is not None:
            return unit_cost
        return float(sum((to_decimal(ln["qty_received"]) * to_decimal(ln["unit_cost"]) for ln in lines), Decimal("0")) / came)

    def list_purchase_returns(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall(
            "SELECT r.*, v.name AS vendor_name, i.name AS item_name, i.uom, b.id AS debit_note_id, b.bill_no AS debit_note_no, b.grand_total FROM proc_returns r "
            "LEFT JOIN proc_vendors v ON v.id = r.vendor_id LEFT JOIN inv_items i ON i.id = r.item_id "
            "LEFT JOIN fin_ap_bills b ON b.tenant_id = r.tenant_id AND b.ref_type = 'purchase_return' AND b.ref_id = r.id "
            "WHERE r.tenant_id = ? AND r.company_id = ? ORDER BY r.created_at DESC",
            (tenant_id, company_id),
        )
