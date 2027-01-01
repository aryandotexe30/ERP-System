"""Works out who is free, and who does each step of an order.

A person's free time on a day is their shift, less leave and days off, less work that already has their name on it, less
their share of the other work on the machines they run. A step is given to the fewest people who can do all of it.

Nothing here reads a database or uses AI. The same facts always give the same names.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Callable, Dict, List, NamedTuple, Sequence, Tuple

ZERO = Decimal("0")
TINY = Decimal("0.01")
NOT_WORTH_IT = Decimal(10)  # minutes. Nobody else is called over for less


class Person(NamedTuple):
    id: str
    name: str
    job: str = ""


class Centre(NamedTuple):
    """A work centre and the people who can run it."""
    id: str
    name: str
    crew: int                              # people at one machine
    efficiency: Decimal                    # 0.85 means that a planned minute takes 1/0.85 minutes of the clock
    machine_day: Callable[[str], Decimal]  # minutes of the clock that one machine runs on a day
    taken: Callable[[str], Decimal]        # planned minutes already taken on a day by other work
    people: Tuple[str, ...]


class Given(NamedTuple):
    """Work that already has a person's name on it."""
    person: str
    centre: str
    day: str
    minutes: Decimal
    what: str


class Task(NamedTuple):
    """One step of a work order and the planned minutes it runs on each day."""
    key: Any
    centre: str
    days: Tuple[Tuple[str, Decimal], ...]


def monday(day: str) -> str:
    date = dt.date.fromisoformat(day)
    return (date - dt.timedelta(days=date.weekday())).isoformat()


def days_of(week: str) -> List[str]:
    first = dt.date.fromisoformat(week)
    return [(first + dt.timedelta(days=n)).isoformat() for n in range(7)]


class Crew:
    def __init__(self, today: str, people: Sequence[Person], centres: Sequence[Centre], at_work: Callable[[str, str], Decimal], given: Sequence[Given] = ()) -> None:
        self.today, self.at_work, self.given = today, at_work, [g for g in given if g.day >= today]
        self.people = {p.id: p for p in people}
        self.centres = {c.id: c._replace(people=tuple(p for p in c.people if p in self.people)) for c in centres}
        self.centres = {k: c for k, c in self.centres.items() if c.people}
        self._left: Dict[Tuple[str, str], Decimal] = {}
        self._other: Dict[Tuple[str, str], Decimal] = {}
        self._weeks: set = set()

    def named(self, person: str, day: str) -> Decimal:
        return sum((g.minutes for g in self.given if g.person == person and g.day == day), ZERO)

    def _open(self, day: str) -> None:
        """Share out a week's other work, which has no name on it yet, in proportion to the time people have left."""
        week = monday(day)
        if week in self._weeks:
            return
        self._weeks.add(week)
        days = [d for d in days_of(week) if d >= self.today]
        for person in self.people:
            for d in days:
                self._left[person, d] = max(ZERO, self.at_work(person, d) - self.named(person, d))
        for centre in sorted(self.centres.values(), key=lambda c: (len(c.people), c.name)):
            other = sum((centre.taken(d) for d in days), ZERO) / centre.efficiency * centre.crew
            other -= sum((g.minutes for g in self.given if g.centre == centre.id and g.day in days), ZERO)
            have = sum((self._left[p, d] for p in centre.people for d in days), ZERO)
            part = min(Decimal(1), max(ZERO, other) / have) if have > 0 else ZERO
            for p in centre.people:
                for d in days:
                    share = self._left[p, d] * part
                    self._left[p, d] -= share
                    self._other[p, d] = self._other.get((p, d), ZERO) + share

    def free(self, person: str, day: str) -> Decimal:
        if day < self.today:
            return ZERO
        self._open(day)
        return self._left[person, day]

    def other(self, person: str, day: str) -> Decimal:
        self._open(day)
        return self._other.get((person, day), ZERO)

    def minutes(self, centre_id: str, day: str) -> Decimal:
        """Planned minutes that the people of a centre can run it for on a day."""
        centre = self.centres[centre_id]
        return sum((self.free(p, day) for p in centre.people), ZERO) / centre.crew * centre.efficiency

    def assign(self, tasks: Sequence[Task]) -> Dict[str, Any]:
        """Names for every task and day, and what is left without anyone: {"work": [(key, day, person, minutes)], "short": [(key, centre, day, minutes)]}."""
        left: Dict[Tuple[str, str], Decimal] = {}
        on: Dict[Any, List[str]] = {}
        work, short = [], []
        for day, n in sorted({(d, n) for n, t in enumerate(tasks) for d, _ in t.days}):
            task = tasks[n]
            centre = self.centres.get(task.centre)
            if not centre:
                continue
            clock = sum((m for d, m in task.days if d == day), ZERO) / centre.efficiency
            need = clock * centre.crew
            size = centre.machine_day(day)
            machines = max(1, -(-clock // size)) if size > 0 else 1
            most = clock / machines  # nobody can be at two machines at once
            doing = on.setdefault(task.key, [])
            for p in centre.people:
                left.setdefault((p, day), self.free(p, day))

            def first(p: str) -> Any:
                return (p not in doing, left[p, day] + TINY < min(need, most), sum(p in c.people for c in self.centres.values()), -left[p, day], self.people[p].name)
            for p in sorted(centre.people, key=first):
                take = min(need, most, left[p, day])
                if take <= TINY:
                    continue
                left[p, day] -= take
                need -= take
                work.append((task.key, day, p, take))
                if p not in doing:
                    doing.append(p)
                if centre.crew == machines == 1 and need <= NOT_WORTH_IT:
                    work[-1] = (task.key, day, p, take + need)
                    need = ZERO
                if need <= TINY:
                    break
            if need > TINY:
                short.append((task.key, centre.id, day, need))
        return {"work": work, "short": short}
