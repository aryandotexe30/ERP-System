from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.core.utils import new_id, round_money, round_qty, to_decimal, utc_now_iso

ZERO = Decimal("0")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

# Accounts this module adds next to the standard ones: code -> (name, type).
ACC_DRIVER, ACC_FASTAG, ACC_RUNNING, ACC_REPAIRS, ACC_PAPERS = "1350", "1360", "6300", "6350", "6360"
FLEET_ACCOUNTS = {
    ACC_DRIVER: ("Driver Advances", "asset"),
    ACC_FASTAG: ("FASTag Balance", "asset"),
    ACC_REPAIRS: ("Vehicle Repairs & Maintenance", "expense"),
    ACC_PAPERS: ("Vehicle Insurance, Permits & Taxes", "expense"),
}
ACC_CASH, ACC_BANK, ACC_GST_CREDIT, ACC_FREIGHT_INCOME = "1000", "1010", "1300", "4100"
MONEY_ACCOUNTS = {"cash": ACC_CASH, "bank": ACC_BANK}

FLEET_ROLES = {"Driver": ["fleet.drive"]}

_NUMERIC_COLUMNS = {
    "capacity_kg", "tank_size", "expected_mileage", "odometer", "load_kg", "planned_km", "start_odometer", "end_odometer", "freight_amount", "value",
    "amount", "tax_amount", "quantity", "rate", "every_km", "last_done_km",
}


def present(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of a row with its decimal strings as numbers."""
    return {k: float(v) if k in _NUMERIC_COLUMNS and isinstance(v, str) and v else v for k, v in row.items()}


def plain(value: Any) -> str:
    """A number for messages: Indian grouping, no trailing zeros."""
    text_value = format(to_decimal(value), "f")
    whole, _, rest = text_value.partition(".")
    sign, whole = ("-", whole[1:]) if whole.startswith("-") else ("", whole)
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    rest = rest.rstrip("0")
    return sign + ",".join([*groups, tail]) + (f".{rest}" if rest else "")


def number(value: Any, label: str, exclusive: bool = False) -> Decimal:
    """Parse user input as a finite decimal that is not negative, or raise ValueError naming the field."""
    try:
        result = to_decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} must be a number") from None
    if not result.is_finite():
        raise ValueError(f"{label} must be a number")
    if result < 0 or (exclusive and result == 0):
        raise ValueError(f"{label} must be {'more than' if exclusive else 'at least'} 0")
    if result > Decimal("1e12"):
        raise ValueError(f"{label} is too large")
    return result


def amount_of(value: Any, label: str = "Amount") -> Decimal:
    result = round_money(number(value, label, exclusive=True))
    if result <= 0:
        raise ValueError(f"{label} must be more than 0")
    return result


def whole(value: Any, label: str, maximum: int = 3650) -> int:
    result = number(value, label)
    if result != int(result) or result > maximum:
        raise ValueError(f"{label} must be a whole number, up to {maximum}")
    return int(result)


def today() -> str:
    """Today in India, wherever the server runs."""
    return dt.datetime.now(IST).date().isoformat()


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def past_date(value: Any, label: str) -> str:
    day = iso_date(value or today(), label)
    if day > today():
        raise ValueError(f"{label} is in the future")
    return day


def moment(value: Any, label: str) -> str:
    """A date and time as UTC. A time without a zone is Indian time."""
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=IST)
        return parsed.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be a date and time") from None


def past_moment(value: Any, label: str) -> str:
    when = moment(value, label) if value else utc_now_iso()
    if when > (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat():
        raise ValueError(f"{label} is in the future")
    return when


def local(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso).astimezone(IST)


def day_of(iso: str) -> str:
    return local(iso).date().isoformat()


def say_time(iso: str) -> str:
    when = local(iso)
    return f"{when.day} {when:%b}, {when.hour % 12 or 12}:{when:%M} {'am' if when.hour < 12 else 'pm'}"


def say_day(iso: str) -> str:
    day = dt.date.fromisoformat(iso)
    return f"{day.day} {day:%b %Y}"


def days_until(day: str) -> int:
    return (dt.date.fromisoformat(day) - dt.date.fromisoformat(today())).days


def choice(value: Any, label: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
    return str(value)


def required(data: Dict[str, Any], **labels: str) -> None:
    missing = [label for key, label in labels.items() if data.get(key) in (None, "", [])]
    if missing:
        raise ValueError(f"Please fill in: {', '.join(missing)}")


def text(value: Any, limit: int = 2000) -> str:
    return str(value or "").strip()[:limit]


class FleetBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.numbering = services["custom_fields"]
        self.storage = services["storage"]
        self.tenancy = services["tenancy"]
        self.finance = services["finance"]

    # ── Storage ────────────────────────────────────────────────────────────
    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [self._store(v) for v in values.values()])

    def _update(self, table: str, tid: str, row_id: str, values: Dict[str, Any]) -> None:
        sets = ", ".join(f"{c} = ?" for c in values)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE tenant_id = ? AND id = ?", [self._store(v) for v in values.values()] + [tid, row_id])

    @staticmethod
    def _store(value: Any) -> Any:
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (list, dict)):
            return json.dumps(value)
        return int(value) if isinstance(value, bool) else value

    def _get(self, table: str, tid: str, cid: str, row_id: Any, label: str, lock: bool = False) -> Dict[str, Any]:
        """One row of this company. With lock, nobody else can change it until the transaction ends."""
        if lock:
            self.db.lock_row(table, tid, str(row_id or ""))
        row = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, str(row_id or "")))
        if not row:
            raise KeyError(f"{label} not found")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None, old: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"fleet.{action}", entity, entity_id, old_values=old, new_values=values)

    def _next(self, tid: str, cid: str, series: str) -> str:
        return str(self.numbering.next_number(tid, cid, series))

    # ── People and companies owned by other modules ────────────────────────
    def _customers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        sales = self.services.get("sales")
        return sales.list_customers(tid, cid) if sales else []

    def _vendors(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        procurement = self.services.get("procurement")
        return procurement.list_vendors(tid, cid) if procurement else []

    @staticmethod
    def _pick(rows: List[Dict[str, Any]], row_id: Any, label: str) -> Dict[str, Any]:
        found = next((r for r in rows if r["id"] == row_id), None)
        if not found:
            raise KeyError(f"{label} not found")
        return found

    # ── Ledger ─────────────────────────────────────────────────────────────
    def _journal(self, tid: str, cid: str, entries: List[Tuple[str, Decimal]], description: str, ref: Tuple[str, str], day: str, actor: str) -> str:
        """Post signed amounts: debits positive, credits negative."""
        self._ensure_accounts(tid, cid)
        lines = [{"account_code": c, "debit": float(a) if a > 0 else 0, "credit": float(-a) if a < 0 else 0} for c, a in entries if a != 0]
        return str(self.finance.post_journal_entry(tid, cid, lines, description, ref_type=ref[0], ref_id=ref[1], entry_date=day, actor_id=actor)["id"])

    def _ensure_accounts(self, tid: str, cid: str) -> None:
        known = {a["code"] for a in self.finance.list_accounts(tid, cid)}
        for code, (name, kind) in FLEET_ACCOUNTS.items():
            if code not in known:
                self.finance.create_account(tid, cid, code, name, kind)


__all__ = [
    "ACC_DRIVER", "ACC_FASTAG", "ACC_FREIGHT_INCOME", "ACC_GST_CREDIT", "ACC_PAPERS", "ACC_REPAIRS", "ACC_RUNNING", "FLEET_ROLES", "FleetBase",
    "MONEY_ACCOUNTS", "ZERO", "amount_of", "choice", "day_of", "days_until", "iso_date", "moment", "new_id", "number", "past_date", "past_moment",
    "plain", "present", "required", "round_money", "round_qty", "say_day", "say_time", "text", "to_decimal", "today", "utc_now_iso", "whole",
]
