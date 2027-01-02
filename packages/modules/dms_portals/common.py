from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence

from packages.core.utils import new_id, to_decimal, utc_now_iso


def text(value: Any, limit: int = 0) -> str:
    result = str(value if value is not None else "").replace("\x00", "").strip()
    if limit and len(result) > limit:
        raise ValueError(f"That is too long. Use at most {limit:,} characters")
    return result


def required(data: Dict[str, Any], **labels: str) -> None:
    for key, label in labels.items():
        if data.get(key) in (None, "", []):
            raise ValueError(f"{label} is needed")


def choice(value: Any, label: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
    return str(value)


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def long_date(iso: str) -> str:
    """8 January 2027, for text that people read."""
    day = dt.date.fromisoformat(iso)
    return f"{day.day} {day:%B %Y}"


def number(value: Any, label: str, above_zero: bool = False) -> Decimal:
    try:
        result = to_decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} must be a number") from None
    if not result.is_finite() or result < 0 or (above_zero and result == 0) or result > Decimal("1e12"):
        raise ValueError(f"{label} must be {'more than zero' if above_zero else 'zero or more'}")
    return result


class Actor:
    """The signed-in member of staff behind a request, with what they may do."""

    def __init__(self, user: Dict[str, Any], matches: Any) -> None:
        self.id = str(user["id"])
        self.name = str(user.get("full_name") or user.get("email") or "")
        self.roles = set(user.get("roles", []))
        self.permissions = list(user.get("permissions", []))
        self._scopes = user.get("api_key_scopes")
        self._matches = matches

    def can(self, permission: str) -> bool:
        # An API key never does more than its scopes, also on routes that check here and not in the router.
        return self._matches(self.permissions, permission) and (self._scopes is None or self._matches(self._scopes, permission))

    @property
    def is_owner(self) -> bool:
        return "*" in self.permissions and (self._scopes is None or "*" in self._scopes)

    def need(self, permission: str) -> None:
        if not self.can(permission):
            raise PermissionError("You don't have permission to do this")


class DmsBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.storage = services["storage"]
        self.numbering = services["custom_fields"]
        self._table_names: Optional[set] = None

    def actor(self, user: Dict[str, Any]) -> Actor:
        return Actor(user, self.auth.scopes_allow)

    def has_table(self, name: str) -> bool:
        """Other modules are optional, so their tables may not exist."""
        if self._table_names is None:
            self._table_names = set(self.db.list_tables())
        return name in self._table_names

    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        cols, marks = ", ".join(values), ", ".join("?" for _ in values)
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

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _row(self, table: str, tid: str, **where: Any) -> Optional[Dict[str, Any]]:
        return next(iter(self._rows(table, tid, **where)), None)

    def _get(self, table: str, tid: str, cid: str, row_id: Any, label: str) -> Dict[str, Any]:
        row = self._row(table, tid, company_id=cid, id=text(row_id))
        if not row:
            raise KeyError(f"{label} not found")
        return row

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"dms.{action}", entity, entity_id, new_values=values)

    def _names(self, tid: str) -> Dict[str, str]:
        return {r["id"]: r["full_name"] for r in self.db.fetchall("SELECT id, full_name FROM core_users WHERE tenant_id = ?", (tid,))}

    def _parties(self, tid: str, cid: str, kind: str) -> Dict[str, Dict[str, Any]]:
        """Customers or suppliers by id. Empty when the module that owns them is not installed."""
        table = "sales_customers" if kind == "customer" else "proc_vendors"
        return {r["id"]: r for r in self._rows(table, tid, "name", company_id=cid)} if self.has_table(table) else {}


__all__ = ["Actor", "DmsBase", "choice", "dt", "iso_date", "json", "long_date", "new_id", "number", "required", "text", "to_decimal", "utc_now_iso"]
