from __future__ import annotations

import datetime as dt
import decimal
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

decimal.getcontext().prec = 28
ZERO = Decimal("0.00")
MONEY_QUANT = Decimal("0.01")
QTY_QUANT = Decimal("0.0001")
COST_QUANT = Decimal("0.000001")


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:16]
    return f"{prefix}_{raw}" if prefix else raw


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def today_iso() -> str:
    return dt.date.today().isoformat()


def to_decimal(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def round_money(value: Any) -> Decimal:
    return to_decimal(value).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP)


def round_qty(value: Any) -> Decimal:
    return to_decimal(value).quantize(QTY_QUANT, rounding=ROUND_HALF_UP)


def round_cost(value: Any) -> Decimal:
    return to_decimal(value).quantize(COST_QUANT, rounding=ROUND_HALF_UP)


def money_float(value: Any) -> float:
    return float(round_money(value))


def qty_float(value: Any) -> float:
    return float(round_qty(value))


def cost_float(value: Any) -> float:
    return float(round_cost(value))
