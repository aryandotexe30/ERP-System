"""Situations the planner thinks up by itself, from this company's own customers, suppliers, machines and orders. No AI is used.

Each one changes the weeks ahead in one way and plays them again. The worst are then combined in pairs, because troubles seldom come alone.
Some of them have happened before and some never have: that is said with each, and nothing here claims to know how likely those are.
"""
from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, List, Mapping, NamedTuple, Sequence

from packages.modules.planning import chance
from packages.modules.planning.chance import Buyer, Material, Product, World

RUNS = 120
PAIRS_FROM = 5   # the worst that are combined
TOGETHER = ". At the same time: "
HARM = 0.01      # of the sales: smaller effects are left out


class Situation(NamedTuple):
    kind: str
    title: str
    seen: str                       # what the records say about it
    do: str
    change: Mapping[str, Any]       # for `alter`


def alter(w: World, sales: float = 0.0, prices: float = 0.0, costs: float = 0.0, late: float = 0.0, wait: float = 0.0, down: int = 0, customer: str = "", stops: str = "", grows: Sequence[Any] = (), material: str = "", supplier: str = "", centre: str = "", order: str = "", slower: float = 0.0, waste: float = 0.0) -> World:
    """The same weeks with one or more changes. Shares are fractions: 0.1 is ten percent more."""
    bigger, more = grows or ("", 0.0)

    def product(p: Product) -> Product:
        mine = dict(p.buyers)
        gone, grown = mine.get(stops, 0.0) if stops else 0.0, mine.get(bigger, 0.0) * more if bigger else 0.0
        whole = 1 - gone + grown
        shares = [(c, (s * (1 + more) if c == bigger else s) / whole) for c, s in p.buyers if c != stops] if whole > 0 else []
        return p._replace(weekly=[q * (1 + sales) * whole for q in p.weekly], price=p.price * (1 + prices), buyers=shares if stops or bigger else p.buyers,
                          uses={m: q * (1 + waste) for m, q in p.uses.items()} if waste else p.uses, minutes={c: m * (1 + waste) for c, m in p.minutes.items()} if waste else p.minutes)

    def bought(m: Material) -> Material:
        here = (not material or m.id == material) and (not supplier or m.supplier == supplier)
        m = m._replace(cost=m.cost * (1 + costs)) if here else m
        return m._replace(coming=[(d + wait, q) for d, q in m.coming], takes=[d + wait for d in m.takes]) if here and wait else m

    def buyer(c: str, b: Buyer) -> Buyer:
        return b._replace(late=[d + late for d in b.late]) if late and customer in ("", c) else b
    return w._replace(
        products=[product(p) for p in w.products], materials=[bought(m) for m in w.materials], buyers={c: buyer(c, b) for c, b in w.buyers.items()},
        orders=[o._replace(cancel=1.0) if (order and o.number == order) or (stops and o.buyer == stops) else o for o in w.orders],
        minutes={c: m * (1 - slower) if slower and centre in ("", c) else m for c, m in w.minutes.items()}, down={c: int(down) for c in w.minutes if centre in ("", c)} if down else w.down)


def both(a: Situation, b: Situation) -> Situation:
    return Situation("both", f"{a.title}{TOGETHER}{b.title}", "Both at once. Each can also come alone", a.do if a.do == b.do else f"{a.do}. {b.do}", {})


def imagine(world: World, names: Mapping[str, str], limit: int = 12) -> Dict[str, Any]:
    """Think up situations, play each of them, and give back the ones that hurt most."""
    found = chance.play(world, RUNS)
    now = _result(found)
    tried = []
    for s in think(world, names):
        then = _result(chance.play(alter(world, **s.change), RUNS))
        tried.append((_harm(now, then), s, then))
    count = len(tried)
    tried.sort(key=lambda t: -t[0])
    worst: List[Any] = []
    for t in tried:  # one of each kind, so that a pair is never the same trouble twice
        if t[0] > 0 and t[1].kind not in {w[1].kind for w in worst} and len(worst) < PAIRS_FROM:
            worst.append(t)
    for (_, a, _), (_, b, _) in combinations(worst, 2):
        then = _result(chance.play(alter(alter(world, **a.change), **b.change), RUNS))
        tried.append((_harm(now, then), both(a, b), then))
        count += 1
    big = [t for t in tried if t[0] >= HARM * max(now["sales"], 1.0)]
    singles = sorted((t for t in big if t[1].kind != "both"), key=lambda t: -t[0])[:limit]
    pairs: List[Any] = []
    used: Dict[str, int] = {}
    for t in sorted((t for t in big if t[1].kind == "both"), key=lambda t: -t[0]):
        parts = t[1].title.split(TOGETHER)
        if len(pairs) < 3 and all(used.get(p, 0) < 2 for p in parts):  # three different pairs say more than one trouble three times
            pairs.append(t)
            used.update({p: used.get(p, 0) + 1 for p in parts})
    row = lambda t: {"title": t[1].title, "seen": t[1].seen, "do": t[1].do, "harm": round(t[0]), **{k: round(v, 3) if k == "below" else round(v) for k, v in t[2].items()}}  # noqa: E731
    return {"tried": count, "now": {k: round(v, 3) if k == "below" else round(v) for k, v in now.items()}, "single": [row(t) for t in singles], "pairs": [row(t) for t in pairs]}


def _result(found: Dict[str, Any]) -> Dict[str, float]:
    return {"lowest": found["lowest"]["middle"], "cash_end": found["cash"][-1]["middle"], "sales": found["sales"], "late": found["late"]}


def _harm(now: Dict[str, float], then: Dict[str, float]) -> float:
    """Rupees: the cash that is missing at its lowest or at the end, and the sales that are lost or go out late because of it."""
    return max(0.0, now["lowest"] - then["lowest"], now["cash_end"] - then["cash_end"]) + max(0.0, now["sales"] - then["sales"]) + max(0.0, then["late"] - now["late"])


def think(w: World, names: Mapping[str, str]) -> List[Situation]:
    """Every situation worth trying for this company."""
    out: List[Situation] = []
    name = lambda key, other: names.get(key) or other  # noqa: E731
    share: Dict[str, float] = {}
    for p in w.products:
        for c, part in p.buyers:
            share[c] = share.get(c, 0.0) + part * sum(p.weekly) * p.price
    for o in w.orders:
        share[o.buyer] = share.get(o.buyer, 0.0) + (o.qty * o.price if o.extra else 0.0)
    largest = sorted((c for c, v in share.items() if v > 0 and c), key=lambda c: -share[c])[:3]
    for c in largest:
        past = w.buyers[c].late if c in w.buyers else []
        slow = sum(1 for d in past if d > 45)
        who = name(c, "A customer")
        out.append(Situation("pays", f"{who} pays 60 days later than usual", f"They were over 45 days late in {slow} of {len(past)} past payments" if slow else "They have never been that late", "Ask for part of the money with the order, and stop sending when two invoices are overdue", {"late": 60, "customer": c}))
        out.append(Situation("leaves", f"{who} goes to a competitor", "Nobody tells you beforehand: watch for a month without an order", "Talk to them now, and make nothing for them that nobody else buys", {"stops": c}))
        out.append(Situation("grows", f"{who} suddenly orders twice as much", "You can lose them if you can't deliver", "Agree on part deliveries, and check overtime and material first", {"grows": (c, 1.0)}))
    for o in sorted((o for o in w.orders if o.extra and o.cancel), key=lambda o: -o.qty * o.price)[:3]:
        out.append(Situation("cancels", f"{name(o.buyer, 'The customer')} cancels {o.number}", "The order can still be cancelled", "Get an advance or a non-cancellable order before you buy the material", {"order": o.number}))
    for s in sorted({m.supplier for m in w.materials if m.supplier}):
        sold = [m for m in w.materials if m.supplier == s]
        over = sum(1 for d in sold[0].late if d >= 14)
        who = name(s, "A supplier")
        out.append(Situation("supplier", f"{who} delivers 3 weeks late", f"Over two weeks late in {over} of {len(sold[0].late)} past deliveries" if over else "They have never been that late", "Keep the minimum stock for three weeks longer, or find a second supplier", {"wait": 21, "supplier": s}))
        out.append(Situation("supplier", f"{who} stops delivering for 2 months", "Never seen in your records", "Find a second supplier now, and try a small order", {"wait": 60, "supplier": s}))
    for c in w.minutes:
        who = name(c, "A machine")
        out.append(Situation("machine", f"{who} breaks down for 2 weeks", "Breakdowns are not in these figures yet", "Keep the spare parts that take long to get, and know who can do the work outside", {"down": 2, "centre": c}))
    dear = max(w.materials, key=lambda m: m.month * m.cost, default=None)
    if dear:
        out.append(Situation("dearer", f"{name(dear.id, 'Your largest material')} costs 30% more", "It is the material you spend most on", "Agree on a price for three months, and check which products still earn money", {"costs": 0.3, "material": dear.id}))
    out += [
        Situation("slump", "Sales fall by a third for the whole quarter", "Would be new, unless you remember such a year", "Buy less at once: the orders on the way are what hurts", {"sales": -1 / 3}),
        Situation("boom", "Sales grow by half at once", "Growth needs cash before it brings any", "Check material and machine hours before you say yes", {"sales": 0.5}),
        Situation("discount", "You have to sell 10% cheaper to keep your customers", "For example when a competitor cuts prices", "Know the lowest price for each product beforehand", {"prices": -0.1}),
        Situation("everyone", "Every customer pays 3 weeks later", "Happens around festivals and the end of the year", "Keep that much cash, or arrange a bank limit before you need it", {"late": 21}),
        Situation("power", "Power cuts take a third of the machine hours", "Not in your records", "Ask for the price of a generator by the day, and move work to the night", {"slower": 1 / 3}),
        Situation("strike", "A transport strike delays every delivery by 10 days", "Not in your records", "Keep ten days of the materials that every product needs", {"wait": 10}),
        Situation("waste", "A tenth of everything made has to be made again", "For example after a bad batch of material", "Test each batch on a short run before the large one", {"waste": 0.1}),
    ]
    return out
