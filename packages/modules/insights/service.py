from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import money_float, to_decimal
from packages.modules.books.ledger import span
from packages.modules.insights import areas, company, jobs
from packages.modules.insights.explain import ExplainMixin
from packages.modules.insights.facts import PARTS, PRODUCTS, Facts
from packages.modules.insights.periods import ZERO, compared_with, months_in


class InsightsService(ExplainMixin):
    """Why the business makes or loses money, and what to do about it. Read only: it never changes the books."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]

    @staticmethod
    def _dates(start: str, end: str) -> Tuple[dt.date, dt.date, dt.date]:
        first, last = (dt.date.fromisoformat(d) for d in span(start, end))
        today = dt.date.today()
        if first > today:
            raise ValueError("This period has not begun yet")
        return first, min(last, today), today

    def _facts(self, tid: str, cid: str, first: dt.date, last: dt.date) -> Facts:
        return Facts(self.db, tid, cid, first.isoformat(), last.isoformat())

    def unpaid(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Invoices customers have not fully paid, as they stand now."""
        rows = self.db.fetchall(
            "SELECT customer_id, customer_name, due_date, grand_total, paid_amount FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? "
            "AND status IN ('open', 'partial', 'overdue') AND invoice_type NOT IN ('credit_note', 'proforma')", (tid, cid))
        return [{**r, "balance": to_decimal(r["grand_total"]) - to_decimal(r["paid_amount"])} for r in rows]

    def review(self, tid: str, cid: str, start: str, end: str, compare: str = "before") -> Dict[str, Any]:
        first, last, today = self._dates(start, end)
        a, b = compared_with(first, last, compare or "before")
        new, earlier = self._facts(tid, cid, first, last), self._facts(tid, cid, a, b)
        # Books that began part way through the earlier period would make any change look huge.
        old: Optional[Facts] = earlier if earlier.revenue > 0 and earlier.revenue * 10 >= new.revenue else None
        months = months_in(first, last)
        before = company.period_words(a, b)
        missing = company.missing_costs(self.db, tid, cid, last, today)
        not_entered = sum((to_decimal(m["usual"]) for m in missing), ZERO)
        even = company.break_even(new, months, not_entered)
        todo = company.actions(old, new, months)
        unpaid = self.unpaid(tid, cid)
        key = (tid, cid)
        return {
            "start": first.isoformat(), "end": last.isoformat(), "words": company.period_words(first, last), "months": round(float(months), 2),
            "compared": {"start": a.isoformat(), "end": b.isoformat(), "words": before, "net": money_float(old.net), "sales": money_float(old.revenue)} if old else None,
            "no_comparison": "" if old else f"The books have {'very few' if earlier.revenue > 0 else 'no'} sales for {before}, so there is no fair comparison.",
            "sales": money_float(new.revenue), "net": money_float(new.net), "likely_net": money_float(new.net - not_entered) if missing else None, "earned": money_float(new.earned), "running": money_float(new.running_total),
            "headline": company.headline(old, new, before), "reason": company.reason(new, even),
            "parts": [{"key": k, "name": name, "sales": money_float(new.parts[k][0]), "cost": money_float(new.parts[k][1]), "earned": money_float(new.part(k))} for k, name in [(PRODUCTS, "Products"), *PARTS.items()] if k in new.parts],
            "costs": [{**r, "amount": money_float(r["amount"])} for r in sorted(new.running.values(), key=lambda r: -r["amount"])],
            "bridge": company.bridge(old, new) if old else [], "break_even": even, "cautions": company.cautions(new, missing, today),
            "actions": todo, "growth": company.growth(old, new, months), "risks": company.risks(new, months, not_entered),
            "plan": company.plan(new, months, todo) if new.net < 0 else None,
            "trend": company.trend(self.db, tid, cid, last),
            "areas": {
                "products": areas.products(old, new, months), "customers": areas.customers(old, new, months, unpaid, today.isoformat()),
                "cash": areas.cash(self.services["books"], key, new, unpaid, today.isoformat()), "stock": areas.stock(self.db, key, today), "buying": areas.buying(self.db, key, old, new),
                "orders": jobs.orders(self.db, key, today), **self._other_work(key, old, new),
            },
        }

    def _other_work(self, key: Any, old: Optional[Facts], new: Facts) -> Dict[str, Any]:
        """Parts of the business not every company has. Those without records are left out."""
        s = self.services
        found = {
            "production": jobs.production(s["manufacturing"], self.db, key, new) if s.get("manufacturing") else None,
            "projects": jobs.projects(s["projects"], key) if s.get("projects") else None,
            "transport": jobs.transport(s["fleet"], key, old, new) if s.get("fleet") else None,
        }
        return {name: area for name, area in found.items() if area}

    def what_if(self, tid: str, cid: str, start: str, end: str, changes: Dict[str, Any]) -> Dict[str, Any]:
        first, last, _ = self._dates(start, end)
        months: Decimal = months_in(first, last)
        return company.what_if(self._facts(tid, cid, first, last), months, changes)
