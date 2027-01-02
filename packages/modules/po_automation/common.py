from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from packages.core.utils import new_id, to_decimal, utc_now_iso

ROBOT = "po_automation"  # stands for the app itself. It is no user, so it can never approve anything

SEND = "po_automation.send"  # the only thing a key made here may do

DEFAULTS: Dict[str, Any] = {
    "automatic": False,             # carry out orders that pass every limit without asking
    "max_value": 100000,            # with GST
    "price_pct": 1,                 # how far a price may be from the price list
    "match_score": 95,              # how sure every line has to be
    "new_customers": False,         # let a customer's first order through
    "late_orders": False,           # let orders through that can't make the asked date
    "ai_orders": False,             # let orders through that AI read from a PDF or picture
    "purchases_wait": True,         # purchase orders made without a person wait for approval, whatever their value
    "pack_days": 1,                 # days from ready to dispatch
}


class PoaBase:
    """Shared plumbing. Each public write runs in one transaction, so a failure leaves nothing half done."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self.db = services["db"]
        self.audit = services["audit"]
        self.auth = services["auth"]
        self.storage = services["storage"]
        self.numbering = services["custom_fields"]
        self.finance = services["finance"]
        self.inventory = services["inventory"]
        self.sales = services["sales"]
        self.procurement = services["procurement"]
        self.mfg = services["manufacturing"]

    def _insert(self, table: str, values: Dict[str, Any]) -> None:
        self.db.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})", [_store(v) for v in values.values()])

    def _update(self, table: str, tid: str, row_id: str, values: Dict[str, Any]) -> None:
        self.db.execute(f"UPDATE {table} SET {', '.join(f'{c} = ?' for c in values)} WHERE tenant_id = ? AND id = ?", [_store(v) for v in values.values()] + [tid, row_id])

    def _rows(self, table: str, tid: str, order: str = "", **where: Any) -> List[Dict[str, Any]]:
        clause = "".join(f" AND {c} = ?" for c in where)
        return self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ?{clause}{' ORDER BY ' + order if order else ''}", [tid, *where.values()])

    def _item(self, tid: str, cid: str, item_id: Any) -> Dict[str, Any]:
        item = self.db.fetchone("SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, str(item_id or "")))
        if not item:
            raise KeyError("Item not found")
        return item

    def _customer(self, tid: str, cid: str, customer_id: Any) -> Dict[str, Any]:
        row = self.db.fetchone("SELECT * FROM sales_customers WHERE tenant_id = ? AND company_id = ? AND id = ?", (tid, cid, str(customer_id or "")))
        if not row:
            raise KeyError("Customer not found")
        return row

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"po_automation.{action}", entity, entity_id, new_values=values)

    # ── Limits ────────────────────────────────────────────────────────────
    def settings(self, tid: str, cid: str) -> Dict[str, Any]:
        rows = self._rows("poa_settings", tid, company_id=cid)
        saved = json.loads(rows[0]["values_json"]) if rows else {}
        return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}

    def save_settings(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            before = self.settings(tid, cid)
            after = dict(before)
            for key, value in data.items():
                if key not in DEFAULTS:
                    continue
                if isinstance(DEFAULTS[key], bool):
                    if not isinstance(value, bool):
                        raise ValueError("Choose yes or no")
                    after[key] = value
                    continue
                label, low, high = {"max_value": ("The largest order", 0, 10**10), "price_pct": ("The price difference", 0, 100), "match_score": ("How sure a match has to be", 50, 100),
                                    "pack_days": ("Days to pack", 0, 60)}[key]
                amount = decimal(value, label)
                if not low <= amount <= high:
                    raise ValueError(f"{label} should be from {low} to {high}")
                after[key] = int(amount) if key in ("match_score", "pack_days") else float(amount)
            self.db.execute("DELETE FROM poa_settings WHERE tenant_id = ? AND company_id = ?", (tid, cid))
            self._insert("poa_settings", {"id": new_id("pas"), "tenant_id": tid, "company_id": cid, "values_json": after, "updated_by": actor, "updated_at": utc_now_iso()})
            self._log(tid, actor, "limits_changed", "poa_settings", cid, {k: v for k, v in after.items() if before[k] != v})
        return after


def decimal(value: Any, label: str) -> Decimal:
    try:
        found = to_decimal(value)
    except InvalidOperation:
        raise ValueError(f"{label} should be a number") from None
    if isinstance(value, bool) or not found.is_finite():
        raise ValueError(f"{label} should be a number")
    return found


def _store(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return int(value) if isinstance(value, bool) else value
