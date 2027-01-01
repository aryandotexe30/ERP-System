"""Works out what an order needs and when it can be ready.

1. Netting. Level by level down the recipes: what is needed, less stock nobody else is waiting for, less goods on the
   way, gives what to make or buy. Lot rules round it up.
2. Finite-capacity scheduling. Each work order starts when its materials are there, and its steps follow each other
   through the free minutes that each work centre really has. Work already on the shop floor comes first.

Nothing here reads a database or uses AI. The same facts always give the same plan.
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_CEILING, Decimal
from itertools import permutations
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

ZERO = Decimal("0")
HORIZON_DAYS = 365
MAX_SEQUENCED = 5  # up to this many end products, every sequence is tried


class Moment(NamedTuple):
    """A day, and how much of its working time has gone (0 to 1)."""
    day: str
    part: Decimal = ZERO


class CannotPlan(Exception):
    """There is no honest date. The message says why and what to do."""


class Step(NamedTuple):
    name: str
    centre: Optional[str]  # None for work done outside
    setup: Decimal
    run: Decimal
    checked: bool = False


class Item(NamedTuple):
    id: str
    name: str
    uom: str
    source: str                      # make | buy | subcontract
    lead_days: int
    on_hand: Decimal = ZERO
    free: Optional[Decimal] = None   # not set aside, when that is known separately
    demand: Tuple[Tuple[str, Decimal, str], ...] = ()  # what others are waiting for: day, quantity, who
    supply: Tuple[Tuple[str, Decimal, str], ...] = ()  # what is on the way
    steps: Tuple[Step, ...] = ()
    lot: Callable[[Decimal], Decimal] = lambda short: short


class Facts(NamedTuple):
    today: str
    items: Dict[str, Item]
    needs: Callable[[str, Decimal], List[Tuple[str, Decimal]]]  # materials for a quantity
    minutes: Callable[[str, str], Decimal]                      # free minutes of a centre on a day
    centres: Dict[str, str] = {}
    is_working: Callable[[str], bool] = lambda day: True


def after(day: str, days: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()


def next_working(facts: Facts, day: str) -> str:
    for n in range(HORIZON_DAYS):
        if facts.is_working(after(day, n)):
            return after(day, n)
    raise CannotPlan("The calendar has no working day in the next year. Check your holidays")


# ── What is free ──────────────────────────────────────────────────────────
def free_from(item: Item, today: str) -> List[Tuple[str, Decimal]]:
    """How much can be promised from each day on without taking it from someone who is already waiting.

    For a day, that is the lowest projected stock from then on.
    """
    days = sorted({today, *(max(d, today) for d, _, _ in item.demand), *(max(d, today) for d, _, _ in item.supply)})
    level, levels = item.on_hand, []
    for day in days:
        level += sum((q for d, q, _ in item.supply if max(d, today) == day), ZERO) - sum((q for d, q, _ in item.demand if max(d, today) == day), ZERO)
        levels.append(level)
    lowest, out = levels[-1], []
    for day, value in zip(reversed(days), reversed(levels)):
        lowest = min(lowest, value)
        out.append((day, max(lowest, ZERO)))
    out.reverse()
    if item.free is not None:
        out[0] = (today, min(out[0][1], max(item.free, ZERO)))
    return out


def net(facts: Facts, wanted: Dict[str, Decimal]) -> Dict[str, Dict[str, Any]]:
    """What each item needs, takes from stock and goods on the way, and still has to be made or bought."""
    levels = _levels(facts, wanted)
    gross = dict(wanted)
    out: Dict[str, Dict[str, Any]] = {}
    for item_id in sorted(levels, key=lambda i: (levels[i], facts.items[i].name)):
        item, need = facts.items[item_id], gross.get(item_id, ZERO)
        if need <= 0:
            continue
        promised = free_from(item, facts.today)
        stock = min(need, promised[0][1])
        left, taken, coming = need - stock, stock, []
        last = after(facts.today, item.lead_days)  # later than this, a fresh order would be as quick
        for day, free in promised[1:]:
            take = min(left, free - taken)
            if day <= last and take > 0:
                coming.append((day, take))
                taken += take
                left -= take
        order = item.lot(left) if left > 0 else ZERO
        out[item_id] = {"item": item, "level": levels[item_id], "need": need, "stock": stock, "coming": coming, "short": left, "order": order, "free": promised[0][1]}
        if order > 0 and item.source != "buy":
            materials = facts.needs(item_id, order)
            if not materials:
                raise CannotPlan(f"{item.name} has no materials in its recipe. Add them under Manufacturing")
            for child, qty in materials:
                gross[child] = gross.get(child, ZERO) + qty
    return out


def _levels(facts: Facts, wanted: Dict[str, Decimal]) -> Dict[str, int]:
    """The deepest place each item has under what is wanted, so that its whole need is known before it is netted."""
    levels: Dict[str, int] = {}

    def visit(item_id: str, level: int) -> None:
        if level > 40:
            raise CannotPlan(f"The recipe of {facts.items[item_id].name} contains itself")
        if levels.get(item_id, -1) >= level:
            return
        levels[item_id] = level
        if facts.items[item_id].source != "buy":
            for child, _ in facts.needs(item_id, Decimal("1")):
                visit(child, level + 1)

    for item_id in wanted:
        visit(item_id, 0)
    return levels


# ── When it can be ready ──────────────────────────────────────────────────
class _Floor:
    """What every work centre does with its free minutes, as spans of each day that are already taken."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts
        self.taken: Dict[Tuple[str, str], List[Tuple[Decimal, Decimal]]] = {}

    def place(self, step: Step, minutes: Decimal, start: Moment) -> Tuple[Moment, Moment, List[Tuple[str, Decimal]]]:
        """Fill the first gaps after `start`. A step may stop at the end of a day, or for a job placed before it, and go on."""
        assert step.centre
        day, part, left, began = start.day, start.part, minutes, None
        used: Dict[str, Decimal] = {}
        for _ in range(HORIZON_DAYS):
            size = self.facts.minutes(step.centre, day)
            if size > 0:
                spans = self.taken.setdefault((step.centre, day), [])
                at = part * size
                for a, b in [*sorted(spans), (size, size)]:
                    if a > at or (left <= 0 and a >= at):
                        use = min(a - at, left)
                        began = began or Moment(day, at / size)
                        if use > 0:
                            spans.append((at, at + use))
                            used[day] = used.get(day, ZERO) + use
                        left -= use
                        if left <= 0:
                            return began, Moment(day, (at + use) / size), list(used.items())
                    at = max(at, b)
            day, part = after(day, 1), ZERO
        raise CannotPlan(f"{self.facts.centres.get(step.centre, 'A work centre')} has no free time for {step.name.lower()} in the next year. "
                         "Check its shifts under Manufacturing, and who can run it under People")


def schedule(facts: Facts, netted: Dict[str, Dict[str, Any]], sequence: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Place work orders one after the other. `sequence` gives the order of the end products; parts go before them."""
    floor = _Floor(facts)
    tomorrow = Moment(next_working(facts, after(facts.today, 1)))
    out: Dict[str, Dict[str, Any]] = {}
    rank = {item_id: n for n, item_id in enumerate(sequence)}
    for item_id in sorted(netted, key=lambda i: (-netted[i]["level"], rank.get(i, -1), netted[i]["item"].name)):
        row = netted[item_id]
        item: Item = row["item"]
        ready = Moment(facts.today)
        if row["coming"]:
            ready = Moment(after(row["coming"][-1][0], 1))
        plan: Dict[str, Any] = {"ready": ready, "start": None, "steps": [], "waits_for": None, "arrives": None}
        if row["order"] > 0 and item.source == "buy":
            plan["arrives"] = after(facts.today, item.lead_days)
            plan["ready"] = max(ready, Moment(after(plan["arrives"], 1)))
        elif row["order"] > 0:
            start = tomorrow
            for child, _ in facts.needs(item_id, row["order"]):
                if out[child]["ready"] > start:
                    start, plan["waits_for"] = out[child]["ready"], child
            start = Moment(next_working(facts, start.day), start.part if facts.is_working(start.day) else ZERO)
            finish = Moment(after(start.day, item.lead_days))
            if item.source == "make" and any(s.centre for s in item.steps):
                finish = start
                first = None
                for step in item.steps:
                    if not step.centre:
                        finish = Moment(after(finish.day, item.lead_days))
                        plan["steps"].append({"step": step, "minutes": None, "start": finish.day, "end": finish.day})
                        continue
                    minutes = step.setup + step.run * row["order"]
                    began, finish, days = floor.place(step, minutes, finish)
                    first = first or began
                    plan["steps"].append({"step": step, "minutes": minutes, "start": began.day, "end": finish.day, "days": days})
                start = first or start
            else:
                plan["by_lead_time"] = True
            plan["start"], plan["finish"] = start, finish
            plan["ready"] = max(ready, finish)
        out[item_id] = plan
    return out


def plan(facts: Facts, wanted: Dict[str, Decimal]) -> Dict[str, Any]:
    """Net the order, then keep the sequence of end products that finishes first."""
    for item_id in wanted:
        if item_id not in facts.items:
            raise CannotPlan("An item on the order is missing from the catalogue")
    netted = net(facts, wanted)
    ends = sorted((i for i in wanted if netted[i]["order"] > 0 and facts.items[i].source == "make"), key=lambda i: facts.items[i].name)
    tries = permutations(ends) if len(ends) <= MAX_SEQUENCED else [tuple(ends)]
    best: Optional[Dict[str, Dict[str, Any]]] = None
    for sequence in tries:
        found = schedule(facts, netted, sequence)
        if best is None or _finish(found, wanted) < _finish(best, wanted):
            best = found
    assert best is not None
    return {"net": netted, "times": best, "ready": max(best[i]["ready"] for i in wanted), "ready_by_item": {i: best[i]["ready"] for i in wanted}}


def _finish(times: Dict[str, Dict[str, Any]], wanted: Dict[str, Decimal]) -> Tuple[Moment, List[Moment]]:
    ready = sorted((times[i]["ready"] for i in wanted), reverse=True)
    return ready[0], ready


def held_up_by(result: Dict[str, Any]) -> List[str]:
    """The chain that sets the date: the item that is ready last, what it waited for, and so on."""
    times = result["times"]
    chain = [max(result["ready_by_item"], key=lambda i: result["ready_by_item"][i])]
    while times[chain[-1]]["waits_for"]:
        chain.append(times[chain[-1]]["waits_for"])
    return chain


# ── Free minutes from shifts and work already planned ─────────────────────
def free_minutes(per_day: Callable[[str], Decimal], weekly_load: Sequence[Tuple[str, Decimal]], today: str) -> Callable[[str], Decimal]:
    """Take the load of each week off its days in equal proportion. What does not fit moves to the next week."""
    share: Dict[str, Decimal] = {}
    carried = ZERO
    for week, load in weekly_load:
        size = sum((per_day(after(week, n)) for n in range(7) if after(week, n) >= today), ZERO)
        todo = load + carried
        carried = max(ZERO, todo - size)
        share[week] = max(ZERO, 1 - todo / size) if size > 0 else ZERO

    def free(day: str) -> Decimal:
        date = dt.date.fromisoformat(day)
        week = (date - dt.timedelta(days=date.weekday())).isoformat()
        return per_day(day) * share.get(week, Decimal("1"))

    return free


def round_up(value: Decimal) -> int:
    return int(value.to_integral_value(ROUND_CEILING))
