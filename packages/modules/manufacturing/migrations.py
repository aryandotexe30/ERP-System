from __future__ import annotations

from typing import List, Tuple

# Quantities, rates and money are stored as decimal strings, like the rest of the platform.
MANUFACTURING_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "mfg_001_engineering",
        """
        CREATE TABLE IF NOT EXISTS mfg_work_centers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            center_type TEXT NOT NULL DEFAULT 'machine', -- machine|labour|assembly
            labour_rate TEXT NOT NULL DEFAULT '0',       -- per hour
            machine_rate TEXT NOT NULL DEFAULT '0',      -- per hour
            overhead_rate TEXT NOT NULL DEFAULT '0',     -- per hour
            stations INTEGER NOT NULL DEFAULT 1,         -- parallel capacity when no machines are listed
            efficiency_pct TEXT NOT NULL DEFAULT '100',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS mfg_machines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'available', -- available|running|down|retired
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS mfg_shifts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 0,
            working_days TEXT NOT NULL DEFAULT '1,2,3,4,5,6', -- ISO weekdays, Monday is 1
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS mfg_work_center_shifts (
            tenant_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            shift_id TEXT NOT NULL,
            PRIMARY KEY (tenant_id, work_center_id, shift_id)
        );

        CREATE TABLE IF NOT EXISTS mfg_holidays (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            holiday_date TEXT NOT NULL,
            name TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, holiday_date)
        );

        CREATE TABLE IF NOT EXISTS mfg_routings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS mfg_routing_ops (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            routing_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            name TEXT NOT NULL,
            work_center_id TEXT,
            setup_minutes TEXT NOT NULL DEFAULT '0',
            run_minutes TEXT NOT NULL DEFAULT '0', -- per unit
            is_subcontract INTEGER NOT NULL DEFAULT 0,
            subcontract_rate TEXT NOT NULL DEFAULT '0', -- per unit
            qc_required INTEGER NOT NULL DEFAULT 0,
            instructions TEXT NOT NULL DEFAULT '',
            UNIQUE (tenant_id, routing_id, seq)
        );

        CREATE TABLE IF NOT EXISTS mfg_boms (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            bom_no TEXT NOT NULL,
            item_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            bom_type TEXT NOT NULL DEFAULT 'discrete', -- discrete|recipe
            is_phantom INTEGER NOT NULL DEFAULT 0,
            base_qty TEXT NOT NULL DEFAULT '1',
            routing_id TEXT,
            status TEXT NOT NULL DEFAULT 'draft', -- draft|active|obsolete
            effective_from TEXT,
            effective_to TEXT, -- exclusive
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, item_id, version)
        );

        CREATE TABLE IF NOT EXISTS mfg_bom_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            bom_id TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            qty TEXT NOT NULL,         -- in the item's stock UOM, per base_qty
            entered_qty TEXT NOT NULL,
            entered_uom TEXT NOT NULL,
            formula_pct TEXT,          -- recipe BOMs only
            scrap_pct TEXT NOT NULL DEFAULT '0',
            issue_method TEXT NOT NULL DEFAULT 'manual', -- manual|backflush
            operation_seq INTEGER
        );

        CREATE TABLE IF NOT EXISTS mfg_bom_outputs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            bom_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            output_type TEXT NOT NULL, -- co_product|by_product|scrap
            qty TEXT NOT NULL,         -- per base_qty
            cost_share_pct TEXT NOT NULL DEFAULT '0', -- co-products
            unit_value TEXT NOT NULL DEFAULT '0'      -- recovery value of by-products and scrap
        );

        CREATE TABLE IF NOT EXISTS mfg_ecns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            ecn_no TEXT NOT NULL,
            title TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL,
            from_bom_id TEXT NOT NULL,
            to_bom_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft', -- draft|submitted|approved|rejected|implemented
            approval_request_id TEXT,
            effective_date TEXT,
            requested_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS mfg_boms_item_idx ON mfg_boms (tenant_id, company_id, item_id, status);
        CREATE INDEX IF NOT EXISTS mfg_bom_lines_idx ON mfg_bom_lines (tenant_id, bom_id);
        """,
    ),
    (
        "mfg_002_production",
        """
        CREATE TABLE IF NOT EXISTS mfg_work_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            wo_no TEXT NOT NULL,
            item_id TEXT NOT NULL,
            bom_id TEXT NOT NULL,
            routing_id TEXT,
            qty_planned TEXT NOT NULL,
            qty_received TEXT NOT NULL DEFAULT '0',
            qty_rejected TEXT NOT NULL DEFAULT '0',
            status TEXT NOT NULL DEFAULT 'draft', -- draft|released|in_progress|completed|closed|cancelled
            priority INTEGER NOT NULL DEFAULT 5,  -- 1 is most urgent
            source_warehouse_id TEXT NOT NULL,
            fg_warehouse_id TEXT NOT NULL,
            planned_start TEXT NOT NULL,
            due_date TEXT NOT NULL,
            actual_start TEXT,
            actual_end TEXT,
            batch_no TEXT,
            sales_order_id TEXT,
            cost_center_id TEXT,
            notes TEXT NOT NULL DEFAULT '',
            std_unit_cost TEXT NOT NULL DEFAULT '0',
            std_material TEXT NOT NULL DEFAULT '0',
            std_labour TEXT NOT NULL DEFAULT '0',
            std_machine TEXT NOT NULL DEFAULT '0',
            std_overhead TEXT NOT NULL DEFAULT '0',
            std_subcontract TEXT NOT NULL DEFAULT '0',
            act_material TEXT NOT NULL DEFAULT '0',
            act_labour TEXT NOT NULL DEFAULT '0',
            act_machine TEXT NOT NULL DEFAULT '0',
            act_overhead TEXT NOT NULL DEFAULT '0',
            act_subcontract TEXT NOT NULL DEFAULT '0',
            value_received TEXT NOT NULL DEFAULT '0',
            variance_posted TEXT NOT NULL DEFAULT '0',
            wip_value TEXT NOT NULL DEFAULT '0',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, wo_no)
        );

        CREATE TABLE IF NOT EXISTS mfg_wo_materials (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            wo_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            operation_seq INTEGER,
            issue_method TEXT NOT NULL,
            qty_required TEXT NOT NULL,
            qty_issued TEXT NOT NULL DEFAULT '0', -- net of returns
            std_unit_cost TEXT NOT NULL DEFAULT '0',
            act_value TEXT NOT NULL DEFAULT '0',
            reservation_id TEXT
        );

        CREATE TABLE IF NOT EXISTS mfg_wo_outputs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            wo_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            output_type TEXT NOT NULL,
            qty_planned TEXT NOT NULL,
            qty_received TEXT NOT NULL DEFAULT '0',
            unit_value TEXT NOT NULL DEFAULT '0'
        );

        CREATE TABLE IF NOT EXISTS mfg_job_cards (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            jc_no TEXT NOT NULL,
            wo_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            name TEXT NOT NULL,
            work_center_id TEXT,
            machine_id TEXT,
            operator_id TEXT,
            operator_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', -- pending|running|paused|completed|cancelled
            std_minutes TEXT NOT NULL DEFAULT '0',
            run_minutes TEXT NOT NULL DEFAULT '0', -- standard, per unit
            actual_minutes TEXT NOT NULL DEFAULT '0',
            qty_good TEXT NOT NULL DEFAULT '0',
            qty_rejected TEXT NOT NULL DEFAULT '0',
            is_subcontract INTEGER NOT NULL DEFAULT 0,
            subcontract_rate TEXT NOT NULL DEFAULT '0',
            qc_status TEXT NOT NULL DEFAULT 'not_required', -- not_required|pending|passed|failed
            instructions TEXT NOT NULL DEFAULT '',
            started_at TEXT,
            completed_at TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_time_logs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_card_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            machine_id TEXT,
            operator_id TEXT NOT NULL,
            operator_name TEXT NOT NULL DEFAULT '',
            started_at TEXT NOT NULL,
            ended_at TEXT,
            minutes TEXT NOT NULL DEFAULT '0',
            cost TEXT NOT NULL DEFAULT '0'
        );

        CREATE TABLE IF NOT EXISTS mfg_rejections (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_card_id TEXT,
            wo_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            reason TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_downtime (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            machine_id TEXT,
            job_card_id TEXT,
            category TEXT NOT NULL DEFAULT 'unplanned', -- planned|unplanned
            reason TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            minutes TEXT NOT NULL DEFAULT '0',
            reported_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_stock_txns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            wo_id TEXT NOT NULL,
            line_id TEXT, -- mfg_wo_materials or mfg_wo_outputs row
            item_id TEXT NOT NULL,
            txn_type TEXT NOT NULL, -- issue|backflush|return|receipt|co_product|by_product|scrap
            qty TEXT NOT NULL,
            value TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            batch_no TEXT,
            journal_id TEXT,
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS mfg_wo_status_idx ON mfg_work_orders (tenant_id, company_id, status);
        CREATE INDEX IF NOT EXISTS mfg_wo_materials_idx ON mfg_wo_materials (tenant_id, wo_id);
        CREATE INDEX IF NOT EXISTS mfg_job_cards_wo_idx ON mfg_job_cards (tenant_id, wo_id);
        CREATE INDEX IF NOT EXISTS mfg_time_logs_idx ON mfg_time_logs (tenant_id, job_card_id);
        CREATE INDEX IF NOT EXISTS mfg_stock_txns_idx ON mfg_stock_txns (tenant_id, wo_id);
        """,
    ),
    (
        "mfg_003_planning",
        """
        CREATE TABLE IF NOT EXISTS mfg_item_params (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            supply_type TEXT NOT NULL,                       -- make|buy|subcontract
            lot_policy TEXT NOT NULL DEFAULT 'lot_for_lot',  -- lot_for_lot|fixed|min_multiple
            lot_size TEXT NOT NULL DEFAULT '0',              -- fixed quantity, or the multiple
            min_lot TEXT NOT NULL DEFAULT '0',
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            safety_stock TEXT NOT NULL DEFAULT '0',
            vendor_id TEXT,                                  -- default job worker
            PRIMARY KEY (tenant_id, company_id, item_id)
        );

        CREATE TABLE IF NOT EXISTS mfg_forecasts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            week_start TEXT NOT NULL, -- a Monday
            qty TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual', -- manual|moving_average
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, item_id, week_start)
        );

        CREATE TABLE IF NOT EXISTS mfg_mps (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            week_start TEXT NOT NULL,
            qty TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned', -- planned|firm|released
            wo_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_mrp_runs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            run_no TEXT NOT NULL,
            horizon_end TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_mrp_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            supply_type TEXT NOT NULL, -- make|buy|subcontract|expedite (already on order, but due too late)
            qty TEXT NOT NULL,
            start_date TEXT NOT NULL,
            due_date TEXT NOT NULL,
            is_late INTEGER NOT NULL DEFAULT 0, -- lead time no longer fits before the due date
            low_level INTEGER NOT NULL DEFAULT 0,
            pegging_json TEXT NOT NULL DEFAULT '[]',
            mps_id TEXT,
            status TEXT NOT NULL DEFAULT 'suggested', -- suggested|converted|dismissed
            converted_type TEXT,
            converted_id TEXT
        );

        CREATE INDEX IF NOT EXISTS mfg_mps_idx ON mfg_mps (tenant_id, company_id, item_id, week_start);
        CREATE INDEX IF NOT EXISTS mfg_mrp_orders_idx ON mfg_mrp_orders (tenant_id, run_id);
        """,
    ),
    (
        "mfg_004_subcontracting",
        """
        CREATE TABLE IF NOT EXISTS mfg_subcontract_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            sc_no TEXT NOT NULL,
            order_type TEXT NOT NULL, -- item (we send components) | operation (a job card is done outside)
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            item_id TEXT NOT NULL,
            bom_id TEXT,
            job_card_id TEXT,
            qty TEXT NOT NULL,
            qty_received TEXT NOT NULL DEFAULT '0',
            qty_rejected TEXT NOT NULL DEFAULT '0',
            rate TEXT NOT NULL,
            tax_rate TEXT NOT NULL DEFAULT '18',
            tds_rate TEXT NOT NULL DEFAULT '0',
            charges_accrued TEXT NOT NULL DEFAULT '0',
            charges_billed TEXT NOT NULL DEFAULT '0',
            source_warehouse_id TEXT NOT NULL,
            vendor_warehouse_id TEXT,
            fg_warehouse_id TEXT NOT NULL,
            due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', -- open|received|closed|cancelled
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_subcontract_materials (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            sc_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            qty_required TEXT NOT NULL,
            qty_sent TEXT NOT NULL DEFAULT '0',
            qty_consumed TEXT NOT NULL DEFAULT '0',
            qty_returned TEXT NOT NULL DEFAULT '0',
            qty_lost TEXT NOT NULL DEFAULT '0'
        );

        CREATE TABLE IF NOT EXISTS mfg_challans (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            challan_no TEXT NOT NULL,
            sc_id TEXT NOT NULL,
            direction TEXT NOT NULL, -- out|in|return|loss
            challan_date TEXT NOT NULL,
            vendor_challan_no TEXT NOT NULL DEFAULT '',
            vehicle_no TEXT NOT NULL DEFAULT '',
            eway_bill_no TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS mfg_challan_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            challan_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            value TEXT NOT NULL DEFAULT '0',
            batch_no TEXT
        );

        CREATE INDEX IF NOT EXISTS mfg_challans_idx ON mfg_challans (tenant_id, sc_id);
        """,
    ),
    (
        "mfg_005_mrp_converted_at",
        """
        ALTER TABLE mfg_mrp_orders ADD COLUMN converted_at TEXT;
        """,
    ),
    (
        "mfg_006_families",
        """
        CREATE TABLE IF NOT EXISTS mfg_families ( -- items that run one after the other without a changeover
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            family TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, item_id)
        );
        CREATE TABLE IF NOT EXISTS mfg_changeovers (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            from_family TEXT NOT NULL,
            to_family TEXT NOT NULL,
            minutes TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, work_center_id, from_family, to_family)
        );
        """,
    ),
]
