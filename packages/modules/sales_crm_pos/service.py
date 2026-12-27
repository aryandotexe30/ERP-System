from __future__ import annotations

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


class SalesCRMPOSService:
    """CRM pipeline, Pricing, Quotations, Sales Orders, Deliveries, RMAs & Offline-First POS."""

    def __init__(
        self,
        db: DatabaseAdapter,
        events: EventBus,
        audit: AuditService,
        custom_fields: CustomFieldService,
        approvals: ApprovalContract,
        finance: FinanceContract,
        inventory: InventoryContract,
        services: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.custom_fields = custom_fields
        self.approvals = approvals
        self.finance = finance
        self.inventory = inventory
        self.services = services if services is not None else {}

    def _company_state(self, tenant_id: str, company_id: str) -> str:
        row = self.db.fetchone(
            "SELECT state_code FROM core_companies WHERE tenant_id = ? AND id = ?",
            (tenant_id, company_id),
        )
        return str(row["state_code"]) if row and row.get("state_code") else "27"

    # ── Customers & CRM ────────────────────────────────────────────────────
    def create_customer(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        email: str = "",
        phone: str = "",
        gstin: str = "",
        state_code: str = "27",
        territory: str = "West",
        price_tier: str = "standard",
        credit_limit: float = 0.0,
    ) -> Dict[str, Any]:
        cid = new_id("cust")
        self.db.execute(
            "INSERT INTO sales_customers (id, tenant_id, company_id, code, name, email, phone, gstin, state_code, territory, price_tier, credit_limit, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, tenant_id, company_id, code.upper().strip(), name.strip(), email, phone, gstin, state_code, territory, price_tier, str(round_money(credit_limit)), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM sales_customers WHERE id = ?", (cid,))
        assert row is not None
        return row

    def list_customers(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM sales_customers WHERE tenant_id = ? AND company_id = ? ORDER BY name ASC", (tenant_id, company_id))
        for r in rows:
            status = self.finance.get_customer_credit_status(tenant_id, company_id, r["id"], float(r["credit_limit"]))
            r["outstanding"] = status["outstanding"]
            r["credit_hold"] = status["credit_hold"]
        return rows

    def create_lead(
        self,
        tenant_id: str,
        company_id: str,
        name: str,
        company_name: str = "",
        email: str = "",
        phone: str = "",
        source: str = "manual",
        estimated_value: float = 0.0,
        territory: str = "West",
    ) -> Dict[str, Any]:
        score = 40
        if email:
            score += 15
        if phone:
            score += 15
        if estimated_value >= 100000:
            score += 20
        if source in ("referral", "web"):
            score += 10
        lid = new_id("lead")
        self.db.execute(
            "INSERT INTO sales_leads (id, tenant_id, company_id, name, company_name, email, phone, source, territory, score, estimated_value, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?)",
            (lid, tenant_id, company_id, name, company_name, email, phone, source, territory, min(100, score), str(round_money(estimated_value)), utc_now_iso()),
        )
        lead = self.db.fetchone("SELECT * FROM sales_leads WHERE id = ?", (lid,))
        assert lead is not None
        self.events.publish(events_schema.SALES_LEAD_CREATED, lead, tenant_id=tenant_id)
        return lead

    def convert_lead_to_opportunity(self, tenant_id: str, company_id: str, lead_id: str, title: Optional[str] = None, stage: str = "qualification") -> Dict[str, Any]:
        lead = self.db.fetchone("SELECT * FROM sales_leads WHERE tenant_id = ? AND id = ?", (tenant_id, lead_id))
        if not lead:
            raise KeyError(f"Lead not found: {lead_id}")
        oid = new_id("opp")
        self.db.execute(
            "INSERT INTO sales_opportunities (id, tenant_id, company_id, lead_id, title, stage, value, probability_pct, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 40, ?)",
            (oid, tenant_id, company_id, lead_id, title or f"Deal - {lead['company_name'] or lead['name']}", stage, lead["estimated_value"], utc_now_iso()),
        )
        self.db.execute("UPDATE sales_leads SET status = 'converted' WHERE id = ?", (lead_id,))
        row = self.db.fetchone("SELECT * FROM sales_opportunities WHERE id = ?", (oid,))
        assert row is not None
        return row

    def pipeline_kanban(self, tenant_id: str, company_id: str) -> Dict[str, List[Dict[str, Any]]]:
        stages = ["prospecting", "qualification", "proposal", "negotiation", "won", "lost"]
        board: Dict[str, List[Dict[str, Any]]] = {s: [] for s in stages}
        rows = self.db.fetchall("SELECT * FROM sales_opportunities WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        for r in rows:
            board.setdefault(r["stage"], []).append(r)
        return board

    # ── Pricing Engine & Quotations ────────────────────────────────────────
    def set_price_rule(self, tenant_id: str, company_id: str, tier: str, item_id: str, unit_price: float, min_qty: float = 1.0, discount_pct: float = 0.0) -> Dict[str, Any]:
        pid = new_id("prc")
        self.db.execute(
            "INSERT INTO sales_price_lists (id, tenant_id, company_id, tier, item_id, min_qty, unit_price, discount_pct) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(tenant_id, company_id, tier, item_id, min_qty) DO UPDATE SET "
            "unit_price = excluded.unit_price, discount_pct = excluded.discount_pct",
            (pid, tenant_id, company_id, tier, item_id, min_qty, str(round_money(unit_price)), discount_pct),
        )
        row = self.db.fetchone(
            "SELECT * FROM sales_price_lists WHERE tenant_id = ? AND company_id = ? AND tier = ? AND item_id = ? AND min_qty = ?",
            (tenant_id, company_id, tier, item_id, min_qty),
        )
        assert row is not None
        return row

    def resolve_unit_price(self, tenant_id: str, company_id: str, item_id: str, qty: float = 1.0, tier: str = "standard") -> float:
        rule = self.db.fetchone(
            "SELECT unit_price, discount_pct FROM sales_price_lists WHERE tenant_id = ? AND company_id = ? AND tier = ? AND item_id = ? AND min_qty <= ? "
            "ORDER BY min_qty DESC LIMIT 1",
            (tenant_id, company_id, tier, item_id, qty),
        )
        if rule:
            return money_float(to_decimal(rule["unit_price"]) * (Decimal("1") - to_decimal(rule["discount_pct"]) / Decimal("100")))
        item = self.inventory.get_item(tenant_id, item_id)
        return float(item["selling_price"]) if item else 0.0

    def create_quotation(self, tenant_id: str, company_id: str, customer_id: str, lines: List[Dict[str, Any]], discount_pct: float = 0.0, actor_id: str = "system") -> Dict[str, Any]:
        cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
        if not cust:
            raise KeyError(f"Customer not found: {customer_id}")
        if not lines:
            raise ValueError("Quotation requires at least one line")
        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            qty = to_decimal(ln["qty"])
            if qty <= 0:
                raise ValueError("Quotation line quantity must be positive")
            price = to_decimal(ln["unit_price"]) if ln.get("unit_price") is not None else to_decimal(self.resolve_unit_price(tenant_id, company_id, ln["item_id"], float(qty), cust["price_tier"]))
            if price < 0:
                raise ValueError("Quotation unit price cannot be negative")
            trate = to_decimal(ln.get("tax_rate", 18.0))
            base = round_money(qty * price * (Decimal("1") - to_decimal(discount_pct) / Decimal("100")))
            tax = round_money(base * trate / Decimal("100"))
            subtotal += base
            tax_total += tax
            parsed.append({"item_id": ln["item_id"], "description": ln.get("description", ln["item_id"]), "qty": qty_float(qty), "unit_price": money_float(price), "tax_rate": float(trate), "line_total": money_float(base + tax)})
        grand = subtotal + tax_total
        qid = new_id("qt")
        qno = self.custom_fields.next_number(tenant_id, company_id, "QT")
        apr_id = None
        if discount_pct >= 15.0:
            apr = self.approvals.request_approval(tenant_id, "quotation", qid, actor_id, amount=float(grand), discount_pct=discount_pct, summary=f"High discount ({discount_pct}%) on {qno}")
            apr_id = apr["id"]
        self.db.execute(
            "INSERT INTO sales_quotations (id, tenant_id, company_id, quote_no, version, customer_id, customer_name, lines_json, subtotal, discount_pct, tax_total, grand_total, status, approval_request_id, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 'sent', ?, ?)",
            (qid, tenant_id, company_id, qno, customer_id, cust["name"], json.dumps(parsed), str(subtotal), discount_pct, str(tax_total), str(grand), apr_id, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM sales_quotations WHERE id = ?", (qid,))
        assert row is not None
        row["lines"] = json.loads(row.pop("lines_json"))
        return row

    # ── Sales Orders, Deliveries & RMAs ────────────────────────────────────
    def create_sales_order(
        self,
        tenant_id: str,
        company_id: str,
        customer_id: str,
        lines: List[Dict[str, Any]],
        warehouse_id: Optional[str] = None,
        reserve_stock: bool = True,
        enforce_credit_limit: bool = True,
        commission_pct: float = 2.0,
        sales_rep_id: Optional[str] = None,
        is_recurring: bool = False,
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
        if not cust:
            raise KeyError(f"Customer not found: {customer_id}")
        if not lines:
            raise ValueError("Sales order requires at least one line")

        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            qty = to_decimal(ln["qty"])
            if qty <= 0:
                raise ValueError("Sales order line quantity must be positive")
            price = to_decimal(ln["unit_price"]) if ln.get("unit_price") is not None else to_decimal(self.resolve_unit_price(tenant_id, company_id, ln["item_id"], float(qty), cust["price_tier"]))
            if price < 0:
                raise ValueError("Sales order unit price cannot be negative")
            trate = to_decimal(ln.get("tax_rate", 18.0))
            base = round_money(qty * price)
            tax = round_money(base * trate / Decimal("100"))
            subtotal += base
            tax_total += tax
            parsed.append({
                "item_id": ln["item_id"],
                "description": ln.get("description", ln["item_id"]),
                "qty": qty,
                "unit_price": round_money(price),
                "tax_rate": round_money(trate),
                "line_total": base + tax,
                "promised_date": ln.get("promised_date"),
            })
        grand = subtotal + tax_total

        if enforce_credit_limit and to_decimal(cust["credit_limit"]) > 0:
            credit = self.finance.get_customer_credit_status(tenant_id, company_id, customer_id, float(cust["credit_limit"]))
            open_so_rows = self.db.fetchall(
                "SELECT grand_total FROM sales_orders "
                "WHERE tenant_id = ? AND company_id = ? AND customer_id = ? AND status IN ('confirmed', 'partial_delivered', 'delivered')",
                (tenant_id, company_id, customer_id),
            )
            open_orders_total = sum((to_decimal(r["grand_total"]) for r in open_so_rows), Decimal("0.00"))
            projected = to_decimal(credit["outstanding"]) + open_orders_total + grand
            if projected > to_decimal(cust["credit_limit"]):
                raise ValueError(
                    f"Credit limit breached for {cust['name']}: limit={cust['credit_limit']}, "
                    f"invoiced={credit['outstanding']}, open_orders={open_orders_total}, projected={projected}"
                )

        oid = new_id("so")
        ono = self.custom_fields.next_number(tenant_id, company_id, "SO")
        comm = round_money(subtotal * to_decimal(commission_pct) / Decimal("100"))

        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO sales_orders (id, tenant_id, company_id, order_no, customer_id, customer_name, order_date, subtotal, tax_total, grand_total, status, is_recurring, sales_rep_id, commission_amount, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?)",
                (oid, tenant_id, company_id, ono, customer_id, cust["name"], today_iso(), str(subtotal), str(tax_total), str(grand), 1 if is_recurring else 0, sales_rep_id, str(comm), utc_now_iso()),
            )
            for p in parsed:
                res_id = None
                if reserve_stock and warehouse_id:
                    res = self.inventory.reserve_stock(tenant_id, company_id, p["item_id"], warehouse_id, float(p["qty"]), "sales_order", oid, actor_id)
                    res_id = res["id"]
                self.db.execute(
                    "INSERT INTO sales_order_lines (id, tenant_id, order_id, item_id, description, qty, delivered_qty, unit_price, tax_rate, line_total, reservation_id, promised_date) "
                    "VALUES (?, ?, ?, ?, ?, ?, '0', ?, ?, ?, ?, ?)",
                    (new_id("sol"), tenant_id, oid, p["item_id"], p["description"], str(round_qty(p["qty"])), str(p["unit_price"]), str(p["tax_rate"]), str(p["line_total"]), res_id, p["promised_date"]),
                )

        so = self.get_sales_order(tenant_id, oid)
        self.events.publish(events_schema.SALES_ORDER_CONFIRMED, so, tenant_id=tenant_id)
        return so

    def get_sales_order(self, tenant_id: str, order_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_orders WHERE tenant_id = ? AND id = ?", (tenant_id, order_id))
        if not row:
            raise KeyError(f"Sales order not found: {order_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM sales_order_lines WHERE tenant_id = ? AND order_id = ?", (tenant_id, order_id))
        return row

    def list_sales_orders(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM sales_orders WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))
        for r in rows:
            r["lines"] = self.db.fetchall("SELECT * FROM sales_order_lines WHERE tenant_id = ? AND order_id = ?", (tenant_id, r["id"]))
        return rows

    def deliver_and_invoice(
        self,
        tenant_id: str,
        company_id: str,
        order_id: str,
        warehouse_id: str,
        carrier: str = "",
        tracking_no: str = "",
        actor_id: str = "system",
        batch_map: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        qms = self.services.get("qms") if self.services else None
        if qms and hasattr(qms, "dispatch_clearance"):
            clearance = qms.dispatch_clearance(tenant_id, company_id, order_id)
            if not clearance.get("cleared", True):
                waiting = clearance.get("waiting_for") or []
                details = ", ".join(f"{w.get('insp_no')} ({w.get('status')})" for w in waiting)
                raise ValueError(f"Dispatch blocked pending Quality clearance: {details or 'inspection pending'}")

        with self.db.transaction(tenant_id):
            so = self.get_sales_order(tenant_id, order_id)
            cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, so["customer_id"]))
            did = new_id("dlv")
            cno = self.custom_fields.next_number(tenant_id, company_id, "DC")
            total_cogs = Decimal("0.00")
            inv_lines: List[Dict[str, Any]] = []

            for ln in so["lines"]:
                remaining = to_decimal(ln["qty"]) - to_decimal(ln["delivered_qty"])
                if remaining <= 0:
                    continue
                if ln.get("reservation_id"):
                    self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
                it_rec = self.inventory.get_item(tenant_id, ln["item_id"])
                chosen_batch = (batch_map or {}).get(ln["item_id"])
                if not chosen_batch and it_rec and int(it_rec.get("track_batch") or 0) == 1:
                    active_b = self.db.fetchone(
                        "SELECT b.batch_no FROM inv_batches b "
                        "JOIN inv_stock_ledger l ON l.tenant_id = b.tenant_id AND l.item_id = b.item_id AND l.batch_no = b.batch_no "
                        "WHERE b.tenant_id = ? AND b.item_id = ? AND b.status = 'active' AND l.warehouse_id = ? "
                        "GROUP BY b.batch_no, b.expiry_date HAVING SUM(CAST(l.qty_delta AS REAL)) >= ? "
                        "ORDER BY CASE WHEN b.expiry_date IS NULL THEN 1 ELSE 0 END, b.expiry_date ASC LIMIT 1",
                        (tenant_id, ln["item_id"], warehouse_id, float(remaining)),
                    )
                    if active_b:
                        chosen_batch = str(active_b["batch_no"])
                mv = self.inventory.record_stock_movement(
                    tenant_id, company_id, ln["item_id"], warehouse_id, -float(remaining),
                    movement_type="sale", batch_no=chosen_batch, ref_type="delivery", ref_id=did, actor_id=actor_id,
                )
                total_cogs += abs(to_decimal(mv["total_value"]))
                self.db.execute(
                    "UPDATE sales_order_lines SET delivered_qty = ? WHERE tenant_id = ? AND id = ?",
                    (str(ln["qty"]), tenant_id, ln["id"]),
                )
                inv_lines.append({
                    "item_id": ln["item_id"],
                    "description": ln["description"],
                    "hsn_sac": (it_rec.get("hsn_sac") or "") if it_rec else "",
                    "qty": float(remaining),
                    "unit_price": float(ln["unit_price"]),
                    "tax_rate": float(ln["tax_rate"]),
                })

            if not inv_lines:
                raise ValueError("Sales order is already fully delivered")

            c_state = self._company_state(tenant_id, company_id)
            ar_inv = self.finance.create_ar_invoice(
                tenant_id, company_id, so["customer_id"], so["customer_name"], inv_lines,
                ref_type="sales_order", ref_id=order_id, actor_id=actor_id,
                company_state=c_state,
                place_of_supply=cust["state_code"] if cust else c_state,
                customer_gstin=cust["gstin"] if cust else "",
            )
            cogs_jrn_id = None
            if total_cogs > 0:
                cj = self.finance.post_journal_entry(
                    tenant_id, company_id,
                    [{"account_code": "5000", "debit": float(total_cogs), "credit": 0}, {"account_code": "1200", "debit": 0, "credit": float(total_cogs)}],
                    description=f"COGS for Delivery {cno} / SO {so['order_no']}", ref_type="delivery", ref_id=did, actor_id=actor_id,
                )
                cogs_jrn_id = cj["id"]

            self.db.execute(
                "INSERT INTO sales_deliveries (id, tenant_id, company_id, challan_no, order_id, warehouse_id, dispatch_date, carrier, tracking_no, invoice_id, cogs_journal_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (did, tenant_id, company_id, cno, order_id, warehouse_id, today_iso(), carrier, tracking_no, ar_inv["id"], cogs_jrn_id, utc_now_iso()),
            )
            self.db.execute("UPDATE sales_orders SET status = 'invoiced' WHERE tenant_id = ? AND id = ?", (tenant_id, order_id))
            dlv = self.db.fetchone("SELECT * FROM sales_deliveries WHERE tenant_id = ? AND id = ?", (tenant_id, did))
            assert dlv is not None
            result = {"delivery": dlv, "invoice": ar_inv, "cogs_amount": money_float(total_cogs)}

        self.events.publish(events_schema.SALES_DELIVERY_DISPATCHED, result, tenant_id=tenant_id)
        return result

    def process_rma(
        self,
        tenant_id: str,
        company_id: str,
        customer_id: str,
        item_id: str,
        warehouse_id: str,
        qty: float,
        refund_unit_price: float,
        reason: str = "",
        order_id: Optional[str] = None,
        actor_id: str = "system",
        tax_rate: Optional[float] = None,
    ) -> Dict[str, Any]:
        req_qty = round_qty(qty)
        if req_qty <= 0:
            raise ValueError("Return quantity must be positive")
        if to_decimal(refund_unit_price) < 0:
            raise ValueError("Refund unit price cannot be negative")

        with self.db.transaction(tenant_id):
            cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
            cname = cust["name"] if cust else customer_id
            it_rec = self.inventory.get_item(tenant_id, item_id)
            resolved_item_id = it_rec["id"] if it_rec else item_id
            c_state = self._company_state(tenant_id, company_id)
            pos_state = str(cust["state_code"]) if cust and cust.get("state_code") else c_state
            cust_gstin = str(cust["gstin"]) if cust and cust.get("gstin") else ""
            resolved_tax = to_decimal(tax_rate) if tax_rate is not None else None
            orig_unit_cost: Optional[Decimal] = None

            if order_id:
                so = self.get_sales_order(tenant_id, order_id)
                matching_lines = [ln for ln in so["lines"] if ln["item_id"] == resolved_item_id]
                if not matching_lines:
                    raise ValueError(f"Item {item_id} was not part of sales order {so['order_no']}")
                sold_qty = sum((to_decimal(ln["delivered_qty"]) for ln in matching_lines), Decimal("0"))
                if sold_qty <= 0:
                    raise ValueError(f"No delivered quantity available to return for item {item_id} on order {so['order_no']}")
                prev_rmas = self.db.fetchall(
                    "SELECT qty FROM sales_rmas WHERE tenant_id = ? AND order_id = ? AND item_id = ?",
                    (tenant_id, order_id, resolved_item_id),
                )
                already_returned = sum((to_decimal(r["qty"]) for r in prev_rmas), Decimal("0"))
                if req_qty > (sold_qty - already_returned):
                    raise ValueError(
                        f"Cannot return {req_qty} units of {item_id}: sold={sold_qty}, already_returned={already_returned}"
                    )
                if resolved_tax is None:
                    resolved_tax = to_decimal(matching_lines[0]["tax_rate"])

                # Look up original invoice state/tax split and delivery unit cost
                orig_inv = self.db.fetchone(
                    "SELECT company_state, place_of_supply, customer_gstin FROM fin_ar_invoices "
                    "WHERE tenant_id = ? AND ref_type = 'sales_order' AND ref_id = ? AND invoice_type = 'tax_invoice' ORDER BY created_at DESC LIMIT 1",
                    (tenant_id, order_id),
                )
                if orig_inv:
                    c_state = str(orig_inv.get("company_state") or c_state)
                    pos_state = str(orig_inv.get("place_of_supply") or pos_state)
                    cust_gstin = str(orig_inv.get("customer_gstin") or cust_gstin)

                dlv_rows = self.db.fetchall(
                    "SELECT id FROM sales_deliveries WHERE tenant_id = ? AND order_id = ?",
                    (tenant_id, order_id),
                )
                if dlv_rows:
                    dlv_ids = [d["id"] for d in dlv_rows]
                    placeholders = ",".join("?" for _ in dlv_ids)
                    stk_rows = self.db.fetchall(
                        f"SELECT qty_delta, total_value FROM inv_stock_ledger "
                        f"WHERE tenant_id = ? AND item_id = ? AND ref_type = 'delivery' AND ref_id IN ({placeholders})",
                        (tenant_id, resolved_item_id, *dlv_ids),
                    )
                    tot_q = sum((abs(to_decimal(s["qty_delta"])) for s in stk_rows), Decimal("0"))
                    tot_v = sum((abs(to_decimal(s["total_value"])) for s in stk_rows), Decimal("0"))
                    if tot_q > 0:
                        orig_unit_cost = tot_v / tot_q

            if resolved_tax is None:
                resolved_tax = to_decimal(it_rec["tax_rate"]) if it_rec else Decimal("18.00")
            if orig_unit_cost is None:
                bal = self.inventory.get_stock_balance(tenant_id, company_id, resolved_item_id, warehouse_id, include_quarantine=True)
                orig_unit_cost = to_decimal(bal["avg_unit_cost"] or (it_rec["standard_cost"] if it_rec else 0))

            rid = new_id("rma")
            rno = self.custom_fields.next_number(tenant_id, company_id, "RMA")
            mv = self.inventory.record_stock_movement(
                tenant_id, company_id, resolved_item_id, warehouse_id, float(req_qty),
                unit_cost=float(orig_unit_cost) if orig_unit_cost > 0 else None,
                movement_type="return", ref_type="rma", ref_id=rid, actor_id=actor_id,
            )
            cogs_reversal = abs(to_decimal(mv["total_value"]))
            if cogs_reversal > 0:
                self.finance.post_journal_entry(
                    tenant_id, company_id,
                    [{"account_code": "1200", "debit": float(cogs_reversal), "credit": 0}, {"account_code": "5000", "debit": 0, "credit": float(cogs_reversal)}],
                    description=f"COGS Reversal for RMA {rno}", ref_type="rma", ref_id=rid, actor_id=actor_id,
                )

            cn = self.finance.create_ar_invoice(
                tenant_id, company_id, customer_id, cname,
                [{
                    "item_id": resolved_item_id,
                    "description": f"RMA Return {rno}: {reason}",
                    "hsn_sac": (it_rec.get("hsn_sac") or "") if it_rec else "",
                    "qty": float(req_qty),
                    "unit_price": refund_unit_price,
                    "tax_rate": float(resolved_tax),
                }],
                invoice_type="credit_note", ref_type="rma", ref_id=rid, actor_id=actor_id,
                company_state=c_state, place_of_supply=pos_state, customer_gstin=cust_gstin,
            )
            self.db.execute(
                "INSERT INTO sales_rmas (id, tenant_id, company_id, rma_no, order_id, customer_id, customer_name, item_id, warehouse_id, qty, refund_unit_price, reason, credit_note_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, tenant_id, company_id, rno, order_id, customer_id, cname, resolved_item_id, warehouse_id, str(req_qty), str(round_money(refund_unit_price)), reason, cn["id"], utc_now_iso()),
            )
            row = self.db.fetchone("SELECT * FROM sales_rmas WHERE tenant_id = ? AND id = ?", (tenant_id, rid))
            assert row is not None
        self.events.publish(events_schema.SALES_RMA_PROCESSED, row, tenant_id=tenant_id)
        return row

    # ── Offline-First POS ──────────────────────────────────────────────────
    def open_pos_shift(self, tenant_id: str, company_id: str, terminal_id: str, cashier_id: str, opening_cash: float = 0.0) -> Dict[str, Any]:
        sid = new_id("shf")
        self.db.execute(
            "INSERT INTO sales_pos_shifts (id, tenant_id, company_id, terminal_id, cashier_id, opening_cash, status, opened_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
            (sid, tenant_id, company_id, terminal_id, cashier_id, str(round_money(opening_cash)), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM sales_pos_shifts WHERE id = ?", (sid,))
        assert row is not None
        return row

    def close_pos_shift(self, tenant_id: str, shift_id: str, counted_cash: float) -> Dict[str, Any]:
        shift = self.db.fetchone("SELECT * FROM sales_pos_shifts WHERE tenant_id = ? AND id = ?", (tenant_id, shift_id))
        if not shift:
            raise KeyError(f"Shift not found: {shift_id}")
        orders = self.db.fetchall("SELECT payments_json FROM sales_pos_orders WHERE tenant_id = ? AND shift_id = ?", (tenant_id, shift_id))
        cash_sales = Decimal("0.00")
        for o in orders:
            for pay in json.loads(o["payments_json"]):
                if pay.get("mode", "").lower() == "cash":
                    cash_sales += to_decimal(pay.get("amount", 0))
        expected = round_money(to_decimal(shift["opening_cash"]) + cash_sales)
        variance = round_money(to_decimal(counted_cash) - expected)
        self.db.execute(
            "UPDATE sales_pos_shifts SET closing_cash=?, expected_cash=?, variance_cash=?, status='closed', closed_at=? WHERE tenant_id = ? AND id = ?",
            (str(round_money(counted_cash)), str(expected), str(variance), utc_now_iso(), tenant_id, shift_id),
        )
        row = self.db.fetchone("SELECT * FROM sales_pos_shifts WHERE id = ?", (shift_id,))
        assert row is not None
        return row

    def sync_pos_batch(self, tenant_id: str, company_id: str, warehouse_id: str, orders: List[Dict[str, Any]], actor_id: str = "system") -> Dict[str, Any]:
        """Idempotent offline-first POS batch sync (deduplicates via client_txn_id; isolates per-order failures)."""
        synced: List[Dict[str, Any]] = []
        skipped: List[str] = []
        failures: List[Dict[str, Any]] = []
        c_state = self._company_state(tenant_id, company_id)

        for order in orders:
            ctx_id = str(order.get("client_txn_id", ""))
            rec = None
            try:
                if not ctx_id:
                    raise ValueError("client_txn_id is required")
                with self.db.transaction(tenant_id):
                    existing = self.db.fetchone("SELECT id FROM sales_pos_orders WHERE tenant_id = ? AND client_txn_id = ?", (tenant_id, ctx_id))
                    if existing:
                        skipped.append(ctx_id)
                        continue
                    items = order.get("items") or []
                    if not items:
                        raise ValueError("POS order requires at least one item")
                    payments = order.get("payments", [{"mode": "cash", "amount": 0}])
                    subtotal = Decimal("0.00")
                    tax_total = Decimal("0.00")
                    total_cogs = Decimal("0.00")
                    inv_lines = []
                    pid = new_id("pos")
                    rno = self.custom_fields.next_number(tenant_id, company_id, "POS")

                    for it in items:
                        qty = to_decimal(it["qty"])
                        if qty <= 0:
                            raise ValueError("POS item quantity must be positive")
                        price = to_decimal(it["unit_price"])
                        if price < 0:
                            raise ValueError("POS item unit_price cannot be negative")
                        trate = to_decimal(it.get("tax_rate", 18.0))
                        base = round_money(qty * price)
                        tax = round_money(base * trate / Decimal("100"))
                        subtotal += base
                        tax_total += tax
                        it_rec = self.inventory.get_item(tenant_id, it["item_id"])
                        chosen_batch = it.get("batch_no")
                        if not chosen_batch and it_rec and int(it_rec.get("track_batch") or 0) == 1:
                            active_b = self.db.fetchone(
                                "SELECT b.batch_no FROM inv_batches b "
                                "JOIN inv_stock_ledger l ON l.tenant_id = b.tenant_id AND l.item_id = b.item_id AND l.batch_no = b.batch_no "
                                "WHERE b.tenant_id = ? AND b.item_id = ? AND b.status = 'active' AND l.warehouse_id = ? "
                                "GROUP BY b.batch_no, b.expiry_date HAVING SUM(CAST(l.qty_delta AS REAL)) >= ? "
                                "ORDER BY CASE WHEN b.expiry_date IS NULL THEN 1 ELSE 0 END, b.expiry_date ASC LIMIT 1",
                                (tenant_id, it["item_id"], warehouse_id, float(qty)),
                            )
                            if active_b:
                                chosen_batch = str(active_b["batch_no"])
                        inv_lines.append({
                            "item_id": it["item_id"],
                            "description": it.get("name", it["item_id"]),
                            "hsn_sac": (it_rec.get("hsn_sac") or "") if it_rec else "",
                            "qty": float(qty),
                            "unit_price": float(price),
                            "tax_rate": float(trate),
                        })
                        mv = self.inventory.record_stock_movement(
                            tenant_id, company_id, it["item_id"], warehouse_id, -float(qty),
                            movement_type="sale", batch_no=chosen_batch, ref_type="pos", ref_id=pid, actor_id=actor_id,
                        )
                        total_cogs += abs(to_decimal(mv["total_value"]))

                    grand = subtotal + tax_total
                    cust_id = order.get("customer_id")
                    cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, cust_id)) if cust_id else None
                    inv = self.finance.create_ar_invoice(
                        tenant_id, company_id, cust_id or "walkin",
                        order.get("customer_name") or (cust["name"] if cust else "Walk-in POS Customer"),
                        inv_lines, ref_type="pos", ref_id=pid, actor_id=actor_id,
                        company_state=c_state,
                        place_of_supply=(cust["state_code"] if cust and cust.get("state_code") else c_state),
                        customer_gstin=(cust["gstin"] if cust and cust.get("gstin") else ""),
                    )
                    if total_cogs > 0:
                        self.finance.post_journal_entry(
                            tenant_id, company_id,
                            [{"account_code": "5000", "debit": float(total_cogs), "credit": 0}, {"account_code": "1200", "debit": 0, "credit": float(total_cogs)}],
                            description=f"COGS for POS Receipt {rno}", ref_type="pos", ref_id=pid, actor_id=actor_id,
                        )

                    total_paid = sum((to_decimal(p.get("amount", 0)) for p in payments), Decimal("0.00"))
                    if total_paid > 0:
                        self.finance.record_payment(  # type: ignore[attr-defined]
                            tenant_id, company_id, "inbound", "customer", cust_id or "walkin",
                            float(min(total_paid, grand)), invoice_id=inv["id"],
                            payment_mode=str(payments[0].get("mode", "cash")).lower(),
                            bank_account_code="1000" if str(payments[0].get("mode", "")).lower() == "cash" else "1010",
                            reference=rno, actor_id=actor_id,
                        )
                    loyalty_earned = int(grand // Decimal("100"))
                    if cust_id and loyalty_earned > 0:
                        self.db.execute(
                            "INSERT INTO sales_loyalty_accounts (tenant_id, company_id, customer_id, points_balance, tier, updated_at) "
                            "VALUES (?, ?, ?, ?, 'silver', ?) "
                            "ON CONFLICT(tenant_id, company_id, customer_id) DO UPDATE SET points_balance = sales_loyalty_accounts.points_balance + excluded.points_balance, updated_at = excluded.updated_at",
                            (tenant_id, company_id, cust_id, loyalty_earned, utc_now_iso()),
                        )

                    self.db.execute(
                        "INSERT INTO sales_pos_orders (id, tenant_id, company_id, client_txn_id, receipt_no, terminal_id, shift_id, customer_id, "
                        "items_json, payments_json, subtotal, tax_total, grand_total, loyalty_earned, loyalty_redeemed, invoice_id, synced_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            pid, tenant_id, company_id, ctx_id, rno, order.get("terminal_id"), order.get("shift_id"), cust_id,
                            json.dumps(items), json.dumps(payments), str(subtotal), str(tax_total), str(grand),
                            loyalty_earned, int(order.get("loyalty_redeemed", 0)), inv["id"], utc_now_iso(),
                        ),
                    )
                    rec = self.db.fetchone("SELECT * FROM sales_pos_orders WHERE tenant_id = ? AND id = ?", (tenant_id, pid))
            except Exception as exc:  # noqa: BLE001
                failures.append({"client_txn_id": ctx_id, "error": str(exc)})
                continue
            if rec is not None:
                synced.append(rec)
                self.events.publish(events_schema.POS_ORDER_SYNCED, rec, tenant_id=tenant_id)
        return {
            "synced_count": len(synced),
            "skipped_duplicates": skipped,
            "failed_count": len(failures),
            "failures": failures,
            "orders": synced,
        }

    def render_thermal_receipt_html(self, tenant_id: str, pos_order_id: str) -> str:
        order = self.db.fetchone("SELECT * FROM sales_pos_orders WHERE tenant_id = ? AND id = ?", (tenant_id, pos_order_id))
        if not order:
            raise KeyError(f"POS order not found: {pos_order_id}")
        items = json.loads(order["items_json"])
        rows = "".join(
            f"<tr><td>{i.get('name', i['item_id'])}</td><td style='text-align:right'>{i['qty']}</td><td style='text-align:right'>{i['unit_price']}</td></tr>"
            for i in items
        )
        return (
            f"<html><body style='font-family:monospace;width:280px'><h3>MSME ERP POS</h3>"
            f"<p>Receipt: {order['receipt_no']}<br>Date: {order['synced_at']}</p>"
            f"<table width='100%'><tr><th align='left'>Item</th><th align='right'>Qty</th><th align='right'>Rate</th></tr>{rows}</table>"
            f"<hr><p>Subtotal: {order['subtotal']}<br>Tax: {order['tax_total']}<br><b>Total: {order['grand_total']}</b></p>"
            f"<p>Loyalty Earned: +{order['loyalty_earned']} pts</p><p>Thank you!</p></body></html>"
        )
