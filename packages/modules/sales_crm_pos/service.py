from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.contracts import events_schema
from packages.contracts.core_contracts import ApprovalContract
from packages.contracts.finance_contract import FinanceContract
from packages.contracts.inventory_contract import InventoryContract
from packages.core.audit import AuditService
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.record_updates import ensure_unique, flag, required_text, text, update_record
from packages.core.utils import money_float, new_id, qty_float, round_cost, round_money, round_qty, to_decimal, today_iso, utc_now_iso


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

    def list_prices(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Every price-list entry with the price it gives, for forms and for a counter that is offline.

        For a quantity, the entry with the highest min_qty that is not above it applies. Without one, the item's selling price does.
        """
        rules = self.db.fetchall(
            "SELECT p.item_id, p.tier, p.min_qty FROM sales_price_lists p JOIN inv_items i ON i.tenant_id = p.tenant_id AND i.id = p.item_id "
            "WHERE p.tenant_id = ? AND p.company_id = ? AND i.is_active = 1 ORDER BY p.item_id, p.tier, p.min_qty",
            (tenant_id, company_id),
        )
        return [{**r, "min_qty": float(r["min_qty"]), "price": self.resolve_unit_price(tenant_id, company_id, r["item_id"], r["min_qty"], r["tier"])} for r in rules]

    def _price_lines(self, tenant_id: str, company_id: str, cust: Dict[str, Any], lines: List[Dict[str, Any]], keep: Decimal = Decimal("1")) -> Any:
        """Check the lines of a quote or order and work out their totals. `keep` is the share left after a discount."""
        if not lines:
            raise ValueError("Add at least one item")
        subtotal = tax_total = Decimal("0.00")
        parsed = []
        for ln in lines:
            item = self.inventory.get_item(tenant_id, ln["item_id"]) or {}
            qty = round_qty(ln["qty"])
            if qty <= 0:
                raise ValueError(f"Quantity of {item.get('name', 'each item')} must be more than zero")
            price = to_decimal(ln["unit_price"]) if ln.get("unit_price") is not None else to_decimal(self.resolve_unit_price(tenant_id, company_id, ln["item_id"], float(qty), cust["price_tier"]))
            if price < 0:
                raise ValueError(f"Price of {item.get('name', 'each item')} can't be negative")
            rate = to_decimal(ln["tax_rate"]) if ln.get("tax_rate") is not None else to_decimal(item.get("tax_rate", 18))
            base = round_money(qty * price * keep)
            tax = round_money(base * rate / Decimal("100"))
            subtotal += base
            tax_total += tax
            parsed.append({"item_id": item.get("id", ln["item_id"]), "description": ln.get("description") or item.get("name", ln["item_id"]), "qty": qty, "unit_price": round_qty(price), "tax_rate": round_money(rate), "line_total": base + tax, "promised_date": ln.get("promised_date") or None})
        return parsed, subtotal, tax_total

    def _undelivered_value(self, tenant_id: str, company_id: str, customer_id: str) -> Decimal:
        rows = self.db.fetchall(
            "SELECT l.qty, l.delivered_qty, l.line_total FROM sales_order_lines l JOIN sales_orders o ON o.id = l.order_id "
            "WHERE o.tenant_id = ? AND o.company_id = ? AND o.customer_id = ? AND o.status IN ('confirmed', 'partial_delivered')",
            (tenant_id, company_id, customer_id),
        )
        open_value = sum((to_decimal(r["line_total"]) * (1 - to_decimal(r["delivered_qty"]) / to_decimal(r["qty"])) for r in rows if to_decimal(r["qty"]) > 0), Decimal("0"))
        return round_money(open_value)

    def create_quotation(self, tenant_id: str, company_id: str, customer_id: str, lines: List[Dict[str, Any]], discount_pct: float = 0.0, actor_id: str = "system", valid_until: Optional[str] = None) -> Dict[str, Any]:
        cust = self._active_customer(tenant_id, customer_id)
        self._check_sellable(tenant_id, [ln["item_id"] for ln in lines])
        keep = Decimal("1") - to_decimal(discount_pct) / Decimal("100")
        if not 0 < keep <= 1:
            raise ValueError("Discount should be from 0 to less than 100%")
        parsed, subtotal, tax_total = self._price_lines(tenant_id, company_id, cust, lines, keep)
        parsed = [{**p, "qty": qty_float(p["qty"]), "unit_price": qty_float(p["unit_price"]), "tax_rate": float(p["tax_rate"]), "line_total": money_float(p["line_total"])} for p in parsed]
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

    def convert_quotation(self, tenant_id: str, company_id: str, quotation_id: str, warehouse_id: Optional[str] = None, reserve_stock: bool = True, actor_id: str = "system",
                          customer_po_no: str = "", customer_po_date: str = "", deliver_by: str = "", non_cancellable: bool = False) -> Dict[str, Any]:
        """Make a sales order from an accepted quote, at the quoted prices after discount."""
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_quotations", tenant_id, quotation_id)
            quote = self.get_quotation(tenant_id, company_id, quotation_id)
            if quote["order_id"]:
                raise ValueError(f"{quote['quote_no']} already has a sales order")
            if quote["status"] == "project":
                raise ValueError(f"{quote['quote_no']} is being done and billed as a project")
            if quote["approval_status"] in ("pending", "rejected"):
                raise ValueError(f"The discount on {quote['quote_no']} is not approved")
            keep = Decimal("1") - to_decimal(quote["discount_pct"]) / Decimal("100")
            lines = [{**ln, "unit_price": qty_float(to_decimal(ln["unit_price"]) * keep)} for ln in quote["lines"]]
            order = self.create_sales_order(tenant_id, company_id, quote["customer_id"], lines, warehouse_id=warehouse_id, reserve_stock=reserve_stock, actor_id=actor_id,
                                            customer_po_no=customer_po_no, customer_po_date=customer_po_date, deliver_by=deliver_by, non_cancellable=non_cancellable)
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
        customer_po_no: str = "",
        customer_po_date: str = "",
        deliver_by: str = "",
        non_cancellable: bool = False,
    ) -> Dict[str, Any]:
        """`deliver_by` is the promised day for lines that carry none of their own."""
        cust = self._active_customer(tenant_id, customer_id)
        deliver_by = self._promised(deliver_by)
        lines = [{**ln, "promised_date": self._promised(ln.get("promised_date")) or deliver_by} for ln in lines]
        po_no, po_date = str(customer_po_no or "").strip()[:60], str(customer_po_date or "").strip()
        if po_date:
            try:
                po_date = dt.date.fromisoformat(po_date).isoformat()
            except ValueError:
                raise ValueError("Enter the date of the customer's PO again") from None
        self._check_sellable(tenant_id, [ln["item_id"] for ln in lines])

        parsed, subtotal, tax_total = self._price_lines(tenant_id, company_id, cust, lines)
        grand = subtotal + tax_total

        if enforce_credit_limit and to_decimal(cust["credit_limit"]) > 0:
            credit = self.finance.get_customer_credit_status(tenant_id, company_id, customer_id, float(cust["credit_limit"]))
            on_order = self._undelivered_value(tenant_id, company_id, customer_id)
            projected = to_decimal(credit["outstanding"]) + on_order + grand
            if projected > to_decimal(cust["credit_limit"]):
                raise ValueError(
                    f"This order takes {cust['name']} to ₹{projected:,.2f}, over the credit limit of ₹{to_decimal(cust['credit_limit']):,.2f}. "
                    f"They owe ₹{to_decimal(credit['outstanding']):,.2f} and have ₹{on_order:,.2f} on order"
                )

        oid = new_id("so")
        ono = self.custom_fields.next_number(tenant_id, company_id, "SO")
        comm = round_money(subtotal * to_decimal(commission_pct) / Decimal("100"))

        with self.db.transaction(tenant_id):
            self.db.execute(
                "INSERT INTO sales_orders (id, tenant_id, company_id, order_no, customer_id, customer_name, order_date, subtotal, tax_total, grand_total, status, is_recurring, sales_rep_id, commission_amount, customer_po_no, customer_po_date, non_cancellable, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', ?, ?, ?, ?, ?, ?, ?)",
                (oid, tenant_id, company_id, ono, customer_id, cust["name"], today_iso(), str(subtotal), str(tax_total), str(grand), 1 if is_recurring else 0, sales_rep_id, str(comm), po_no, po_date, int(bool(non_cancellable)), utc_now_iso()),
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

    @staticmethod
    def _promised(value: Any) -> str:
        if not value:
            return ""
        try:
            return dt.date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            raise ValueError("Enter the delivery date again") from None

    def set_order_terms(self, tenant_id: str, company_id: str, order_id: str, data: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        """Change the promised day of what is still to be delivered, and whether the customer may still cancel."""
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_orders", tenant_id, order_id)
            order = self.get_sales_order(tenant_id, order_id)
            if order["company_id"] != company_id:
                raise KeyError("Sales order not found")
            if order["status"] not in ("confirmed", "partial_delivered"):
                raise ValueError(f"{order['order_no']} has nothing left to deliver")
            old = {"non_cancellable": order["non_cancellable"], "deliver_by": sorted({ln["promised_date"] or "" for ln in order["lines"]})}
            if "deliver_by" in data:
                day = self._promised(data["deliver_by"]) or None
                for ln in order["lines"]:
                    if to_decimal(ln["delivered_qty"]) < to_decimal(ln["qty"]):
                        self.db.execute("UPDATE sales_order_lines SET promised_date = ? WHERE tenant_id = ? AND id = ?", (day, tenant_id, ln["id"]))
            if "non_cancellable" in data:
                self.db.execute("UPDATE sales_orders SET non_cancellable = ? WHERE tenant_id = ? AND id = ?", (int(bool(data["non_cancellable"])), tenant_id, order_id))
            self.audit.log(tenant_id, actor_id, "sales.order_terms_changed", "sales_order", order_id, old_values=old, new_values={k: data[k] for k in ("deliver_by", "non_cancellable") if k in data})
        return self.get_sales_order(tenant_id, order_id)

    def get_sales_order(self, tenant_id: str, order_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_orders WHERE tenant_id = ? AND id = ?", (tenant_id, order_id))
        if not row:
            raise KeyError(f"Sales order not found: {order_id}")
        row["lines"] = self.db.fetchall("SELECT * FROM sales_order_lines WHERE tenant_id = ? AND order_id = ?", (tenant_id, order_id))
        return row

    def cancel_sales_order(self, tenant_id: str, company_id: str, order_id: str, reason: str = "", actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_orders", tenant_id, order_id)
            order = self.get_sales_order(tenant_id, order_id)
            if order["company_id"] != company_id:
                raise KeyError("Sales order not found")
            if order["status"] == "project":
                raise ValueError(f"{order['order_no']} is being done as a project. Cancel the project first")
            if order["status"] == "cancelled":
                raise ValueError(f"{order['order_no']} is already cancelled")
            if int(order["non_cancellable"]):
                raise ValueError(f"{order['order_no']} was agreed as non-cancellable. If you both agree to end it, change that on the order first")
            if any(to_decimal(ln["delivered_qty"]) > 0 for ln in order["lines"]):
                raise ValueError(f"{order['order_no']} has goods delivered on it. Record a return instead")
            for ln in order["lines"]:
                if ln["reservation_id"]:
                    self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
            self.db.execute("UPDATE sales_orders SET status = 'cancelled' WHERE tenant_id = ? AND id = ?", (tenant_id, order_id))
            self.audit.log(tenant_id, actor_id, "sales.order_cancelled", "sales_order", order_id, old_values={"status": order["status"]}, new_values={"status": "cancelled", "reason": reason})
        return self.get_sales_order(tenant_id, order_id)

    def reserve_order_stock(self, tenant_id: str, company_id: str, order_id: str, warehouse_id: str, limits: Optional[Dict[str, float]] = None, actor_id: str = "system") -> Dict[str, float]:
        """Set aside what is free for an order that is still to be sent, as far as the stock goes.

        `limits` maps order line ids to the most to hold for them. Lines left out of it are not touched. Returns what each line now holds.
        """
        held: Dict[str, float] = {}
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_orders", tenant_id, order_id)
            order = self.get_sales_order(tenant_id, order_id)
            if order["company_id"] != company_id or order["status"] not in ("confirmed", "partial_delivered"):
                return held
            for ln in order["lines"]:
                if limits is not None and ln["id"] not in limits:
                    continue
                want = to_decimal(ln["qty"]) - to_decimal(ln["delivered_qty"])
                if limits is not None:
                    want = min(want, to_decimal(limits[ln["id"]]))
                if ln["reservation_id"]:
                    self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
                qty = round_qty(min(want, to_decimal(self.inventory.get_stock_balance(tenant_id, company_id, ln["item_id"], warehouse_id)["available"])))
                res = self.inventory.reserve_stock(tenant_id, company_id, ln["item_id"], warehouse_id, float(qty), "sales_order", order_id, actor_id) if qty > 0 else None
                self.db.execute("UPDATE sales_order_lines SET reservation_id = ? WHERE tenant_id = ? AND id = ?", (res["id"] if res else None, tenant_id, ln["id"]))
                held[ln["id"]] = float(qty)
        return held

    # ── Orders and quotes done as a project ────────────────────────────────
    def project_source(self, tenant_id: str, company_id: str, kind: str, source_id: str) -> Dict[str, Any]:
        """What a project takes over from a sales order or quote, and why it can't be started, if so."""
        if kind == "order":
            row = self.get_sales_order(tenant_id, source_id)
            if row["company_id"] != company_id:
                raise KeyError("Sales order not found")
            number = row["order_no"]
            if row["status"] == "cancelled":
                blocked = f"{number} is cancelled"
            elif row["status"] not in ("confirmed", "project") or any(to_decimal(ln["delivered_qty"]) > 0 for ln in row["lines"]):
                blocked = f"{number} has goods delivered and billed on it, so it can't become a project"
            else:
                blocked = ""
        elif kind == "quote":
            row = self.get_quotation(tenant_id, company_id, source_id)
            number, blocked = row["quote_no"], ""
            if row["order_id"]:
                blocked = f"{number} already has a sales order. Start the project from the order"
            elif row["approval_status"] in ("pending", "rejected"):
                blocked = f"The discount on {number} is not approved"
            elif row["status"] == "rejected":
                blocked = f"The customer declined {number}"
        else:
            raise ValueError("Choose a sales order or a quote")
        rates = {float(ln["tax_rate"]) for ln in row["lines"]}
        return {"kind": kind, "id": row["id"], "number": number, "customer_id": row["customer_id"], "customer_name": row["customer_name"], "subtotal": money_float(row["subtotal"]),
                "tax_rate": rates.pop() if len(rates) == 1 else None, "customer_po_no": row.get("customer_po_no") or "", "items": [ln["description"] for ln in row["lines"]],
                "taken": row["status"] == "project", "blocked": blocked}

    def hand_to_project(self, tenant_id: str, company_id: str, kind: str, source_id: str, actor_id: str = "system") -> Dict[str, Any]:
        """From here the project bills the customer, so the order can't be delivered or invoiced as well."""
        with self.db.transaction(tenant_id):
            table = "sales_orders" if kind == "order" else "sales_quotations"
            self.db.lock_row(table, tenant_id, source_id)
            source = self.project_source(tenant_id, company_id, kind, source_id)
            if source["taken"]:
                raise ValueError(f"{source['number']} is already being done as a project")
            if source["blocked"]:
                raise ValueError(source["blocked"])
            if kind == "order":
                for ln in self.get_sales_order(tenant_id, source_id)["lines"]:
                    if ln["reservation_id"]:
                        self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
                self.db.execute("UPDATE sales_order_lines SET reservation_id = NULL WHERE tenant_id = ? AND order_id = ?", (tenant_id, source_id))
            self.db.execute(f"UPDATE {table} SET status = 'project' WHERE tenant_id = ? AND id = ?", (tenant_id, source_id))
            self.audit.log(tenant_id, actor_id, "sales.became_project", table[:-1], source_id, new_values={"status": "project"})
        return source

    def release_from_project(self, tenant_id: str, company_id: str, kind: str, source_id: str, actor_id: str = "system") -> None:
        """The project was cancelled without a bill, so the order or quote is open again. Stock is not set aside again."""
        with self.db.transaction(tenant_id):
            table = "sales_orders" if kind == "order" else "sales_quotations"
            self.db.lock_row(table, tenant_id, source_id)
            back = "'confirmed'" if kind == "order" else "CASE WHEN e_signed_by IS NULL THEN 'sent' ELSE 'accepted' END"
            self.db.execute(f"UPDATE {table} SET status = {back} WHERE tenant_id = ? AND company_id = ? AND id = ? AND status = 'project'", (tenant_id, company_id, source_id))
            self.audit.log(tenant_id, actor_id, "sales.project_cancelled", table[:-1], source_id, old_values={"status": "project"})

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
        lines: Dict[str, List[Dict[str, Any]]] = {}
        for line in self.db.fetchall(
            "SELECT l.* FROM sales_order_lines l JOIN sales_orders o ON o.id = l.order_id WHERE o.tenant_id = ? AND o.company_id = ?", (tenant_id, company_id)
        ):
            lines.setdefault(line["order_id"], []).append(line)
        for r in rows:
            r["lines"] = lines.get(r["id"], [])
        return rows

    def _dispatch_clearance(self, tenant_id: str, company_id: str, order_id: str) -> str:
        """Why Quality is holding this order, or an empty text. Quality registers after Sales, so it is looked up when needed."""
        quality = self.services.get("qms")
        if not quality:
            return ""
        answer = quality.dispatch_clearance(tenant_id, company_id, order_id)
        if answer["cleared"]:
            return ""
        return f"Waiting for quality inspection {', '.join(w['insp_no'] for w in answer['waiting_for'])}. The order can go once it passes"

    def _company_state(self, tenant_id: str, company_id: str) -> str:
        row = self.db.fetchone("SELECT state_code FROM core_companies WHERE tenant_id = ? AND id = ?", (tenant_id, company_id))
        return str(row["state_code"]) if row and row["state_code"] else "27"

    @staticmethod
    def _due_date(cust: Optional[Dict[str, Any]]) -> str:
        days = int(cust["payment_terms_days"]) if cust else 30
        return (dt.date.today() + dt.timedelta(days=days)).isoformat()

    def _issue_stock(self, tenant_id: str, company_id: str, item: Dict[str, Any], warehouse_id: str, qty: Decimal, ref_type: str, ref_id: str, actor_id: str, batch_no: Optional[str] = None) -> Decimal:
        """Take sold goods out of stock, oldest expiry first for batch-tracked items. Returns their cost."""
        picks = [(batch_no, qty)]
        if int(item.get("track_batch") or 0) and not batch_no:
            held = self.db.fetchall(
                "SELECT b.batch_no, SUM(CAST(l.qty_delta AS REAL)) AS held FROM inv_batches b "
                "JOIN inv_stock_ledger l ON l.tenant_id = b.tenant_id AND l.item_id = b.item_id AND l.batch_no = b.batch_no "
                "WHERE b.tenant_id = ? AND b.item_id = ? AND b.status = 'active' AND l.warehouse_id = ? "
                "GROUP BY b.batch_no, b.expiry_date HAVING SUM(CAST(l.qty_delta AS REAL)) > 0 "
                "ORDER BY CASE WHEN b.expiry_date IS NULL THEN 1 ELSE 0 END, b.expiry_date ASC, b.batch_no ASC",
                (tenant_id, item["id"], warehouse_id),
            )
            picks, left = [], qty
            for b in held:
                take = min(left, round_qty(b["held"]))
                if take > 0:
                    picks.append((str(b["batch_no"]), take))
                    left -= take
            if left > 0:
                raise ValueError(f"Only {qty_float(qty - left):g} {item['uom']} of {item['name']} in usable batches here, {qty_float(qty):g} needed")
        cost = Decimal("0.00")
        for batch, take in picks:
            move = self.inventory.record_stock_movement(
                tenant_id, company_id, item["id"], warehouse_id, -float(take),
                movement_type="sale", batch_no=batch, ref_type=ref_type, ref_id=ref_id, actor_id=actor_id,
            )
            cost += abs(to_decimal(move["total_value"]))
        return cost

    def _post_cost_of_sale(self, tenant_id: str, company_id: str, cost: Decimal, description: str, ref_type: str, ref_id: str, actor_id: str) -> Optional[str]:
        """Move the cost of goods out of stock into cost of sales. A negative cost brings returned goods back."""
        if cost == 0:
            return None
        amount = float(abs(cost))
        out = cost > 0
        journal = self.finance.post_journal_entry(
            tenant_id, company_id,
            [{"account_code": "5000" if out else "1200", "debit": amount, "credit": 0}, {"account_code": "1200" if out else "5000", "debit": 0, "credit": amount}],
            description=description, ref_type=ref_type, ref_id=ref_id, actor_id=actor_id,
        )
        return str(journal["id"])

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
        quantities: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """Send goods and invoice them. `quantities` maps order line ids to what goes now; without it everything left goes."""
        clearance = self._dispatch_clearance(tenant_id, company_id, order_id)
        if clearance:
            raise ValueError(clearance)
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_orders", tenant_id, order_id)
            so = self.get_sales_order(tenant_id, order_id)
            if so["status"] == "cancelled":
                raise ValueError(f"{so['order_no']} is cancelled")
            if so["status"] == "project":
                raise ValueError(f"{so['order_no']} is being done and billed as a project")
            unknown = set(quantities or {}) - {ln["id"] for ln in so["lines"]}
            if unknown:
                raise ValueError(f"Some lines are not on {so['order_no']}")
            cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, so["customer_id"]))
            did = new_id("dlv")
            cno = self.custom_fields.next_number(tenant_id, company_id, "DC")
            total_cogs = Decimal("0.00")
            inv_lines: List[Dict[str, Any]] = []
            all_sent = True

            for ln in so["lines"]:
                remaining = to_decimal(ln["qty"]) - to_decimal(ln["delivered_qty"])
                sending = remaining if quantities is None else round_qty(quantities.get(ln["id"], 0))
                if sending < 0 or sending > remaining:
                    raise ValueError(f"{ln['description']}: only {qty_float(remaining):g} left to deliver")
                if sending < remaining:
                    all_sent = False
                if sending <= 0:
                    continue
                if ln.get("reservation_id"):
                    self.inventory.release_reservation(tenant_id, ln["reservation_id"], actor_id)
                item = self.inventory.get_item(tenant_id, ln["item_id"]) or {}
                total_cogs += self._issue_stock(tenant_id, company_id, item, warehouse_id, sending, "delivery", did, actor_id, (batch_map or {}).get(ln["item_id"]))
                reservation_id = None
                if ln.get("reservation_id") and sending < remaining:
                    reservation_id = self.inventory.reserve_stock(tenant_id, company_id, ln["item_id"], warehouse_id, float(remaining - sending), "sales_order", order_id, actor_id)["id"]
                self.db.execute(
                    "UPDATE sales_order_lines SET delivered_qty = ?, reservation_id = ? WHERE tenant_id = ? AND id = ?",
                    (str(to_decimal(ln["delivered_qty"]) + sending), reservation_id, tenant_id, ln["id"]),
                )
                inv_lines.append({
                    "item_id": ln["item_id"], "description": ln["description"], "hsn_sac": item.get("hsn_sac", ""),
                    "qty": float(sending), "unit_price": float(ln["unit_price"]), "tax_rate": float(ln["tax_rate"]),
                })

            if not inv_lines:
                raise ValueError(f"Nothing left to deliver on {so['order_no']}" if all_sent else "Enter how much to deliver")

            c_state = self._company_state(tenant_id, company_id)
            ar_inv = self.finance.create_ar_invoice(
                tenant_id, company_id, so["customer_id"], so["customer_name"], inv_lines,
                ref_type="sales_order", ref_id=order_id, actor_id=actor_id, due_date=self._due_date(cust),
                company_state=self._company_state(tenant_id, company_id),
                place_of_supply=cust["state_code"] if cust else None,
                customer_gstin=cust["gstin"] if cust else "",
            )
            cogs_jrn_id = self._post_cost_of_sale(tenant_id, company_id, total_cogs, f"COGS for Delivery {cno} / SO {so['order_no']}", "delivery", did, actor_id)

            self.db.execute(
                "INSERT INTO sales_deliveries (id, tenant_id, company_id, challan_no, order_id, warehouse_id, dispatch_date, carrier, tracking_no, invoice_id, cogs_journal_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (did, tenant_id, company_id, cno, order_id, warehouse_id, today_iso(), carrier, tracking_no, ar_inv["id"], cogs_jrn_id, utc_now_iso()),
            )
            self.db.execute("UPDATE sales_orders SET status = ? WHERE tenant_id = ? AND id = ?", ("invoiced" if all_sent else "partial_delivered", tenant_id, order_id))
            dlv = self.db.fetchone("SELECT * FROM sales_deliveries WHERE tenant_id = ? AND id = ?", (tenant_id, did))
            assert dlv is not None
            result = {"delivery": dlv, "invoice": ar_inv, "cogs_amount": money_float(total_cogs)}

        self.events.publish(events_schema.SALES_DELIVERY_DISPATCHED, result, tenant_id=tenant_id)
        return result

    def _sale_being_returned(self, tenant_id: str, company_id: str, customer_id: str, item_id: str, order_id: Optional[str], invoice_id: Optional[str]) -> Dict[str, Any]:
        """The invoiced lines and stock issues behind a return, with what has come back already."""
        if order_id:
            where, params = "i.ref_type = 'sales_order' AND i.ref_id = ?", [order_id]
        elif invoice_id:
            where, params = "i.id = ?", [invoice_id]
        else:
            raise ValueError("Choose the order or invoice the goods were sold on")
        lines = self.db.fetchall(
            "SELECT i.id AS invoice_id, i.ref_type, i.ref_id, i.company_state, i.place_of_supply, i.customer_gstin, l.qty, l.unit_price, l.tax_rate, l.hsn_sac, l.description "
            "FROM fin_ar_invoices i JOIN fin_ar_invoice_lines l ON l.invoice_id = i.id "
            f"WHERE i.tenant_id = ? AND i.company_id = ? AND i.customer_id = ? AND i.invoice_type = 'tax_invoice' AND l.item_id = ? AND {where} ORDER BY i.created_at",
            [tenant_id, company_id, customer_id, item_id, *params],
        )
        if not lines:
            raise ValueError("That item was not sold to this customer on the order or invoice chosen")
        first = lines[0]
        if first["ref_type"] == "sales_order":
            order_id, issues = first["ref_id"], self.db.fetchall(
                "SELECT s.qty_delta, s.total_value, s.batch_no FROM inv_stock_ledger s JOIN sales_deliveries d ON d.id = s.ref_id "
                "WHERE s.tenant_id = ? AND s.ref_type = 'delivery' AND s.item_id = ? AND d.order_id = ? ORDER BY s.seq",
                (tenant_id, item_id, first["ref_id"]),
            )
        else:
            issues = self.db.fetchall(
                "SELECT qty_delta, total_value, batch_no FROM inv_stock_ledger WHERE tenant_id = ? AND ref_type = 'pos' AND item_id = ? AND ref_id = ? ORDER BY seq",
                (tenant_id, item_id, first["ref_id"]),
            )
        source = ("order_id", order_id) if order_id else ("invoice_id", first["invoice_id"])
        back = self.db.fetchall(f"SELECT qty FROM sales_rmas WHERE tenant_id = ? AND item_id = ? AND {source[0]} = ?", (tenant_id, item_id, source[1]))
        issued = sum((abs(to_decimal(i["qty_delta"])) for i in issues), Decimal("0"))
        return {
            **first, "order_id": order_id,
            "sold": sum((to_decimal(l["qty"]) for l in lines), Decimal("0")),
            "returned": sum((to_decimal(r["qty"]) for r in back), Decimal("0")),
            "unit_cost": sum((abs(to_decimal(i["total_value"])) for i in issues), Decimal("0")) / issued if issued else None,
            "batch_no": next((i["batch_no"] for i in issues if i["batch_no"]), None),
        }

    def process_rma(self, tenant_id: str, company_id: str, customer_id: str, item_id: str, warehouse_id: str, qty: float, refund_unit_price: Optional[float] = None, reason: str = "", order_id: Optional[str] = None, actor_id: str = "system", invoice_id: Optional[str] = None, batch_no: Optional[str] = None) -> Dict[str, Any]:
        """Take goods back from a customer: stock in at the cost it left at, and a credit note at the price and GST it was sold at."""
        amount = round_qty(qty)
        if amount <= 0:
            raise ValueError("Returned quantity must be more than zero")
        with self.db.transaction(tenant_id):
            cust = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND id = ?", (tenant_id, customer_id))
            cname = cust["name"] if cust else "Walk-in customer"
            sale = self._sale_being_returned(tenant_id, company_id, customer_id, item_id, order_id, invoice_id)
            left = sale["sold"] - sale["returned"]
            if amount > left:
                raise ValueError(f"Only {qty_float(left):g} of {sale['description']} can still be returned")
            sold_at = to_decimal(sale["unit_price"])
            price = sold_at if refund_unit_price is None else round_money(refund_unit_price)
            if not 0 < price <= sold_at:
                raise ValueError(f"The refund can't be more than the ₹{sold_at:,.2f} each was sold for")
            rid = new_id("rma")
            rno = self.custom_fields.next_number(tenant_id, company_id, "RMA")
            move = self.inventory.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, float(amount),
                unit_cost=float(round_cost(sale["unit_cost"])) if sale["unit_cost"] is not None else None,
                movement_type="return", batch_no=batch_no or sale["batch_no"], ref_type="rma", ref_id=rid, actor_id=actor_id,
            )
            self._post_cost_of_sale(tenant_id, company_id, -to_decimal(move["total_value"]), f"Cost of goods returned on {rno}", "rma", rid, actor_id)
            cn = self.finance.create_ar_invoice(
                tenant_id, company_id, customer_id, cname,
                [{"item_id": item_id, "description": sale["description"], "hsn_sac": sale["hsn_sac"], "qty": float(amount), "unit_price": float(price), "tax_rate": float(sale["tax_rate"])}],
                invoice_type="credit_note", ref_type="rma", ref_id=rid, actor_id=actor_id,
                company_state=sale["company_state"], place_of_supply=sale["place_of_supply"], customer_gstin=sale["customer_gstin"],
            )
            self.db.execute(
                "INSERT INTO sales_rmas (id, tenant_id, company_id, rma_no, order_id, invoice_id, customer_id, customer_name, item_id, warehouse_id, qty, refund_unit_price, reason, credit_note_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (rid, tenant_id, company_id, rno, sale["order_id"], sale["invoice_id"], customer_id, cname, item_id, warehouse_id, str(amount), str(price), reason, cn["id"], utc_now_iso()),
            )
            if sale["invoice_id"] and self.finance.get_ar_invoice(tenant_id, sale["invoice_id"])["balance_due"] > 0:
                self.finance.use_credit(tenant_id, company_id, cn["id"], sale["invoice_id"], actor_id=actor_id)
            row = self.db.fetchone("SELECT * FROM sales_rmas WHERE tenant_id = ? AND id = ?", (tenant_id, rid))
            assert row is not None
        self.events.publish(events_schema.SALES_RMA_PROCESSED, row, tenant_id=tenant_id)
        return row

    # ── Offline-First POS ──────────────────────────────────────────────────
    def open_pos_shift(self, tenant_id: str, company_id: str, terminal_id: str, cashier_id: str, opening_cash: float = 0.0) -> Dict[str, Any]:
        """Start counting the cash of one till. A till has one open shift at a time."""
        terminal_id = str(terminal_id).strip()
        if not terminal_id:
            raise ValueError("Give the till a name")
        opening = self._cash_amount(opening_cash, "Opening cash")
        with self.db.transaction(tenant_id):
            self.db.lock_row("core_companies", tenant_id, company_id)
            if self.db.fetchone("SELECT id FROM sales_pos_shifts WHERE tenant_id = ? AND company_id = ? AND terminal_id = ? AND status = 'open'", (tenant_id, company_id, terminal_id)):
                raise ValueError(f"{terminal_id} is already open. Count and close it first")
            sid = new_id("shf")
            self.db.execute(
                "INSERT INTO sales_pos_shifts (id, tenant_id, company_id, terminal_id, cashier_id, opening_cash, status, opened_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                (sid, tenant_id, company_id, terminal_id, cashier_id, str(opening), utc_now_iso()),
            )
            return self._shift(tenant_id, sid)

    def close_pos_shift(self, tenant_id: str, shift_id: str, counted_cash: float, paid_out: float = 0.0, note: str = "") -> Dict[str, Any]:
        """Compare the cash counted in the till with what should be there: opening cash, plus cash sales, less cash taken out."""
        counted = self._cash_amount(counted_cash, "Counted cash")
        out = self._cash_amount(paid_out, "Cash taken out")
        with self.db.transaction(tenant_id):
            self.db.lock_row("sales_pos_shifts", tenant_id, shift_id)
            shift = self._shift(tenant_id, shift_id)
            done = self.db.execute(
                "UPDATE sales_pos_shifts SET closing_cash = ?, paid_out = ?, note = ?, status = 'closed', closed_at = ? WHERE tenant_id = ? AND id = ? AND status = 'open'",
                (str(counted), str(out), str(note or "").strip(), utc_now_iso(), tenant_id, shift_id),
            )
            if done.rowcount != 1:
                raise ValueError(f"{shift['terminal_id']} was already counted and closed")
            self._settle_shift(tenant_id, shift_id)
            return self._shift(tenant_id, shift_id)

    def list_pos_shifts(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        """Open tills, then the latest closed ones, each with the money taken so far and the cash that should be in it."""
        rows = self.db.fetchall(
            "SELECT s.*, u.full_name AS cashier_name FROM sales_pos_shifts s LEFT JOIN core_users u ON u.tenant_id = s.tenant_id AND u.id = s.cashier_id "
            "WHERE s.tenant_id = ? AND s.company_id = ? ORDER BY CASE WHEN s.status = 'open' THEN 0 ELSE 1 END, s.opened_at DESC LIMIT 60",
            (tenant_id, company_id),
        )
        for row in rows:
            taken, bills = self._shift_takings(tenant_id, row["id"])
            row["taken"] = {mode: money_float(amount) for mode, amount in taken.items()}
            row["bills"] = bills
            if row["status"] == "open":
                row["expected_cash"] = str(round_money(to_decimal(row["opening_cash"]) + taken.get("cash", Decimal("0"))))
        return rows

    @staticmethod
    def _cash_amount(value: Any, label: str) -> Decimal:
        amount = round_money(value)
        if not amount.is_finite() or amount < 0:
            raise ValueError(f"{label} can't be below zero")
        return amount

    def _shift(self, tenant_id: str, shift_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_pos_shifts WHERE tenant_id = ? AND id = ?", (tenant_id, shift_id))
        if not row:
            raise KeyError("That till can't be found")
        return row

    def _shift_takings(self, tenant_id: str, shift_id: str) -> Tuple[Dict[str, Decimal], int]:
        """Money kept from a shift's bills by way of paying, and the number of bills. Change given back is not counted."""
        taken: Dict[str, Decimal] = {}
        bills = self.db.fetchall("SELECT payments_json, grand_total FROM sales_pos_orders WHERE tenant_id = ? AND shift_id = ?", (tenant_id, shift_id))
        for bill in bills:
            for mode, amount in self._payments_kept(json.loads(bill["payments_json"]), to_decimal(bill["grand_total"])):
                taken[mode] = taken.get(mode, Decimal("0")) + amount
        return taken, len(bills)

    @staticmethod
    def _payments_kept(payments: List[Dict[str, Any]], total: Decimal) -> List[Tuple[str, Decimal]]:
        """Each payment up to what the bill comes to: change given back is not income."""
        kept = []
        for pay in payments:
            amount = min(round_money(pay.get("amount", 0)), total)
            if amount > 0:
                kept.append((str(pay.get("mode", "cash")).lower(), amount))
                total -= amount
        return kept

    def _settle_shift(self, tenant_id: str, shift_id: str) -> None:
        """Work out the expected cash and the difference of a closed shift, also when one of its bills arrives late."""
        shift = self._shift(tenant_id, shift_id)
        taken, _ = self._shift_takings(tenant_id, shift_id)
        expected = round_money(to_decimal(shift["opening_cash"]) + taken.get("cash", Decimal("0")) - to_decimal(shift["paid_out"]))
        self.db.execute(
            "UPDATE sales_pos_shifts SET expected_cash = ?, variance_cash = ? WHERE tenant_id = ? AND id = ?",
            (str(expected), str(round_money(to_decimal(shift["closing_cash"]) - expected)), tenant_id, shift_id),
        )

    def sync_pos_batch(self, tenant_id: str, company_id: str, warehouse_id: str, orders: List[Dict[str, Any]], actor_id: str = "system") -> Dict[str, Any]:
        """Save counter bills. Each bill stands alone: one that is refused is listed in `failed` and the rest go through.

        A bill sent twice is saved once, recognised by its client_txn_id.
        """
        synced: List[Dict[str, Any]] = []
        skipped: List[str] = []
        failed: List[Dict[str, str]] = []
        for order in orders:
            txn_id = str(order["client_txn_id"])
            try:
                saved = self._save_pos_bill(tenant_id, company_id, warehouse_id, order, txn_id, actor_id)
            except (KeyError, ValueError) as exc:
                failed.append({"client_txn_id": txn_id, "error": str(exc.args[0]) if exc.args else "The bill is not complete"})
                continue
            if saved is None:
                skipped.append(txn_id)
                continue
            synced.append(saved)
            self.events.publish(events_schema.POS_ORDER_SYNCED, saved, tenant_id=tenant_id)
        return {"synced_count": len(synced), "skipped_duplicates": skipped, "orders": synced, "failed": failed}

    def _save_pos_bill(self, tenant_id: str, company_id: str, warehouse_id: str, order: Dict[str, Any], txn_id: str, actor_id: str) -> Optional[Dict[str, Any]]:
        with self.db.transaction(tenant_id):
            if self.db.fetchone("SELECT id FROM sales_pos_orders WHERE tenant_id = ? AND client_txn_id = ?", (tenant_id, txn_id)):
                return None
            items = order["items"]
            shift = None
            if order.get("shift_id"):
                self.db.lock_row("sales_pos_shifts", tenant_id, order["shift_id"])
                shift = self._shift(tenant_id, order["shift_id"])
            if shift and shift["company_id"] != company_id:
                raise ValueError("That till belongs to another company")
            cust_id = order.get("customer_id") or None
            cust = self._active_customer(tenant_id, cust_id) if cust_id else None
            self._check_sellable(tenant_id, [it["item_id"] for it in items])
            lines, subtotal, tax_total = self._price_lines(tenant_id, company_id, cust or {"price_tier": "standard"}, [{**it, "description": it.get("name")} for it in items])
            grand = subtotal + tax_total
            pid = new_id("pos")
            rno = self.custom_fields.next_number(tenant_id, company_id, "POS")
            cost = Decimal("0.00")
            inv_lines = []
            for ln in lines:
                item = self.inventory.get_item(tenant_id, ln["item_id"]) or {}
                cost += self._issue_stock(tenant_id, company_id, item, warehouse_id, ln["qty"], "pos", pid, actor_id)
                inv_lines.append({
                    "item_id": ln["item_id"], "description": ln["description"], "hsn_sac": item.get("hsn_sac", ""),
                    "qty": float(ln["qty"]), "unit_price": float(ln["unit_price"]), "tax_rate": float(ln["tax_rate"]),
                })
            state = self._company_state(tenant_id, company_id)
            inv = self.finance.create_ar_invoice(
                tenant_id, company_id, cust_id or "walkin", cust["name"] if cust else order.get("customer_name") or "Walk-in customer", inv_lines,
                ref_type="pos", ref_id=pid, actor_id=actor_id, company_state=state, place_of_supply=state,  # goods change hands at the shop
                customer_gstin=cust["gstin"] if cust else "", due_date=self._due_date(cust) if cust else today_iso(),
            )
            self._post_cost_of_sale(tenant_id, company_id, cost, f"Cost of goods sold on {rno}", "pos", pid, actor_id)
            payments = order.get("payments", [{"mode": "cash", "amount": grand}])  # none listed: paid in full, in cash
            left = grand
            for mode, amount in self._payments_kept(payments, grand):
                self.finance.record_payment(  # type: ignore[attr-defined]
                    tenant_id, company_id, "inbound", "customer", cust_id or "walkin", float(amount), invoice_id=inv["id"],
                    payment_mode=mode, bank_account_code="1000" if mode == "cash" else "1010", reference=rno, actor_id=actor_id,
                )
                left -= amount
            if left > 0 and not cust:
                raise ValueError(f"₹{left:,.2f} is not paid. Choose a customer to sell on credit")
            points = int(grand // Decimal("100"))
            if cust_id and points > 0:
                self.db.execute(
                    "INSERT INTO sales_loyalty_accounts (tenant_id, company_id, customer_id, points_balance, tier, updated_at) "
                    "VALUES (?, ?, ?, ?, 'silver', ?) "
                    "ON CONFLICT(tenant_id, company_id, customer_id) DO UPDATE SET points_balance = sales_loyalty_accounts.points_balance + excluded.points_balance, updated_at = excluded.updated_at",
                    (tenant_id, company_id, cust_id, points, utc_now_iso()),
                )
            self.db.execute(
                "INSERT INTO sales_pos_orders (id, tenant_id, company_id, client_txn_id, receipt_no, terminal_id, shift_id, customer_id, "
                "items_json, payments_json, subtotal, tax_total, grand_total, loyalty_earned, loyalty_redeemed, invoice_id, synced_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    pid, tenant_id, company_id, txn_id, rno, order.get("terminal_id") or (shift["terminal_id"] if shift else None), order.get("shift_id"), cust_id,
                    json.dumps(items), json.dumps(payments, default=str), str(subtotal), str(tax_total), str(grand),
                    points if cust_id else 0, int(order.get("loyalty_redeemed", 0)), inv["id"], utc_now_iso(),
                ),
            )
            if shift and shift["status"] == "closed":
                self._settle_shift(tenant_id, shift["id"])
            return self.db.fetchone("SELECT * FROM sales_pos_orders WHERE tenant_id = ? AND id = ?", (tenant_id, pid))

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
