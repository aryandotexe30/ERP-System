from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from packages.core.utils import new_id, round_money, round_qty, to_decimal, today_iso, utc_now_iso

ZERO = Decimal("0")
HUNDRED = Decimal("100")

ACC_CASH = "1000"
ACC_BANK = "1010"
ACC_INVENTORY = "1200"
ACC_INPUT_GST = "1300"
ACC_REVENUE = "4100"       # Service & Project Revenue
ACC_PROJECT_COST = "5000"  # Cost of Goods Sold
ACC_UNBILLED = "1110"
ACC_ADVANCE = "2050"
# Accounts this module adds to the standard chart when it first needs them.
PROJECT_ACCOUNTS = {
    ACC_UNBILLED: ("Unbilled Project Revenue", "asset"),
    ACC_ADVANCE: ("Project Revenue Billed in Advance", "liability"),
}

PROJECT_ROLES = {"ProjectMember": ["projects.read", "projects.time"]}

BILLING_METHODS = ("fixed", "milestone", "time_materials", "non_billable")
CATEGORIES = ("labour", "material", "expense", "subcontract")

# Decimal columns, returned to callers as numbers instead of strings.
_NUMERIC_COLUMNS = {
    "contract_value", "tax_rate", "markup_pct", "est_hours", "progress_pct", "bill_amount", "weekly_hours", "cost_rate", "bill_rate",
    "hours", "hours_per_week", "qty", "returned_qty", "unit_cost", "amount", "tax_amount", "contract_amount", "extras_amount", "subtotal",
    "tax_total", "grand_total", "unbilled", "advance", "earned", "billed",
}


def present(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of a row with its decimal strings as numbers."""
    return {k: float(v) if k in _NUMERIC_COLUMNS and isinstance(v, str) and v else v for k, v in row.items()}


def number(value: Any, label: str, minimum: Optional[Decimal] = ZERO, maximum: Optional[Decimal] = None, exclusive: bool = False) -> Decimal:
    """Parse user input as a finite decimal, or raise ValueError naming the field."""
    try:
        result = to_decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} must be a number") from None
    if not result.is_finite():
        raise ValueError(f"{label} must be a number")
    if minimum is not None and (result < minimum or (exclusive and result == minimum)):
        raise ValueError(f"{label} must be {'more than' if exclusive else 'at least'} {minimum}")
    if maximum is not None and result > maximum:
        raise ValueError(f"{label} can't be more than {maximum}")
    return result


def money(value: Any, label: str, exclusive: bool = False) -> Decimal:
    return round_money(number(value, label, ZERO, exclusive=exclusive))


def percent(value: Any, label: str) -> Decimal:
    return round_money(number(value, label, ZERO, HUNDRED))


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def optional_date(value: Any, label: str) -> Optional[str]:
    return iso_date(value, label) if value else None


def choice(value: Any, label: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
    return str(value)


def required(data: Dict[str, Any], **labels: str) -> None:
    missing = [label for key, label in labels.items() if data.get(key) in (None, "", [])]
    if missing:
        raise ValueError(f"Please fill in: {', '.join(missing)}")


def text(value: Any) -> str:
    return str(value or "").strip()


def flag(value: Any) -> int:
    return 1 if value in (True, 1, "1", "true", "yes", "on") else 0


# ── Working calendar. A work week of 6 means Monday to Saturday. ───────────
def day(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def monday(value: str) -> dt.date:
    d = day(value)
    return d - dt.timedelta(days=d.weekday())


def next_workday(d: dt.date, week: int) -> dt.date:
    while d.weekday() >= week:
        d += dt.timedelta(days=1)
    return d


def shift_workdays(d: dt.date, count: int, week: int) -> dt.date:
    """The working day `count` working days after d. Zero gives d, or the next working day."""
    d = next_workday(d, week)
    for _ in range(count):
        d = next_workday(d + dt.timedelta(days=1), week)
    return d


def workdays(start: dt.date, end: dt.date, week: int) -> int:
    """Working days from start to end, both included."""
    if end < start:
        return 0
    weeks, extra = divmod((end - start).days + 1, 7)
    return weeks * week + sum(1 for i in range(extra) if (start + dt.timedelta(days=i)).weekday() < week)


class ProjectsBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.tenancy = services["tenancy"]
        self.numbering = services["custom_fields"]
        self.finance = services["finance"]
        self.inventory = services["inventory"]

    # ── Storage ────────────────────────────────────────────────────────────
    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [self._store(v) for v in values.values()])

    def _update(self, table: str, tid: str, row_id: str, values: Dict[str, Any]) -> None:
        sets = ", ".join(f"{c} = ?" for c in values)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE tenant_id = ? AND id = ?", [self._store(v) for v in values.values()] + [tid, row_id])

    def _delete(self, table: str, tid: str, **where: Any) -> None:
        clause = "".join(f" AND {c} = ?" for c in where)
        self.db.execute(f"DELETE FROM {table} WHERE tenant_id = ?{clause}", [tid, *where.values()])

    @staticmethod
    def _store(value: Any) -> Any:
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (list, dict)):
            return json.dumps(value)
        return int(value) if isinstance(value, bool) else value

    def _get(self, table: str, tid: str, row_id: Any, label: str, cid: Optional[str] = None) -> Dict[str, Any]:
        row = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND id = ?", (tid, str(row_id or "")))
        if not row or (cid is not None and row["company_id"] != cid):
            raise KeyError(f"{label} not found")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(
            f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"projects.{action}", entity, entity_id, new_values=values)

    def _stamp(self, tid: str, cid: str, prefix: str, actor: str) -> Dict[str, Any]:
        """The columns every record starts with."""
        return {"id": new_id(prefix), "tenant_id": tid, "company_id": cid, "created_by": actor, "created_at": utc_now_iso()}

    # ── Lookups ────────────────────────────────────────────────────────────
    def _project(self, tid: str, cid: str, project_id: Any, lock: bool = False) -> Dict[str, Any]:
        if lock:
            self.db.lock_row("proj_projects", tid, str(project_id or ""))
        return self._get("proj_projects", tid, project_id, "Project", cid)

    def _open_project(self, tid: str, cid: str, project_id: Any) -> Dict[str, Any]:
        """Lock a project that may still take work. Finished and cancelled projects refuse."""
        project = self._project(tid, cid, project_id, lock=True)
        if project["status"] in ("completed", "cancelled"):
            raise ValueError(f"{project['project_no']} is {project['status']}. Reopen it first.")
        return project

    def _task(self, tid: str, project_id: str, task_id: Any) -> Dict[str, Any]:
        task = self._get("proj_tasks", tid, task_id, "Task")
        if task["project_id"] != project_id:
            raise ValueError("That task belongs to another project")
        return task

    def _user_name(self, tid: str, user_id: Optional[str]) -> str:
        return (self.auth.get_user(tid, user_id) or {}).get("full_name", user_id) if user_id else ""

    def _customers(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        sales = self.services.get("sales")
        return sales.list_customers(tid, cid) if sales else []

    def _vendors(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        procurement = self.services.get("procurement")
        return procurement.list_vendors(tid, cid) if procurement else []

    # ── Ledger ─────────────────────────────────────────────────────────────
    def _ensure_accounts(self, tid: str, cid: str) -> None:
        have = {a["code"] for a in self.finance.list_accounts(tid, cid)}
        for code, (name, kind) in PROJECT_ACCOUNTS.items():
            if code not in have:
                self.finance.create_account(tid, cid, code, name, kind)

    def _journal(self, tid: str, cid: str, entries: Iterable[Tuple[str, Decimal]], description: str, ref: Tuple[str, str], actor: str,
                 date: Optional[str] = None, cost_center: Optional[str] = None) -> Optional[str]:
        """Post signed amounts (debits positive, credits negative). Returns None when everything is zero."""
        self.finance.ensure_default_coa(tid, cid)
        lines = [
            {"account_code": code, "debit": float(a) if a > 0 else 0, "credit": float(-a) if a < 0 else 0,
             "cost_center_id": cost_center if code == ACC_PROJECT_COST or code.startswith("6") else None}
            for code, a in ((c, round_money(v)) for c, v in entries) if a != 0
        ]
        if not lines:
            return None
        return self.finance.post_journal_entry(tid, cid, lines, description, ref_type=ref[0], ref_id=ref[1], entry_date=date, actor_id=actor)["id"]


def rupees(value: Any, places: int = 0) -> str:
    """An amount the way it is written in India: ₹5,80,000."""
    whole, _, paise = f"{abs(to_decimal(value)):.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    pairs = [head[max(i - 2, 0):i] for i in range(len(head), 0, -2)][::-1]
    return "₹" + ",".join([*pairs, tail]) + (f".{paise}" if paise else "")


__all__ = [
    "ACC_ADVANCE", "ACC_BANK", "ACC_CASH", "ACC_INPUT_GST", "ACC_INVENTORY", "ACC_PROJECT_COST", "ACC_REVENUE", "ACC_UNBILLED", "BILLING_METHODS",
    "CATEGORIES", "HUNDRED", "PROJECT_ROLES", "ProjectsBase", "ZERO", "choice", "day", "flag", "iso_date", "monday", "money", "new_id",
    "next_workday", "number", "optional_date", "percent", "present", "required", "round_money", "round_qty", "rupees", "shift_workdays",
    "text", "to_decimal", "today_iso", "utc_now_iso", "workdays",
]
