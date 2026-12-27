from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from packages.core.utils import new_id, round_money, round_qty, to_decimal, today_iso, utc_now_iso

ZERO = Decimal("0")

ACC_INVENTORY = "1200"
ACC_PAYABLE = "2000"
ACC_LOSS = "5100"  # Inventory Variance / Shrinkage

QMS_ROLES = {
    "QualityManager": ["qms.*", "inventory.read", "manufacturing.read"],
    "QualityInspector": ["qms.read", "qms.inspect"],
}

# Decimal columns, returned to callers as numbers instead of strings.
_NUMERIC_COLUMNS = {"target", "min_value", "max_value", "sample_value", "sample_qty", "held_qty", "unit_cost", "loss_value"}


def present(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of a row with its decimal strings as numbers."""
    return {
        k: float(v) if isinstance(v, str) and v and (k in _NUMERIC_COLUMNS or k == "qty" or k.startswith("qty_")) else v
        for k, v in row.items()
    }


def plain(value: Any) -> str:
    """A decimal without trailing zeros, for messages."""
    text = format(to_decimal(value), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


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


def positive_qty(value: Any, label: str) -> Decimal:
    qty = round_qty(number(value, label, ZERO, exclusive=True))
    if qty <= 0:
        raise ValueError(f"{label} is smaller than the 4 decimals that stock can hold")
    return qty


def iso_date(value: Any, label: str) -> str:
    try:
        return dt.date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{label} must be a date like 2026-12-31") from None


def choice(value: Any, label: str, allowed: Sequence[str]) -> str:
    if value not in allowed:
        raise ValueError(f"{label} must be one of: {', '.join(allowed)}")
    return str(value)


def required(data: Dict[str, Any], *keys: str) -> None:
    missing = [k for k in keys if data.get(k) in (None, "", [])]
    if missing:
        raise ValueError(f"Missing: {', '.join(missing)}")


def text(value: Any) -> str:
    return str(value or "").strip()


def text_list(value: Any) -> List[str]:
    """Accept a list, or one comma-separated string."""
    parts = value.split(",") if isinstance(value, str) else (value or [])
    return [text(p) for p in parts if text(p)]


class QualityBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.numbering = services["custom_fields"]
        self.finance = services["finance"]
        self.inventory = services["inventory"]

    def now(self) -> str:
        return utc_now_iso()

    # ── Storage ────────────────────────────────────────────────────────────
    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        self.db.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", [self._store(v) for v in values.values()])

    def _update(self, table: str, tid: str, row_id: str, values: Dict[str, Any]) -> None:
        sets = ", ".join(f"{c} = ?" for c in values)
        self.db.execute(
            f"UPDATE {table} SET {sets} WHERE tenant_id = ? AND id = ?",
            [self._store(v) for v in values.values()] + [tid, row_id],
        )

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
            raise KeyError(f"{label} not found: {row_id}")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(
            f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}",
            [tid, *where.values()],
        )

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"qms.{action}", entity, entity_id, new_values=values)

    def _user_name(self, tid: str, user_id: Optional[str]) -> str:
        return (self.auth.get_user(tid, user_id) or {}).get("full_name", user_id) if user_id else ""

    # ── Master data owned by other modules ─────────────────────────────────
    def _item(self, tid: str, cid: str, item_id: Any) -> Dict[str, Any]:
        item = self.inventory.get_item(tid, str(item_id or ""))
        if not item or item["company_id"] != cid:
            raise KeyError(f"Item not found: {item_id}")
        return item

    def _label(self, tid: str, rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Present rows with sku, item_name and uom added. Rows without an item get blanks."""
        cache: Dict[str, Dict[str, Any]] = {}
        out = []
        for row in rows:
            iid = row.get("item_id") or ""
            if iid not in cache:
                cache[iid] = (self.inventory.get_item(tid, iid) if iid else None) or {}
            item = cache[iid]
            out.append({**present(row), "sku": item.get("sku", iid), "item_name": item.get("name", ""), "uom": item.get("uom", "")})
        return out

    def _warehouse(self, tid: str, cid: str, warehouse_id: Optional[str], default_code: str = "MAIN") -> str:
        for wh in self.inventory.list_warehouses(tid, cid):
            if (warehouse_id and wh["id"] == warehouse_id) or (not warehouse_id and wh["code"] == default_code):
                return str(wh["id"])
        raise KeyError(f"Warehouse not found: {warehouse_id or default_code}")

    def _quarantine_warehouses(self, tid: str, cid: str) -> List[str]:
        return [w["id"] for w in self.inventory.list_warehouses(tid, cid) if w["warehouse_type"] == "quarantine"]

    def _parties(self, tid: str, cid: str, kind: str) -> List[Dict[str, Any]]:
        """Vendors or customers, or nothing when the module that owns them is not installed."""
        if kind == "vendor":
            owner = self.services.get("procurement")
            return owner.list_vendors(tid, cid) if owner else []
        owner = self.services.get("sales")
        return owner.list_customers(tid, cid) if owner else []

    def _party_name(self, tid: str, cid: str, kind: str, party_id: Optional[str]) -> str:
        return next((p["name"] for p in self._parties(tid, cid, kind) if p["id"] == party_id), "") if party_id else ""

    # ── Stock and ledger postings ──────────────────────────────────────────
    def _batch_ledger(self, tid: str, cid: str, item_id: str, batch_no: str) -> List[Dict[str, Any]]:
        """Every movement of a batch, oldest first. The ledger lists the newest first."""
        return [e for e in reversed(self.inventory.list_ledger(tid, cid, item_id, limit=1_000_000)) if e["batch_no"] == batch_no]

    def _on_hand(self, tid: str, cid: str, item_id: str, warehouse_id: str, batch_no: Optional[str]) -> Decimal:
        total = to_decimal(self.inventory.get_stock_balance(tid, cid, item_id, warehouse_id, include_quarantine=True)["on_hand"])
        if batch_no:
            in_batch = sum((to_decimal(e["qty_delta"]) for e in self._batch_ledger(tid, cid, item_id, batch_no) if e["warehouse_id"] == warehouse_id), ZERO)
            total = min(total, in_batch)
        return max(ZERO, total)

    def _transfer(self, tid: str, cid: str, item_id: str, source: str, target: str, qty: Decimal, batch_no: Optional[str],
                  serials: List[str], ref: Tuple[str, str], actor: str) -> None:
        """Move stock between warehouses at its current cost, so the general ledger does not change."""
        if qty <= 0 or source == target:
            return
        for serial, step in self._steps(qty, serials):
            common = {"batch_no": batch_no or None, "serial_no": serial, "ref_type": ref[0], "ref_id": ref[1], "actor_id": actor}
            out = self.inventory.record_stock_movement(tid, cid, item_id, source, -float(step), movement_type="transfer_out", **common)
            self.inventory.record_stock_movement(tid, cid, item_id, target, float(step), unit_cost=float(out["unit_cost"]),
                                                 movement_type="transfer_in", **common)

    def _remove(self, tid: str, cid: str, item_id: str, warehouse_id: str, qty: Decimal, batch_no: Optional[str],
                serials: List[str], ref: Tuple[str, str], actor: str) -> Decimal:
        """Take stock out for good and return its ledger value."""
        value = ZERO
        for serial, step in self._steps(qty, serials):
            entry = self.inventory.record_stock_movement(
                tid, cid, item_id, warehouse_id, -float(step), movement_type="adjustment", batch_no=batch_no or None,
                serial_no=serial, ref_type=ref[0], ref_id=ref[1], actor_id=actor,
            )
            value += abs(to_decimal(entry["total_value"]))
        return value

    @staticmethod
    def _steps(qty: Decimal, serials: List[str]) -> List[Tuple[Optional[str], Decimal]]:
        return [(s, Decimal(1)) for s in serials] if serials and Decimal(len(serials)) == qty else [(None, qty)]

    def _journal(self, tid: str, cid: str, entries: List[Tuple[str, Decimal]], description: str, ref: Tuple[str, str], actor: str) -> Optional[str]:
        """Post signed amounts (debits positive, credits negative). Returns None when everything is zero."""
        self.finance.ensure_default_coa(tid, cid)
        lines = [
            {"account_code": code, "debit": float(amount) if amount > 0 else 0, "credit": float(-amount) if amount < 0 else 0}
            for code, amount in ((c, round_money(a)) for c, a in entries) if amount != 0
        ]
        if not lines:
            return None
        return self.finance.post_journal_entry(tid, cid, lines, description, ref_type=ref[0], ref_id=ref[1], actor_id=actor)["id"]


__all__ = [
    "ACC_INVENTORY", "ACC_LOSS", "ACC_PAYABLE", "QMS_ROLES", "QualityBase", "ZERO", "choice", "iso_date", "new_id", "number",
    "plain", "positive_qty", "present", "required", "round_money", "round_qty", "text", "text_list", "to_decimal", "today_iso",
]
