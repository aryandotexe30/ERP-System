"""One period read from the posted ledger, split so that its parts add up to the reported profit exactly.

Profit = what products earned + what each other part of the business earned - running costs.
What products earned is then traced to items and customers. Whatever can't be traced is kept as its own line, never dropped.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import to_decimal
from packages.modules.insights.periods import ZERO

PRODUCTS = "products"
PARTS = {"projects": "Projects", "service": "Service and repairs", "transport": "Transport", "production": "Production over or under its planned cost", "other": "Other direct costs"}
BY_PREFIX = (("proj_", "projects"), ("cmms_", "service"), ("fleet_", "transport"), ("mfg_", "production"))
VARIANCE = "5220"
CARRIED = "Wages and machine time carried into goods made"  # these come back as the cost of the goods, once sold
STOCK_SALES = ("delivery", "pos", "rma")


def part_of(ref_type: Optional[str]) -> str:
    return next((part for prefix, part in BY_PREFIX if (ref_type or "").startswith(prefix)), "")


class Tally:
    """Quantity, sales before GST and cost of one item or customer."""

    def __init__(self, name: str, sku: str = "") -> None:
        self.name, self.sku = name, sku
        self.qty = self.sales = self.cost = ZERO

    @property
    def profit(self) -> Decimal:
        return self.sales - self.cost

    @property
    def price(self) -> Decimal:
        return self.sales / self.qty

    @property
    def unit_cost(self) -> Decimal:
        return self.cost / self.qty


class Facts:
    def __init__(self, db: Any, tenant_id: str, company_id: str, start: str, end: str) -> None:
        self.start, self.end = start, end
        self._db, self._key = db, (tenant_id, company_id)
        self.revenue = self.cost_of_goods = self.expenses = ZERO
        self.discounts = ZERO
        self.parts: Dict[str, List[Decimal]] = defaultdict(lambda: [ZERO, ZERO])  # income, cost
        self.running: Dict[str, Dict[str, Any]] = {}
        self.items: Dict[str, Tally] = {}
        self.customers: Dict[str, Tally] = {}
        self._read_ledger()
        self._read_sales()

    def _span(self) -> Tuple[str, str, str, str]:
        return (*self._key, self.start, self.end)

    # ── The ledger ────────────────────────────────────────────────────────
    def _read_ledger(self) -> None:
        rows = self._db.fetchall(
            "SELECT l.account_code, a.name, a.account_type, l.debit, l.credit, j.ref_type, i.ref_type AS invoice_ref, i.id AS invoice_id, b.ref_type AS bill_ref "
            "FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id "
            "JOIN fin_accounts a ON a.tenant_id = l.tenant_id AND a.company_id = l.company_id AND a.code = l.account_code "
            "LEFT JOIN fin_ar_invoices i ON j.ref_type = 'ar_invoice' AND i.tenant_id = j.tenant_id AND i.id = j.ref_id "
            "LEFT JOIN fin_ap_bills b ON j.ref_type = 'ap_bill' AND b.tenant_id = j.tenant_id AND b.id = j.ref_id "
            "WHERE l.tenant_id = ? AND l.company_id = ? AND j.entry_date >= ? AND j.entry_date <= ? AND a.account_type IN ('revenue', 'cogs', 'expense')",
            self._span(),
        )
        self.entries = len(rows)
        for r in rows:
            gain = to_decimal(r["credit"]) - to_decimal(r["debit"])
            kind = r["account_type"]
            part = part_of(r["invoice_ref"] or r["bill_ref"] or r["ref_type"])
            if kind == "revenue":
                self.revenue += gain
                self.parts[part or (PRODUCTS if r["invoice_id"] else "other")][0] += gain
                continue
            if kind == "cogs":
                self.cost_of_goods -= gain
                carried = part == "production" and r["account_code"] != VARIANCE
                part = "" if carried else part or (PRODUCTS if r["ref_type"] in STOCK_SALES else "other")
            else:
                self.expenses -= gain
            if part:
                self.parts[part][1] -= gain
            else:
                row = self.running.setdefault(r["account_code"], {"code": r["account_code"], "name": CARRIED if kind == "cogs" else r["name"], "amount": ZERO})
                row["amount"] -= gain

    @property
    def net(self) -> Decimal:
        return self.revenue - self.cost_of_goods - self.expenses

    @property
    def running_total(self) -> Decimal:
        return sum((r["amount"] for r in self.running.values()), ZERO)

    @property
    def earned(self) -> Decimal:
        """What was left of sales after the costs that belong to them, before running costs."""
        return sum((income - cost for income, cost in self.parts.values()), ZERO)

    def part(self, key: str) -> Decimal:
        income, cost = self.parts[key] if key in self.parts else (ZERO, ZERO)
        return income - cost

    @property
    def untraced(self) -> Decimal:
        """Product income and cost in the books that no item explains, such as a line typed on an invoice without an item."""
        return self.part(PRODUCTS) - sum((i.profit for i in self.items.values()), ZERO)

    # ── Items and customers ───────────────────────────────────────────────
    def _read_sales(self) -> None:
        names = {i["id"]: i for i in self._db.fetchall("SELECT id, name, sku, item_type FROM inv_items WHERE tenant_id = ? AND company_id = ?", self._key)}
        self.services = {k for k, i in names.items() if i["item_type"] == "service"}
        buyers = self._db.fetchall("SELECT id, customer_id, customer_name, ref_type, ref_id FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ?", self._key)
        buyer_of = {i["id"]: (i["customer_id"], i["customer_name"]) for i in buyers}
        by_ref = {(i["ref_type"], i["ref_id"]): i["id"] for i in buyers if i["ref_type"] in ("pos", "rma")}
        for d in self._db.fetchall("SELECT id, invoice_id FROM sales_deliveries WHERE tenant_id = ? AND company_id = ?", self._key):
            by_ref[("delivery", d["id"])] = d["invoice_id"]

        def add(item_id: str, invoice_id: Optional[str], qty: Decimal, sales: Decimal, cost: Decimal) -> None:
            item = names.get(item_id) or {"name": "An item that was removed", "sku": ""}
            customer_id, customer = buyer_of.get(invoice_id or "", ("", "Not invoiced yet"))
            for tally in (self.items.setdefault(item_id, Tally(item["name"], item["sku"])), self.customers.setdefault(customer_id, Tally(customer))):
                tally.qty += qty
                tally.sales += sales
                tally.cost += cost

        for ln in self._db.fetchall(
            "SELECT l.item_id, l.invoice_id, l.qty, l.discount_amount, l.tax_amount, l.line_total, i.invoice_type, i.ref_type FROM fin_ar_invoice_lines l "
            "JOIN fin_ar_invoices i ON i.tenant_id = l.tenant_id AND i.id = l.invoice_id "
            "JOIN fin_journals j ON j.tenant_id = i.tenant_id AND j.id = i.journal_id "
            "JOIN fin_accounts a ON a.tenant_id = i.tenant_id AND a.company_id = i.company_id AND a.code = l.account_code "
            "WHERE i.tenant_id = ? AND i.company_id = ? AND j.entry_date >= ? AND j.entry_date <= ? AND a.account_type = 'revenue' AND l.item_id IS NOT NULL",
            self._span(),
        ):
            if part_of(ln["ref_type"]):
                continue
            sign = -1 if ln["invoice_type"] == "credit_note" else 1
            self.discounts += sign * to_decimal(ln["discount_amount"])
            add(ln["item_id"], ln["invoice_id"], sign * to_decimal(ln["qty"]), sign * (to_decimal(ln["line_total"]) - to_decimal(ln["tax_amount"])), ZERO)
        for e in self._db.fetchall(
            "SELECT s.item_id, s.total_value, s.ref_type, s.ref_id FROM inv_stock_ledger s WHERE s.tenant_id = ? AND s.company_id = ? AND s.ref_type IN ('delivery', 'pos', 'rma') "
            "AND EXISTS (SELECT 1 FROM fin_journals j WHERE j.tenant_id = s.tenant_id AND j.ref_type = s.ref_type AND j.ref_id = s.ref_id AND j.entry_date >= ? AND j.entry_date <= ?)",
            self._span(),
        ):
            add(e["item_id"], by_ref.get((e["ref_type"], e["ref_id"])), ZERO, ZERO, -to_decimal(e["total_value"]))
