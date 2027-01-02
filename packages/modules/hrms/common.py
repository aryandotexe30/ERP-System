from __future__ import annotations

import base64
import binascii
import calendar
import datetime as dt
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from packages.contracts import events_schema
from packages.core.utils import new_id, round_money, to_decimal, utc_now_iso
from packages.modules.hrms.statutory import DEFAULT_RULES

ZERO = Decimal("0")
MAX_FILE_BYTES = 5 * 1024 * 1024
FILE_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/webp",
              "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}

STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
    "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland",
    "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand",
    "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh",
}

DEFAULT_SETTINGS: Dict[str, Any] = {
    "confirmed": False,             # payroll waits until someone has read and saved these
    "utc_offset_minutes": 330,
    "leave_year_start": 4,
    "unmarked_day": "present",      # what a working day without a record counts as: present|absent
    "pay_basis": "calendar",        # one day's pay is the month divided by its days, or by 26: calendar|26
    "late_marks_per_half_day": 0,
    "overtime_rate": 2,
    "overtime_minimum_minutes": 30,
    "outside_site": "flag",         # check-in away from the work site: flag|refuse
    "pf_enabled": True,
    "esi_enabled": True,
    "pt_enabled": True,
    "tds_enabled": True,
    "second_approver": False,       # the person who prepares a pay run may not approve it
    "pf_code": "",
    "esi_code": "",
    "tan": "",
}


def number(value: Any, label: str, minimum: Optional[int] = 0, exclusive: bool = False, maximum: Optional[int] = 10**10) -> Decimal:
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
        raise ValueError(f"{label} cannot be more than {maximum}")
    return result


def money(value: Any, label: str) -> Decimal:
    amount = round_money(number(value, label, 0, exclusive=True))
    if amount <= 0:
        raise ValueError(f"{label} must be at least 0.01")
    return amount


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def optional_date(value: Any, label: str) -> Optional[str]:
    return iso_date(value, label) if value else None


def clock(value: Any, label: str) -> str:
    try:
        return dt.time.fromisoformat(str(value)).strftime("%H:%M")
    except ValueError:
        raise ValueError(f"{label} must be a time like 09:30") from None


def month(value: Any, label: str = "Month") -> str:
    text_value = str(value or "")
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", text_value):
        raise ValueError(f"{label} must look like 2026-12")
    return text_value


def month_range(period: str) -> Tuple[dt.date, dt.date]:
    year, mon = int(period[:4]), int(period[5:7])
    return dt.date(year, mon, 1), dt.date(year, mon, calendar.monthrange(year, mon)[1])


def next_month(period: str, step: int = 1) -> str:
    count = int(period[:4]) * 12 + int(period[5:7]) - 1 + step
    return f"{count // 12:04d}-{count % 12 + 1:02d}"


def days_between(start: dt.date, end: dt.date) -> List[dt.date]:
    return [start + dt.timedelta(days=n) for n in range((end - start).days + 1)]


def choice(value: Any, label: str, allowed: Iterable[str]) -> str:
    options = list(allowed)
    if value not in options:
        raise ValueError(f"{label} must be one of: {', '.join(options)}")
    return str(value)


def required(data: Dict[str, Any], **labels: str) -> None:
    missing = [label for key, label in labels.items() if data.get(key) in (None, "", [])]
    if missing:
        raise ValueError(f"Please fill in: {', '.join(missing)}")


def text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def flag(value: Any) -> int:
    return 1 if value in (True, 1, "1", "true", "yes", "on") else 0


def age_on(born: Optional[str], day: dt.date) -> Optional[int]:
    if not born:
        return None
    b = dt.date.fromisoformat(born)
    return day.year - b.year - ((day.month, day.day) < (b.month, b.day))


def decode_file(data: Dict[str, Any]) -> Tuple[bytes, str, str]:
    """Read an uploaded file sent as base64. Returns its bytes, name and type."""
    kind = choice(data.get("content_type"), "File type", sorted(FILE_TYPES))
    try:
        raw = base64.b64decode(str(data.get("content") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The file did not arrive in one piece. Please try again") from None
    if not raw:
        raise ValueError("The file is empty")
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("The file is larger than 5 MB")
    return raw, text(data.get("filename"))[:120] or "file", kind


class HRBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.tenancy = services["tenancy"]
        self.numbering = services["custom_fields"]
        self.storage = services["storage"]
        self.finance = services["finance"]

    # ── Storage ────────────────────────────────────────────────────────────
    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [self._store(v) for v in values.values()])

    def _update(self, table: str, tid: str, row_id: str, values: Dict[str, Any], key: str = "id") -> None:
        sets = ", ".join(f"{c} = ?" for c in values)
        self.db.execute(f"UPDATE {table} SET {sets} WHERE tenant_id = ? AND {key} = ?", [self._store(v) for v in values.values()] + [tid, row_id])

    @staticmethod
    def _store(value: Any) -> Any:
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (list, dict)):
            return json.dumps(value, default=lambda v: format(v, "f"))
        return int(value) if isinstance(value, bool) else value

    def _get(self, table: str, tid: str, row_id: Any, label: str, cid: Optional[str] = None) -> Dict[str, Any]:
        row = self.db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND id = ?", (tid, str(row_id or "")))
        if not row or (cid is not None and row["company_id"] != cid):
            raise KeyError(f"{label} not found")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _between(self, table: str, tid: str, column: str, start: str, end: str, **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ? AND {column} >= ? AND {column} <= ?{clause} ORDER BY {column}", [tid, start, end, *where.values()])

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        """Audit logs are open to more people than payroll, so never pass pay or personal details in values."""
        self.audit.log(tid, actor, f"hrms.{action}", entity, entity_id, new_values=values)

    def _user_name(self, tid: str, user_id: Optional[str]) -> str:
        return (self.auth.get_user(tid, user_id) or {}).get("full_name", "") if user_id else ""

    def _letterhead(self, tid: str, cid: str) -> Dict[str, str]:
        """The company's name and address, for payslips and letters."""
        c = self.tenancy.get_company(tid, cid) or {}
        a = c.get("address") or {}
        place = " ".join(str(x) for x in (a.get("city"), a.get("pincode")) if x)
        return {"company": c.get("legal_name") or c.get("name", ""), "company_address": ", ".join(str(x) for x in (a.get("line1"), a.get("line2"), place, a.get("state")) if x)}

    def _notify(self, tid: str, user_id: Optional[str], subject: str, body: str) -> None:
        """Tell someone through the notification module, when it is installed. Keep pay details out."""
        if user_id:
            self.events.publish(events_schema.NOTIFICATION_DISPATCH, {
                "channel": "in_app", "recipient": user_id, "subject": subject, "body": body, "metadata": {"module": "hrms"}}, tenant_id=tid)

    # ── Settings and rules ─────────────────────────────────────────────────
    def get_settings(self, tid: str, cid: str) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT data_json FROM hrms_settings WHERE tenant_id = ? AND company_id = ?", (tid, cid))
        return {**DEFAULT_SETTINGS, **(json.loads(row["data_json"]) if row else {})}

    def save_settings(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        merged = self.get_settings(tid, cid)
        for key, default in DEFAULT_SETTINGS.items():
            if key not in data or key == "confirmed":
                continue
            value = data[key]
            merged[key] = bool(flag(value)) if isinstance(default, bool) else text(value) if isinstance(default, str) else float(number(value, key.replace("_", " "), -720 if key == "utc_offset_minutes" else 0, maximum=1000))
        choice(merged["unmarked_day"], "Days without a record", ("present", "absent"))
        choice(merged["pay_basis"], "Daily pay", ("calendar", "26"))
        choice(merged["outside_site"], "Check-in away from the site", ("flag", "refuse"))
        for key in ("utc_offset_minutes", "leave_year_start", "late_marks_per_half_day", "overtime_minimum_minutes"):
            merged[key] = int(merged[key])
        if merged["leave_year_start"] not in range(1, 13):
            raise ValueError("The leave year must start in a month from 1 to 12")
        merged["confirmed"] = True
        now = utc_now_iso()
        with self.db.transaction(tid):
            self.db.execute(
                "INSERT INTO hrms_settings (tenant_id, company_id, data_json, updated_by, updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(tenant_id, company_id) DO UPDATE SET data_json = excluded.data_json, updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                (tid, cid, json.dumps(merged), actor, now))
            self._log(tid, actor, "settings.saved", "hrms_settings", cid, merged)
        return merged

    def list_rules(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Every version of every rule, oldest first. A company's own version replaces a shipped one with the same date."""
        rules = {
            (kind, state, start): {"id": None, "kind": kind, "state_code": state, "effective_from": start, "source": source, "values": values}
            for kind, state, start, source, values in DEFAULT_RULES
        }
        for r in self._rows("hrms_rules", tid, company_id=cid):
            rules[(r["kind"], r["state_code"], r["effective_from"])] = {
                "id": r["id"], "kind": r["kind"], "state_code": r["state_code"], "effective_from": r["effective_from"],
                "source": r["source"], "values": json.loads(r["values_json"])}
        return [rules[key] for key in sorted(rules)]

    def _rule(self, rules: Sequence[Dict[str, Any]], kind: str, day: str, state: str = "") -> Optional[Dict[str, Any]]:
        found = [r for r in rules if r["kind"] == kind and r["state_code"] == state and r["effective_from"] <= day]
        return found[-1]["values"] if found else None

    def today(self, tid: str, cid: str) -> dt.date:
        return self.local_now(tid, cid).date()

    def local_now(self, tid: str, cid: str) -> dt.datetime:
        """The company's wall-clock time. The server may run in another time zone."""
        offset = dt.timedelta(minutes=self.get_settings(tid, cid)["utc_offset_minutes"])
        return (dt.datetime.now(dt.timezone.utc) + offset).replace(tzinfo=None, microsecond=0)


__all__ = [
    "DEFAULT_SETTINGS", "HRBase", "STATES", "ZERO", "age_on", "choice", "clock", "days_between", "decode_file", "flag", "iso_date", "money",
    "month", "month_range", "new_id", "next_month", "number", "optional_date", "required", "round_money", "text", "to_decimal", "utc_now_iso",
]
