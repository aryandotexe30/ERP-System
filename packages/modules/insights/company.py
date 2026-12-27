"""Why the company made or lost money, what changed, and what each fix is worth.

Every rule here is plain arithmetic on Facts: the same books always give the same answer, and no AI is involved.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from statistics import median
from typing import Any, Dict, List, Optional, Tuple

from packages.core.utils import money_float, round_money, to_decimal
from packages.modules.insights.facts import PARTS, PRODUCTS, Facts, Tally
from packages.modules.insights.periods import ZERO, is_whole, month_end, month_keys, pct, percent, plural, rs

PRICE_STEP = Decimal("0.02")
SMALL = Decimal("500")  # a month: below this a finding is noise
DEPRECIATION = "6200"


# ── What changed ──────────────────────────────────────────────────────────
def item_change(old: Optional[Tally], new: Optional[Tally]) -> Dict[str, Decimal]:
    """Splits the change in what one item earned. The parts add up to the change exactly.

    volume = (new qty - old qty) x what one unit earned before
    price  = (new price - old price) x new qty
    cost   = the rest, which is (old unit cost - new unit cost) x new qty
    """
    before, after = old.profit if old else ZERO, new.profit if new else ZERO
    change = round_money(after) - round_money(before)
    if old and new and old.qty > 0 and new.qty > 0:
        volume = round_money((new.qty - old.qty) * (old.price - old.unit_cost))
        price = round_money((new.price - old.price) * new.qty)
        return {"volume": volume, "price": price, "cost": change - volume - price}
    if new and new.qty > 0:
        return {"added": change}
    return {"stopped": change}


LABELS = {
    "volume": ("Selling more of the same products", "Selling less of the same products"),
    "price": ("Higher selling prices", "Lower selling prices"),
    "cost": ("Goods cost less per unit", "Goods cost more per unit"),
    "added": ("Products not sold in the earlier period", "Products not sold in the earlier period, at a loss"),
    "stopped": ("Loss-making products no longer sold", "Products sold earlier but not now"),
    "untraced": ("Product sales and costs without an item", "Product sales and costs without an item"),
}


def bridge(old: Facts, new: Facts) -> List[Dict[str, Any]]:
    """From the earlier profit to this one. The rows add up to the difference to the paisa."""
    sums: Dict[str, Decimal] = {}
    details: Dict[str, List[Tuple[str, Decimal]]] = {}
    traced = ZERO
    for item_id in sorted(set(old.items) | set(new.items)):
        a, b = old.items.get(item_id), new.items.get(item_id)
        for key, amount in item_change(a, b).items():
            sums[key] = sums.get(key, ZERO) + amount
            traced += amount
            details.setdefault(key, []).append(((b or a).name, amount))  # type: ignore[union-attr]
    sums["untraced"] = new.part(PRODUCTS) - old.part(PRODUCTS) - traced
    rows = []
    for key, (up, down) in LABELS.items():
        amount = sums.get(key, ZERO)
        if amount:
            top = sorted((d for d in details.get(key, []) if d[1] * amount > 0 and abs(d[1]) >= 1), key=lambda d: -abs(d[1]))[:4]
            rows.append({"key": key, "label": up if amount > 0 else down, "amount": money_float(amount), "top": [{"name": n, "amount": money_float(v)} for n, v in top]})
    for key, name in PARTS.items():
        amount = new.part(key) - old.part(key)
        if amount:
            rows.append({"key": key, "label": f"{name}: {'better' if amount > 0 else 'worse'}", "amount": money_float(amount), "top": []})
    for code in sorted(set(old.running) | set(new.running)):
        was, now = (f.running[code]["amount"] if code in f.running else ZERO for f in (old, new))
        if was != now:
            name = (new.running.get(code) or old.running[code])["name"]
            words = ("more", "less") if was < 0 or now < 0 else ("down", "up")  # an amount below zero lowers the running costs
            rows.append({"key": code, "label": f"{name}: {words[0] if now < was else words[1]}", "amount": money_float(was - now), "top": [], "was": money_float(was), "now": money_float(now)})
    return sorted(rows, key=lambda r: -abs(r["amount"]))


# ── What it takes to break even ───────────────────────────────────────────
def break_even(f: Facts, months: Decimal, not_entered: Decimal = ZERO) -> Dict[str, Any]:
    """Sales that just cover the running costs, with those not entered yet, if each rupee of sales keeps earning what it earns now."""
    running = f.running_total + not_entered
    share = f.earned / f.revenue if f.revenue > 0 else ZERO
    out: Dict[str, Any] = {"earned_per_100": round(float(share * 100), 1), "running_month": money_float(running / months), "not_entered": money_float(not_entered), "sales_month": money_float(f.revenue / months), "needed_month": None, "room": None}
    if share > 0:
        needed = running / share
        out["needed_month"] = money_float(needed / months)
        out["room"] = pct(f.revenue - needed, f.revenue)
    return out


def what_if(f: Facts, months: Decimal, changes: Dict[str, Any]) -> Dict[str, Any]:
    """Monthly profit if prices, quantities, cost of goods and running costs moved by these percentages."""
    rates = {}
    for key in ("price", "volume", "cost", "running"):
        try:
            rates[key] = to_decimal(changes.get(key) or 0) / 100
        except ArithmeticError:
            raise ValueError("Enter each change as a number") from None
        if not rates[key].is_finite() or not -1 <= rates[key] <= 10:
            raise ValueError("Each change must be between -100% and 1000%")
    direct = f.revenue - f.earned
    sales = f.revenue * (1 + rates["price"]) * (1 + rates["volume"])
    costs = direct * (1 + rates["volume"]) * (1 + rates["cost"])
    running = f.running_total * (1 + rates["running"])
    profit = sales - costs - running
    return {k: money_float(v / months) for k, v in (("sales", sales), ("direct", costs), ("running", running), ("profit", profit), ("now", f.net), ("change", profit - f.net))}


# ── Can the figures be trusted ────────────────────────────────────────────
def missing_costs(db: Any, tenant_id: str, company_id: str, end: dt.date, today: dt.date) -> List[Dict[str, Any]]:
    """Costs entered in each of the three months before, but not in the last month of the period."""
    if end != month_end(end) and end < today:
        return []
    keys = month_keys(end, 4)
    rows = db.fetchall(
        "SELECT l.account_code, a.name, l.debit, l.credit, j.entry_date FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id "
        "JOIN fin_accounts a ON a.tenant_id = l.tenant_id AND a.company_id = l.company_id AND a.code = l.account_code "
        "WHERE l.tenant_id = ? AND l.company_id = ? AND j.entry_date >= ? AND j.entry_date <= ? AND a.account_type = 'expense'",
        (tenant_id, company_id, keys[0] + "-01", end.isoformat()),
    )
    sums: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        acc = sums.setdefault(r["account_code"], {"name": r["name"], "months": dict.fromkeys(keys, ZERO)})
        acc["months"][r["entry_date"][:7]] += to_decimal(r["debit"]) - to_decimal(r["credit"])
    out = []
    for code, acc in sorted(sums.items()):
        *earlier, last = acc["months"].values()
        if last == 0 and all(v > 0 for v in earlier):
            out.append({"code": code, "name": acc["name"], "usual": money_float(median(earlier))})
    return out


def cautions(f: Facts, missing: List[Dict[str, Any]], today: dt.date) -> List[Dict[str, Any]]:
    out = []
    end = dt.date.fromisoformat(f.end)
    if missing:
        total = sum((to_decimal(m["usual"]) for m in missing), ZERO)
        names = ", ".join(m["name"] for m in missing)
        when = "yet this month" if end >= today else f"in {end.strftime('%B')}"
        out.append({"key": "missing", "text": f"Not entered {when}, though entered in each of the three months before: {names}. The usual amount is about {rs(total)}, so the real profit is probably nearer {rs(f.net - total)}.", "amount": money_float(total)})
    free = [i for k, i in f.items.items() if k not in f.services and i.sales > 0 and i.cost <= 0]
    if free:
        sold = sum((i.sales for i in free), ZERO)
        out.append({"key": "no_cost", "text": f"{plural(len(free), 'product was', 'products were')} sold with no cost in the stock records ({', '.join(i.name for i in free[:3])}). Their sales of {rs(sold)} count fully as profit, which is too good to be true.", "amount": money_float(sold)})
    if f.revenue > 0 and abs(f.untraced) > f.revenue / 10:
        out.append({"key": "untraced", "text": f"{rs(f.untraced)} of product profit comes from invoices without an item, so it can't be explained by product.", "amount": money_float(f.untraced)})
    if (end - dt.date.fromisoformat(f.start)).days < 27:
        out.append({"key": "short", "text": "This is less than a month. A few large invoices can change the picture.", "amount": 0.0})
    return out


# ── What to do ────────────────────────────────────────────────────────────
def _action(key: str, title: str, monthly: Decimal, how: str, sum_: str, assumes: str, names: Optional[List[str]] = None, exact: bool = False) -> Dict[str, Any]:
    return {"key": key, "title": title, "monthly": money_float(monthly), "how": how, "sum": sum_, "assumes": assumes, "names": names or [], "exact": exact}


def actions(old: Optional[Facts], new: Facts, months: Decimal) -> List[Dict[str, Any]]:
    """Each product is used by one action only, so the effects can be added together."""
    out: List[Dict[str, Any]] = []
    free = {k: i for k, i in new.items.items() if i.qty > 0 and i.cost > 0}

    def take(amounts: Dict[str, Decimal]) -> Tuple[Decimal, List[str]]:
        chosen = sorted(((k, v) for k, v in amounts.items() if v / months >= SMALL / 5), key=lambda kv: -kv[1])
        total = sum((v for _, v in chosen), ZERO)
        if total / months < SMALL:
            return ZERO, []
        return total, [free.pop(k).name for k, _ in chosen]

    total, names = take({k: -i.profit for k, i in free.items() if i.profit < 0})
    if total:
        out.append(_action("below_cost", f"Stop selling {plural(len(names), 'product')} below cost", total / months, "Raise the price to at least what the goods cost, buy or make them cheaper, or stop selling them.",
                           f"They cost {rs(total)} more than they sold for in this period.", "The same quantities, sold at cost.", names, exact=True))
    if old:
        same = {k: item_change(old.items.get(k), i) for k, i in free.items()}
        total, names = take({k: -c.get("price", ZERO) for k, c in same.items() if c.get("price", ZERO) < 0})
        if total:
            out.append(_action("price_fell", f"Bring back the earlier price of {plural(len(names), 'product')}", total / months, "Check who gave the lower price and why. Correct the price list, and ask for approval below it.",
                               f"The fall in average price times the quantity sold now is {rs(total)}.", "Customers buy the same quantity at the earlier price.", names))
        total, names = take({k: -c.get("cost", ZERO) for k, c in same.items() if k in free and c.get("cost", ZERO) < 0})
        if total:
            out.append(_action("cost_rose", f"Win back the higher cost of {plural(len(names), 'product')}", total / months, "Ask suppliers for the earlier rate, get a second quotation, cut wastage, or pass the rise on in your price.",
                               f"The rise in cost per unit times the quantity sold now is {rs(total)}.", "The whole rise is recovered, in a better rate or in your price.", names))
        growth = max(Decimal(1), new.revenue / old.revenue) if old.revenue > 0 else Decimal(1)
        for code, row in new.running.items():
            was = old.running[code]["amount"] if code in old.running else ZERO
            extra = row["amount"] - was * growth
            if code != DEPRECIATION and was > 0 and extra / months >= SMALL and extra > was / 20:
                out.append(_action(f"running_{code}", f"Bring {row['name']} back in line with sales", extra / months, "Go through the entries of this period and mark what was not needed or can be bought cheaper.",
                                   f"{rs(was)} before and {rs(row['amount'])} now. In step with sales it would be {rs(was * growth)}.", "This cost can grow no faster than sales. Leave out a one-time cost."))
    if new.revenue > 0 and new.part(PRODUCTS) > 0:
        usual = new.part(PRODUCTS) / new.parts[PRODUCTS][0]
        thin = {k: i.sales * PRICE_STEP for k, i in free.items() if i.sales > 0 and i.profit / i.sales < usual * Decimal("0.75") and i.sales * PRICE_STEP / months >= SMALL / 5}
        sold = sum((free[k].sales for k in thin), ZERO)
        kept = sum((free[k].profit for k in thin), ZERO)
        total, names = take(thin)
        if total:
            safe = pct(PRICE_STEP, PRICE_STEP + kept / sold)
            out.append(_action("thin", f"Raise the price of {plural(len(names), 'low-margin product')} by 2%", total / months, "Start with products your customers can't easily compare, and with new orders.",
                               f"2% of their sales of {rs(sold)}. You are still better off if you lose less than {percent(safe)} of the quantity.", "Customers buy the same quantity.", names))
    if new.discounts > new.revenue / 100 and new.discounts / months >= SMALL * 2:
        out.append(_action("discounts", "Halve the discounts on invoices", new.discounts / 2 / months, "Set a limit per salesperson and ask for approval above it.", f"Discounts came to {rs(new.discounts)} in this period.", "Customers accept half the discount."))
    over = -new.part("production")
    if over / months >= SMALL:
        out.append(_action("production", "Bring production back to its planned cost", over / months, "Open Manufacturing and look at the work orders that used more material or time than planned.",
                           f"Production cost {rs(over)} more than planned.", "The plans (material lists and times) are right."))
    own = -new.part("transport")
    if own / months >= SMALL:
        out.append(_action("part_transport", "Cover more of what your vehicles cost", own / months, "Charge freight where the customer will pay it, join trips, and see which repairs were one-time.",
                           f"Freight billed {rs(new.parts['transport'][0])}, vehicle costs {rs(new.parts['transport'][1])}.", "Freight covers the whole cost. Trips with your own goods and one-time repairs make that hard, so expect less."))
    for key in ("projects", "service"):
        lost = -new.part(key)
        if lost / months >= SMALL and new.parts[key][0] > 0:
            out.append(_action(f"part_{key}", f"Stop the loss in {PARTS[key].lower()}", lost / months, "Compare what each job was billed with what it cost, and correct the rate for the next one.",
                               f"Billed {rs(new.parts[key][0])}, cost {rs(new.parts[key][1])}.", "Billing covers the direct cost.", exact=True))
    return sorted(out, key=lambda a: -a["monthly"])


def plan(new: Facts, months: Decimal, todo: List[Dict[str, Any]]) -> Dict[str, Any]:
    """For a loss: the fewest actions that cover it, and the extra sales needed for what they don't cover."""
    gap = -new.net / months
    covered, used = ZERO, []
    for a in todo:
        if covered >= gap:
            break
        covered += to_decimal(a["monthly"])
        used.append(a["key"])
    left = max(gap - covered, ZERO)
    share = new.earned / new.revenue if new.revenue > 0 else ZERO
    return {"gap": money_float(gap), "actions": used, "covered": money_float(covered), "left": money_float(left), "extra_sales": money_float(left / share) if share > 0 else None}


def stopped_customers(old: Optional[Facts], new: Facts) -> List[Tally]:
    """Customers who brought a profit in the earlier period and bought nothing in this one."""
    if not old:
        return []
    return sorted((c for k, c in old.customers.items() if k and c.profit > 0 and (k not in new.customers or new.customers[k].sales <= 0)), key=lambda c: -c.profit)


def growth(old: Optional[Facts], new: Facts, months: Decimal) -> List[Dict[str, Any]]:
    """What protects and grows a profit."""
    out = []
    best = max((i for i in new.items.values() if i.sales > 0 and i.cost > 0), key=lambda i: i.profit, default=None)
    if best and best.profit > 0:
        out.append(_action("best_item", f"Sell 10% more of {best.name}", best.profit / 10 / months, "It earns the most. Offer it first to customers who buy other products.",
                           f"It earned {rs(best.profit)} in this period, {percent(pct(best.profit, best.sales))} of its sales.", "The same price, the same cost and no extra running costs."))
    gone = stopped_customers(old, new)
    if gone:
        lost = sum((c.profit for c in gone), ZERO)
        out.append(_action("win_back", f"Win back {plural(len(gone), 'customer')} who stopped buying", lost / months, "Call each one and ask why. A wrong price, a late delivery or an unsettled complaint is often quick to put right.",
                           f"They brought {rs(lost)} in the earlier period and nothing now.", "All of them buy as before.", [c.name for c in gone[:5]]))
    return sorted(out, key=lambda a: -a["monthly"])


def risks(new: Facts, months: Decimal, not_entered: Decimal = ZERO) -> List[str]:
    out = []
    net = new.net - not_entered
    if net > 0 and new.running_total + not_entered > 0 and new.earned > 0:
        out.append(f"Sales can fall by {percent(pct(net, new.earned))} before you start to lose money, if running costs stay the same.")
    good = {k: c for k, c in new.customers.items() if c.profit > 0 and k not in ("", "walkin")}
    if good:
        top = max(good.values(), key=lambda c: c.profit)
        share = pct(top.profit, new.earned)
        if share >= 15:
            left = (net - top.profit) / months
            out.append(f"{top.name} brings {percent(share)} of what you earn before running costs. Without them you would {'make' if left > 0 else 'lose'} {rs(abs(left))} a month.")
    return out


# ── In words ──────────────────────────────────────────────────────────────
def headline(old: Optional[Facts], new: Facts, before: str) -> str:
    if not new.entries:
        return "Nothing was entered in this period."
    if new.net < 0:
        text = f"You lost {rs(-new.net)}."
    elif new.net > 0:
        text = f"You made {rs(new.net)}, which is {percent(pct(new.net, new.revenue))} of sales." if new.revenue > 0 else f"You made {rs(new.net)}."
    else:
        text = "You made neither a profit nor a loss."
    if old:
        diff = new.net - old.net
        if diff:
            text += f" That is {rs(abs(diff))} {'better' if diff > 0 else 'worse'} than {before}."
    return text


def reason(new: Facts, even: Dict[str, Any]) -> str:
    """Why the result is what it is, without looking at an earlier period."""
    if new.revenue <= 0:
        return f"There were no sales to carry running costs of {rs(new.running_total)}." if new.running_total > 0 else ""
    of_100 = f"Of every ₹100 of sales, ₹{even['earned_per_100']:g} is left after the direct costs of what you sold, and running costs take ₹{pct(new.running_total, new.revenue):g}."
    if new.net >= 0:
        return of_100
    if new.earned <= 0:
        return "What you sold cost more than you billed for it, so selling more makes the loss bigger. Prices or direct costs have to change first."
    return f"{of_100} So sales are too small, or running costs too large, by {rs(-new.net)}."


def trend(db: Any, tenant_id: str, company_id: str, end: dt.date) -> List[Dict[str, Any]]:
    keys = month_keys(end, 12)
    rows = db.fetchall(
        "SELECT a.account_type, l.debit, l.credit, j.entry_date FROM fin_journal_lines l JOIN fin_journals j ON j.tenant_id = l.tenant_id AND j.id = l.journal_id "
        "JOIN fin_accounts a ON a.tenant_id = l.tenant_id AND a.company_id = l.company_id AND a.code = l.account_code "
        "WHERE l.tenant_id = ? AND l.company_id = ? AND j.entry_date >= ? AND j.entry_date <= ? AND a.account_type IN ('revenue', 'cogs', 'expense')",
        (tenant_id, company_id, keys[0] + "-01", end.isoformat()),
    )
    sums: Dict[str, List[Decimal]] = {}
    for r in rows:
        row = sums.setdefault(r["entry_date"][:7], [ZERO, ZERO])
        gain = to_decimal(r["credit"]) - to_decimal(r["debit"])
        row[1] += gain
        if r["account_type"] == "revenue":
            row[0] += gain
    first = min(sums, default="")
    return [{"month": k, "sales": money_float(sums.get(k, [ZERO, ZERO])[0]), "profit": money_float(sums.get(k, [ZERO, ZERO])[1])} for k in keys if first and k >= first]


def period_words(start: dt.date, end: dt.date) -> str:
    if is_whole(start, end):
        a, b = start.strftime("%B %Y"), end.strftime("%B %Y")
        return a if a == b else f"{start.strftime('%B') if start.year == end.year else a} to {b}"
    if (start.year, start.month) == (end.year, end.month):
        return f"{start.day} to {end.day} {end.strftime('%B %Y')}"
    return f"{start.day} {start.strftime('%b %Y')} to {end.day} {end.strftime('%b %Y')}"
