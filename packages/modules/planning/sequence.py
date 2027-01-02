"""The best order to run jobs on the machines.

Every job has a day it is needed and minutes of work, and a machine stands still when it changes from one product family to another.
Running one family after another saves that time, but it makes goods early and can make others late. A plan is judged on two things,
in this turn: how late customers' orders are (value x days, and a broken promise counts like some more days), then rupees: machine time lost, interest on goods made early, and sales at risk
when stock is filled up late. An order that is late in every plan is then finished before stock is made, unless that stock would run out.
Nothing here reads a database, and the same jobs always give the same plan.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import accumulate
from typing import Any, Dict, FrozenSet, Iterator, List, Mapping, NamedTuple, Optional, Sequence, Set, Tuple

INTEREST = 0.12  # a year, as in the Profit Doctor
TRIES = 5000     # plans looked at after the ready-made ones
WINDOWS = (2, 3, 5, 7, 14)
PATIENCE = (0.5, 1, 2, 4, 8)
BROKEN = 3       # missing a promised day at all counts as much as so many days of waiting
EPS = 1e-7


class Job(NamedTuple):
    id: str
    item: str
    centre: str = ""              # empty for work done elsewhere
    minutes: float = 0.0
    setup: float = 0.0            # when no changeover time is known
    family: str = ""
    after: Tuple[str, ...] = ()   # jobs that must be finished first
    ready: float = 0.0            # day its bought material is there
    wait: float = 0.0             # days it takes when done elsewhere
    due: Optional[int] = None     # must be finished on this day, 0 is today
    promised: float = 0.0         # value of the customer's order it is for
    at_risk: float = 0.0          # rupees a day when stock is filled up late
    empty: Optional[int] = None   # day the shelf is really empty; from `due` until then only the minimum is touched, at half the risk
    worth: float = 0.0            # rupees tied up once it is finished
    missed: bool = False          # the promised day is over, so only the waiting can still be shortened
    delivery: bool = False        # goods that leave the store on `due`, not work


class Centre(NamedTuple):
    name: str
    units: int
    minutes: Sequence[float]      # free minutes of one machine, day by day
    rate: float = 0.0             # rupees a minute
    last: Tuple[str, str] = ("", "")  # item and family that ran last
    changes: Mapping[Tuple[str, str], float] = {}


Order = Dict[str, List[str]]


class NoTime(Exception):
    """A machine has work but no working hours."""


def change(centre: Centre, before: Tuple[str, str], job: Job) -> float:
    """Minutes between two jobs: none for the same item or family, the entered time between families, else the usual setup."""
    item, family = before
    if item == job.item or (family and family == job.family):
        return 0.0
    return centre.changes.get((family, job.family), job.setup) if family and job.family else job.setup


class Shop:
    def __init__(self, jobs: Sequence[Job], centres: Mapping[str, Centre]) -> None:
        self.jobs = {j.id: j for j in jobs}
        self.centres = centres
        self.sums = {}
        for key in {j.centre for j in jobs if j.centre}:
            self.sums[key] = [0.0, *accumulate(centres[key].minutes)]
            if self.sums[key][-1] <= 0:
                raise NoTime(f"{centres[key].name} has work to do but no working hours. Set its shifts under Manufacturing")
        self.users: Dict[str, List[str]] = defaultdict(list)
        for j in jobs:
            for before in j.after:
                self.users[before].append(j.id)
        self.rank = self._ranks()
        self._first: Dict[str, float] = {}
        self._promises: Dict[str, FrozenSet[str]] = {}

    def _ranks(self) -> Dict[str, Tuple[int, int]]:
        """For each job: the first day anything needs it, and how many steps follow it."""
        done: Dict[str, Tuple[int, int]] = {}

        def visit(key: str) -> Tuple[int, int]:
            if key not in done:
                later = [visit(u) for u in self.users[key]]
                own = self.jobs[key].due
                done[key] = (min([d for d, _ in later] + ([own] if own is not None else [])) if later or own is not None else 9999, 1 + max((n for _, n in later), default=-1))
            return done[key]
        for key in self.jobs:
            visit(key)
        return done

    # ── The clock ──────────────────────────────────────────────────────────
    def minute(self, centre: str, moment: float) -> float:
        """Working minutes of one machine that have gone at this moment. 2.25 is a quarter through the third day."""
        sums = self.sums[centre]
        day = int(moment)
        return sums[-1] if day >= len(sums) - 1 else sums[day] + (moment - day) * (sums[day + 1] - sums[day])

    def _moment(self, centre: str, minute: float) -> float:
        sums = self.sums[centre]
        if minute >= sums[-1] - EPS:
            return float(len(sums) - 1)
        day = max(0, bisect_left(sums, minute - EPS) - 1)
        free = sums[day + 1] - sums[day]
        return day + min(1.0, max(0.0, (minute - sums[day]) / free if free else 0.0))

    # ── One plan ───────────────────────────────────────────────────────────
    def run(self, order: Order) -> Optional[Dict[str, Tuple[float, float, float, int]]]:
        """Start, finish, changeover minutes and machine of every job. None when the order would have a job wait for one that comes after it."""
        done: Dict[str, Tuple[float, float, float, int]] = {}
        machines = {c: [(0.0, self.centres[c].last)] * max(1, self.centres[c].units) for c in order if c}
        at = {c: 0 for c in order}
        jobs, moved = self.jobs, True
        while moved:
            moved = False
            for c, keys in order.items():
                i = at[c]
                while i < len(keys):
                    job = jobs[keys[i]]
                    ready = job.ready
                    for before in job.after:
                        if before not in done:
                            ready = -1.0
                            break
                        ready = max(ready, done[before][1])
                    if ready < 0:
                        break
                    if c:
                        centre, lines = self.centres[c], machines[c]
                        from_ = self.minute(c, ready)
                        best = None
                        for m, (free, last) in enumerate(lines):
                            lost = change(centre, last, job)
                            start = max(free + lost, from_)
                            if best is None or start < best[0]:
                                best = (start, lost, m)
                        start, lost, m = best  # type: ignore[misc]
                        end = start + job.minutes
                        lines[m] = (end, (job.item, job.family))
                        done[job.id] = (self._moment(c, start), self._moment(c, end), lost, m)
                    else:
                        done[job.id] = (ready, ready + job.wait, 0.0, 0)
                    i += 1
                    moved = True
                at[c] = i
        return done if len(done) == len(jobs) else None

    def late(self, job: Job, finish: float) -> int:
        """Whole days after the day it was needed. Finished during that day is in time."""
        return 0 if job.due is None else max(0, int(finish - EPS) - job.due)

    def without(self, job: Job, finish: float) -> int:
        """Whole days that the shelf is empty before this comes."""
        return self.late(job, finish) if job.empty is None else max(0, int(finish - EPS) - max(job.empty, job.due or 0))

    def needed(self, key: str, times: Mapping[str, Tuple[float, float, float, int]]) -> float:
        job = self.jobs[key]
        # A delivery is a job without work: the goods wait in the store until its day.
        when = [max(times[u][0], float(self.jobs[u].due or 0)) if self.jobs[u].delivery else times[u][0] for u in self.users[key]] + ([float(job.due)] if job.due is not None else [])
        return min(when) if when else times[key][1]

    def judge(self, order: Order) -> Optional[Tuple[float, float]]:
        """Rupee-days that customers wait too long, each broken promise counted as some days more, and what the plan costs in rupees."""
        times = self.run(order)
        if times is None:
            return None
        waits = rupees = 0.0
        for key, (_, finish, lost, _) in times.items():
            job = self.jobs[key]
            days = self.late(job, finish)
            waits += job.promised * (days + (BROKEN if days and not job.missed else 0))
            rupees += job.at_risk * (days + self.without(job, finish)) / 2 + (lost * self.centres[job.centre].rate if lost else 0.0)
            if job.worth:
                early = self.needed(key, times) - finish
                if early > 0:
                    rupees += job.worth * early * INTEREST / 365
        return round(waits, 2), round(rupees, 2)

    # ── Looking for the best plan ──────────────────────────────────────────
    def by_date(self) -> Order:
        """What needs to be ready first is made first. The usual way, and the one others are compared with."""
        return self._grouped(1)

    def _grouped(self, window: int, waits: bool = False) -> Order:
        """Jobs needed in the same few days are run family by family. A window of one day is plain date order.

        With `waits`, a job counts from the day its material is there, so that it doesn't hold up the machine until then."""
        day = {k: max(self.rank[k][0], int(self._earliest(k))) if waits else self.rank[k][0] for k in self.jobs}
        order: Order = defaultdict(list)
        for key in self.jobs:
            order[self.jobs[key].centre].append(key)
        for centre, keys in order.items():
            first: Dict[Tuple[int, str], int] = {}
            place = {k: n for n, k in enumerate(keys)}
            group = {k: (day[k] // window, self.jobs[k].family or self.jobs[k].item) for k in keys}
            for k in keys:
                first[group[k]] = min(first.get(group[k], 9999), day[k])
            if window == 1:
                keys.sort(key=lambda k: (day[k], -self.rank[k][1], place[k]))
            else:
                set_for = self.centres[centre].last[1] if centre else ""  # on equal days the family the machine is set for goes first
                keys.sort(key=lambda k: (group[k][0], first[group[k]], group[k][1] != set_for, group[k][1], day[k], -self.rank[k][1], place[k]))
        return dict(order)

    def _earliest(self, key: str) -> float:
        """The first day the material for a job, and for what it is made from, can be there."""
        if key not in self._first:
            self._first[key] = max([self.jobs[key].ready, *(self._earliest(b) for b in self.jobs[key].after)])
        return self._first[key]

    def campaigns(self) -> Order:
        """Every family once, in one go: the fewest changeovers there can be."""
        return self._grouped(10000)

    def by_urgency(self, patience: float) -> Order:
        """Whenever a machine is free it takes the most urgent work that can start then, so it never waits while there is something to do.

        Urgent is what brings much value for each minute and has little time left. A changeover counts as work. With more `patience`
        work that is not due yet counts for more. Known as the apparent tardiness cost rule.
        """
        behind = {k: self._behind(k) for k in self.jobs if self.jobs[k].centre}
        rate = {c: max(1.0, sums[-1] / (len(sums) - 1)) for c, sums in self.sums.items()}  # minutes of a usual day
        usual = {c: sum(self.jobs[k].minutes for k in behind if self.jobs[k].centre == c) / max(1, sum(1 for k in behind if self.jobs[k].centre == c)) / rate[c] for c in self.sums}
        order: Order = defaultdict(list)
        machines = {c: [(0.0, self.centres[c].last)] * max(1, self.centres[c].units) for c in self.sums}
        done: Dict[str, float] = {}
        left = list(self.jobs)
        while left:
            for key in [k for k in left if not self.jobs[k].centre and all(b in done for b in self.jobs[k].after)]:
                job = self.jobs[key]
                done[key] = max([job.ready, *(done[b] for b in job.after)]) + job.wait
                order[""].append(key)
                left.remove(key)
            best = None
            for key in left:
                job = self.jobs[key]
                if not job.centre or not all(b in done for b in job.after):
                    continue
                lines = machines[job.centre]
                m = min(range(len(lines)), key=lambda i: lines[i][0])
                lost = change(self.centres[job.centre], lines[m][1], job)
                from_ = self.minute(job.centre, max([job.ready, *(done[b] for b in job.after)]))
                start = max(lines[m][0], from_ - lost)
                day = self._moment(job.centre, start)
                takes = max(1e-4, (lost + job.minutes) / rate[job.centre])
                value = sum(v * math.exp(-max(0.0, due + 1 - rest - day - takes) / (patience * max(usual[job.centre], 1e-4))) for v, due, rest in behind[key]) / takes
                found = (round(day, 1), -value, key)  # a tenth of a day is not worth waiting for
                if best is None or found < best[0]:
                    best = (found, key, m, lost)
            if best is None:
                if not any(not self.jobs[k].centre and all(b in done for b in self.jobs[k].after) for k in left):
                    break  # jobs that wait for each other
                continue
            _, key, m, lost = best
            job = self.jobs[key]
            lines = machines[job.centre]
            start = max(lines[m][0] + lost, self.minute(job.centre, max([job.ready, *(done[b] for b in job.after)])))
            lines[m] = (start + job.minutes, (job.item, job.family))
            done[key] = self._moment(job.centre, start + job.minutes)
            order[job.centre].append(key)
            left.remove(key)
        for key in left:
            order[self.jobs[key].centre].append(key)
        return dict(order)

    def _behind(self, key: str) -> List[Tuple[float, int, float]]:
        """The deliveries a job is for: value, the day they are due, and the days of work that still follow. Customers come long before stock."""
        job, out = self.jobs[key], []
        if job.promised or job.at_risk:
            out.append((job.promised + job.at_risk / 100, job.due or 0, 0.0))
        for u in self.users[key]:
            after = self.jobs[u]
            days = after.minutes / max(1.0, self.sums[after.centre][-1] / (len(self.sums[after.centre]) - 1)) if after.centre else after.wait
            out += [(v, due, rest + days) for v, due, rest in self._behind(u)]
        return out

    def best(self) -> Order:
        # The best ready-made plans of both kinds are improved, because plans of one kind tend to get stuck at the same place.
        families = self._ranked([self._grouped(w, waits) for waits in (False, True) for w in (1, *WINDOWS, 10000)])
        starts = [*self._ranked([self.by_urgency(p) for p in PATIENCE])[:2], *families[:1]]
        if not starts:
            return self.by_date()
        found = [self._improve(order, cost, TRIES // len(starts)) for cost, order in starts]
        return self._late_first(min(found, key=lambda f: f[1])[0])

    def _ranked(self, orders: Sequence[Order]) -> List[Tuple[Tuple[float, float], Order]]:
        """Different plans that can be run, the best first."""
        found: List[Tuple[Tuple[float, float], Order]] = []
        for order in orders:
            cost = self.judge(order)
            if cost is not None and not any(order == o for _, o in found):
                found.append((cost, order))
        return sorted(found, key=lambda f: f[0])

    # ── An order that is late already ──────────────────────────────────────
    def _late_first(self, order: Order) -> Order:
        """Work for stock doesn't interrupt an order that is late already, unless that stock would run out."""
        for centre in sorted(c for c in order if c):
            for key in reversed(order[centre]):
                moved, _ = self._after_late(order, centre, key)
                order = moved or order
        return order

    def goes_first(self, order: Order) -> Dict[str, str]:
        """Why work for stock is still done before an order that is late: "customer", "waiting", or the delivery to stock that would come too late."""
        return {key: why for centre, keys in order.items() if centre for key in keys for why in [self._after_late(order, centre, key)[1]] if why}

    def _after_late(self, order: Order, centre: str, key: str) -> Tuple[Optional[Order], str]:
        """The plan with a job for stock moved behind the late order it stands in front of, or the reason to leave it there."""
        times = self.run(order)
        if times is None or self._for_customers(key):
            return None, ""
        keys = order[centre]
        behind = [k for k in keys[keys.index(key) + 1:] if any(self.late(self.jobs[u], times[u][1]) for u in self._for_customers(k))]
        if not behind:
            return None, ""
        rest = [k for k in keys if k != key]
        to = rest.index(behind[-1]) + 1
        trial = {**order, centre: rest[:to] + [key] + rest[to:]}
        now, then, after = self.judge(order), self.judge(trial), self.run(trial)
        if now is None or then is None or after is None:
            return None, ""
        if not any(after[k][1] < times[k][1] - EPS for k in behind):
            return None, "waiting"  # the late order can't use the time, its material is not there
        if then[0] > now[0]:
            return None, "customer"
        empty = [k for k, j in self.jobs.items() if j.delivery and not j.promised and self.without(j, after[k][1]) > self.without(j, times[k][1])]
        if empty:
            return None, min(empty, key=lambda k: (key not in self._made_from(k), self.jobs[k].empty or 0, k))
        return trial, ""

    def _made_from(self, key: str) -> Set[str]:
        """Every job that has to be done before this one."""
        return set(self.jobs[key].after).union(*(self._made_from(b) for b in self.jobs[key].after))

    def _for_customers(self, key: str) -> FrozenSet[str]:
        """The promised deliveries a job is needed for, itself included."""
        if key not in self._promises:
            own = [key] if self.jobs[key].promised else []
            self._promises[key] = frozenset(own).union(*(self._for_customers(u) for u in self.users[key]))
        return self._promises[key]

    def _improve(self, order: Order, cost: Tuple[float, float], tries: int) -> Tuple[Order, Tuple[float, float]]:
        """Move runs and single jobs, and swap jobs, for as long as that makes the plan better."""
        better = True
        while better and tries > 0:
            better = False
            for centre in sorted(c for c in order if c):
                for step in range(len(self._pieces(order[centre])) + len(order[centre])):
                    for keys in self._neighbours(order[centre], step):
                        if tries <= 0:
                            return order, cost
                        tries -= 1
                        trial = {**order, centre: keys}
                        found = self.judge(trial)
                        if found is not None and found < cost:
                            order, cost, better = trial, found, True
                            break
        return order, cost

    def _neighbours(self, keys: List[str], step: int) -> Iterator[List[str]]:
        pieces = self._pieces(keys)
        if step < len(pieces):
            size, i = pieces[step]
            piece, rest = keys[i:i + size], keys[:i] + keys[i + size:]
            for to in range(len(rest) + 1):
                if to != i:
                    yield rest[:to] + piece + rest[to:]
            return
        i = step - len(pieces)
        for k in range(i + 2, len(keys)):
            yield [*keys[:i], keys[k], *keys[i + 1:k], keys[i], *keys[k + 1:]]

    def _pieces(self, keys: List[str]) -> List[Tuple[int, int]]:
        """What to try to move: whole runs of one family first, then single jobs."""
        runs: List[Tuple[int, int]] = []
        start = 0
        for i in range(1, len(keys) + 1):
            if i == len(keys) or self._kind(keys[i]) != self._kind(keys[start]):
                if i - start > 1:
                    runs.append((i - start, start))
                start = i
        return [*runs, *((1, i) for i in range(len(keys)))]

    def _kind(self, key: str) -> str:
        return self.jobs[key].family or self.jobs[key].item

    def only_for(self, item: str) -> List[str]:
        """The jobs that nothing but the deliveries of this item needs, in the order they have to be done."""
        found: Dict[str, bool] = {}

        def visit(key: str) -> bool:
            if key not in found:
                found[key] = self.jobs[key].item == item if self.jobs[key].delivery else bool(self.users[key]) and all([visit(u) for u in self.users[key]])
            return found[key]
        return sorted((k for k in self.jobs if visit(k)), key=lambda k: -self.rank[k][1])

    def fit_in(self, order: Order, extra: Sequence[str]) -> Order:
        """Add jobs to a plan at the first place each of them can take without making any customer in it wait longer."""
        out = {c: list(keys) for c, keys in order.items()}
        for key in extra:
            out.setdefault(self.jobs[key].centre, []).append(key)
        base = self.judge(out)
        for key in extra:
            centre = self.jobs[key].centre
            times = self.run(out)
            if not centre or base is None or times is None:
                continue
            best, rest = times[key][1], [k for k in out[centre] if k != key]
            for to in range(len(rest)):
                trial = {**out, centre: rest[:to] + [key] + rest[to:]}
                found, when = self.judge(trial), self.run(trial)
                if found is not None and when is not None and found[0] <= base[0] and when[key][1] < best - EPS:
                    out, best = trial, when[key][1]
                    break
        return out

    # ── What a plan means ──────────────────────────────────────────────────
    def describe(self, order: Order) -> Dict[str, Any]:
        times = self.run(order)
        cost = self.judge(order)
        if times is None or cost is None:
            raise ValueError("These jobs wait for each other")
        changes: Counter = Counter()
        lost: Dict[str, float] = defaultdict(float)
        stock: Dict[int, float] = defaultdict(float)
        for key, (_, finish, minutes, _) in times.items():
            job = self.jobs[key]
            if minutes:
                changes[job.centre] += 1
                lost[job.centre] += minutes
            for day in range(int(finish - EPS), int(self.needed(key, times))):  # in the store at the end of the day and not needed yet
                stock[day] += job.worth
        return {"times": times, "waits": sum(self.jobs[k].promised * self.late(self.jobs[k], t[1]) for k, t in times.items()), "cost": cost[1], "changes": dict(changes), "lost": dict(lost), "early": max(stock.values(), default=0.0),
                "lost_cost": sum(m * self.centres[c].rate for c, m in lost.items())}


def reject_rate(good: float, rejected: float, runs: int) -> float:
    """The share that is thrown away, from at least three runs. Never more than half, so one bad entry can't double a plan."""
    made = good + rejected
    return min(0.5, rejected / made) if runs >= 3 and made > 0 else 0.0
