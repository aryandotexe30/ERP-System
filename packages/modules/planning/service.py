from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import statistics
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set

from packages.core.utils import round_qty, to_decimal, utc_now_iso
from packages.modules.ai_assistant.engines import delivery_time
from packages.modules.manufacturing.planning import add_days, monday
from packages.modules.planning import engines, history
from packages.modules.planning.explain import ExplainMixin
from packages.modules.planning.history import Order, by_month, month_after
from packages.modules.planning.outlook import OutlookMixin
from packages.modules.planning.production import NO_LOSS, ProductionMixin
from packages.modules.planning.simulation import SimulationMixin

DEFAULTS = {"months_needed": 10, "new_customer_pct": 10, "cash_floor": 0}
WEEKS = 13
COUNTER = "Counter sales"


class PlanningService(OutlookMixin, ProductionMixin, ExplainMixin, SimulationMixin):
    """What to keep in stock, how much and why. It proposes levels and changes nothing until a person applies them."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db, self.audit = services["db"], services["audit"]
        self.inventory, self.manufacturing = services["inventory"], services["manufacturing"]

    # ── Settings, choices and what customers say ───────────────────────────
    def settings(self, tid: str, cid: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT values_json FROM plan_settings WHERE tenant_id = ? AND company_id = ?", (tid, cid))
        return {**DEFAULTS, **(json.loads(row["values_json"]) if row else {})}

    def save_settings(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        old = self.settings(tid, cid)
        new = {"months_needed": int(self._number(data.get("months_needed", old["months_needed"]), "Months", 1, 12)),
               "new_customer_pct": self._number(data.get("new_customer_pct", old["new_customer_pct"]), "The share for new customers", 0, 100),
               "cash_floor": self._number(data.get("cash_floor", old["cash_floor"]), "The least cash you want", 0, 1e12)}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM plan_settings WHERE tenant_id = ? AND company_id = ?", (tid, cid))
            self.db.execute("INSERT INTO plan_settings (tenant_id, company_id, values_json, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)", (tid, cid, json.dumps(new), actor, utc_now_iso()))
            self.audit.log(tid, actor, "planning.settings_changed", "company", cid, old_values=old, new_values=new)
        return new

    def set_rule(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """A person's own choice for a product, or for one customer of it. `auto` goes back to the suggestion."""
        policy, item_id, customer_id = str(data.get("policy") or ""), str(data.get("item_id") or ""), str(data.get("customer_id") or "")
        if policy not in ("stock", "order", "auto"):
            raise ValueError("Choose to keep it in stock, to make it to order, or to follow the suggestion")
        self._item(tid, cid, item_id)
        if customer_id:
            self._customer(tid, cid, customer_id)
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM plan_rules WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND customer_id = ?", (tid, cid, item_id, customer_id))
            if policy != "auto":
                self.db.execute("INSERT INTO plan_rules (tenant_id, company_id, item_id, customer_id, policy, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", (tid, cid, item_id, customer_id, policy, actor, utc_now_iso()))
            self.audit.log(tid, actor, "planning.rule_set", "inv_item", item_id, new_values={"policy": policy, "customer_id": customer_id})
        return {"item_id": item_id, "customer_id": customer_id, "policy": policy}

    def save_customer_forecast(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """What a customer says they will buy: one quantity a month, for one or more months. Zero is a figure too, and an empty quantity takes it away."""
        item_id, customer_id = str(data.get("item_id") or ""), str(data.get("customer_id") or "")
        self._item(tid, cid, item_id)
        self._customer(tid, cid, customer_id)
        try:
            first = dt.date.fromisoformat(f"{str(data.get('month') or '')[:7]}-01")
        except ValueError:
            raise ValueError("Choose the first month") from None
        months = int(self._number(data.get("months") or 1, "The number of months", 1, 12))
        qty = None if data.get("qty") in (None, "") else self._number(data["qty"], "The quantity", 0, 1e9)
        with self.db.transaction(tid):
            for n in range(months):
                key = (tid, cid, customer_id, item_id, month_after(f"{first:%Y-%m}", n))
                self.db.execute("DELETE FROM plan_customer_forecasts WHERE tenant_id = ? AND company_id = ? AND customer_id = ? AND item_id = ? AND month = ?", key)
                if qty is not None:
                    self.db.execute("INSERT INTO plan_customer_forecasts (tenant_id, company_id, customer_id, item_id, month, qty, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (*key, str(qty), actor, utc_now_iso()))
            self.audit.log(tid, actor, "planning.customer_forecast_saved", "sales_customer", customer_id, new_values={"item_id": item_id, "month": f"{first:%Y-%m}", "months": months, "qty": qty})
        return {"saved": months}

    @staticmethod
    def _number(value: Any, label: str, low: float, high: float) -> float:
        try:
            result = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number") from None
        if not low <= result <= high:  # also refuses NaN
            raise ValueError(f"{label} must be from {low:g} to {high:g}")
        return result

    def _item(self, tid: str, cid: str, item_id: str) -> Dict[str, Any]:
        item = self.inventory.get_item(tid, item_id)
        if not item or item["company_id"] != cid:
            raise KeyError("Item not found")
        return item

    def _customer(self, tid: str, cid: str, customer_id: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, customer_id))
        if not row:
            raise KeyError("Customer not found")
        return row

    # ── The plan ───────────────────────────────────────────────────────────
    def plan(self, tid: str, cid: str) -> Dict[str, Any]:
        today, settings = dt.date.today(), self.settings(tid, cid)
        orders = history.read_orders(self.db, tid, cid)
        months = history.full_months(orders, today)
        coming = [month_after(f"{today:%Y-%m}", n) for n in range(engines.HORIZON)]
        stock = {i["id"]: i for i in self.inventory.list_items(tid, cid)}
        rules = {(r["item_id"], r["customer_id"]): r["policy"] for r in self.db.fetchall("SELECT item_id, customer_id, policy FROM plan_rules WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        names = {c["id"]: c["name"] for c in self.db.fetchall("SELECT id, name FROM sales_customers WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        said: Dict[Any, Dict[str, float]] = {}
        for r in self.db.fetchall("SELECT customer_id, item_id, month, qty FROM plan_customer_forecasts WHERE tenant_id = ? AND company_id = ?", (tid, cid)):
            said.setdefault((r["item_id"], r["customer_id"]), {})[r["month"]] = float(r["qty"])

        sold: Dict[str, Dict[str, List[Order]]] = {}
        for o in orders:
            if o.item in stock and int(stock[o.item]["is_active"]) and stock[o.item]["item_type"] not in ("service", "bundle", "variant_parent"):
                sold.setdefault(o.item, {}).setdefault(o.customer, []).append(o)
        for item, customer in said:
            if item in stock:
                sold.setdefault(item, {}).setdefault(customer, [])
        products = {item: self._product(item, who, months, coming, settings, rules, names, said) for item, who in sold.items()}

        facts = self.manufacturing.planning_facts(tid, cid, sorted(products), weeks=1)
        losses = self.losses(tid, cid)
        usage, for_orders = self._usage(facts, losses), self._for_orders(facts, losses)
        stocked = {i for i, p in products.items() if p["policy"] == "stock"}
        parts: Dict[str, List[Dict[str, Any]]] = {}
        for item in sorted(stocked):
            for material, qty in usage.get(item, {}).items():
                parts.setdefault(material, []).append({"product": item, "usage": qty, **engines.times(products[item]["demand"], qty)})
        held = stocked | {m for m in parts if rules.get((m, "")) != "order"}

        took, regular = history.delivery_days(self.db, tid, cid)
        full: Dict[str, engines.Stage] = {}
        near: Dict[str, engines.Stage] = {}
        sources: Dict[str, Dict[str, Any]] = {}
        for item, f in facts["items"].items():
            typed = f["lead_time_days"]
            found = delivery_time(took.get(item, []) if f["supply_type"] == "buy" else [], typed)
            children = tuple(m for m, _ in facts["materials"](item, Decimal(1000)))
            full[item] = engines.Stage(f["name"], found["days"], children, item in held)
            sources[item] = {**found, "typed": typed, "deliveries": regular.get(item)}
            # Goods that come on agreed days are only waited for until the next one.
            near[item] = full[item]._replace(days=min(found["days"], regular[item]["every"])) if item in regular else full[item]

        def row(item: str, demand: Dict[str, Any], share: float) -> Dict[str, Any]:
            f, now = facts["items"][item], engines.lead_time(near, item, use_stock=True)
            source = sources[item]
            varies = 0.0 if source["deliveries"] else source["varies"]
            keep = engines.minimum(demand["next"], demand["spread"], now["days"], varies, share)
            waiting, on_way = float(sum(q for _, q, _ in f["demand"])), float(sum(q for _, q, _ in f["supply"]))
            free = float(f["on_hand"]) + on_way - waiting - for_orders[item]
            is_held = item in held
            short = free < keep["order_at"] if is_held else item not in products and free < -1e-6  # a material that is only bought to order, for an order that is there
            missing = keep["order_at"] + keep["per_month"] - free
            if is_held and not short:  # enough in all, but is it enough in time? Agreed deliveries can be spread over months
                arrivals = [(max(0, (dt.date.fromisoformat(day[:10]) - today).days), float(q)) for day, q, _ in f["supply"]]
                missing = engines.gap(float(f["on_hand"]), arrivals, waiting + for_orders[item], keep["per_month"], keep["minimum"], source["days"])
                short = missing > 0
            more = float(f["lot"](round_qty(missing))) if short else 0.0
            return {
                "id": item, "sku": f["sku"], "name": f["name"], "uom": f["uom"], "how": f["supply_type"], "stocked": is_held, "in_store": float(f["on_hand"]), "on_way": on_way, "waiting": waiting, "for_orders": for_orders[item], "free": free, **keep,
                "lead": now, "lead_full": engines.lead_time(full, item, use_stock=False), "supply": source, "more": math.ceil(more - 1e-9) if f["uom"] in ("PCS", "NOS", "ROLL", "BOX") else round(more, 3),
                "state": "order" if not is_held and not short else "none" if not keep["per_month"] and not short else "out" if float(f["on_hand"]) <= 0 else "short" if short else "enough", "next": [round(q, 3) for q in demand["next"]], "spread": demand["spread"], "tested": demand["tested"],
                "now_minimum": float(stock[item]["safety_stock"] or 0), "now_reorder": float(stock[item]["reorder_level"] or 0),
            }

        share = settings["new_customer_pct"] / 100
        out = []
        for item, p in products.items():
            demand = p["demand"] if item in stocked else engines.together([])
            if parts.get(item):  # sold as it is, and also used to make others
                demand = engines.together([demand, *parts[item]])
            sales = p["demand"]["next"] if item in stocked else [0.0] * engines.HORIZON
            out.append({**{k: v for k, v in p.items() if k != "demand"}, "sales_next": [round(q, 3) for q in sales], **row(item, demand, share if item in stocked else 0.0)})
        materials = [{**row(m, engines.together(uses), 0.0), "used_in": [{"name": facts["items"][u["product"]]["name"], "usage": u["usage"], "per_month": statistics.fmean(u["next"][:3])} for u in uses]} for m, uses in parts.items() if m not in products]
        only = {m for i in products if i not in stocked for m in usage.get(i, {})} - set(parts) - set(products)
        materials += [{**row(m, engines.together([]), 0.0), "used_in": []} for m in sorted(only)]
        out.sort(key=lambda r: (not r["stocked"], -r["average"] * float(stock[r["id"]]["selling_price"] or 0), r["name"]))
        materials.sort(key=lambda r: (not r["stocked"], -r["lead"]["days"], r["name"]))
        return {"today": today.isoformat(), "months": months, "coming": coming, "settings": settings, "products": out, "materials": materials}

    def _product(self, item: str, who: Dict[str, List[Order]], months: List[str], coming: List[str], settings: Dict[str, Any], rules: Any, names: Dict[str, str], said: Any) -> Dict[str, Any]:
        everyone = [o for rows in who.values() for o in rows]
        total = by_month(everyone, months)
        found = engines.policy(total, settings["months_needed"])
        chosen = rules.get((item, ""))
        parts: List[Dict[str, Any]] = []
        pool: List[Order] = []
        large: List[Dict[str, Any]] = []
        customers = []
        for customer, rows in who.items():
            series = by_month(rows, months)
            kind = engines.habit(series)
            rule = rules.get((item, customer)) if customer else None
            told, bought = said.get((item, customer), {}), dict(zip(months[-len(series):], series)) if series else {}
            rate = engines.hit_rate({m: q for m, q in told.items() if m in months}, {**{m: 0.0 for m in months}, **bought})
            own = engines.forecast(series, seasonal=kind == engines.SEASONAL)
            counted = kind in (engines.REGULAR, engines.SEASONAL) if rule is None else rule == "stock"
            if counted:
                if rate["ok"]:  # their word, corrected by how much of it they usually buy
                    own = {**own, "next": [told[m] * rate["share"] if m in told else q for m, q in zip(coming, own["next"])]}
                parts.append(own)
            elif rule is None and kind != engines.STOPPED:
                others = [o for c, r in who.items() if c != customer for o in r]
                year = months[-12:]
                usual = sum(by_month(others, year)) / len(year) if year else 0.0
                for o in rows:
                    if engines.one_off(o.qty, usual):
                        if o.left or o.day[:7] in year:
                            large.append({"customer": names.get(customer, COUNTER), "number": o.number, "day": o.day, "qty": o.qty, "left": o.left, "firm": o.firm, "others": usual, "months": o.qty / usual if usual else None})
                    else:
                        pool.append(o)
            customers.append({
                "id": customer, "name": names.get(customer, COUNTER), "kind": kind, "counted": counted, "rule": rule, "average": statistics.fmean(series[-12:]) if series else 0.0, "bought_in": sum(1 for q in series[-12:] if q > 0), "of": len(series[-12:]),
                "last": max((o.day for o in rows), default=""), "direction": engines.direction(series), "next": [round(q, 3) for q in own["next"]] if counted else None, "method": own["method"], "trust": own["trust"], "miss": own["miss"],
                "said": [{"month": m, "qty": q} for m, q in sorted(told.items()) if m >= coming[0]], "said_rate": rate,
            })
        small = by_month(pool, months)
        if small:
            parts.append(engines.forecast(small))
        customers.sort(key=lambda c: (-c["average"], c["name"]))
        policy = chosen or found["policy"]
        why = found["why"] if not chosen else f"Your choice. The figures say: {found['why'][0].lower()}{found['why'][1:]}"
        demand = engines.together(parts)
        year = statistics.fmean(total[-12:]) if total else 0.0
        trust = "rough" if demand["tested"] < 4 or not year or demand["spread"] > 0.6 * year else "good" if demand["tested"] >= 6 and demand["spread"] <= 0.3 * year else "fair"
        return {"policy": policy, "suggested": found["policy"], "chosen": bool(chosen), "why": why, "past": [{"month": m, "qty": q} for m, q in zip(months[len(months) - len(total):], total)], "average": year,
                "direction": engines.direction(total), "customers": customers, "pooled": statistics.fmean(small[-12:]) if small else 0.0, "large": large, "trust": trust, "demand": demand}

    @staticmethod
    def _usage(facts: Dict[str, Any], losses: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
        """For each made item: how much of everything below it one good unit needs, with what is really rejected and wasted. Worked out for 1,000, so that rounding does not show."""
        done: Dict[str, Dict[str, float]] = {}

        def visit(item: str) -> Dict[str, float]:
            if item not in done:
                needs: Dict[str, float] = {}
                real = losses.get(item, NO_LOSS)
                for part, qty in facts["materials"](item, Decimal(1000)):
                    each = float(qty) / 1000 * real["material"] / (1 - real["rate"])
                    needs[part] = needs.get(part, 0.0) + each
                    for below, more in visit(part).items():
                        needs[below] = needs.get(below, 0.0) + each * more
                done[item] = needs
            return done[item]

        for item in facts["items"]:
            visit(item)
        return done

    @staticmethod
    def _for_orders(facts: Dict[str, Any], losses: Dict[str, Dict[str, Any]]) -> Dict[str, float]:
        """How much of each part the open orders for other items still need, after the goods and half-finished goods that are there or on the way."""
        done: Dict[str, float] = {}
        makes: Dict[str, List[str]] = {}
        for item in facts["items"]:
            for part, _ in facts["materials"](item, Decimal(1000)):
                makes.setdefault(part, []).append(item)

        def visit(part: str) -> float:
            if part not in done:
                needs = 0.0
                for item in makes.get(part, []):
                    f, real = facts["items"][item], losses.get(item, NO_LOSS)
                    missing = float(sum(q for _, q, _ in f["demand"])) + visit(item) - float(f["on_hand"]) - float(sum(q for _, q, _ in f["supply"]))
                    if missing > 1e-6:
                        needs += sum(float(q) for p, q in facts["materials"](item, Decimal(1000)) if p == part) / 1000 * real["material"] / (1 - real["rate"]) * missing
                done[part] = needs
            return done[part]

        for item in facts["items"]:
            visit(item)
        return done

    # ── Putting it to use ──────────────────────────────────────────────────
    def apply(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Save the levels on the items and the forecast for the material plan. Weeks a person set by hand are kept."""
        found = self.plan(tid, cid)
        rows = {r["id"]: r for r in [*found["products"], *found["materials"]]}
        wanted: Optional[Set[str]] = set(data["items"]) if isinstance(data.get("items"), list) else None
        if wanted is not None and (not wanted or wanted - set(rows)):
            raise ValueError("Choose items that are in the plan")
        products = {r["id"] for r in found["products"]}
        first, count = monday(found["today"]), {"stock": 0, "order": 0}
        with self.db.transaction(tid):
            for item, r in rows.items():
                if wanted is not None and item not in wanted:
                    continue
                count["stock" if r["stocked"] else "order"] += 1
                keep, level = (round(r["minimum"], 2), round(r["order_at"], 2)) if r["stocked"] else (0.0, 0.0)
                self.manufacturing.set_item_params(tid, cid, {"item_id": item, "safety_stock": keep}, actor)
                self.inventory.update_item(tid, cid, item, {"safety_stock": keep, "reorder_level": level}, actor)
                if item in products:
                    self._forecast_weeks(tid, cid, item, dict(zip(found["coming"], r["sales_next"])), first)
            self.audit.log(tid, actor, "planning.levels_applied", "company", cid, new_values=count)
        return count

    def _forecast_weeks(self, tid: str, cid: str, item: str, by_month_: Dict[str, float], first: str) -> None:
        self.db.execute("DELETE FROM mfg_forecasts WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND week_start >= ? AND source <> 'manual'", (tid, cid, item, first))
        manual = {r["week_start"] for r in self.db.fetchall("SELECT week_start FROM mfg_forecasts WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND source = 'manual'", (tid, cid, item))}
        for n in range(WEEKS):
            week = add_days(first, 7 * n)
            days = [dt.date.fromisoformat(add_days(week, d)) for d in range(7)]
            qty = sum(by_month_.get(f"{d:%Y-%m}", by_month_.get(f"{days[-1]:%Y-%m}", 0.0)) / calendar.monthrange(d.year, d.month)[1] for d in days)
            if qty > 0 and week not in manual:
                self.manufacturing._put_forecast(tid, cid, item, week, round_qty(to_decimal(str(round(qty, 4)))), "planner")
