from __future__ import annotations

"""Time that counts towards a service promise: only opening hours, in Indian time."""

import datetime as dt
from typing import Any, Dict, Iterator, Tuple

from packages.core.utils import utc_now_iso

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_LOOKAHEAD_DAYS = 3660


def today() -> str:
    return dt.datetime.now(IST).date().isoformat()


def parse(iso: str) -> dt.datetime:
    value = dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    return value if value.tzinfo else value.replace(tzinfo=IST)


def stamp(value: dt.datetime) -> str:
    """The same format as utc_now_iso, so stored times compare as text."""
    return value.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()


def spoken(date: str) -> str:
    """28 Dec 2026"""
    day = dt.date.fromisoformat(date)
    return f"{day.day} {day:%b %Y}"


def add_months(date: str, months: int) -> str:
    """The same day some months later, or that month's last day when it is shorter."""
    start = dt.date.fromisoformat(date)
    year, month = divmod(start.month - 1 + months, 12)
    first = dt.date(start.year + year, month + 1, 1)
    last = ((first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)).day
    return first.replace(day=min(start.day, last)).isoformat()


def add_days(date: str, days: int) -> str:
    return (dt.date.fromisoformat(date) + dt.timedelta(days=days)).isoformat()


def _windows(policy: Dict[str, Any], start: dt.datetime) -> Iterator[Tuple[dt.datetime, dt.datetime]]:
    """Opening hours from the day of `start` onwards."""
    opens, closes = (dt.time.fromisoformat(policy[k]) for k in ("day_start", "day_end"))
    days = {int(d) for d in str(policy["working_days"]).split(",")}
    day = start.astimezone(IST).date()
    for _ in range(_LOOKAHEAD_DAYS):
        if day.isoweekday() in days and day.isoformat() not in policy["holidays"]:
            yield dt.datetime.combine(day, opens, IST), dt.datetime.combine(day, closes, IST)
        day += dt.timedelta(days=1)


def due_after(policy: Dict[str, Any], start_iso: str, minutes: float) -> str:
    start, left = parse(start_iso), dt.timedelta(minutes=float(minutes))
    if policy["round_the_clock"]:
        return stamp(start + left)
    for opens, closes in _windows(policy, start):
        begin = max(opens, start)
        if closes <= begin:
            continue
        if closes - begin >= left:
            return stamp(begin + left)
        left -= closes - begin
    raise ValueError("This service promise has no working days left to count")


def minutes_between(policy: Dict[str, Any], start_iso: str, end_iso: str) -> int:
    start, end = parse(start_iso), parse(end_iso)
    if end <= start:
        return 0
    if policy["round_the_clock"]:
        return int((end - start).total_seconds() // 60)
    total = dt.timedelta()
    for opens, closes in _windows(policy, start):
        if opens >= end:
            break
        total += max(dt.timedelta(), min(closes, end) - max(opens, start))
    return int(total.total_seconds() // 60)


def clock_minutes(start_iso: str, end_iso: str) -> int:
    return max(0, int((parse(end_iso) - parse(start_iso)).total_seconds() // 60))


__all__ = ["IST", "add_days", "add_months", "clock_minutes", "due_after", "minutes_between", "parse", "stamp", "today", "utc_now_iso"]
