"""The arithmetic of risk: how likely something is, and what it would cost.

Plain functions without a database or an AI model. The weeks ahead are played through many times. Each time, late payments, sales and
deliveries are drawn from what really happened before, and the share of plays in which something goes wrong is its chance. The draws
come from a fixed start, so the same figures always give the same answer, and a what-if differs only by the change that was made.
"""
from __future__ import annotations

import math
import random
import statistics
from typing import Any, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

WEEKS = 13
RUNS = 800
OWN = 12            # own past cases that stand on their own
KNOWN = 6           # payments that are needed to know a habit
FORECASTS = 4       # earlier ones that are needed to know how far off they usually are
RARE = 1000         # a change this unlikely to be luck is taken as real
BORROWED = 4        # cases borrowed from everyone else when there are fewer
LOW, HIGH = 0.1, 0.9  # the range that should hold 8 times in 10


# ── Samples ───────────────────────────────────────────────────────────────
def quantile(values: Sequence[float], share: float) -> float:
    """`values` must be sorted."""
    if not values:
        return 0.0
    place = share * (len(values) - 1)
    low = math.floor(place)
    return values[low] + (values[min(low + 1, len(values) - 1)] - values[low]) * (place - low)


def blend(own: Sequence[float], everyone: Sequence[float]) -> List[float]:
    """The last cases of this one. With only a few, four typical cases of everyone are added, so that two good payers don't look certain."""
    last = list(own[-OWN:])
    if len(last) < OWN and everyone:
        rest = sorted(everyone)
        last += [quantile(rest, (i + 0.5) / BORROWED) for i in range(BORROWED)]
    return sorted(last)


def habit(cases: Sequence[Tuple[float, bool]], everyone: Sequence[float]) -> List[float]:
    """How late this customer pays now. `cases`: days after the due date for each invoice, oldest first, and whether it is still open.

    An open invoice tells something before any money comes: it takes at least as long as it has waited. When the latest invoices are all
    so late that this would be luck only once in RARE times, it is a new habit, and the payments before it no longer count.
    It began where the invoices since then stand out the most. By luck alone each of them would add 1 on average.
    """
    most, began = -math.inf, None
    for start in range(max(0, len(cases) - OWN), len(cases)):
        before = [d for d, is_open in cases[:start] if not is_open][-OWN:]
        if len(before) < KNOWN:
            continue
        as_late = lambda days: (sum(1 for d in before if d >= days) + 0.5) / (len(before) + 0.5)  # noqa: E731
        waiting = math.prod(as_late(d) for d, is_open in cases[start:] if is_open)  # that not one of them has been paid yet
        came = [as_late(d) for d, is_open in cases[start:] if not is_open]
        size = -math.log(math.prod(came))
        late = math.exp(-size) * sum(size ** k / math.factorial(k) for k in range(len(came))) if came else 1.0  # Fisher's way of adding up tests
        stands_out = sum(-math.log(as_late(d)) - 1 for d, _ in cases[start:])
        if waiting * late < 1 / RARE and stands_out > most:
            most, began = stands_out, start
    if began is not None:
        return sorted(_closed(cases[began:]))
    paid = [d for d, is_open in cases if not is_open]
    worst = max(paid[-OWN:], default=0.0)
    return blend(_closed([(d, is_open) for d, is_open in cases if not is_open or d > worst]), everyone)


def _closed(cases: Sequence[Tuple[float, bool]]) -> List[float]:
    """An invoice that is still open gets the days it will take in the end, by the same rule as in `draw`."""
    waiting = sum(1 for _, is_open in cases if is_open)
    out, n = [], 0
    for days, is_open in cases:
        out.append(draw([], (n + 0.5) / waiting, days) if is_open else days)
        n += is_open
    return out


def chance_over(values: Sequence[float], limit: float) -> float:
    return sum(1 for v in values if v > limit) / len(values) if values else 0.0


def draw(values: Sequence[float], u: float, over: Optional[float] = None) -> float:
    """One case, chosen by `u` from 0 to 1. `over`: it has already taken longer than this, so only longer cases count."""
    left = values if over is None else [v for v in values if v > over]
    if left:
        return left[min(int(u * len(left)), len(left) - 1)]
    return 0.0 if over is None else over + 15 + 45 * u  # longer than ever before: between two weeks and two months more


# ── Between stock and order ───────────────────────────────────────────────
def switch(months: Sequence[float], needed: int, ahead: int = 3) -> Dict[str, Any]:
    """The chance that a product is made to stock `ahead` months from now, by the rule of `needed` months with sales out of 12.

    The months still to come sell with the share seen in the last year. With two years of history the same calendar month counts as well.
    """
    if len(months) < 12:
        return {"ok": False, "chance": None}
    sold = [q > 0 for q in months]
    usual = (sum(sold[-12:]) + 0.5) / 13
    chances = {sum(sold[len(sold) - 12 + ahead:]): 1.0}
    for step in range(ahead):
        same = [sold[i] for i in range(len(sold) - 12 + step, -1, -12)] if len(sold) >= 24 else []
        p = (sum(same) + usual) / (len(same) + 1)
        after: Dict[int, float] = {}
        for count, share in chances.items():
            after[count + 1] = after.get(count + 1, 0.0) + share * p
            after[count] = after.get(count, 0.0) + share * (1 - p)
        chances = after
    return {"ok": True, "chance": sum(share for count, share in chances.items() if count >= needed)}


def cancel_chance(cancelled: int, orders: int) -> float:
    """Of a large order that isn't firm. Starts from one in four and moves with every large order that was kept or cancelled."""
    return (cancelled + 1) / (orders + 4)


# ── The weeks ahead ───────────────────────────────────────────────────────
class Product(NamedTuple):
    id: str
    weekly: Sequence[float]             # expected sales a week
    spread: float                       # usual miss of a month's forecast, as a share of it
    price: float                        # before GST
    stock: float
    uses: Mapping[str, float]           # bought material for one unit
    minutes: Mapping[str, float]        # work centre: minutes for one unit
    buyers: Sequence[Tuple[str, float]]  # customer and share of the expected sales
    tax: float = 0.18


class Material(NamedTuple):
    id: str
    stock: float
    cost: float                         # before GST
    order_at: float
    month: float                        # what one order brings above that level
    takes: Sequence[float]              # days from order to arrival, past cases
    terms: float                        # days to pay after the bill
    advance: float                      # share paid with the order
    coming: Sequence[Tuple[float, float]]  # days until expected, quantity
    late: Sequence[float]               # days later than promised, past cases
    supplier: str = ""
    tax: float = 0.18


class Buyer(NamedTuple):
    terms: float
    late: Sequence[float]               # days after the due date, past cases


class Owed(NamedTuple):
    buyer: str
    amount: float
    due: float                          # days from today; below zero is overdue


class Sale(NamedTuple):
    """An open order."""
    number: str
    buyer: str
    product: str
    qty: float
    price: float
    due: float
    cancel: float = 0.0
    extra: bool = False                 # comes on top of the expected sales


class World(NamedTuple):
    cash: float
    products: Sequence[Product]
    materials: Sequence[Material]
    buyers: Mapping[str, Buyer]
    owed: Sequence[Owed]
    bills: Sequence[Tuple[float, float]]    # days from today, amount
    orders: Sequence[Sale]
    minutes: Mapping[str, float]            # work centre: minutes a week
    running: float                          # running costs a month
    month_ends: Sequence[int]               # weeks in which they are paid
    tax_weeks: Sequence[Tuple[int, int]]    # week in which GST is paid, and the last week it covers
    down: Mapping[str, int] = {}            # work centre: weeks from today in which it stands still
    tax_owed: float = 0.0                   # GST of the time before today, less the credit
    misses: Sequence[Sequence[float]] = ()  # for each earlier forecast of cash: what really came less what was expected, week by week as far as it is known


def consume(expected: Sequence[float], orders: Sequence[Tuple[int, float]], reach: int = 4) -> List[float]:
    """What is still expected on top of the orders in hand. An order uses up the forecast of its own week first, then of the weeks around it."""
    left = list(expected)
    for week, qty in sorted(orders):
        for step in [0, *(s for d in range(1, reach + 1) for s in (-d, d))]:
            i = week + step
            if qty > 0 and 0 <= i < len(left):
                used = min(left[i], qty)
                left[i] -= used
                qty -= used
    return left


def play(world: World, runs: int = RUNS, weeks: int = WEEKS, seed: int = 7) -> Dict[str, Any]:
    """Play the weeks through `runs` times: sell, make, buy, collect and pay. Returns ranges and chances."""
    cash_paths: List[List[float]] = []
    received: List[float] = []
    parts = {p.id: [] for p in world.products}      # value sent late or not at all, in each run
    first_late: Dict[str, List[int]] = {p.id: [] for p in world.products}
    out_of: Dict[str, List[int]] = {m.id: [] for m in world.materials}
    blocked = {m.id: 0.0 for m in world.materials}  # sales value held up by a material
    busy = {c: 0.0 for c in world.minutes}
    held = {c: 0 for c in world.minutes}
    totals: List[Tuple[float, float]] = []
    week_of = lambda days: max(0, int(days // 7))  # noqa: E731
    by_product: Dict[str, List[Sale]] = {}
    for o in world.orders:
        by_product.setdefault(o.product, []).append(o)
    base = {p.id: consume(p.weekly[:weeks], [(week_of(o.due), o.qty) for o in by_product.get(p.id, []) if not o.extra]) for p in world.products}
    miss = [m for m in world.misses if m] if len(world.misses) >= FORECASTS else []
    for run in range(runs):
        # Every draw is made first and in the same order, so that a change in the figures never shifts another draw.
        rng = random.Random(seed * 100003 + run)
        swing = {p.id: [rng.gauss(0, 1) for _ in range(weeks // 4 + 1)] for p in world.products}
        habits = {b: sorted(rng.choices(row.late, k=len(row.late))) for b, row in world.buyers.items()}  # the few payments seen could have been others
        pays_new = {b: [rng.random() for _ in range(weeks)] for b in world.buyers}
        pays_owed = [rng.random() for _ in world.owed]
        cancels = {o.number + o.product: rng.random() for o in world.orders}
        slips = {m.id: [rng.random() for _ in range(max(1, len(m.coming)))] for m in world.materials}
        takes = {m.id: [rng.random() for _ in range(weeks)] for m in world.materials}

        flow = [0.0] * weeks
        in_30 = 0.0
        for row, u in zip(world.owed, pays_owed):
            waits = -row.due if row.due < 0 else None
            late = habits[row.buyer] if waits is None or habits[row.buyer][-1] > waits else world.buyers[row.buyer].late
            pay = row.due + draw(late, u, waits)
            pay = max(0.0, pay)
            in_30 += row.amount if pay < 30 else 0.0
            if week_of(pay) < weeks:
                flow[week_of(pay)] += row.amount
        for due, amount in world.bills:
            if week_of(due) < weeks:
                flow[week_of(due)] -= amount
        for w in world.month_ends:
            flow[w] -= world.running

        stock = {m.id: m.stock for m in world.materials}
        ordered = {m.id: sum(q for _, q in m.coming) for m in world.materials}
        arrive: Dict[Tuple[str, int], float] = {}
        tax = [0.0] * weeks

        def bill(m: Material, week: int, qty: float, prepaid: float) -> None:
            value = qty * m.cost * (1 + m.tax)
            pay = week + max(0, round(m.terms / 7))
            if pay < weeks:
                flow[pay] -= value * (1 - prepaid)
            tax[week] -= qty * m.cost * m.tax

        for m in world.materials:
            for (due, qty), u in zip(m.coming, slips[m.id]):
                late = draw(m.late, u, -due if due < 0 else None) if m.late else 0.0
                w = week_of(max(0.0, due + late))
                if w < weeks:
                    arrive[m.id, w] = arrive.get((m.id, w), 0.0) + qty
                    bill(m, w, qty, m.advance)
        finished = {p.id: p.stock for p in world.products}
        queue: Dict[str, List[Tuple[str, float, float]]] = {p.id: [] for p in world.products}  # customer, price, quantity; the oldest first
        late_value = {p.id: 0.0 for p in world.products}
        dry = {m.id: -1 for m in world.materials}
        sold = made_cost = 0.0
        for w in range(weeks):
            for m in world.materials:
                got = arrive.get((m.id, w), 0.0)
                stock[m.id] += got
                ordered[m.id] -= got
            free = {c: 0.0 if w < world.down.get(c, 0) else m for c, m in world.minutes.items()}
            for p in world.products:
                due_now = [o for o in by_product.get(p.id, []) if week_of(o.due) == w and cancels[o.number + o.product] >= o.cancel]
                expected = base[p.id][w] * max(0.0, 1 + p.spread * swing[p.id][w // 4])
                line = queue[p.id]
                line += [(o.buyer, o.price, o.qty) for o in due_now]
                if expected > 0:
                    line.append(("", p.price, expected))  # shared among the usual customers
                need = sum(q for _, _, q in line)
                make = max(0.0, need - finished[p.id])
                limit = make
                stopper = ""
                for mat, each in p.uses.items():
                    if each > 0 and mat in stock and stock[mat] / each < limit - 1e-9:
                        limit, stopper = max(0.0, stock[mat] / each), mat
                for centre, each in p.minutes.items():
                    if each > 0 and centre in free and free[centre] / each < limit - 1e-9:
                        limit, stopper = max(0.0, free[centre] / each), centre
                for mat, each in p.uses.items():
                    if mat in stock:
                        stock[mat] = max(0.0, stock[mat] - limit * each)
                for centre, each in p.minutes.items():
                    if centre in free:
                        free[centre] = max(0.0, free[centre] - limit * each)
                        busy[centre] += limit * each
                send = min(need, finished[p.id] + limit)
                finished[p.id] = max(0.0, finished[p.id] + limit - need)
                sent: List[Tuple[str, float]] = []
                left, rest = send, []
                for b, each_price, q in line:
                    now = min(q, left)
                    left -= now
                    if now > 0:
                        sent += [(b, now * each_price)] if b or not p.buyers else [(c, now * each_price * share) for c, share in p.buyers]
                    if q - now > 1e-9:
                        rest.append((b, each_price, q - now))
                queue[p.id] = rest
                if need - send > 0.02 * max(need, 1.0):
                    value = sum(q * each_price for _, each_price, q in rest)
                    if not late_value[p.id]:
                        first_late[p.id].append(w)
                        if stopper in held:
                            held[stopper] += 1
                    late_value[p.id] = max(late_value[p.id], value)
                    if stopper in dry:
                        dry[stopper] = w if dry[stopper] < 0 else dry[stopper]
                        blocked[stopper] += value / weeks
                for b, value in sent:
                    sold += value
                    tax[w] += value * p.tax
                    who = world.buyers.get(b)
                    if who and value:
                        pay = week_of(7 * w + 3 + max(0.0, who.terms + draw(habits[b], pays_new[b][w])))
                        if pay < weeks:
                            flow[pay] += value * (1 + p.tax)
            for m in world.materials:
                if m.order_at > 0 and stock[m.id] + ordered[m.id] < m.order_at:
                    qty = m.order_at + m.month - stock[m.id] - ordered[m.id]
                    ordered[m.id] += qty
                    flow[w] -= qty * m.cost * (1 + m.tax) * m.advance
                    at = w + max(1, int((3.5 + draw(m.takes, takes[m.id][w])) // 7))  # ordered in the middle of the week
                    if at < weeks:
                        arrive[m.id, at] = arrive.get((m.id, at), 0.0) + qty
                        bill(m, at, qty, m.advance)
        since, credit = 0, world.tax_owed
        for pay, until in world.tax_weeks:
            credit += sum(tax[since:until + 1])
            since = until + 1
            if credit > 0:
                flow[pay] -= credit
                credit = 0.0
        # No model knows everything. Each play can be as far off as one of the earlier forecasts was, in either direction.
        off = miss[run % len(miss)] if miss else ()
        side = 1 if run // max(1, len(miss)) % 2 else -1
        path, now = [], world.cash
        for w, amount in enumerate(flow):
            now += amount
            path.append(now + (side * off[min(w, len(off) - 1)] if off else 0.0))
        cash_paths.append(path)
        received.append(in_30)
        for p in world.products:
            parts[p.id].append(late_value[p.id])
        for m in world.materials:
            if dry[m.id] >= 0:
                out_of[m.id].append(dry[m.id])
        totals.append((sold, sum(late_value.values())))
    band = []
    for w in range(weeks):
        values = sorted(path[w] for path in cash_paths)
        band.append({"low": quantile(values, LOW), "middle": quantile(values, 0.5), "high": quantile(values, HIGH)})
    lowest = sorted(min(path) for path in cash_paths)
    received.sort()
    return {
        "runs": runs, "cash": band, "lowest": {"low": quantile(lowest, LOW), "middle": quantile(lowest, 0.5)}, "lowest_all": lowest,
        "received_30": {"low": quantile(received, LOW), "middle": quantile(received, 0.5), "high": quantile(received, HIGH)},
        "products": {k: {"chance": sum(1 for x in v if x > 0) / runs, "value": statistics.fmean([x for x in v if x > 0] or [0.0]), "week": round(statistics.median(first_late[k])) if first_late[k] else None} for k, v in parts.items()},
        "materials": {k: {"chance": len(v) / runs, "week": round(statistics.median(v)) if v else None, "value": blocked[k] * weeks / max(1, len(v))} for k, v in out_of.items()},
        "centres": {c: {"busy": busy[c] / runs / weeks / world.minutes[c] if world.minutes[c] else 0.0, "chance": min(1.0, held[c] / runs)} for c in busy},
        "sales": statistics.fmean(t[0] for t in totals), "late": statistics.fmean(t[1] for t in totals),
    }


def chance_below(lowest: Sequence[float], floor: float) -> float:
    return sum(1 for v in lowest if v < floor) / len(lowest) if lowest else 0.0


# ── Checking old predictions ──────────────────────────────────────────────
def score_ranges(rows: Sequence[Tuple[float, float, float, float]]) -> Dict[str, Any]:
    """Each row is low, middle, high and what happened. A good range holds about 8 in 10, and a small miss makes it useful."""
    if not rows:
        return {"tests": 0, "inside": 0, "miss": None}
    real = sum(abs(r[3]) for r in rows)
    return {"tests": len(rows), "inside": sum(1 for lo, _, hi, x in rows if lo - 1e-6 <= x <= hi + 1e-6), "miss": sum(abs(x - mid) for _, mid, _, x in rows) / real if real else None}


def score_months(rows: Sequence[Tuple[float, float, float]]) -> Dict[str, Any]:
    """Each row is what was predicted for a month, what the month before sold, and what happened. Repeating the last month is the test to beat."""
    real = sum(r[2] for r in rows)
    return {"tests": len(rows), "miss": sum(abs(x - guess) for guess, _, x in rows) / real if real else None, "plain": sum(abs(x - before) for _, before, x in rows) / real if real else None}


def score_switches(series: Sequence[Sequence[float]], needed: int, ahead: int = 3) -> Dict[str, Any]:
    """Were products made to stock or to order as predicted three months before?"""
    tests = right = same = 0
    for months in series:
        for end in range(12, len(months) - ahead + 1):
            found = switch(months[:end], needed, ahead)
            stock = sum(1 for q in months[end + ahead - 12:end + ahead] if q > 0) >= needed
            before = sum(1 for q in months[end - 12:end] if q > 0) >= needed
            tests += 1
            right += (found["chance"] >= 0.5) == stock
            same += before == stock
    return {"tests": tests, "right": right, "plain": same}
