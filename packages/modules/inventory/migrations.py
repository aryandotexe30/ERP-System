from __future__ import annotations

from decimal import Decimal
from typing import Dict, List, Tuple

from packages.core.db.base import DatabaseAdapter
from packages.core.db.migrations import MigrationAction
from packages.core.utils import round_qty, to_decimal


def _migrate_inv_003_backfill_layers_and_seq(db: DatabaseAdapter) -> None:
    """Number legacy seq=0 ledger rows in order and consume receipt layers by past issues."""
    legacy_scopes = db.fetchall(
        "SELECT DISTINCT tenant_id, company_id FROM inv_stock_ledger WHERE seq = 0"
    )
    if not legacy_scopes:
        return

    order_tiebreaker = "rowid" if db.backend_name == "sqlite" else "ctid"
    for scope in legacy_scopes:
        tid = str(scope["tenant_id"])
        cid = str(scope["company_id"])
        rows = db.fetchall(
            f"SELECT id, item_id, warehouse_id, qty_delta, seq, created_at FROM inv_stock_ledger "
            f"WHERE tenant_id = ? AND company_id = ? "
            f"ORDER BY CASE WHEN seq = 0 THEN 0 ELSE 1 END, seq ASC, created_at ASC, {order_tiebreaker} ASC",
            (tid, cid),
        )
        for idx, row in enumerate(rows, start=1):
            if int(row["seq"]) != idx:
                db.execute(
                    "UPDATE inv_stock_ledger SET seq = ? WHERE tenant_id = ? AND id = ?",
                    (idx, tid, row["id"]),
                )

        # Replay inbound/outbound layers per (item_id, warehouse_id) in chronological seq order
        by_key: Dict[Tuple[str, str], List[Dict[str, object]]] = {}
        for row in rows:
            by_key.setdefault((str(row["item_id"]), str(row["warehouse_id"])), []).append(row)

        for (item_id, _wh_id), group_rows in by_key.items():
            item_row = db.fetchone(
                "SELECT valuation_method FROM inv_items WHERE tenant_id = ? AND id = ?",
                (tid, item_id),
            )
            method = str(item_row["valuation_method"]) if item_row else "FIFO"
            layers: List[Dict[str, object]] = []
            for row in group_rows:
                qty = to_decimal(row["qty_delta"])
                if qty > 0:
                    layers.append({"id": row["id"], "remaining": qty})
                elif qty < 0:
                    to_consume = abs(qty)
                    indices = reversed(range(len(layers))) if method == "LIFO" else range(len(layers))
                    for i in indices:
                        avail = layers[i]["remaining"]
                        assert isinstance(avail, Decimal)
                        if avail <= 0:
                            continue
                        take = min(avail, to_consume)
                        layers[i]["remaining"] = avail - take
                        to_consume -= take
                        if to_consume <= 0:
                            break
                    db.execute(
                        "UPDATE inv_stock_ledger SET remaining_qty = '0' WHERE tenant_id = ? AND id = ?",
                        (tid, row["id"]),
                    )
            for layer in layers:
                rem = layer["remaining"]
                assert isinstance(rem, Decimal)
                db.execute(
                    "UPDATE inv_stock_ledger SET remaining_qty = ? WHERE tenant_id = ? AND id = ?",
                    (str(round_qty(rem)), tid, layer["id"]),
                )


INVENTORY_MIGRATIONS: List[Tuple[str, MigrationAction]] = [
    (
        "inv_001_initial",
        """
        CREATE TABLE IF NOT EXISTS inv_uoms (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inv_uom_conversions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            from_uom TEXT NOT NULL,
            to_uom TEXT NOT NULL,
            factor TEXT NOT NULL,
            UNIQUE (tenant_id, from_uom, to_uom)
        );

        CREATE TABLE IF NOT EXISTS inv_items (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'General',
            item_type TEXT NOT NULL DEFAULT 'stock', -- stock|variant_parent|bundle|service
            uom TEXT NOT NULL DEFAULT 'PCS',
            hsn_sac TEXT NOT NULL DEFAULT '',
            barcode TEXT NOT NULL DEFAULT '',
            tax_rate TEXT NOT NULL DEFAULT '18.00',
            standard_cost TEXT NOT NULL DEFAULT '0.00',
            selling_price TEXT NOT NULL DEFAULT '0.00',
            valuation_method TEXT NOT NULL DEFAULT 'weighted_avg', -- FIFO|LIFO|weighted_avg|standard
            reorder_level REAL NOT NULL DEFAULT 0,
            safety_stock REAL NOT NULL DEFAULT 0,
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            track_batch INTEGER NOT NULL DEFAULT 0,
            track_serial INTEGER NOT NULL DEFAULT 0,
            abc_class TEXT NOT NULL DEFAULT 'B',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, sku)
        );

        CREATE TABLE IF NOT EXISTS inv_item_variants (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            parent_item_id TEXT NOT NULL,
            variant_item_id TEXT NOT NULL,
            attributes_json TEXT NOT NULL DEFAULT '{}'
        );

        CREATE TABLE IF NOT EXISTS inv_warehouses (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            warehouse_type TEXT NOT NULL DEFAULT 'standard', -- standard|transit|quarantine|scrap
            branch_id TEXT,
            city TEXT NOT NULL DEFAULT '',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS inv_bins (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            code TEXT NOT NULL,
            zone TEXT NOT NULL DEFAULT 'A',
            aisle TEXT NOT NULL DEFAULT '01',
            rack TEXT NOT NULL DEFAULT '01',
            shelf TEXT NOT NULL DEFAULT '01',
            UNIQUE (tenant_id, warehouse_id, code)
        );

        CREATE TABLE IF NOT EXISTS inv_batches (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            batch_no TEXT NOT NULL,
            mfg_date TEXT,
            expiry_date TEXT,
            status TEXT NOT NULL DEFAULT 'active', -- active|quarantined|expired
            quarantine_reason TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, item_id, batch_no)
        );

        CREATE TABLE IF NOT EXISTS inv_serials (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            serial_no TEXT NOT NULL,
            warehouse_id TEXT,
            batch_no TEXT,
            status TEXT NOT NULL DEFAULT 'in_stock', -- in_stock|reserved|sold|scrapped|rma
            warranty_expiry TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, item_id, serial_no)
        );

        CREATE TABLE IF NOT EXISTS inv_stock_ledger (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            bin_id TEXT,
            batch_no TEXT,
            serial_no TEXT,
            movement_type TEXT NOT NULL, -- opening|grn|issue|transfer_in|transfer_out|sale|return|adjustment|cycle_count|production
            qty_delta TEXT NOT NULL,
            unit_cost TEXT NOT NULL,
            total_value TEXT NOT NULL,
            balance_qty_after TEXT NOT NULL,
            valuation_rate_after TEXT NOT NULL,
            ref_type TEXT,
            ref_id TEXT,
            actor_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inv_reservations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            ref_type TEXT NOT NULL,
            ref_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active', -- active|consumed|released
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inv_transfers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            transfer_no TEXT NOT NULL,
            item_id TEXT NOT NULL,
            from_warehouse_id TEXT NOT NULL,
            to_warehouse_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            batch_no TEXT,
            status TEXT NOT NULL DEFAULT 'completed',
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inv_pick_lists (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            pick_no TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            strategy TEXT NOT NULL DEFAULT 'FEFO', -- FEFO|FIFO|zone
            ref_type TEXT,
            ref_id TEXT,
            items_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'open', -- open|picked|packed|dispatched
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS inv_cycle_counts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            count_no TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            system_qty TEXT NOT NULL,
            counted_qty TEXT NOT NULL,
            variance_qty TEXT NOT NULL,
            variance_value TEXT NOT NULL,
            journal_id TEXT,
            counted_by TEXT,
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        "inv_002_layers_and_seq",
        """
        ALTER TABLE inv_stock_ledger ADD COLUMN remaining_qty TEXT NOT NULL DEFAULT '0';
        ALTER TABLE inv_stock_ledger ADD COLUMN seq INTEGER NOT NULL DEFAULT 0;
        UPDATE inv_stock_ledger SET remaining_qty = qty_delta WHERE CAST(qty_delta AS REAL) > 0;
        """,
    ),
    ("inv_003_backfill_layers_and_seq", _migrate_inv_003_backfill_layers_and_seq),
    (
        "inv_100_can_be_sold",
        """
        ALTER TABLE inv_items ADD COLUMN can_be_sold INTEGER NOT NULL DEFAULT 1;
        """,
    ),
    (
        "inv_101_indexes",
        """
        CREATE INDEX IF NOT EXISTS idx_inv_stock_ledger_item_id ON inv_stock_ledger (tenant_id, item_id, warehouse_id);
        CREATE INDEX IF NOT EXISTS idx_inv_reservations_item_id ON inv_reservations (tenant_id, item_id, status);
        """,
    ),
]
