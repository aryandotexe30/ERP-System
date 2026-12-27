"""Periods, the fair period to compare with, and figures in words."""
from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal
from typing import Any, List, Tuple

from packages.core.utils import to_decimal

ZERO = Decimal("0")
MONTH_DAYS = Decimal("30.4375")


def month_end(day: dt.date) -> dt.date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def add_months(day: dt.date, count: int) -> dt.date:
    n = day.year * 12 + day.month - 1 + count
    year, month = divmod(n, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def month_count(start: dt.date, end: dt.date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def is_whole(start: dt.date, end: dt.date) -> bool:
    return start.day == 1 and end == month_end(end)


def compared_with(start: dt.date, end: dt.date, how: str = "before") -> Tuple[dt.date, dt.date]:
    """The same stretch just before, or a year earlier. Whole months are compared with whole months, and a month so far with the same days of the month before."""
    if how == "year":
        back = 12
    elif how == "before":
        if start.day != 1:
            days = (end - start).days + 1
            return start - dt.timedelta(days=days), start - dt.timedelta(days=1)
        back = month_count(start, end)
    else:
        raise ValueError("Compare with the period before, or with last year")
    last = add_months(end, -back)
    return add_months(start, -back), month_end(last) if is_whole(start, end) else last


def months_in(start: dt.date, end: dt.date) -> Decimal:
    if is_whole(start, end):
        return Decimal(month_count(start, end))
    return Decimal((end - start).days + 1) / MONTH_DAYS


def month_keys(end: dt.date, count: int) -> List[str]:
    return [add_months(end.replace(day=1), -i).isoformat()[:7] for i in range(count - 1, -1, -1)]


def rs(value: Any) -> str:
    """₹12,34,567 in Indian grouping, without paise."""
    n = int(to_decimal(value).quantize(Decimal("1"), rounding="ROUND_HALF_UP"))
    digits = str(abs(n))
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ("−₹" if n < 0 else "₹") + ",".join([*groups, tail])


def pct(part: Any, whole: Any) -> float:
    whole = to_decimal(whole)
    return round(float(to_decimal(part) / whole * 100), 1) if whole else 0.0


def percent(value: float) -> str:
    return f"{value:g}%"


def plural(count: int, one: str, many: str = "") -> str:
    return f"{count} {one if count == 1 else many or one + 's'}"
