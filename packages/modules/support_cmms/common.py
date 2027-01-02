from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.core.utils import new_id, round_money, round_qty, to_decimal, utc_now_iso
from packages.modules.support_cmms import worktime

ZERO = Decimal("0")
PRIORITIES = ("low", "normal", "high", "urgent")

ACC_INVENTORY = "1200"
ACC_SALES = "4000"
ACC_SERVICE = "4100"
# Added to the chart of accounts the first time a spare part is used.
ACC_CUSTOMER_PARTS = ("5410", "Service Parts Used", "cogs")
ACC_PLANT_PARTS = ("6610", "Repairs & Maintenance", "expense")

CMMS_ROLES = {
    "SupportAgent": ["cmms.read", "cmms.ticket"],
    "ServiceTechnician": ["cmms.read", "cmms.work"],
}

_NUMERIC = {
    "value", "amount", "tax_rate", "labour_cost_rate", "labour_charge_rate", "visit_charge", "labour_cost", "parts_cost", "cost", "unit_cost", "unit_price",
    "qty", "qty_returned", "min_value", "max_value", "last_value", "every_reading", "next_due_reading",
}
_JSON = {"targets", "escalations", "holidays", "checklist"}


def present(row: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of a row with decimal strings as numbers and JSON columns opened."""
    return {
        k: float(v) if k in _NUMERIC and isinstance(v, str) and v else json.loads(v) if k in _JSON and isinstance(v, str) else v
        for k, v in row.items()
    }


def number(value: Any, label: str, minimum: Optional[Decimal] = ZERO, exclusive: bool = False) -> Decimal:
    """Parse user input as a finite decimal, or raise ValueError naming the field."""
    try:
        result = to_decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} must be a number") from None
    if not result.is_finite():
        raise ValueError(f"{label} must be a number")
    if minimum is not None and (result < minimum or (exclusive and result == minimum)):
        raise ValueError(f"{label} must be {'more than' if exclusive else 'at least'} {minimum}")
    return result


def whole(value: Any, label: str, low: int, high: int) -> int:
    result = number(value, label, None)
    if result != int(result) or not low <= result <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}")
    return int(result)


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def iso_time(value: Any, label: str) -> str:
    try:
        return dt.time.fromisoformat(str(value)).strftime("%H:%M")
    except ValueError:
        raise ValueError(f"{label} must be a time like 09:30") from None


def moment(value: Any, label: str) -> str:
    """A date and time typed by a person, in Indian time unless it says otherwise. Not in the future."""
    try:
        result = worktime.stamp(worktime.parse(str(value)))
    except ValueError:
        raise ValueError(f"{label} must be a date and time") from None
    if result > utc_now_iso():
        raise ValueError(f"{label} is in the future")
    return result


def choice(value: Any, label: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
    return str(value)


def required(data: Dict[str, Any], **labels: str) -> None:
    missing = [label for key, label in labels.items() if text(data.get(key)) == ""]
    if missing:
        raise ValueError(f"Fill in: {', '.join(missing)}")


def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def lines(value: Any) -> List[str]:
    """Accept a list, or text with one entry per line."""
    parts = value.splitlines() if isinstance(value, str) else (value or [])
    return [text(p) for p in parts if text(p)]


class ServiceBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.storage = services["storage"]
        self.numbering = services["custom_fields"]
        self.finance = services["finance"]
        self.inventory = services["inventory"]

    def now(self) -> str:
        return utc_now_iso()

    def today(self) -> str:
        return worktime.today()

    # ── Storage ────────────────────────────────────────────────────────────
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

    def _get(self, table: str, tid: str, row_id: Any, label: str, cid: Optional[str] = None, lock: bool = False) -> Dict[str, Any]:
        """Read one row. With lock, wait for anyone else who is changing it, then read it."""
        if lock:
            self.db.lock_row(table, tid, str(row_id or ""))
        row = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND id = ?", (tid, str(row_id or "")))
        if not row or (cid is not None and row["company_id"] != cid):
            raise KeyError(f"{label} not found: {row_id}")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"cmms.{action}", entity, entity_id, new_values=values)

    # ── People ─────────────────────────────────────────────────────────────
    def _user_name(self, tid: str, user_id: Optional[str]) -> str:
        if not user_id:
            return ""
        return (self.auth.get_user(tid, user_id) or {}).get("full_name") or ("Automatic" if user_id == "system" else user_id)

    def _names(self, tid: str, user_ids: Any) -> Dict[Any, str]:
        return {u: self._user_name(tid, u) for u in set(user_ids)}

    def _may(self, tid: str, user_id: str, permission: str) -> bool:
        return user_id == "system" or self.auth.has_permission(tid, user_id, permission)

    def _staff(self, tid: str, user_id: Any, permission: str) -> Optional[str]:
        """Check that someone can be given this work. Empty means nobody."""
        if not text(user_id):
            return None
        user = self.auth.get_user(tid, str(user_id))
        if not user or not user["is_active"]:
            raise ValueError("That person is not an active user")
        if not self.auth.has_permission(tid, user["id"], permission):
            raise ValueError(f"{user['full_name']} has no access to this work. Give them the {'ServiceTechnician' if permission == 'cmms.work' else 'SupportAgent'} role first")
        return str(user["id"])

    # ── Master data owned by other modules ─────────────────────────────────
    def _customers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        sales = self.services.get("sales")
        return sales.list_customers(tid, cid) if sales else []

    def _customer(self, tid: str, cid: str, customer_id: Any) -> Dict[str, Any]:
        found = next((c for c in self._customers(tid, cid) if c["id"] == customer_id), None)
        if not found:
            raise KeyError(f"Customer not found: {customer_id}")
        return found

    def _item(self, tid: str, cid: str, item_id: Any) -> Dict[str, Any]:
        item = self.inventory.get_item(tid, str(item_id or ""))
        if not item or item["company_id"] != cid:
            raise KeyError(f"Item not found: {item_id}")
        return item

    def _account(self, tid: str, cid: str, account: Tuple[str, str, str]) -> str:
        """The code of an account this module needs, created on first use."""
        self.finance.ensure_default_coa(tid, cid)
        code, name, kind = account
        if not any(a["code"] == code for a in self.finance.list_accounts(tid, cid)):
            self.finance.create_account(tid, cid, code, name, kind)
        return code

    def _invoice(self, tid: str, cid: str, customer_id: str, invoice_lines: List[Dict[str, Any]], ref: Tuple[str, str], actor: str) -> Dict[str, Any]:
        """Bill a customer with the GST split that their state calls for."""
        customer = self._customer(tid, cid, customer_id)
        company = self.services["tenancy"].get_company(tid, cid) or {}
        issued = self.today()
        return self.finance.create_ar_invoice(
            tid, cid, customer["id"], customer["name"], invoice_lines, issue_date=issued,
            due_date=worktime.add_days(issued, int(customer.get("payment_terms_days") or 30)), ref_type=ref[0], ref_id=ref[1], actor_id=actor,
            place_of_supply=customer["state_code"], company_state=company.get("state_code") or "27", customer_gstin=customer["gstin"],
        )

    # ── Settings ───────────────────────────────────────────────────────────
    def settings(self, tid: str, cid: str) -> Dict[str, Any]:
        rows = self._rows("cmms_settings", tid, company_id=cid)
        if not rows:
            with self.db.transaction(tid):
                self.db.lock_row("core_tenants", tid, tid)
                if not self._rows("cmms_settings", tid, company_id=cid):
                    self._insert("cmms_settings", {"id": new_id("cst"), "tenant_id": tid, "company_id": cid, "updated_at": self.now()})
            rows = self._rows("cmms_settings", tid, company_id=cid)
        return present(rows[0])

    def save_settings(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        row = self.settings(tid, cid)
        values: Dict[str, Any] = {k: round_money(number(data[k], label)) for k, label in (
            ("labour_cost_rate", "Cost of an hour"), ("labour_charge_rate", "Charge for an hour"), ("visit_charge", "Visit charge"), ("tax_rate", "GST rate")) if k in data}
        if "renewal_days" in data:
            values["renewal_days"] = whole(data["renewal_days"], "Renewal notice", 1, 365)
        if "autoclose_days" in data:
            values["autoclose_days"] = whole(data["autoclose_days"], "Days before closing", 1, 90)
        if text(data.get("sac_code")):
            values["sac_code"] = text(data["sac_code"])
        with self.db.transaction(tid):
            self._update("cmms_settings", tid, row["id"], {**values, "updated_at": self.now()})
            self._log(tid, actor, "settings_changed", "cmms_settings", row["id"], {k: str(v) for k, v in values.items()})
        return self.settings(tid, cid)


__all__ = [
    "ACC_CUSTOMER_PARTS", "ACC_INVENTORY", "ACC_PLANT_PARTS", "ACC_SALES", "ACC_SERVICE", "CMMS_ROLES", "PRIORITIES", "ServiceBase", "ZERO", "choice",
    "iso_date", "iso_time", "lines", "moment", "new_id", "number", "present", "required", "round_money", "round_qty", "text", "to_decimal", "whole", "worktime",
]
