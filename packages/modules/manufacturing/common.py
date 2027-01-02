from __future__ import annotations

import datetime as dt
import threading
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from packages.core.utils import new_id, round_cost, round_money, round_qty, to_decimal, today_iso, utc_now_iso

ZERO = Decimal("0")

# GL accounts. 1200 and 2010 come from the default chart; the rest are created on first use.
ACC_INVENTORY = "1200"
ACC_UNBILLED = "2010"
ACC_WIP = "1210"
ACC_VARIANCE = "5220"
ACC_ABSORBED = "5300"
MFG_ACCOUNTS = [
    (ACC_WIP, "Work in Progress", "asset"),
    (ACC_VARIANCE, "Manufacturing Variance", "cogs"),
    (ACC_ABSORBED, "Production Costs Absorbed", "cogs"),
]

MFG_ROLES = {
    "ProductionManager": ["manufacturing.*", "inventory.read", "procurement.read"],
    "MachineOperator": ["manufacturing.execute"],
}

# Decimal columns, returned to callers as numbers instead of strings.
_NUMERIC_PREFIXES = ("qty", "std_", "act_", "charges_")
_NUMERIC_COLUMNS = {
    "labour_rate", "machine_rate", "overhead_rate", "efficiency_pct", "setup_minutes", "run_minutes",
    "subcontract_rate", "base_qty", "entered_qty", "formula_pct", "scrap_pct", "cost_share_pct", "unit_value",
    "value_received", "variance_posted", "wip_value", "actual_minutes", "minutes", "cost", "value",
    "lot_size", "min_lot", "safety_stock", "rate", "tax_rate", "tds_rate",
}


def present(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of a row with its decimal strings as numbers."""
    return {
        k: float(v) if isinstance(v, str) and (k in _NUMERIC_COLUMNS or k.startswith(_NUMERIC_PREFIXES)) else v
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


def positive(value: Any, label: str) -> Decimal:
    return number(value, label, ZERO, exclusive=True)


def positive_qty(value: Any, label: str) -> Decimal:
    qty = round_qty(positive(value, label))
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


# Recipes, routes and machines: small tables that a plan reads again and again, a few rows at a time.
RECIPE_TABLES = {
    "mfg_boms", "mfg_bom_lines", "mfg_bom_outputs", "mfg_item_params", "mfg_routing_ops",
    "mfg_work_centers", "mfg_machines", "mfg_shifts", "mfg_work_center_shifts",
}
_here = threading.local()


class ManufacturingBase:
    """Shared plumbing. Public write methods run in one transaction, so a failure leaves nothing half-done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.events = services["events"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.approvals = services["approvals"]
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
        return int(value) if isinstance(value, bool) else value

    @contextmanager
    def _in_bulk(self, kept: Optional[Dict[Any, Any]] = None) -> Iterator[Dict[Any, Any]]:
        """For work that only reads. Inside the block each recipe table, and the stock of all items, is read once and kept.

        The block gives what it keeps, and a later block can go on with that.
        """
        if getattr(_here, "kept", None) is not None:
            yield _here.kept
            return
        _here.kept = {} if kept is None else kept
        try:
            yield _here.kept
        finally:
            _here.kept = None

    @staticmethod
    def _once(key: Any, read: Any) -> Any:
        """What was read under this key inside `_in_bulk`, or None outside it."""
        kept = getattr(_here, "kept", None)
        if kept is None:
            return None
        if key not in kept:
            kept[key] = read()
        return kept[key]

    def _get(self, table: str, tid: str, row_id: Any, label: str, cid: Optional[str] = None) -> Dict[str, Any]:
        row = next(iter(self._rows(table, tid, id=str(row_id or ""))), None)
        if not row or (cid is not None and row["company_id"] != cid):
            raise KeyError(f"{label} not found: {row_id}")
        return row

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        ordered = f" ORDER BY {order}" if order else ""
        if where and table in RECIPE_TABLES:
            def read() -> Dict[Any, List[Dict[str, Any]]]:
                groups: Dict[Any, List[Dict[str, Any]]] = {}
                for row in self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{ordered}", [tid]):
                    groups.setdefault(tuple(row[c] for c in where), []).append(row)
                return groups
            groups = self._once((table, tid, order, tuple(where)), read)
            if groups is not None:
                return [dict(row) for row in groups.get(tuple(where.values()), [])]
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{ordered}", [tid, *where.values()])

    def _rows_by(self, table: str, tid: str, column: str, ids: Sequence[str], order: str = "") -> Dict[str, List[Dict[str, Any]]]:
        """The rows that belong to any of these, by the one they belong to."""
        found: Dict[str, List[Dict[str, Any]]] = {i: [] for i in ids}
        for at in range(0, len(ids), 500):
            some = ids[at : at + 500]
            for row in self.db.fetchall(
                f"SELECT * FROM {table} WHERE tenant_id = ? AND {column} IN ({', '.join('?' for _ in some)}){' ORDER BY ' + order if order else ''}", [tid, *some],
            ):
                found[row[column]].append(row)
        return found

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"manufacturing.{action}", entity, entity_id, new_values=values)

    # ── Master data owned by other modules ─────────────────────────────────
    def _item(self, tid: str, cid: str, item_id: Any) -> Dict[str, Any]:
        known = self._once(("items", tid), lambda: {r["id"]: r for r in self.db.fetchall("SELECT * FROM inv_items WHERE tenant_id = ?", (tid,))}) or {}
        item = dict(known.get(item_id) or {}) or self.inventory.get_item(tid, str(item_id or ""))
        if not item or item["company_id"] != cid:
            raise KeyError(f"Item not found: {item_id}")
        return item

    def _balance(self, tid: str, cid: str, item_id: str, warehouse_id: Optional[str] = None) -> Dict[str, Any]:
        """An item's stock."""
        known = self._once(("stock", tid, cid, warehouse_id), lambda: self.inventory.get_stock_balances(tid, cid, warehouse_id)) or {}
        return known.get(item_id) or self.inventory.get_stock_balance(tid, cid, item_id, warehouse_id)

    def _label_items(self, tid: str, rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Present rows with sku, item_name and uom added."""
        cache: Dict[str, Dict[str, Any]] = {}
        out = []
        for row in rows:
            iid = row["item_id"]
            if iid not in cache:
                cache[iid] = self.inventory.get_item(tid, iid) or {}
            item = cache[iid]
            out.append({**present(row), "sku": item.get("sku", iid), "item_name": item.get("name", ""), "uom": item.get("uom", "")})
        return out

    def _warehouse(self, tid: str, cid: str, warehouse_id: Optional[str], default_code: str = "MAIN") -> str:
        for wh in self.inventory.list_warehouses(tid, cid):
            if (warehouse_id and wh["id"] == warehouse_id) or (not warehouse_id and wh["code"] == default_code):
                return str(wh["id"])
        raise KeyError(f"Warehouse not found: {warehouse_id or default_code}")

    def _vendor(self, tid: str, cid: str, vendor_id: Any) -> Dict[str, Any]:
        for vendor in self.services["procurement"].list_vendors(tid, cid):
            if vendor["id"] == vendor_id:
                return vendor
        raise KeyError(f"Vendor not found: {vendor_id}")

    # ── Stock and ledger postings ──────────────────────────────────────────
    def _move(
        self, tid: str, cid: str, item: Dict[str, Any], warehouse_id: str, qty: Decimal, movement_type: str,
        ref: Tuple[str, str], actor: str, unit_cost: Optional[Decimal] = None, batch_no: Optional[str] = None,
        serial_nos: Optional[List[str]] = None, expiry_date: Optional[str] = None,
    ) -> Decimal:
        """Move stock and return the absolute value the stock ledger recorded, so the GL can match it exactly."""
        if item["track_batch"] and not batch_no:
            raise ValueError(f"{item['sku']} is batch-tracked: enter a batch number")
        serials: List[Optional[str]] = [None]
        if item["track_serial"]:
            given = [str(s).strip() for s in (serial_nos or []) if str(s).strip()]
            if len(set(given)) != len(given) or Decimal(len(given)) != abs(qty):
                raise ValueError(f"{item['sku']} is serial-tracked: enter {abs(qty).normalize():f} different serial numbers")
            serials = list(given)
        step = qty / len(serials)
        total = ZERO
        for serial in serials:
            entry = self.inventory.record_stock_movement(
                tid, cid, item["id"], warehouse_id, float(step),
                unit_cost=float(unit_cost) if unit_cost is not None else None,
                movement_type=movement_type, batch_no=batch_no or None, serial_no=serial,
                ref_type=ref[0], ref_id=ref[1], actor_id=actor, expiry_date=expiry_date or None,
            )
            total += abs(to_decimal(entry["total_value"]))
        return total

    def _journal(self, tid: str, cid: str, entries: List[Tuple[str, Decimal]], description: str, ref: Tuple[str, str],
                 actor: str, cost_center_id: Optional[str] = None) -> Optional[str]:
        """Post signed amounts (debits positive, credits negative). Returns None when everything is zero."""
        self.ensure_accounts(tid, cid)
        lines = [
            {
                "account_code": code,
                "debit": float(amount) if amount > 0 else 0,
                "credit": float(-amount) if amount < 0 else 0,
                "cost_center_id": cost_center_id,
            }
            for code, amount in ((c, round_money(a)) for c, a in entries)
            if amount != 0
        ]
        if not lines:
            return None
        return self.finance.post_journal_entry(tid, cid, lines, description, ref_type=ref[0], ref_id=ref[1], actor_id=actor)["id"]

    def ensure_accounts(self, tid: str, cid: str) -> None:
        existing = {a["code"] for a in self.finance.list_accounts(tid, cid)}
        for code, name, kind in MFG_ACCOUNTS:
            if code not in existing:
                self.finance.create_account(tid, cid, code, name, kind)

    def ensure_roles(self, tid: str) -> List[str]:
        existing = {r["name"] for r in self.auth.list_roles(tid)}
        created = [name for name in MFG_ROLES if name not in existing]
        for name in created:
            self.auth.create_role(tid, name, MFG_ROLES[name], "Created by Manufacturing")
        return created


__all__ = [
    "ACC_ABSORBED", "ACC_INVENTORY", "ACC_UNBILLED", "ACC_VARIANCE", "ACC_WIP", "ManufacturingBase", "ZERO",
    "choice", "iso_date", "new_id", "number", "positive", "positive_qty", "present", "required", "round_cost", "round_money",
    "round_qty", "to_decimal", "today_iso",
]
