from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Set

from packages.contracts import events_schema
from packages.contracts.finance_contract import FinanceContract
from packages.contracts.inventory_contract import InventoryContract
from packages.core.audit import AuditService
from packages.core.custom_fields import CustomFieldService
from packages.core.db.base import DatabaseAdapter
from packages.core.events import EventBus
from packages.core.record_updates import ensure_unique, flag, required_text, text, update_record
from packages.core.utils import cost_float, money_float, new_id, qty_float, round_cost, round_money, round_qty, to_decimal, utc_now_iso

DEFAULT_UOMS = [
    ("PCS", "Pieces"),
    ("BOX", "Box"),
    ("KG", "Kilogram"),
    ("GM", "Gram"),
    ("LTR", "Litre"),
    ("MTR", "Meter"),
    ("SET", "Set"),
    ("DZ", "Dozen"),
]


class InventoryService(InventoryContract):
    """Multi-warehouse WMS, Batch/FEFO, Serials, FIFO/LIFO/Weighted Avg valuation, ATP & Cycle Counts."""

    def __init__(
        self,
        db: DatabaseAdapter,
        events: EventBus,
        audit: AuditService,
        custom_fields: CustomFieldService,
        finance: Optional[FinanceContract] = None,
    ) -> None:
        self.db = db
        self.events = events
        self.audit = audit
        self.custom_fields = custom_fields
        self.finance = finance
        self._seed_uoms()

    def _seed_uoms(self) -> None:
        for code, name in DEFAULT_UOMS:
            self.db.execute(
                "INSERT INTO inv_uoms (code, name) VALUES (?, ?) ON CONFLICT(code) DO NOTHING",
                (code, name),
            )

    def set_uom_conversion(self, tenant_id: str, from_uom: str, to_uom: str, factor: float) -> Dict[str, Any]:
        cid = new_id("uomc")
        self.db.execute(
            "INSERT INTO inv_uom_conversions (id, tenant_id, from_uom, to_uom, factor) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(tenant_id, from_uom, to_uom) DO UPDATE SET factor = excluded.factor",
            (cid, tenant_id, from_uom.upper(), to_uom.upper(), str(to_decimal(factor))),
        )
        row = self.db.fetchone(
            "SELECT * FROM inv_uom_conversions WHERE tenant_id = ? AND from_uom = ? AND to_uom = ?",
            (tenant_id, from_uom.upper(), to_uom.upper()),
        )
        assert row is not None
        return row

    def convert_uom(self, tenant_id: str, qty: float, from_uom: str, to_uom: str) -> float:
        fu, tu = from_uom.upper(), to_uom.upper()
        if fu == tu:
            return qty_float(qty)
        row = self.db.fetchone(
            "SELECT factor FROM inv_uom_conversions WHERE tenant_id = ? AND from_uom = ? AND to_uom = ?",
            (tenant_id, fu, tu),
        )
        if row:
            return qty_float(to_decimal(qty) * to_decimal(row["factor"]))
        rev = self.db.fetchone(
            "SELECT factor FROM inv_uom_conversions WHERE tenant_id = ? AND from_uom = ? AND to_uom = ?",
            (tenant_id, tu, fu),
        )
        if rev and to_decimal(rev["factor"]) > 0:
            return qty_float(to_decimal(qty) / to_decimal(rev["factor"]))
        raise ValueError(f"No UOM conversion configured for {fu} -> {tu}")

    # ── Item Master ────────────────────────────────────────────────────────
    def create_item(
        self,
        tenant_id: str,
        company_id: str,
        sku: str,
        name: str,
        category: str = "General",
        uom: str = "PCS",
        standard_cost: float = 0.0,
        selling_price: float = 0.0,
        tax_rate: float = 18.0,
        hsn_sac: str = "",
        barcode: str = "",
        valuation_method: str = "weighted_avg",
        reorder_level: float = 0.0,
        safety_stock: float = 0.0,
        track_batch: bool = False,
        track_serial: bool = False,
        item_type: str = "stock",
        lead_time_days: int = 7,
        can_be_sold: bool = True,
    ) -> Dict[str, Any]:
        iid = new_id("itm")
        ensure_unique(self.db, "inv_items", "Item", tenant_id, company_id, "sku", sku.upper().strip())
        self.db.execute(
            "INSERT INTO inv_items (id, tenant_id, company_id, sku, name, category, item_type, uom, hsn_sac, barcode, "
            "tax_rate, standard_cost, selling_price, valuation_method, reorder_level, safety_stock, lead_time_days, "
            "track_batch, track_serial, can_be_sold, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                iid, tenant_id, company_id, sku.upper().strip(), name.strip(), category, item_type, uom.upper(),
                hsn_sac, barcode or sku.upper().strip(), str(round_money(tax_rate)),
                str(round_cost(standard_cost)), str(round_money(selling_price)), valuation_method,
                reorder_level, safety_stock, lead_time_days, 1 if track_batch else 0, 1 if track_serial else 0, 1 if can_be_sold else 0,
                utc_now_iso(),
            ),
        )
        item = self.get_item(tenant_id, iid)
        assert item is not None
        return item

    def update_item(self, tenant_id: str, company_id: str, item_id: str, changes: Dict[str, Any], actor_id: str = "system") -> Dict[str, Any]:
        def method(value: Any) -> str:
            if value not in ("weighted_avg", "FIFO", "LIFO", "standard"):
                raise ValueError(f"Unknown valuation method '{value}'")
            return str(value)

        fields = {
            "sku": lambda v: required_text("Item code")(v).upper(),
            "name": required_text("Name"),
            "uom": lambda v: required_text("Unit")(v).upper(),
            "valuation_method": method,
            "standard_cost": lambda v: str(round_cost(v)),
            **{f: lambda v: str(round_money(v)) for f in ("tax_rate", "selling_price")},
            **{f: text for f in ("category", "hsn_sac", "barcode")},
            **{f: float for f in ("reorder_level", "safety_stock")},
            "lead_time_days": int,
            **{f: flag for f in ("track_batch", "track_serial", "is_active", "can_be_sold")},
        }
        with self.db.transaction(tenant_id):
            old = self.db.fetchone("SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, item_id))
            fixed = {"uom": "unit", "valuation_method": "valuation method", "track_batch": "batch tracking", "track_serial": "serial tracking"}
            changed = [label for f, label in fixed.items() if old and f in changes and str(fields[f](changes[f])) != str(old[f])]
            if changed and self.db.fetchone("SELECT id FROM inv_stock_ledger WHERE tenant_id = ? AND item_id = ? LIMIT 1", (tenant_id, item_id)):
                raise ValueError(f"The {' and '.join(changed)} can't change once the item has stock movements. Make a new item instead")
            return update_record(self.db, self.audit, "inv_items", "Item", tenant_id, company_id, item_id, changes, fields, actor_id, unique="sku")

    def get_item(self, tenant_id: str, item_id: str) -> Optional[Dict[str, Any]]:
        return self.db.fetchone(
            "SELECT * FROM inv_items WHERE tenant_id = ? AND (id = ? OR sku = ? OR barcode = ?)",
            (tenant_id, item_id, item_id.upper(), item_id),
        )

    def list_items(self, tenant_id: str, company_id: str, warehouse_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Every item with its stock, in one warehouse when ``warehouse_id`` is given."""
        items = self.db.fetchall(
            "SELECT * FROM inv_items WHERE tenant_id = ? AND company_id = ? ORDER BY sku ASC",
            (tenant_id, company_id),
        )
        balance = self._all_stock(tenant_id, company_id)
        for it in items:
            total_bal = balance(it["id"], warehouse_id, include_quarantine=True)
            atp_bal = balance(it["id"], warehouse_id)
            it["on_hand"] = total_bal["on_hand"]
            it["reserved"] = atp_bal["reserved"]
            it["available"] = atp_bal["available"]
            it["stock_value"] = total_bal["stock_value"]
        return items

    # ── Warehouses & Bins ──────────────────────────────────────────────────
    def ensure_default_warehouses(self, tenant_id: str, company_id: str) -> Dict[str, Dict[str, Any]]:
        defaults = [
            ("MAIN", "Main Warehouse", "standard"),
            ("TRANSIT", "In-Transit Warehouse", "transit"),
            ("QUAR", "Quarantine / QC Hold", "quarantine"),
            ("SCRAP", "Scrap & Rejection", "scrap"),
        ]
        result: Dict[str, Dict[str, Any]] = {}
        there = {r["code"]: r for r in self.db.fetchall("SELECT * FROM inv_warehouses WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))}
        for code, name, wtype in defaults:
            result[code] = there.get(code) or self.create_warehouse(tenant_id, company_id, code, name, warehouse_type=wtype)
        return result

    def create_warehouse(
        self,
        tenant_id: str,
        company_id: str,
        code: str,
        name: str,
        warehouse_type: str = "standard",
        city: str = "",
        branch_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        wid = new_id("wh")
        self.db.execute(
            "INSERT INTO inv_warehouses (id, tenant_id, company_id, code, name, warehouse_type, branch_id, city, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
            (wid, tenant_id, company_id, code.upper().strip(), name.strip(), warehouse_type, branch_id, city, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM inv_warehouses WHERE id = ?", (wid,))
        assert row is not None
        return row

    def list_warehouses(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        self.ensure_default_warehouses(tenant_id, company_id)
        return self.db.fetchall(
            "SELECT * FROM inv_warehouses WHERE tenant_id = ? AND company_id = ? ORDER BY code ASC",
            (tenant_id, company_id),
        )

    def create_bin(self, tenant_id: str, warehouse_id: str, code: str, zone: str = "A", aisle: str = "01", rack: str = "01", shelf: str = "01") -> Dict[str, Any]:
        bid = new_id("bin")
        self.db.execute(
            "INSERT INTO inv_bins (id, tenant_id, warehouse_id, code, zone, aisle, rack, shelf) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (bid, tenant_id, warehouse_id, code.upper(), zone, aisle, rack, shelf),
        )
        row = self.db.fetchone("SELECT * FROM inv_bins WHERE id = ?", (bid,))
        assert row is not None
        return row

    # ── Stock Ledger & Valuation Engine ────────────────────────────────────
    def _compute_valuation_rate(self, tenant_id: str, company_id: str, item: Dict[str, Any], warehouse_id: str, qty_delta: Decimal, unit_cost: Decimal) -> Decimal:
        method = item.get("valuation_method", "weighted_avg")
        if method == "standard":
            return round_cost(item.get("standard_cost", 0))
        if qty_delta <= 0:
            last = self.db.fetchone(
                "SELECT valuation_rate_after FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? "
                "ORDER BY seq DESC, created_at DESC LIMIT 1",
                (tenant_id, company_id, item["id"], warehouse_id),
            )
            return round_cost(last["valuation_rate_after"]) if last else round_cost(item.get("standard_cost", 0))
        rows = self.db.fetchall(
            "SELECT qty_delta, total_value FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ?",
            (tenant_id, company_id, item["id"], warehouse_id),
        )
        cur_qty = sum((to_decimal(r["qty_delta"]) for r in rows), Decimal("0"))
        cur_val = sum((to_decimal(r["total_value"]) for r in rows), Decimal("0"))
        new_qty = cur_qty + qty_delta
        if new_qty <= 0:
            return round_cost(unit_cost)
        return round_cost((cur_val + qty_delta * unit_cost) / new_qty)

    def _fifo_lifo_issue_cost(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        issue_qty: Decimal,
        method: str,
        batch_no: Optional[str] = None,
    ) -> Decimal:
        order = "ASC" if method == "FIFO" else "DESC"
        inbounds: List[Dict[str, Any]] = []
        if batch_no:
            inbounds = self.db.fetchall(
                f"SELECT id, remaining_qty, unit_cost FROM inv_stock_ledger "
                f"WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND batch_no = ? AND CAST(remaining_qty AS REAL) > 0 "
                f"ORDER BY seq {order}, created_at {order}",
                (tenant_id, company_id, item_id, warehouse_id, batch_no),
            )
        if not inbounds:
            inbounds = self.db.fetchall(
                f"SELECT id, remaining_qty, unit_cost FROM inv_stock_ledger "
                f"WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND CAST(remaining_qty AS REAL) > 0 "
                f"ORDER BY seq {order}, created_at {order}",
                (tenant_id, company_id, item_id, warehouse_id),
            )
        if not inbounds:
            return Decimal("0.000000")
        remaining = issue_qty
        cost_acc = Decimal("0")
        for row in inbounds:
            avail = to_decimal(row["remaining_qty"])
            take = min(avail, remaining)
            cost_acc += take * to_decimal(row["unit_cost"])
            new_rem = round_qty(avail - take)
            self.db.execute(
                "UPDATE inv_stock_ledger SET remaining_qty = ? WHERE tenant_id = ? AND id = ?",
                (str(new_rem), tenant_id, row["id"]),
            )
            remaining -= take
            if remaining <= 0:
                break
        if remaining > 0:
            cost_acc += remaining * to_decimal(inbounds[-1]["unit_cost"])
        return round_cost(cost_acc / issue_qty)

    def _shortage(self, tenant_id: str, item: Dict[str, Any], warehouse_id: str, there: Any, needed: Any, balance: Optional[Dict[str, Any]] = None) -> str:
        """Say what is missing and where, in words a storekeeper can act on."""
        def amount(value: Any) -> str:
            return f"{round_qty(value).normalize():f}"

        row = self.db.fetchone("SELECT name FROM inv_warehouses WHERE tenant_id = ? AND id = ?", (tenant_id, warehouse_id))
        place = row["name"] if row else "this warehouse"
        held = []
        if balance and balance["reserved"]:
            held.append(f"{amount(balance['reserved'])} set aside for orders")
        if balance and balance["quarantined"]:
            held.append(f"{amount(balance['quarantined'])} on quality hold")
        reason = f" ({', '.join(held)})" if held else ""
        free = " free" if held else ""
        return f"Only {amount(there)} {item['uom']} of {item['name']}{free} in {place}{reason}, {amount(needed)} needed"

    def record_stock_movement(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        qty_delta: float,
        unit_cost: Optional[float] = None,
        movement_type: str = "adjustment",
        batch_no: Optional[str] = None,
        serial_no: Optional[str] = None,
        ref_type: Optional[str] = None,
        ref_id: Optional[str] = None,
        bin_id: Optional[str] = None,
        actor_id: Optional[str] = None,
        expiry_date: Optional[str] = None,
    ) -> Dict[str, Any]:
        qty = round_qty(qty_delta)
        if qty == 0:
            raise ValueError("qty_delta cannot be zero")

        low_stock_event: Optional[Dict[str, Any]] = None
        with self.db.transaction(tenant_id):
            item = self.get_item(tenant_id, item_id)
            if not item:
                raise KeyError(f"Item not found: {item_id}")
            self.db.lock_row("inv_items", tenant_id, item["id"])

            wh = self.db.fetchone(
                "SELECT id, warehouse_type FROM inv_warehouses WHERE tenant_id = ? AND id = ?",
                (tenant_id, warehouse_id),
            )
            if wh and wh["warehouse_type"] == "quarantine":
                if movement_type in ("sale", "issue", "production", "production_issue"):
                    raise ValueError(f"Movement type '{movement_type}' is not allowed in a quarantine warehouse")

            if qty < 0 and int(item.get("track_batch") or 0) == 1 and movement_type not in ("transfer_out", "adjustment", "cycle_count"):
                if not batch_no:
                    raise ValueError(f"batch_no is required to issue batch-tracked item {item['sku']}")

            if batch_no:
                batch = self.db.fetchone(
                    "SELECT * FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND batch_no = ?",
                    (tenant_id, item["id"], batch_no),
                )
                if batch and batch["status"] == "quarantined" and qty < 0 and movement_type not in ("transfer_out", "adjustment"):
                    raise ValueError(f"Batch {batch_no} is quarantined and cannot be issued")
                if not batch and qty > 0:
                    self.db.execute(
                        "INSERT INTO inv_batches (id, tenant_id, company_id, item_id, batch_no, expiry_date, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
                        (new_id("bat"), tenant_id, company_id, item["id"], batch_no, expiry_date, utc_now_iso()),
                    )
                if qty < 0:
                    batch_rows = self.db.fetchall(
                        "SELECT qty_delta FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND batch_no = ?",
                        (tenant_id, company_id, item["id"], warehouse_id, batch_no),
                    )
                    batch_on_hand = sum((to_decimal(r["qty_delta"]) for r in batch_rows), Decimal("0"))
                    if (batch_on_hand + qty) < 0:
                        raise ValueError(
                            f"Insufficient stock in batch {batch_no} for {item['sku']} in warehouse {warehouse_id}: "
                            f"on_hand={batch_on_hand}, requested={abs(qty)}"
                        )

            cur_bal = self.get_stock_balance(tenant_id, company_id, item["id"], warehouse_id, include_quarantine=True)
            avail_bal = self.get_stock_balance(tenant_id, company_id, item["id"], warehouse_id, include_quarantine=False)
            on_hand = to_decimal(cur_bal["on_hand"])
            available = to_decimal(avail_bal["available"])
            if qty < 0 and (on_hand + qty) < 0:
                raise ValueError(self._shortage(tenant_id, item, warehouse_id, on_hand, abs(qty)))
            if qty < 0 and movement_type in ("sale", "issue") and (available + qty) < 0:
                raise ValueError(self._shortage(tenant_id, item, warehouse_id, available, abs(qty), avail_bal))

            method = item.get("valuation_method", "weighted_avg")
            if unit_cost is not None:
                ucost = round_cost(unit_cost)
            elif qty < 0 and method in ("FIFO", "LIFO"):
                ucost = self._fifo_lifo_issue_cost(tenant_id, company_id, item["id"], warehouse_id, abs(qty), method, batch_no=batch_no)
            else:
                ucost = round_cost(cur_bal["avg_unit_cost"] or item["standard_cost"])

            tval = round_money(qty * ucost)
            new_bal_qty = round_qty(on_hand + qty)
            if new_bal_qty == 0 and qty < 0:
                # Avoid penny residue when closing out the final unit(s)
                tval = -round_money(to_decimal(cur_bal["stock_value"]))
            val_rate = self._compute_valuation_rate(tenant_id, company_id, item, warehouse_id, qty, ucost)

            seq_row = self.db.fetchone(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ?",
                (tenant_id, company_id),
            )
            next_seq = int(seq_row["max_seq"]) + 1 if seq_row else 1
            rem_qty_str = str(qty) if qty > 0 else "0"

            lid = new_id("stk")
            self.db.execute(
                "INSERT INTO inv_stock_ledger (id, tenant_id, company_id, item_id, warehouse_id, bin_id, batch_no, serial_no, "
                "movement_type, qty_delta, remaining_qty, seq, unit_cost, total_value, balance_qty_after, valuation_rate_after, ref_type, ref_id, actor_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    lid, tenant_id, company_id, item["id"], warehouse_id, bin_id, batch_no, serial_no,
                    movement_type, str(qty), rem_qty_str, next_seq, str(ucost), str(tval), str(new_bal_qty), str(val_rate),
                    ref_type, ref_id, actor_id or "system", utc_now_iso(),
                ),
            )

            if serial_no:
                if qty > 0:
                    self.db.execute(
                        "INSERT INTO inv_serials (id, tenant_id, company_id, item_id, serial_no, warehouse_id, batch_no, status, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, 'in_stock', ?) "
                        "ON CONFLICT(tenant_id, item_id, serial_no) DO UPDATE SET "
                        "warehouse_id = excluded.warehouse_id, batch_no = excluded.batch_no, status = 'in_stock'",
                        (new_id("ser"), tenant_id, company_id, item["id"], serial_no, warehouse_id, batch_no, utc_now_iso()),
                    )
                else:
                    self.db.execute(
                        "UPDATE inv_serials SET status = 'sold' WHERE tenant_id = ? AND item_id = ? AND serial_no = ?",
                        (tenant_id, item["id"], serial_no),
                    )

            entry = self.db.fetchone("SELECT * FROM inv_stock_ledger WHERE id = ?", (lid,))
            assert entry is not None

            total_bal = self.get_stock_balance(tenant_id, company_id, item["id"])
            if float(item["reorder_level"]) > 0 and total_bal["available"] <= float(item["reorder_level"]):
                low_stock_event = {
                    "item_id": item["id"], "sku": item["sku"],
                    "available": total_bal["available"], "reorder_level": item["reorder_level"],
                }

        self.events.publish(events_schema.INVENTORY_STOCK_MOVED, entry, tenant_id=tenant_id)
        if low_stock_event:
            self.events.publish(events_schema.INVENTORY_STOCK_LOW, low_stock_event, tenant_id=tenant_id)
        return entry

    def get_stock_balance(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: Optional[str] = None,
        include_quarantine: bool = False,
    ) -> Dict[str, Any]:
        item = self.get_item(tenant_id, item_id)
        resolved_id = item["id"] if item else item_id
        if warehouse_id:
            ledger_rows = self.db.fetchall(
                "SELECT qty_delta, total_value, batch_no FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ?",
                (tenant_id, company_id, resolved_id, warehouse_id),
            )
            res_rows = self.db.fetchall(
                "SELECT qty FROM inv_reservations WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND status = 'active'",
                (tenant_id, company_id, resolved_id, warehouse_id),
            )
        elif include_quarantine:
            ledger_rows = self.db.fetchall(
                "SELECT qty_delta, total_value, batch_no FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ?",
                (tenant_id, company_id, resolved_id),
            )
            res_rows = self.db.fetchall(
                "SELECT qty FROM inv_reservations WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND status = 'active'",
                (tenant_id, company_id, resolved_id),
            )
        else:
            ledger_rows = self.db.fetchall(
                "SELECT l.qty_delta, l.total_value, l.batch_no FROM inv_stock_ledger l "
                "JOIN inv_warehouses w ON w.id = l.warehouse_id "
                "WHERE l.tenant_id = ? AND l.company_id = ? AND l.item_id = ? AND w.warehouse_type = 'standard'",
                (tenant_id, company_id, resolved_id),
            )
            res_rows = self.db.fetchall(
                "SELECT qty FROM inv_reservations WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND status = 'active'",
                (tenant_id, company_id, resolved_id),
            )
        q_batches = {
            str(b["batch_no"])
            for b in self.db.fetchall(
                "SELECT batch_no FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND status = 'quarantined'",
                (tenant_id, resolved_id),
            )
        }
        return self._balance(resolved_id, warehouse_id, include_quarantine, ledger_rows, res_rows, q_batches)

    @staticmethod
    def _balance(item_id: str, warehouse_id: Optional[str], include_quarantine: bool, ledger_rows: List[Dict[str, Any]], res_rows: List[Dict[str, Any]], q_batches: Set[str]) -> Dict[str, Any]:
        on_hand = sum((to_decimal(r["qty_delta"]) for r in ledger_rows), Decimal("0"))
        quarantined_qty = Decimal("0")
        if q_batches:
            by_batch: Dict[str, Decimal] = {}
            for r in ledger_rows:
                bno = r.get("batch_no")
                if bno and str(bno) in q_batches:
                    by_batch[str(bno)] = by_batch.get(str(bno), Decimal("0")) + to_decimal(r["qty_delta"])
            quarantined_qty = sum((q for q in by_batch.values() if q > 0), Decimal("0"))
        stock_val = sum((to_decimal(r["total_value"]) for r in ledger_rows), Decimal("0"))
        reserved = sum((to_decimal(r["qty"]) for r in res_rows), Decimal("0"))
        if include_quarantine:
            available = on_hand - reserved
        else:
            available = max(Decimal("0"), on_hand - reserved - quarantined_qty)
        avg_cost = round_cost(stock_val / on_hand) if on_hand > 0 else Decimal("0.000000")
        return {
            "item_id": item_id,
            "warehouse_id": warehouse_id,
            "on_hand": qty_float(on_hand),
            "reserved": qty_float(reserved),
            "quarantined": qty_float(quarantined_qty),
            "available": qty_float(available),
            "avg_unit_cost": cost_float(avg_cost),
            "stock_value": money_float(max(Decimal("0.00"), stock_val)),
        }

    def _all_stock(self, tenant_id: str, company_id: str) -> Callable[..., Dict[str, Any]]:
        """Read the stock of every item at once. The answer gives the same balance as `get_stock_balance`, without asking again."""
        ledger: Dict[str, List[Dict[str, Any]]] = {}
        reserved: Dict[str, List[Dict[str, Any]]] = {}
        held: Dict[str, Set[str]] = {}
        for r in self.db.fetchall(
            "SELECT l.item_id, l.warehouse_id, w.warehouse_type, l.qty_delta, l.total_value, l.batch_no FROM inv_stock_ledger l "
            "LEFT JOIN inv_warehouses w ON w.id = l.warehouse_id WHERE l.tenant_id = ? AND l.company_id = ?",
            (tenant_id, company_id),
        ):
            ledger.setdefault(r["item_id"], []).append(r)
        for r in self.db.fetchall("SELECT item_id, warehouse_id, qty FROM inv_reservations WHERE tenant_id = ? AND company_id = ? AND status = 'active'", (tenant_id, company_id)):
            reserved.setdefault(r["item_id"], []).append(r)
        for r in self.db.fetchall("SELECT item_id, batch_no FROM inv_batches WHERE tenant_id = ? AND status = 'quarantined'", (tenant_id,)):
            held.setdefault(r["item_id"], set()).add(str(r["batch_no"]))

        def balance(item_id: str, warehouse_id: Optional[str] = None, include_quarantine: bool = False) -> Dict[str, Any]:
            moves, kept = ledger.get(item_id, []), reserved.get(item_id, [])
            if warehouse_id:
                moves, kept = ([r for r in rows if r["warehouse_id"] == warehouse_id] for rows in (moves, kept))
            elif not include_quarantine:
                moves = [r for r in moves if r["warehouse_type"] == "standard"]
            return self._balance(item_id, warehouse_id, include_quarantine, moves, kept, held.get(item_id, set()))

        return balance

    def get_stock_balances(self, tenant_id: str, company_id: str, warehouse_id: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
        """`get_stock_balance` of every item of the company, by item."""
        balance = self._all_stock(tenant_id, company_id)
        return {r["id"]: balance(r["id"], warehouse_id) for r in self.db.fetchall("SELECT id FROM inv_items WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))}

    def record_manual_movement(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        qty_delta: float,
        unit_cost: Optional[float] = None,
        movement_type: str = "adjustment",
        batch_no: Optional[str] = None,
        serial_no: Optional[str] = None,
        expiry_date: Optional[str] = None,
        offset_account_code: Optional[str] = None,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record a manual stock movement and post the corresponding Inventory GL entry."""
        with self.db.transaction(tenant_id):
            entry = self.record_stock_movement(
                tenant_id, company_id, item_id, warehouse_id, qty_delta,
                unit_cost=unit_cost, movement_type=movement_type,
                batch_no=batch_no, serial_no=serial_no,
                expiry_date=expiry_date, ref_type="manual_movement", actor_id=actor_id,
            )
            val = to_decimal(entry["total_value"])
            journal_id = None
            if self.finance and val != 0 and movement_type not in ("transfer_in", "transfer_out"):
                offset = offset_account_code or ("3000" if movement_type == "opening" else "5100")
                abs_val = float(abs(val))
                if val > 0:
                    j_lines = [{"account_code": "1200", "debit": abs_val, "credit": 0}, {"account_code": offset, "debit": 0, "credit": abs_val}]
                else:
                    j_lines = [{"account_code": offset, "debit": abs_val, "credit": 0}, {"account_code": "1200", "debit": 0, "credit": abs_val}]
                jrn = self.finance.post_journal_entry(
                    tenant_id, company_id, j_lines,
                    description=f"Manual stock {movement_type} for item {entry['item_id']}",
                    ref_type="stock_movement", ref_id=entry["id"], actor_id=actor_id,
                )
                journal_id = jrn["id"]
            out = dict(entry)
            out["journal_id"] = journal_id
            return out

    def apply_landed_cost_to_stock(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        allocated_cost: float,
        qty_received: float,
        grn_id: str,
        landed_cost_id: str,
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        """Add landed cost to the goods of this receipt still in stock. The returned total_value is what was added; the rest belongs to goods already sold."""
        alloc = round_money(allocated_cost)
        q_rcv = to_decimal(qty_received)
        if alloc <= 0 or q_rcv <= 0:
            raise ValueError("allocated_cost and qty_received must be positive")
        per_unit_add = round_cost(alloc / q_rcv)
        with self.db.transaction(tenant_id):
            item = self.get_item(tenant_id, item_id)
            if not item:
                raise KeyError(f"Item not found: {item_id}")
            self.db.lock_row("inv_items", tenant_id, item["id"])

            grn_layers = self.db.fetchall(
                "SELECT id, unit_cost FROM inv_stock_ledger "
                "WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND ref_type = 'grn' AND ref_id = ?",
                (tenant_id, company_id, item["id"], warehouse_id, grn_id),
            )
            for layer in grn_layers:
                new_ucost = round_cost(to_decimal(layer["unit_cost"]) + per_unit_add)
                self.db.execute(
                    "UPDATE inv_stock_ledger SET unit_cost = ? WHERE tenant_id = ? AND id = ?",
                    (str(new_ucost), tenant_id, layer["id"]),
                )

            held: Dict[str, Any] = {}
            for row in self.db.fetchall("SELECT warehouse_id, qty_delta FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ?", (tenant_id, company_id, item["id"])):
                held[row["warehouse_id"]] = held.get(row["warehouse_id"], Decimal("0")) + to_decimal(row["qty_delta"])
            in_stock = sum(held.values(), Decimal("0"))
            if in_stock <= 0:
                return {"id": None, "item_id": item["id"], "total_value": "0.00"}
            alloc = round_money(alloc * min(in_stock, q_rcv) / q_rcv)
            if held.get(warehouse_id, Decimal("0")) <= 0:  # the goods were moved on, so their cost follows them
                warehouse_id = max(held, key=lambda w: held[w])
            cur_bal = self.get_stock_balance(tenant_id, company_id, item["id"], warehouse_id, include_quarantine=True)
            cur_qty = to_decimal(cur_bal["on_hand"])
            new_val = to_decimal(cur_bal["stock_value"]) + alloc
            new_rate = round_cost(new_val / cur_qty) if cur_qty > 0 else per_unit_add

            seq_row = self.db.fetchone(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ?",
                (tenant_id, company_id),
            )
            next_seq = int(seq_row["max_seq"]) + 1 if seq_row else 1
            lid = new_id("stk")
            self.db.execute(
                "INSERT INTO inv_stock_ledger (id, tenant_id, company_id, item_id, warehouse_id, movement_type, "
                "qty_delta, remaining_qty, seq, unit_cost, total_value, balance_qty_after, valuation_rate_after, "
                "ref_type, ref_id, actor_id, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'landed_cost', '0', '0', ?, ?, ?, ?, ?, 'landed_cost', ?, ?, ?)",
                (
                    lid, tenant_id, company_id, item["id"], warehouse_id,
                    next_seq, str(per_unit_add), str(alloc), str(round_qty(cur_qty)), str(new_rate),
                    landed_cost_id, actor_id, utc_now_iso(),
                ),
            )
            entry = self.db.fetchone("SELECT * FROM inv_stock_ledger WHERE id = ?", (lid,))
            assert entry is not None
            return entry

    def get_batch_balances(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        item = self.get_item(tenant_id, item_id)
        resolved_id = item["id"] if item else item_id
        if warehouse_id:
            rows = self.db.fetchall(
                "SELECT batch_no, qty_delta FROM inv_stock_ledger "
                "WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND warehouse_id = ? AND batch_no IS NOT NULL",
                (tenant_id, company_id, resolved_id, warehouse_id),
            )
        else:
            rows = self.db.fetchall(
                "SELECT batch_no, qty_delta FROM inv_stock_ledger "
                "WHERE tenant_id = ? AND company_id = ? AND item_id = ? AND batch_no IS NOT NULL",
                (tenant_id, company_id, resolved_id),
            )
        totals: Dict[str, Decimal] = {}
        for r in rows:
            bno = str(r["batch_no"])
            totals[bno] = totals.get(bno, Decimal("0")) + to_decimal(r["qty_delta"])

        meta_rows = self.db.fetchall(
            "SELECT batch_no, status, expiry_date, quarantine_reason FROM inv_batches WHERE tenant_id = ? AND item_id = ?",
            (tenant_id, resolved_id),
        )
        meta = {str(m["batch_no"]): m for m in meta_rows}
        all_batches = sorted(set(totals.keys()) | set(meta.keys()))
        result: List[Dict[str, Any]] = []
        for bno in all_batches:
            qty = totals.get(bno, Decimal("0"))
            if warehouse_id and bno not in totals:
                continue
            m = meta.get(bno) or {}
            result.append(
                {
                    "batch_no": bno,
                    "on_hand": qty_float(qty),
                    "status": str(m.get("status") or "active"),
                    "expiry_date": m.get("expiry_date"),
                    "quarantine_reason": m.get("quarantine_reason"),
                }
            )
        return result

    def reserve_stock(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        warehouse_id: str,
        qty: float,
        ref_type: str,
        ref_id: str,
        actor_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if to_decimal(qty) <= 0:
            raise ValueError("Reservation quantity must be positive")
        with self.db.transaction(tenant_id):
            item = self.get_item(tenant_id, item_id)
            if not item:
                raise KeyError(f"Item not found: {item_id}")
            self.db.lock_row("inv_items", tenant_id, item["id"])
            wh = self.db.fetchone(
                "SELECT id, warehouse_type FROM inv_warehouses WHERE tenant_id = ? AND id = ?",
                (tenant_id, warehouse_id),
            )
            if wh and wh["warehouse_type"] == "quarantine":
                raise ValueError("Cannot reserve stock in a quarantine warehouse")
            bal = self.get_stock_balance(tenant_id, company_id, item["id"], warehouse_id)
            if bal["available"] < float(qty):
                raise ValueError(self._shortage(tenant_id, item, warehouse_id, bal["available"], qty, bal))
            rid = new_id("res")
            self.db.execute(
                "INSERT INTO inv_reservations (id, tenant_id, company_id, item_id, warehouse_id, qty, ref_type, ref_id, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
                (rid, tenant_id, company_id, item["id"], warehouse_id, str(round_qty(qty)), ref_type, ref_id, utc_now_iso()),
            )
            row = self.db.fetchone("SELECT * FROM inv_reservations WHERE id = ?", (rid,))
            assert row is not None
            return row

    def release_reservation(self, tenant_id: str, reservation_id: str, actor_id: Optional[str] = None) -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            self.db.execute("UPDATE inv_reservations SET status = 'released' WHERE tenant_id = ? AND id = ?", (tenant_id, reservation_id))
            row = self.db.fetchone("SELECT * FROM inv_reservations WHERE tenant_id = ? AND id = ?", (tenant_id, reservation_id))
            if not row:
                raise KeyError(f"Reservation not found: {reservation_id}")
            return row

    def quarantine_batch(self, tenant_id: str, company_id: str, item_id: str, batch_no: str, reason: str, actor_id: Optional[str] = None) -> Dict[str, Any]:
        item = self.get_item(tenant_id, item_id)
        resolved = item["id"] if item else item_id
        self.db.execute(
            "UPDATE inv_batches SET status = 'quarantined', quarantine_reason = ? WHERE tenant_id = ? AND item_id = ? AND batch_no = ?",
            (reason, tenant_id, resolved, batch_no),
        )
        row = self.db.fetchone("SELECT * FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND batch_no = ?", (tenant_id, resolved, batch_no))
        if not row:
            bid = new_id("bat")
            self.db.execute(
                "INSERT INTO inv_batches (id, tenant_id, company_id, item_id, batch_no, status, quarantine_reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'quarantined', ?, ?)",
                (bid, tenant_id, company_id, resolved, batch_no, reason, utc_now_iso()),
            )
            row = self.db.fetchone("SELECT * FROM inv_batches WHERE id = ?", (bid,))
        assert row is not None
        self.audit.log(tenant_id, actor_id or "system", "inventory.batch_quarantined", "inv_batch", row["id"], new_values={"reason": reason})
        self.events.publish(events_schema.INVENTORY_BATCH_QUARANTINED, row, tenant_id=tenant_id)
        return row

    def release_batch(self, tenant_id: str, company_id: str, item_id: str, batch_no: str, reason: str, actor_id: Optional[str] = None) -> Dict[str, Any]:
        item = self.get_item(tenant_id, item_id)
        resolved = item["id"] if item else item_id
        existing = self.db.fetchone(
            "SELECT * FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND batch_no = ?",
            (tenant_id, resolved, batch_no),
        )
        if not existing:
            raise KeyError(f"Batch not found: {batch_no}")
        self.db.execute(
            "UPDATE inv_batches SET status = 'active', quarantine_reason = NULL WHERE tenant_id = ? AND item_id = ? AND batch_no = ?",
            (tenant_id, resolved, batch_no),
        )
        row = self.db.fetchone(
            "SELECT * FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND batch_no = ?",
            (tenant_id, resolved, batch_no),
        )
        assert row is not None
        self.audit.log(
            tenant_id,
            actor_id or "system",
            "inventory.batch_released",
            "inv_batch",
            row["id"],
            old_values={"status": existing["status"], "quarantine_reason": existing.get("quarantine_reason")},
            new_values={"status": "active", "reason": reason},
        )
        return row

    def transfer_stock(
        self,
        tenant_id: str,
        company_id: str,
        item_id: str,
        from_warehouse_id: str,
        to_warehouse_id: str,
        qty: float,
        batch_no: Optional[str] = None,
        actor_id: str = "system",
    ) -> Dict[str, Any]:
        if to_decimal(qty) <= 0:
            raise ValueError("Transfer quantity must be positive")
        if from_warehouse_id == to_warehouse_id:
            raise ValueError("Source and destination warehouse must differ")
        tno = self.custom_fields.next_number(tenant_id, company_id, "TRF")
        tid = new_id("trf")
        with self.db.transaction(tenant_id):
            out_row = self.record_stock_movement(
                tenant_id, company_id, item_id, from_warehouse_id, -abs(qty),
                movement_type="transfer_out", batch_no=batch_no, ref_type="transfer", ref_id=tid, actor_id=actor_id,
            )
            self.record_stock_movement(
                tenant_id, company_id, item_id, to_warehouse_id, abs(qty),
                unit_cost=float(out_row["unit_cost"]),
                movement_type="transfer_in", batch_no=batch_no, ref_type="transfer", ref_id=tid, actor_id=actor_id,
            )
            self.db.execute(
                "INSERT INTO inv_transfers (id, tenant_id, company_id, transfer_no, item_id, from_warehouse_id, to_warehouse_id, qty, batch_no, status, created_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?)",
                (tid, tenant_id, company_id, tno, out_row["item_id"], from_warehouse_id, to_warehouse_id, str(round_qty(qty)), batch_no, actor_id, utc_now_iso()),
            )
        row = self.db.fetchone("SELECT * FROM inv_transfers WHERE id = ?", (tid,))
        assert row is not None
        return row

    def create_pick_list(self, tenant_id: str, company_id: str, warehouse_id: str, items: List[Dict[str, Any]], strategy: str = "FEFO", ref_type: Optional[str] = None, ref_id: Optional[str] = None) -> Dict[str, Any]:
        enriched: List[Dict[str, Any]] = []
        for req in items:
            batches = self.db.fetchall(
                "SELECT batch_no, expiry_date FROM inv_batches WHERE tenant_id = ? AND item_id = ? AND status = 'active' "
                "ORDER BY CASE WHEN expiry_date IS NULL THEN 1 ELSE 0 END, expiry_date ASC",
                (tenant_id, req["item_id"]),
            )
            suggested_batch = batches[0]["batch_no"] if batches else None
            enriched.append({**req, "suggested_batch": suggested_batch})
        pid = new_id("pick")
        pno = self.custom_fields.next_number(tenant_id, company_id, "PICK")
        self.db.execute(
            "INSERT INTO inv_pick_lists (id, tenant_id, company_id, pick_no, warehouse_id, strategy, ref_type, ref_id, items_json, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)",
            (pid, tenant_id, company_id, pno, warehouse_id, strategy, ref_type, ref_id, json.dumps(enriched), utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM inv_pick_lists WHERE id = ?", (pid,))
        assert row is not None
        row["items"] = json.loads(row.pop("items_json") or "[]")
        return row

    def post_cycle_count(self, tenant_id: str, company_id: str, warehouse_id: str, item_id: str, counted_qty: float, actor_id: str = "system") -> Dict[str, Any]:
        with self.db.transaction(tenant_id):
            bal = self.get_stock_balance(tenant_id, company_id, item_id, warehouse_id, include_quarantine=True)
            sys_qty = to_decimal(bal["on_hand"])
            cnt_qty = round_qty(counted_qty)
            variance = cnt_qty - sys_qty
            unit_cost = to_decimal(bal["avg_unit_cost"])
            var_value = round_money(variance * unit_cost)
            cid = new_id("ccnt")
            cno = self.custom_fields.next_number(tenant_id, company_id, "CC")
            journal_id = None

            if variance != 0:
                self.record_stock_movement(
                    tenant_id, company_id, item_id, warehouse_id, float(variance),
                    unit_cost=float(unit_cost) if unit_cost > 0 else None,
                    movement_type="cycle_count", ref_type="cycle_count", ref_id=cid, actor_id=actor_id,
                )
                if self.finance and var_value != 0:
                    abs_val = float(abs(var_value))
                    if variance > 0:
                        j_lines = [{"account_code": "1200", "debit": abs_val, "credit": 0}, {"account_code": "5100", "debit": 0, "credit": abs_val}]
                    else:
                        j_lines = [{"account_code": "5100", "debit": abs_val, "credit": 0}, {"account_code": "1200", "debit": 0, "credit": abs_val}]
                    jrn = self.finance.post_journal_entry(tenant_id, company_id, j_lines, f"Cycle Count Variance {cno}", ref_type="cycle_count", ref_id=cid, actor_id=actor_id)
                    journal_id = jrn["id"]

            self.db.execute(
                "INSERT INTO inv_cycle_counts (id, tenant_id, company_id, count_no, warehouse_id, item_id, system_qty, counted_qty, variance_qty, variance_value, journal_id, counted_by, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cid, tenant_id, company_id, cno, warehouse_id, bal["item_id"], str(sys_qty), str(cnt_qty), str(variance), str(var_value), journal_id, actor_id, utc_now_iso()),
            )
            row = self.db.fetchone("SELECT * FROM inv_cycle_counts WHERE id = ?", (cid,))
            assert row is not None
        self.events.publish(events_schema.INVENTORY_CYCLE_COUNT_POSTED, row, tenant_id=tenant_id)
        return row

    def get_low_stock_items(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        items = self.list_items(tenant_id, company_id)
        return [it for it in items if float(it["reorder_level"]) > 0 and it["available"] <= float(it["reorder_level"])]

    def abc_analysis(self, tenant_id: str, company_id: str) -> List[Dict[str, Any]]:
        items = self.list_items(tenant_id, company_id)
        ranked = sorted(items, key=lambda x: x["stock_value"], reverse=True)
        total_val = sum(x["stock_value"] for x in ranked) or 1.0
        cum = 0.0
        result: List[Dict[str, Any]] = []
        for it in ranked:
            pct = (it["stock_value"] / total_val) * 100.0
            cum += pct
            cls = "A" if cum <= 70.0 else ("B" if cum <= 90.0 else "C")
            if it["abc_class"] != cls:
                self.db.execute("UPDATE inv_items SET abc_class = ? WHERE id = ?", (cls, it["id"]))
            result.append({"item_id": it["id"], "sku": it["sku"], "name": it["name"], "stock_value": it["stock_value"], "share_pct": round(pct, 2), "abc_class": cls})
        return result

    def list_ledger(self, tenant_id: str, company_id: str, item_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if item_id:
            return self.db.fetchall(
                "SELECT * FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? AND item_id = ? ORDER BY created_at DESC, seq DESC LIMIT ?",
                (tenant_id, company_id, item_id, limit),
            )
        return self.db.fetchall(
            "SELECT * FROM inv_stock_ledger WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC, seq DESC LIMIT ?",
            (tenant_id, company_id, limit),
        )
