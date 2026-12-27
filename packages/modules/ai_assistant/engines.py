"""The arithmetic behind the advice: demand, reorder quantities, late payments and quality.

Plain functions without a database, a clock or an AI model. The same input always gives the same answer. Each returns the
figures it used, so that a screen can show how an answer was worked out, and says when there is too little to go on.
"""
from __future__ import annotations

import math
import statistics
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

MIN_WEEKS = 6           # of history before a forecast is given
MIN_WEEKS_USED = 3      # weeks in which something was used at all
TEST_WEEKS = 12         # weeks on which the ways to forecast are compared
SERVICE_LEVEL = 0.95    # chance that stock lasts until the goods arrive
Z_SERVICE = 1.645       # standard normal value for it
COVER_WEEKS = 4         # how long an order should last after it arrives
MIN_RECEIPTS = 3        # receipts before a supplier's real delivery time replaces the one typed in
MIN_PAID = 3            # paid invoices before a customer's habit is used
MIN_LOTS = 10           # inspections before a rejection rate says anything


# ── Demand ────────────────────────────────────────────────────────────────
def _average(weeks: int) -> Callable[[Sequence[float]], float]:
    return lambda past: statistics.fmean(past[-weeks:])


def _smooth(weight: float) -> Callable[[Sequence[float]], float]:
    def run(past: Sequence[float]) -> float:
        level = statistics.fmean(past[:4])
        for value in past[4:]:
            level += weight * (value - level)
        return level
    return run


METHODS: List[Tuple[str, Callable[[Sequence[float]], float]]] = [
    ("average of the last 8 weeks", _average(8)),
    ("average of the last 4 weeks", _average(4)),
    ("average of the last 26 weeks", _average(26)),
    ("average that gives recent weeks a little more weight", _smooth(0.2)),
    ("average that gives recent weeks much more weight", _smooth(0.4)),
]


def forecast(weeks: Sequence[float]) -> Dict[str, Any]:
    """Use per week from now on. `weeks` is the use in each full week, oldest first.

    Every method predicts each of the last weeks from only the weeks before it. The one with the smallest squared error
    wins, and that error is also the uncertainty that the safety stock is built on.
    """
    used = sum(1 for w in weeks if w > 0)
    if len(weeks) < MIN_WEEKS or used < MIN_WEEKS_USED:
        return {"ok": False, "weeks": len(weeks), "why": f"Only {len(weeks)} full weeks of history, with use in {used}. At least {MIN_WEEKS} weeks and use in {MIN_WEEKS_USED} are needed."}
    tests = range(max(4, len(weeks) - TEST_WEEKS), len(weeks))
    best: Optional[Tuple[float, str, float, float]] = None
    for name, method in METHODS:
        errors = [weeks[i] - method(weeks[:i]) for i in tests]
        spread = math.sqrt(statistics.fmean(e * e for e in errors))
        if best is None or spread < best[0] - 1e-9:
            best = (spread, name, method(weeks), sum(abs(e) for e in errors))
    assert best is not None
    spread, name, rate, missed = best
    actual = sum(weeks[i] for i in tests)
    miss = missed / actual if actual else None
    trust = "rough" if miss is None or len(weeks) < 8 or miss > 0.7 else "good" if len(weeks) >= 12 and miss <= 0.35 else "fair"
    return {"ok": True, "weeks": len(weeks), "per_week": rate, "spread": spread, "method": name, "tested_on": len(tests), "miss": miss, "trust": trust}


# ── Reordering ────────────────────────────────────────────────────────────
def delivery_time(days: Sequence[int], typed_days: int) -> Dict[str, Any]:
    """Days from order to arrival: from real receipts when there are enough, otherwise what was typed on the item."""
    if len(days) >= MIN_RECEIPTS:
        return {"days": statistics.fmean(days), "varies": statistics.stdev(days), "receipts": len(days)}
    return {"days": float(typed_days), "varies": 0.0, "receipts": 0}


def reorder(available: float, on_order: float, demand: Dict[str, Any], delivery: Dict[str, Any], typed_level: float = 0) -> Dict[str, Any]:
    """Whether to buy now and how much.

    Order point = use during delivery + safety stock, where safety stock = 1.645 x root(delivery weeks x weekly error^2 +
    weekly use^2 x delivery variation^2). At or below it, the order brings stock and goods on order up to the order point
    plus four weeks of use. Without enough history, the level typed on the item is used and the order brings stock to twice it.
    """
    position = available + on_order
    if not demand["ok"] or not demand["per_week"]:
        buy = typed_level > 0 and position <= typed_level
        return {"basis": "level" if typed_level > 0 else "none", "buy": buy, "qty": math.ceil(2 * typed_level - position) if buy else 0, "order_point": typed_level, "position": position, "days_left": None, "order_in": None, "late": False}
    rate, weeks = demand["per_week"], delivery["days"] / 7
    during = rate * weeks
    safety = Z_SERVICE * math.sqrt(weeks * demand["spread"] ** 2 + (rate * delivery["varies"] / 7) ** 2)
    point = during + safety
    buy = position <= point
    return {
        "basis": "history", "buy": buy, "qty": math.ceil(round(point + rate * COVER_WEEKS - position, 6)) if buy else 0, "order_point": point, "position": position,
        "during_delivery": during, "safety": safety, "cover": rate * COVER_WEEKS, "days_left": max(0.0, available) / rate * 7,
        "order_in": max(0, math.floor((position - point) / rate * 7)), "late": available < during,
    }


# ── Late payments ─────────────────────────────────────────────────────────
def paying_habit(days_late: Sequence[int]) -> Dict[str, Any]:
    """A customer's usual delay: the middle of the last paid invoices. Below zero means early."""
    if len(days_late) < MIN_PAID:
        return {"ok": False, "invoices": len(days_late)}
    return {"ok": True, "invoices": len(days_late), "usual": round(statistics.median(days_late)), "worst": max(days_late)}


def reminder_tone(days_late: int) -> str:
    return "gentle" if days_late <= 7 else "firm" if days_late <= 30 else "final"


# ── Quality ───────────────────────────────────────────────────────────────
def likely_range(bad: int, total: int) -> Tuple[float, float]:
    """Wilson's 95% range for a share."""
    z = 1.96
    share, denominator = bad / total, 1 + z * z / total
    middle = (share + z * z / (2 * total)) / denominator
    half = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, middle - half), min(1.0, middle + half)


def rejection(bad: int, total: int, bad_before: int, total_before: int) -> Dict[str, Any]:
    """Share of inspected lots with something rejected, and whether it really changed (two shares, 95%)."""
    if total < MIN_LOTS:
        return {"ok": False, "bad": bad, "lots": total, "change": "unknown"}
    low, high = likely_range(bad, total)
    change = "unknown"
    if total_before >= MIN_LOTS:
        pooled = (bad + bad_before) / (total + total_before)
        noise = math.sqrt(pooled * (1 - pooled) * (1 / total + 1 / total_before))
        z = (bad / total - bad_before / total_before) / noise if noise else 0.0
        change = "worse" if z > 1.96 else "better" if z < -1.96 else "same"
    return {"ok": True, "bad": bad, "lots": total, "share": bad / total, "low": low, "high": high, "change": change}
