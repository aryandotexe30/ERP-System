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
from packages.core.record_updates import ensure_unique, flag, required_text, text, update_record
from packages.core.utils import money_float, new_id, qty_float, round_money, round_qty, to_decimal, today_iso, utc_now_iso


DEAL_STAGES = ("prospecting", "qualification", "proposal", "negotiation", "won", "lost")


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
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.custom_fields = custom_fields
        self.approvals = approvals
        self.finance = finance
        self.inventory = inventory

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
        billing_address: str = "",
        shipping_address: str = "",
        payment_terms_days: int = 30,
    ) -> Dict[str, Any]:
        cid = new_id("cust")
        ensure_unique(self.db, "sales_customers", "Customer", tenant_id, company_id, "code", code.upper().strip())
        self.db.execute(
            "INSERT INTO sales_customers (id, tenant_id, company_id, code, name, email, phone, gstin, state_code, territory, price_tier, credit_limit, billing_address, shipping_address, payment_terms_days, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (cid, tenant_id, company_id, code.upper().strip(), name.strip(), email, phone, gstin, state_code, territory, price_tier, str(round_money(credit_limit)), billing_address.strip(), shipping_address.strip(), payment_terms_days, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM sales_customers WHERE id = ?", (cid,))
        assert row is not None
        return row

    def update_customer(self, tenant_id: str, company_id: str, customer_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        fields = {
            "code": lambda v: required_text("Code")(v).upper(),
            "name": required_text("Name"),
            "credit_limit": lambda v: str(round_money(v)),
            "payment_terms_days": int,
            "is_active": flag,
            **{f: text for f in ("email", "phone", "gstin", "state_code", "territory", "price_tier", "billing_address", "shipping_address")},
        }
        return update_record(self.db, self.audit, "sales_customers", "Customer", tenant_id, company_id, customer_id, changes, fields, actor_id, unique="code")

    def _active_customer(self, tenant_id: str, customer_id: str) -> Dict[str, Any]:
        cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
        if not cust:
            raise KeyError(f"Customer not found: {customer_id}")
        if not int(cust["is_active"]):
            raise ValueError(f"{cust['name']} is switched off. Switch the customer on again to sell to them")
        return cust

    def _check_sellable(self, tenant_id: str, item_ids: List[str]) -> None:
        for item_id in item_ids:
            item = self.inventory.get_item(tenant_id, item_id)
            if not item:
                raise KeyError(f"Item not found: {item_id}")
            if not int(item["is_active"]):
                raise ValueError(f"{item['name']} is switched off and can't be sold")
            if not int(item["can_be_sold"]):
                raise ValueError(f"{item['name']} is marked as not for sale. Change that on the item to sell it")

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

    def update_opportunity(self, tenant_id: str, company_id: str, opportunity_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        def stage(value: Any) -> str:
            if value not in DEAL_STAGES:
                raise ValueError(f"Unknown stage '{value}'. Use one of: {', '.join(DEAL_STAGES)}")
            return str(value)

        def chance(value: Any) -> int:
            pct = int(value)
            if not 0 <= pct <= 100:
                raise ValueError("Chance of winning should be between 0 and 100")
            return pct

        changes = dict(changes)
        if changes.get("stage") in ("won", "lost") and "probability_pct" not in changes:
            changes["probability_pct"] = 100 if changes["stage"] == "won" else 0
        fields = {"title": required_text("Title"), "stage": stage, "probability_pct": chance, "value": lambda v: str(round_money(v)), "expected_close_date": lambda v: text(v) or None}
        return update_record(self.db, self.audit, "sales_opportunities", "Deal", tenant_id, company_id, opportunity_id, changes, fields, actor_id)

    def pipeline_kanban(self, tenant_id: str, company_id: str) -> Dict[str, List[Dict[str, Any]]]:
        board: Dict[str, List[Dict[str, Any]]] = {s: [] for s in DEAL_STAGES}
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

    def create_quotation(self, tenant_id: str, company_id: str, customer_id: str, lines: List[Dict[str, Any]], discount_pct: float = 0.0, actor_id: str = "system", valid_until: Optional[str] = None) -> Dict[str, Any]:
        cust = self._active_customer(tenant_id, customer_id)
        self._check_sellable(tenant_id, [ln["item_id"] for ln in lines])
        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            qty = to_decimal(ln["qty"])
            price = to_decimal(ln["unit_price"]) if ln.get("unit_price") is not None else to_decimal(self.resolve_unit_price(tenant_id, company_id, ln["item_id"], float(qty), cust["price_tier"]))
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
            "INSERT INTO sales_quotations (id, tenant_id, company_id, quote_no, version, customer_id, customer_name, lines_json, subtotal, discount_pct, tax_total, grand_total, status, approval_request_id, valid_until, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 'sent', ?, ?, ?)",
            (qid, tenant_id, company_id, qno, customer_id, cust["name"], json.dumps(parsed), str(subtotal), discount_pct, str(tax_total), str(grand), apr_id, valid_until, utc_now_iso()),
        )
        return self.get_quotation(tenant_id, company_id, qid)

    def _with_lines(self, tenant_id: str, quote: Dict[str, Any]) -> Dict[str, Any]:
        quote["lines"] = json.loads(quote.pop("lines_json"))
        quote["approval_status"] = None
        if quote["approval_request_id"]:
            quote["approval_status"] = self.approvals.get_request(tenant_id, quote["approval_request_id"]).get("status")
        return quote

    def get_quotation(self, tenant_id: str, company_id: str, quotation_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_quotations WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, quotation_id))
        if not row:
            raise KeyError("Quotation not found")
        return self._with_lines(tenant_id, row)

    def list_quotations(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        rows = self.db.fetchall("SELECT * FROM sales_quotations WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC, quote_no DESC", (tenant_id, company_id))
        return [self._with_lines(tenant_id, r) for r in rows]

    def convert_quotation(self, tenant_id: str, company_id: str, quotation_id: str, warehouse_id: Optional[str] = None, reserve_stock: bool = True, actor_id: str = "system") -> Dict[str, Any]:
        """Make a sales order from an accepted quote, at the quoted prices after discount."""
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_quotations", tenant_id, quotation_id)
            quote = self.get_quotation(tenant_id, company_id, quotation_id)
            if quote["order_id"]:
                raise ValueError(f"{quote['quote_no']} already has a sales order")
            if quote["approval_status"] in ("pending", "rejected"):
                raise ValueError(f"The discount on {quote['quote_no']} is not approved")
            keep = Decimal("1") - to_decimal(quote["discount_pct"]) / Decimal("100")
            lines = [{**ln, "unit_price": money_float(to_decimal(ln["unit_price"]) * keep)} for ln in quote["lines"]]
            order = self.create_sales_order(tenant_id, company_id, quote["customer_id"], lines, warehouse_id=warehouse_id, reserve_stock=reserve_stock, actor_id=actor_id)
            self.db.execute("UPDATE sales_quotations SET status = 'converted', order_id = ? WHERE tenant_id = ? AND id = ?", (order["id"], tenant_id, quotation_id))
        return order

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
        cust = self._active_customer(tenant_id, customer_id)
        self._check_sellable(tenant_id, [ln["item_id"] for ln in lines])

        subtotal = Decimal("0.00")
        tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            qty = to_decimal(ln["qty"])
            price = to_decimal(ln["unit_price"]) if ln.get("unit_price") is not None else to_decimal(self.resolve_unit_price(tenant_id, company_id, ln["item_id"], float(qty), cust["price_tier"]))
            trate = to_decimal(ln.get("tax_rate", 18.0))
            base = round_money(qty * price)
            tax = round_money(base * trate / Decimal("100"))
            subtotal += base
            tax_total += tax
            parsed.append({"item_id": ln["item_id"], "description": ln.get("description", ln["item_id"]), "qty": qty, "unit_price": round_money(price), "tax_rate": round_money(trate), "line_total": base + tax})
        grand = subtotal + tax_total

        if enforce_credit_limit and to_decimal(cust["credit_limit"]) > 0:
            credit = self.finance.get_customer_credit_status(tenant_id, company_id, customer_id, float(cust["credit_limit"]))
            if to_decimal(credit["outstanding"]) + grand > to_decimal(cust["credit_limit"]):
                raise ValueError(f"Credit limit breached for {cust['name']}: limit={cust['credit_limit']}, projected={to_decimal(credit['outstanding']) + grand}")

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
                    "INSERT INTO sales_order_lines (id, tenant_id, order_id, item_id, description, qty, delivered_qty, unit_price, tax_rate, line_total, reservation_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, '0', ?, ?, ?, ?)",
                    (new_id("sol"), tenant_id, oid, p["item_id"], p["description"], str(round_qty(p["qty"])), str(p["unit_price"]), str(p["tax_rate"]), str(p["line_total"]), res_id),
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

    def cancel_sales_order(self, tenant_id: str, company_id: str, order_id: str, reason: str = "", actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            order = self.get_sales_order(tenant_id, order_id)
            if order["company_id"] != company_id:
                raise KeyError("Sales order not found")
            if order["status"] == "cancelled":
                raise ValueError(f"{order['order_no']} is already cancelled")
            if any(to_decimal(ln["delivered_qty"]) > 0 for ln in order["lines"]):
                raise ValueError(f"{order['order_no']} has goods delivered on it. Record a return instead")
            for ln in order["lines"]:
                if ln["reservation_id"]:
                    self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
            self.db.execute("UPDATE sales_orders SET status = 'cancelled' WHERE tenant_id = ? AND id = ?", (tenant_id, order_id))
            self.audit.log(tenant_id, actor_id, "sales.order_cancelled", "sales_order", order_id, old_values={"status": order["status"]}, new_values={"status": "cancelled", "reason": reason})
        return self.get_sales_order(tenant_id, order_id)

    def list_deliveries(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall(
            "SELECT d.*, o.order_no, o.customer_id, o.customer_name, i.invoice_no FROM sales_deliveries d JOIN sales_orders o ON o.id = d.order_id "
            "LEFT JOIN fin_ar_invoices i ON i.id = d.invoice_id WHERE d.tenant_id = ? AND d.company_id = ? ORDER BY d.created_at DESC",
            (tenant_id, company_id),
        )

    def list_returns(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        return self.db.fetchall("SELECT * FROM sales_rmas WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (tenant_id, company_id))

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
        with self.db.transaction(tenant_id):
            so = self.get_sales_order(tenant_id, order_id)
            if so["status"] == "cancelled":
                raise ValueError(f"{so['order_no']} is cancelled")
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
                chosen_batch = (batch_map or {}).get(ln["item_id"])
                if not chosen_batch:
                    it_rec = self.inventory.get_item(tenant_id, ln["item_id"])
                    if it_rec and int(it_rec.get("track_batch") or 0) == 1:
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
                    "item_id": ln["item_id"], "description": ln["description"],
                    "qty": float(remaining), "unit_price": float(ln["unit_price"]), "tax_rate": float(ln["tax_rate"]),
                })

            if not inv_lines:
                raise ValueError("Sales order is already fully delivered")

            ar_inv = self.finance.create_ar_invoice(
                tenant_id, company_id, so["customer_id"], so["customer_name"], inv_lines,
                ref_type="sales_order", ref_id=order_id, actor_id=actor_id,
                place_of_supply=cust["state_code"] if cust else "27",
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

    def process_rma(self, tenant_id: str, company_id: str, customer_id: str, item_id: str, warehouse_id: str, qty: float, refund_unit_price: float, reason: str = "", order_id: Optional[str] = None, actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            cust = self.db.fetchone("SELECT name FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
            cname = cust["name"] if cust else customer_id
            rid = new_id("rma")
            rno = self.custom_fields.next_number(tenant_id, company_id, "RMA")
            self.inventory.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, abs(qty),
                movement_type="return", ref_type="rma", ref_id=rid, actor_id=actor_id,
            )
            cn = self.finance.create_ar_invoice(
                tenant_id, company_id, customer_id, cname,
                [{"item_id": item_id, "description": f"RMA Return {rno}: {reason}", "qty": qty, "unit_price": refund_unit_price, "tax_rate": 18.0}],
                invoice_type="credit_note", ref_type="rma", ref_id=rid, actor_id=actor_id,
            )
            self.db.execute(
                "INSERT INTO sales_rmas (id, tenant_id, company_id, rma_no, order_id, customer_id, customer_name, item_id, warehouse_id, qty, refund_unit_price, reason, credit_note_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, tenant_id, company_id, rno, order_id, customer_id, cname, item_id, warehouse_id, str(round_qty(qty)), str(round_money(refund_unit_price)), reason, cn["id"], utc_now_iso()),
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
        """Idempotent offline-first POS batch sync (deduplicates via client_txn_id)."""
        synced: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for order in orders:
            ctx_id = str(order["client_txn_id"])
            rec = None
            with self.db.transaction(tenant_id):
                existing = self.db.fetchone("SELECT id FROM sales_pos_orders WHERE tenant_id = ? AND client_txn_id = ?", (tenant_id, ctx_id))
                if existing:
                    skipped.append(ctx_id)
                    continue
                items = order["items"]
                payments = order.get("payments", [{"mode": "cash", "amount": 0}])
                subtotal = Decimal("0.00")
                tax_total = Decimal("0.00")
                inv_lines = []
                pid = new_id("pos")
                rno = self.custom_fields.next_number(tenant_id, company_id, "POS")

                for it in items:
                    qty = to_decimal(it["qty"])
                    price = to_decimal(it["unit_price"])
                    trate = to_decimal(it.get("tax_rate", 18.0))
                    base = round_money(qty * price)
                    tax = round_money(base * trate / Decimal("100"))
                    subtotal += base
                    tax_total += tax
                    inv_lines.append({"item_id": it["item_id"], "description": it.get("name", it["item_id"]), "qty": float(qty), "unit_price": float(price), "tax_rate": float(trate)})
                    self.inventory.record_stock_movement(
                        tenant_id, company_id, it["item_id"], warehouse_id, -float(qty),
                        movement_type="sale", ref_type="pos", ref_id=pid, actor_id=actor_id,
                    )

                grand = subtotal + tax_total
                inv = self.finance.create_ar_invoice(
                    tenant_id, company_id, order.get("customer_id") or "walkin", order.get("customer_name") or "Walk-in POS Customer",
                    inv_lines, ref_type="pos", ref_id=pid, actor_id=actor_id,
                )
                total_paid = sum((to_decimal(p.get("amount", 0)) for p in payments), Decimal("0.00"))
                if total_paid > 0:
                    self.finance.record_payment(  # type: ignore[attr-defined]
                        tenant_id, company_id, "inbound", "customer", order.get("customer_id") or "walkin",
                        float(min(total_paid, grand)), invoice_id=inv["id"],
                        payment_mode=str(payments[0].get("mode", "cash")).lower(),
                        bank_account_code="1000" if str(payments[0].get("mode", "")).lower() == "cash" else "1010",
                        reference=rno, actor_id=actor_id,
                    )
                loyalty_earned = int(grand // Decimal("100"))
                cust_id = order.get("customer_id")
                if cust_id and loyalty_earned > 0:
                    self.db.execute(
                        "INSERT INTO sales_loyalty_accounts (tenant_id, company_id, customer_id, points_balance, tier, updated_at) "
                        "VALUES (?, ?, ?, ?, 'silver', ?) "
                        "ON CONFLICT(tenant_id, company_id, customer_id) DO UPDATE SET points_balance = points_balance + excluded.points_balance, updated_at = excluded.updated_at",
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
            if rec is not None:
                synced.append(rec)
                self.events.publish(events_schema.POS_ORDER_SYNCED, rec, tenant_id=tenant_id)
        return {"synced_count": len(synced), "skipped_duplicates": skipped, "orders": synced}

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
