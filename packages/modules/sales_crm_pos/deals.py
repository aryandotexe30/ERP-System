"""From an enquiry to the customer's purchase order: what they need it for, samples and trials, quotes, and the order that closes the deal.

The customer and the product are set up from what was typed for the enquiry, at the first quote or at the purchase order. Nothing is typed twice.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from packages.core.record_updates import required_text, text, update_record
from packages.core.utils import new_id, qty_float, round_money, to_decimal, today_iso, utc_now_iso

DEAL_STAGES = ("prospecting", "qualification", "proposal", "negotiation", "won", "lost")
CLOSED = ("won", "lost")
KINDS = ("sample", "data_sheet", "trial")
RESULTS = ("waiting", "passed", "failed")


def _amount(label: str) -> Any:
    def clean(value: Any) -> str:
        try:
            number = to_decimal(value or 0)
        except (ValueError, ArithmeticError):
            raise ValueError(f"{label} must be a number") from None
        if not 0 <= number <= 10 ** 12:  # also refuses NaN
            raise ValueError(f"{label} can't be below zero")
        return f"{number:f}"
    return clean


def _one_of(label: str, allowed: Any) -> Any:
    def clean(value: Any) -> str:
        if value not in allowed:
            raise ValueError(f"Unknown {label} '{value}'. Use one of: {', '.join(allowed)}")
        return str(value)
    return clean


class DealsMixin:
    db: Any
    audit: Any
    inventory: Any
    services: Dict[str, Any]

    # ── The enquiry ────────────────────────────────────────────────────────
    def create_deal(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Who asked, and for what. A customer you already have is chosen, anyone else is typed. `lead_id` is a lead that exists already and becomes this deal."""
        qty, price = to_decimal(_amount("The quantity")(data.get("qty"))), to_decimal(_amount("The price")(data.get("target_price")))
        with self.db.transaction(tid):
            customer = self._own("sales_customers", "Customer", tid, cid, data["customer_id"]) if data.get("customer_id") else None
            item = self._own("inv_items", "Item", tid, cid, data["item_id"]) if data.get("item_id") else None
            who = customer["name"] if customer else required_text("Who asked")(data.get("company_name") or data.get("name"))
            product = item["name"] if item else text(data.get("product_name"))
            if not product and not text(data.get("application")):
                raise ValueError("Say what they need: a product, or what it is for")
            value = to_decimal(data.get("value") or 0) or qty * (price or to_decimal(item["selling_price"] if item else 0))
            lead = self._own("sales_leads", "Lead", tid, cid, data["lead_id"]) if data.get("lead_id") else None
            if lead:
                if lead["status"] in ("converted", "lost"):
                    raise ValueError("This lead is a deal already, or closed")
            elif not customer:
                lead = self.create_lead(tid, cid, text(data.get("name")) or who, who, text(data.get("email")), text(data.get("phone")), data.get("source") or "manual", float(value))  # type: ignore[attr-defined]
            if lead:
                self.db.execute("UPDATE sales_leads SET status = 'converted' WHERE tenant_id = ? AND id = ?", (tid, lead["id"]))
            oid = new_id("opp")
            self.db.execute(
                "INSERT INTO sales_opportunities (id, tenant_id, company_id, lead_id, customer_id, title, stage, value, probability_pct, owner_id, created_at) VALUES (?, ?, ?, ?, ?, ?, 'prospecting', ?, 25, ?, ?)",
                (oid, tid, cid, lead["id"] if lead else None, customer["id"] if customer else None, who, str(round_money(value)), actor, utc_now_iso()))
            self.audit.log(tid, actor, "sales.deal_created", "sales_opportunities", oid, new_values={"title": who})
            self.update_opportunity(tid, cid, oid, {k: data[k] for k in ("application", "item_id", "product_name", "qty", "uom", "target_price", "needed_by") if data.get(k) not in (None, "")}, actor)
        return self.get_deal(tid, cid, oid)

    def update_opportunity(self, tenant_id: str, company_id: str, opportunity_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        def chance(value: Any) -> int:
            pct = int(value)
            if not 0 <= pct <= 100:
                raise ValueError("Chance of winning should be between 0 and 100")
            return pct

        def item(value: Any) -> Optional[str]:
            return str(self._own("inv_items", "Item", tenant_id, company_id, value)["id"]) if value else None

        changes = dict(changes)
        stage = changes.get("stage")
        if stage in CLOSED and "probability_pct" not in changes:
            changes["probability_pct"] = 100 if stage == "won" else 0
        if stage == "lost" and not text(changes.get("lost_reason")):
            raise ValueError("Say why it was lost, so that you can see what costs you orders")
        fields = {"title": required_text("Title"), "stage": _one_of("stage", DEAL_STAGES), "probability_pct": chance, "value": lambda v: str(round_money(v)), "expected_close_date": lambda v: text(v) or None,
                  "application": text, "item_id": item, "product_name": text, "qty": _amount("The quantity"), "uom": text, "target_price": _amount("The price"), "needed_by": text, "lost_reason": text}
        with self.db.transaction(tenant_id):
            row: Dict[str, Any] = update_record(self.db, self.audit, "sales_opportunities", "Deal", tenant_id, company_id, opportunity_id, changes, fields, actor_id)
            if stage:
                self.db.execute("UPDATE sales_opportunities SET closed_at = ? WHERE tenant_id = ? AND id = ?", (utc_now_iso() if stage in CLOSED else "", tenant_id, opportunity_id))
                if stage not in CLOSED:  # opened again: it has no order any more
                    self.db.execute("UPDATE sales_opportunities SET order_id = NULL WHERE tenant_id = ? AND id = ?", (tenant_id, opportunity_id))
        return row

    def _own(self, table: str, label: str, tid: str, cid: str, row_id: Any) -> Dict[str, Any]:
        row: Optional[Dict[str, Any]] = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, str(row_id or "")))
        if not row:
            raise KeyError(f"{label} not found")
        return row

    def _open_deal(self, tid: str, cid: str, deal_id: str) -> Dict[str, Any]:
        self.db.lock_row("sales_opportunities", tid, deal_id)
        deal = self._own("sales_opportunities", "Deal", tid, cid, deal_id)
        if deal["stage"] in CLOSED:
            raise ValueError("This deal is closed. Move it back to an open stage first")
        return deal

    def get_deal(self, tid: str, cid: str, deal_id: str) -> Dict[str, Any]:
        deal = self._own("sales_opportunities", "Deal", tid, cid, deal_id)
        lead = self.db.fetchone("SELECT name, company_name, phone, email, source FROM sales_leads WHERE tenant_id = ? AND id = ?", (tid, deal["lead_id"])) if deal["lead_id"] else None
        customer = self.db.fetchone("SELECT id, name, phone, email, state_code, gstin FROM sales_customers WHERE tenant_id = ? AND id = ?", (tid, deal["customer_id"])) if deal["customer_id"] else None
        item = self.db.fetchone("SELECT id, sku, name, uom, selling_price, standard_cost, tax_rate FROM inv_items WHERE tenant_id = ? AND id = ?", (tid, deal["item_id"])) if deal["item_id"] else None
        order = self.db.fetchone("SELECT id, order_no, customer_po_no, grand_total, status FROM sales_orders WHERE tenant_id = ? AND id = ?", (tid, deal["order_id"])) if deal["order_id"] else None
        quotes = [self._with_lines(tid, q) for q in self.db.fetchall("SELECT * FROM sales_quotations WHERE tenant_id = ? AND opportunity_id = ? ORDER BY created_at DESC, quote_no DESC", (tid, deal_id))]  # type: ignore[attr-defined]
        trials = self.db.fetchall("SELECT * FROM sales_deal_trials WHERE tenant_id = ? AND opportunity_id = ? ORDER BY sent_on DESC, created_at DESC", (tid, deal_id))
        return {**deal, "lead": lead, "customer": customer, "item": item, "order": order, "quotes": quotes, "trials": trials}

    # ── Samples, data sheets and trials ────────────────────────────────────
    def save_trial(self, tid: str, cid: str, deal_id: str, data: Dict[str, Any], actor: str, trial_id: str = "") -> Dict[str, Any]:
        """Write down what was sent, or how it went. The first one moves the deal to samples and trial."""
        with self.db.transaction(tid):
            deal = self._open_deal(tid, cid, deal_id)
            if trial_id:
                old = self.db.fetchone("SELECT * FROM sales_deal_trials WHERE tenant_id = ? AND opportunity_id = ? AND id = ?", (tid, deal_id, trial_id))
                if not old:
                    raise KeyError("Trial not found")
                result = _one_of("result", RESULTS)(data.get("result"))
                self.db.execute("UPDATE sales_deal_trials SET result = ?, remarks = ?, result_on = ? WHERE tenant_id = ? AND id = ?", (result, text(data.get("remarks")), "" if result == "waiting" else text(data.get("result_on")) or today_iso(), tid, trial_id))
            else:
                trial_id = new_id("trl")
                self.db.execute("INSERT INTO sales_deal_trials (id, tenant_id, company_id, opportunity_id, kind, description, qty, sent_on, follow_up_on, result, remarks, result_on, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', '', '', ?, ?)",
                                (trial_id, tid, cid, deal_id, _one_of("kind", KINDS)(data.get("kind")), required_text("What was sent")(data.get("description")), text(data.get("qty")), text(data.get("sent_on")) or today_iso(), text(data.get("follow_up_on")), actor, utc_now_iso()))
                if deal["stage"] in ("prospecting", "qualification"):
                    self.update_opportunity(tid, cid, deal_id, {"stage": "proposal"}, actor)
            self.audit.log(tid, actor, "sales.trial_saved", "sales_opportunities", deal_id, new_values={"trial": trial_id, "result": data.get("result", "waiting")})
        return self.get_deal(tid, cid, deal_id)

    # ── Can we make it, by when, and at what cost? ─────────────────────────
    def deal_promise(self, tid: str, cid: str, deal_id: str) -> Dict[str, Any]:
        deal = self._own("sales_opportunities", "Deal", tid, cid, deal_id)
        qty = to_decimal(deal["qty"] or 0)
        if not deal["item_id"] or qty <= 0:
            return {"ok": False, "why": "Choose one of your products and a quantity, and the date and cost are worked out here"}
        planner = self.services.get("planning")
        if not planner:
            return {"ok": False, "why": "The date needs the Stock planner module"}
        found: Dict[str, Any] = planner.promise(tid, cid, deal["item_id"], float(qty), deal["needed_by"] or "")
        if not found["ok"]:
            return found
        tier = self.db.fetchone("SELECT price_tier FROM sales_customers WHERE tenant_id = ? AND id = ?", (tid, deal["customer_id"])) if deal["customer_id"] else None
        price = float(deal["target_price"] or 0) or self.resolve_unit_price(tid, cid, deal["item_id"], float(qty), tier["price_tier"] if tier else "standard")  # type: ignore[attr-defined]
        return {**found, "price": price, "margin": price - found["unit_cost"], "margin_pct": (price - found["unit_cost"]) / price * 100 if price else None}

    # ── Setting up the customer and product from the enquiry ───────────────
    def _next_code(self, table: str, column: str, prefix: str, tid: str, cid: str) -> str:
        used = [int(m.group(1)) for r in self.db.fetchall(f"SELECT {column} AS code FROM {table} WHERE tenant_id = ? AND company_id = ?", (tid, cid)) for m in [re.fullmatch(rf"{prefix}-(\d{{1,9}})", r["code"])] if m]
        return f"{prefix}-{max(used, default=0) + 1:03d}"

    def _set_up(self, tid: str, cid: str, deal: Dict[str, Any], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """The deal with a customer and a product. Whatever is missing is made from the enquiry and the few details in `data`."""
        customer_id, item_id = deal["customer_id"], deal["item_id"]
        if not customer_id:
            lead = self.db.fetchone("SELECT * FROM sales_leads WHERE tenant_id = ? AND id = ?", (tid, deal["lead_id"])) or {}
            name = lead.get("company_name") or lead.get("name") or deal["title"]
            same = self.db.fetchone("SELECT id FROM sales_customers WHERE tenant_id = ? AND company_id = ? AND LOWER(name) = LOWER(?)", (tid, cid, name))
            state = text(data.get("state_code"))
            if not same and not re.fullmatch(r"\d{2}", state):
                raise ValueError(f"Choose the state of {name}. It decides which GST is charged")
            customer_id = same["id"] if same else self.create_customer(tid, cid, self._next_code("sales_customers", "code", "CUST", tid, cid), name, lead.get("email") or "", lead.get("phone") or "", text(data.get("gstin")).upper(), state)["id"]  # type: ignore[attr-defined]
        if not item_id:
            auth = self.services.get("auth")
            if actor != "system" and auth and not auth.has_permission(tid, actor, "inventory.write"):
                raise PermissionError(f"{deal['product_name'] or 'This product'} is new, and your role can't add items. Ask someone who can, then choose it on this deal")
            name = required_text("The product")(deal["product_name"])
            price = to_decimal(data.get("unit_price") or deal["target_price"] or 0)
            item_id = self.inventory.create_item(tid, cid, self._next_code("inv_items", "sku", "ITEM", tid, cid), name, uom=deal["uom"] or "PCS", selling_price=float(price), tax_rate=float(18 if data.get("tax_rate") in (None, "") else data["tax_rate"]), hsn_sac=text(data.get("hsn_sac")))["id"]
        if (customer_id, item_id) != (deal["customer_id"], deal["item_id"]):
            self.db.execute("UPDATE sales_opportunities SET customer_id = ?, item_id = ? WHERE tenant_id = ? AND id = ?", (customer_id, item_id, tid, deal["id"]))
            self.audit.log(tid, actor, "sales.deal_set_up", "sales_opportunities", deal["id"], new_values={"customer_id": customer_id, "item_id": item_id})
        return {**deal, "customer_id": customer_id, "item_id": item_id}

    def _line(self, deal: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        qty, price = to_decimal(data.get("qty") or deal["qty"] or 0), to_decimal(data.get("unit_price") or deal["target_price"] or 0)
        if qty <= 0:
            raise ValueError("Enter the quantity")
        if price <= 0:
            raise ValueError("Enter the price")
        return {"item_id": deal["item_id"], "qty": qty_float(qty), "unit_price": qty_float(price)}

    # ── Quote, purchase order, closed ──────────────────────────────────────
    def quote_deal(self, tid: str, cid: str, deal_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """A quote can be made at any stage, because the price is often part of the trial. It doesn't move the deal."""
        with self.db.transaction(tid):
            deal = self._set_up(tid, cid, self._open_deal(tid, cid, deal_id), data, actor)
            quote: Dict[str, Any] = self.create_quotation(tid, cid, deal["customer_id"], [self._line(deal, data)], float(data.get("discount_pct") or 0), actor, data.get("valid_until") or None)  # type: ignore[attr-defined]
            self.db.execute("UPDATE sales_quotations SET opportunity_id = ? WHERE tenant_id = ? AND id = ?", (deal_id, tid, quote["id"]))
            self.db.execute("UPDATE sales_opportunities SET value = ? WHERE tenant_id = ? AND id = ?", (quote["subtotal"], tid, deal_id))
        return {**quote, "opportunity_id": deal_id}

    def receive_deal_po(self, tid: str, cid: str, deal_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """The customer's PO makes the sales order, from a quote or from the deal itself, and closes the deal."""
        terms = {"customer_po_no": required_text("The customer's PO number")(data.get("customer_po_no")), "customer_po_date": text(data.get("customer_po_date")), "deliver_by": text(data.get("deliver_by")) or "", "non_cancellable": bool(data.get("non_cancellable"))}
        with self.db.transaction(tid):
            deal = self._open_deal(tid, cid, deal_id)
            if data.get("quote_id"):
                quote = self._own("sales_quotations", "Quotation", tid, cid, data["quote_id"])
                if quote["opportunity_id"] != deal_id:
                    raise ValueError("That quote belongs to another deal")
                order: Dict[str, Any] = self.convert_quotation(tid, cid, quote["id"], None, False, actor, **terms)  # type: ignore[attr-defined]
            else:
                deal = self._set_up(tid, cid, deal, data, actor)
                order = self.create_sales_order(tid, cid, deal["customer_id"], [self._line(deal, data)], reserve_stock=False, actor_id=actor, deal_id=deal_id, **terms)  # type: ignore[attr-defined]
                self._won(tid, cid, deal_id, order, actor)
        return order

    def _won(self, tid: str, cid: str, deal_id: str, order: Dict[str, Any], actor: str, value: Any = None) -> None:
        deal = self._own("sales_opportunities", "Deal", tid, cid, deal_id)
        if deal["stage"] == "won":
            return
        self.update_opportunity(tid, cid, deal_id, {"stage": "won", "value": order["subtotal"] if value is None else value, "lost_reason": ""}, actor)
        self.db.execute("UPDATE sales_opportunities SET order_id = ?, customer_id = ? WHERE tenant_id = ? AND id = ?", (order["id"], order["customer_id"], tid, deal_id))

    def _close_matching_deal(self, tid: str, cid: str, order: Dict[str, Any], actor: str) -> None:
        """An order with a customer's PO number closes their deal for the same product, wherever it was entered.
        A person decides when there are two such deals, or when the quantity is under half or over double what the deal is for: that is more likely one of their usual orders."""
        if not order["customer_po_no"]:
            return
        ordered: Dict[str, List[Dict[str, Any]]] = {}
        for ln in order["lines"]:
            ordered.setdefault(ln["item_id"], []).append(ln)
        found: List[Dict[str, Any]] = [d for d in self.db.fetchall("SELECT id, item_id, qty FROM sales_opportunities WHERE tenant_id = ? AND company_id = ? AND customer_id = ? AND stage NOT IN ('won', 'lost')", (tid, cid, order["customer_id"])) if d["item_id"] in ordered]
        if len(found) != 1:
            return
        lines, wanted = ordered[found[0]["item_id"]], to_decimal(found[0]["qty"] or 0)
        qty = sum((to_decimal(ln["qty"]) for ln in lines), to_decimal(0))
        if wanted > 0 and wanted <= qty * 2 and qty <= wanted * 2:
            self._won(tid, cid, found[0]["id"], order, actor, sum((to_decimal(ln["qty"]) * to_decimal(ln["unit_price"]) for ln in lines), to_decimal(0)))

    def deal_summary(self, tid: str, cid: str) -> Dict[str, Any]:
        """How many were won, what they were lost for, and which samples are waiting for an answer."""
        closed = self.db.fetchall("SELECT stage, value, lost_reason FROM sales_opportunities WHERE tenant_id = ? AND company_id = ? AND stage IN ('won', 'lost')", (tid, cid))
        reasons: Dict[str, Dict[str, Any]] = {}
        for r in closed:
            if r["stage"] == "lost":
                row = reasons.setdefault((r["lost_reason"] or "Not said").strip().lower(), {"reason": r["lost_reason"] or "Not said", "deals": 0, "value": 0.0})
                row["deals"] += 1
                row["value"] += float(r["value"])
        waiting = self.db.fetchall("SELECT t.*, o.title FROM sales_deal_trials t JOIN sales_opportunities o ON o.tenant_id = t.tenant_id AND o.id = t.opportunity_id WHERE t.tenant_id = ? AND t.company_id = ? AND t.result = 'waiting' AND t.kind <> 'data_sheet' AND o.stage NOT IN ('won', 'lost') ORDER BY t.follow_up_on, t.sent_on", (tid, cid))
        return {"won": sum(1 for r in closed if r["stage"] == "won"), "lost": sum(1 for r in closed if r["stage"] == "lost"), "reasons": sorted(reasons.values(), key=lambda r: -r["value"]), "waiting": waiting}
