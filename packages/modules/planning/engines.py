"""The arithmetic of stock planning: buying habits, forecasts, stock or order, lead time and minimum stock.

Plain functions without a database, a clock or an AI model, so the same figures always give the same answer. Quantities are per
calendar month, oldest first, and only full months count.
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

HORIZON = 12            # months forecast ahead
MIN_MONTHS = 4          # of history before a forecast is given
TEST_MONTHS = 6         # months on which the ways to forecast are compared
SEASON_MONTHS = 24      # of history before a season is believed without a clear second one
BETTER = 0.9            # growth or season must beat a plain average by this much, or the average is used
Z_SERVICE = 1.645       # stock lasts through 95% of lead times
DAYS_IN_MONTH = 365.25 / 12
NEW, REGULAR, SEASONAL, OCCASIONAL, STOPPED = "new", "regular", "seasonal", "occasional", "stopped"


# ── Buying habits ─────────────────────────────────────────────────────────
def habit(months: Sequence[float]) -> str:
    """How a customer buys a product. `months` starts with the first month they bought it."""
    if len(months) < 3:
        return NEW
    if len(months) >= SEASON_MONTHS:
        year, before = ({i for i, q in enumerate(part) if q > 0} for part in (months[-12:], months[-24:-12]))
        if 2 <= len(year) <= 8 and len(year & before) / len(year | before) >= 0.7:
            return SEASONAL
    elif len(months) >= 14 and _second_season(months):
        return SEASONAL
    last = months[-12:]
    if len(last) >= 6 and not any(last[-3:]) and sum(1 for q in last[:-3] if q > 0) / len(last[:-3]) >= 0.75:
        return STOPPED
    return REGULAR if sum(1 for q in last if q > 0) / len(last) >= 0.75 else OCCASIONAL


def _second_season(months: Sequence[float]) -> bool:
    """Before two full years: one unbroken run of 2 to 6 months in the last 12, and every month there are two years of agrees with it."""
    year = [q > 0 for q in months[-12:]]
    runs = sum(1 for i in range(12) if year[i] and not year[i - 1])  # December is followed by January
    return 2 <= sum(year) <= 6 and runs == 1 and all((months[i] > 0) == (months[i + 12] > 0) for i in range(len(months) - 12))


def direction(months: Sequence[float]) -> Dict[str, Any]:
    """Growing or shrinking over the last year, when the change is clearer than the usual ups and downs."""
    last = months[-12:]
    n, mean = len(last), statistics.fmean(last) if last else 0.0
    if n < 6 or mean <= 0:
        return {"way": "unknown", "per_month": 0.0}
    slope, level = _line(last)
    left = sum((q - level - slope * i) ** 2 for i, q in enumerate(last))
    error = math.sqrt(left / (n - 2) / sum((i - (n - 1) / 2) ** 2 for i in range(n)))
    clear = abs(slope) * (n - 1) / mean >= 0.15 and abs(slope) > 2.5 * error
    return {"way": "steady" if not clear else "growing" if slope > 0 else "shrinking", "per_month": slope}


# ── Forecast ──────────────────────────────────────────────────────────────
def _line(values: Sequence[float]) -> Tuple[float, float]:
    middle, mean = (len(values) - 1) / 2, statistics.fmean(values)
    slope = sum((i - middle) * (v - mean) for i, v in enumerate(values)) / sum((i - middle) ** 2 for i in range(len(values)))
    return slope, mean - slope * middle


def _average(count: int) -> Callable[[Sequence[float], int], List[float]]:
    return lambda past, steps: [statistics.fmean(past[-count:])] * steps


def _growth(past: Sequence[float], steps: int) -> List[float]:
    """The straight line of the last year, carried on for three months and then held, because growth rarely lasts at the same pace."""
    values = past[-12:]
    slope, level = _line(values)
    return [max(0.0, level + slope * (len(values) - 1 + min(step, 3))) for step in range(1, steps + 1)]


def _season(past: Sequence[float], steps: int) -> List[float]:
    """Each calendar month's usual share of its year, on the level of the last 12 months."""
    level = statistics.fmean(past[-12:])
    out = []
    for step in range(steps):
        shares = []
        for back in range(1, len(past) // 12 + 1):
            year = past[len(past) - 12 * back:len(past) - 12 * (back - 1)]
            usual = statistics.fmean(year)
            if usual > 0:
                shares.append(year[step % 12] / usual)
        out.append(level * statistics.fmean(shares) if shares else 0.0)
    return out


class Method(NamedTuple):
    name: str
    run: Callable[[Sequence[float], int], List[float]]
    needs: int      # months before the month it predicts
    history: int    # months in all before it is considered
    plain: bool


METHODS = (
    Method("average of the last 6 months", _average(6), 1, 1, True),
    Method("average of the last 3 months", _average(3), 1, 1, True),
    Method("average of the last 12 months", _average(12), 1, 1, True),
    Method("growth over the last year", _growth, 3, 9, False),
    Method("same months of earlier years", _season, 12, SEASON_MONTHS, False),
)


def forecast(months: Sequence[float], horizon: int = HORIZON, seasonal: bool = False) -> Dict[str, Any]:
    """Quantity for each coming month.

    Every method predicts each of the last months from only the months before it, and the smallest squared error wins. `misses` are
    those errors (what happened less what was predicted, oldest first), which the safety stock is built on.
    """
    if len(months) < MIN_MONTHS or not any(months):
        return {"ok": False, "months": len(months), "next": [statistics.fmean(months) if months else 0.0] * horizon, "misses": [], "method": "average so far", "spread": 0.0, "miss": None, "trust": "rough"}
    usable = [m for m in METHODS if (seasonal and m.run is _season and len(months) >= 14) or (len(months) >= m.history and (not seasonal or not m.plain))]
    usable = usable or list(METHODS[:3])
    window = 12 if any(m.run is _season for m in usable) else TEST_MONTHS  # a season has to prove itself over a whole year
    first = max(max(m.needs for m in usable), 3, len(months) - window)
    best: Optional[Tuple[float, Method, List[float]]] = None
    for method in usable:
        misses = [months[i] - method.run(months[:i], 1)[0] for i in range(first, len(months))]
        spread = math.sqrt(statistics.fmean(e * e for e in misses))
        limit = math.inf if best is None else best[0] if method.plain or not best[1].plain else best[0] * BETTER
        if spread < limit - 1e-9 or best is None:
            best = (spread, method, misses)
    assert best is not None
    spread, method, misses = best
    actual = sum(months[first:])
    miss = sum(abs(e) for e in misses) / actual if actual else None
    trust = "rough" if miss is None or len(misses) < 4 or miss > 0.6 else "good" if len(months) >= 9 and miss <= 0.25 else "fair"
    return {"ok": True, "months": len(months), "next": method.run(months, horizon), "misses": misses, "method": method.name, "spread": spread, "miss": miss, "trust": trust}


def together(parts: Sequence[Dict[str, Any]], horizon: int = HORIZON) -> Dict[str, Any]:
    """Add the forecasts of several customers. Their misses are added month by month, so those that cancel out do so here too."""
    out = [sum(p["next"][i] for p in parts) for i in range(horizon)]
    tested = [p["misses"] for p in parts if p["misses"]]
    if not tested:
        return {"next": out, "misses": [], "spread": 0.0, "tested": 0}
    longest = max(len(m) for m in tested)
    sums = [sum(m[len(m) - back] for m in tested if back <= len(m)) for back in range(longest, 0, -1)]
    return {"next": out, "misses": sums, "spread": math.sqrt(statistics.fmean(s * s for s in sums)), "tested": len(sums)}


def times(part: Dict[str, Any], usage: float) -> Dict[str, Any]:
    """What a material needs when its product has this forecast."""
    return {"next": [q * usage for q in part["next"]], "misses": [m * usage for m in part["misses"]]}


def hit_rate(said: Mapping[str, float], bought: Mapping[str, float]) -> Dict[str, Any]:
    """How much of their own forecast a customer really buys, over the months that have both."""
    both = [m for m in said if m in bought and said[m] > 0]
    told = sum(said[m] for m in both)
    return {"ok": len(both) >= 3, "months": len(both), "share": sum(bought[m] for m in both) / told if told else None}


# ── Stock or order ────────────────────────────────────────────────────────
def policy(months: Sequence[float], needed: int = 10) -> Dict[str, Any]:
    """Made to stock when it sells in at least `needed` of 12 months. A younger product needs the same share of its months, and half a year."""
    last = months[-12:]
    sold = sum(1 for q in last if q > 0)
    if len(last) < 6:
        return {"policy": "order", "sold": sold, "of": len(last), "why": f"Too new to stock: {len(last)} full months of sales so far, 6 are needed"}
    least = math.ceil(needed * len(last) / 12)
    stock = sold >= least
    return {"policy": "stock" if stock else "order", "sold": sold, "of": len(last), "why": f"Sold in {sold} of the last {len(last)} months. {least} are needed to keep it in stock"}


def one_off(qty: float, others_per_month: float) -> bool:
    """An order from an occasional customer that everyone else would need more than three months to use up."""
    return others_per_month >= 0 and qty > 3 * others_per_month


# ── Lead time ─────────────────────────────────────────────────────────────
class Stage(NamedTuple):
    name: str
    days: float                 # its own: buying it, or making it once the materials are there
    parts: Tuple[str, ...] = ()  # what it is made from
    stocked: bool = False


def lead_time(stages: Mapping[str, Stage], item: str, use_stock: bool) -> Dict[str, Any]:
    """The longest chain: own days plus the slowest part. With `use_stock`, parts that are kept in stock take no time."""
    def walk(key: str, seen: Tuple[str, ...]) -> Tuple[float, List[str]]:
        if key in seen:
            raise ValueError(f"The recipe of {stages[key].name} contains itself")
        best: Tuple[float, List[str]] = (0.0, [])
        for part in stages[key].parts:
            if use_stock and stages[part].stocked:
                continue
            found = walk(part, (*seen, key))
            if found[0] > best[0]:
                best = found
        return stages[key].days + best[0], [*best[1], key]
    days, chain = walk(item, ())
    return {"days": days, "chain": [{"id": k, "name": stages[k].name, "days": stages[k].days} for k in chain]}


# ── Minimum stock ─────────────────────────────────────────────────────────
def minimum(coming: Sequence[float], spread: float, days: float, varies: float = 0.0, new_share: float = 0.0) -> Dict[str, float]:
    """What to have in the store, and at what level to make or buy more.

    Safety = 1.645 × root(lead months × monthly miss² + (monthly use × lead variation)²). A share of a month is added for customers who
    are not in the forecast yet. More is ordered at: use during the lead time + safety + that share.
    """
    months = days / DAYS_IN_MONTH
    reach = max(1, min(len(coming), math.ceil(months) + 1))
    rate = statistics.fmean(coming[:reach]) if coming else 0.0
    during = rate * months
    safety = Z_SERVICE * math.sqrt(months * spread ** 2 + (rate * varies / DAYS_IN_MONTH) ** 2)
    new = rate * new_share
    return {"per_month": rate, "during": during, "safety": safety, "for_new": new, "minimum": safety + new, "order_at": during + safety + new}


def gap(on_hand: float, arrivals: Sequence[Tuple[float, float]], orders: float, per_month: float, least: float, lead: float) -> float:
    """What is missing because goods on the way come too late, though there is enough of them in all. Zero when nothing is missing.

    Anything ordered today is here after the lead time, so the week after that is looked at. If it falls below the minimum then, the
    largest gap of the month that follows is ordered. Open orders are used up at twice the usual pace at most: a factory can't do more.
    """
    a_day = per_month / DAYS_IN_MONTH

    def missing(day: int) -> float:
        need = max(a_day * day, min(orders, 2 * a_day * day))
        return least + need - on_hand - sum(q for when, q in arrivals if when <= day)
    first = math.ceil(lead)
    if max(missing(d) for d in range(first, first + 8)) <= 1e-6:
        return 0.0
    return max(missing(d) for d in range(first, first + 31))
