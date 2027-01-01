from __future__ import annotations

from typing import List, Tuple

POA_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "poa_001_initial",
        """
        CREATE TABLE IF NOT EXISTS poa_settings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            values_json TEXT NOT NULL DEFAULT '{}',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS poa_item_names (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            customer_id TEXT NOT NULL DEFAULT '', -- empty: used by everyone
            name TEXT NOT NULL,
            plain TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'typed', -- typed|learned
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, customer_id, plain)
        );

        CREATE TABLE IF NOT EXISTS poa_item_packs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            unit TEXT NOT NULL,
            holds TEXT NOT NULL,
            UNIQUE (tenant_id, item_id, unit)
        );

        CREATE TABLE IF NOT EXISTS poa_item_cards (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            details TEXT NOT NULL DEFAULT '',
            picture_key TEXT NOT NULL DEFAULT '',
            picture_type TEXT NOT NULL DEFAULT '',
            UNIQUE (tenant_id, item_id)
        );

        CREATE TABLE IF NOT EXISTS poa_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            ref_no TEXT NOT NULL,
            source TEXT NOT NULL,                 -- file|text|api
            filename TEXT NOT NULL DEFAULT '',
            file_key TEXT NOT NULL DEFAULT '',
            content_type TEXT NOT NULL DEFAULT '',
            content_hash TEXT NOT NULL,
            original_text TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,                 -- reading|unread|review|done|rejected|undone
            read_by TEXT NOT NULL DEFAULT '',     -- rules|ai|person
            problem TEXT NOT NULL DEFAULT '',
            customer_id TEXT NOT NULL DEFAULT '',
            customer_name TEXT NOT NULL DEFAULT '',
            customer_score INTEGER NOT NULL DEFAULT 0,
            customer_how TEXT NOT NULL DEFAULT '',
            po_number TEXT NOT NULL DEFAULT '',
            po_date TEXT NOT NULL DEFAULT '',
            needed_by TEXT NOT NULL DEFAULT '',
            read_json TEXT NOT NULL DEFAULT '{}',
            checks_json TEXT NOT NULL DEFAULT '[]',
            plan_json TEXT NOT NULL DEFAULT '{}',
            advice_json TEXT NOT NULL DEFAULT '{}',
            option_id TEXT NOT NULL DEFAULT '',
            order_value TEXT NOT NULL DEFAULT '0',
            sales_order_id TEXT NOT NULL DEFAULT '',
            automatic INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            started_at TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_poa_orders_hash ON poa_orders (tenant_id, company_id, content_hash);

        CREATE TABLE IF NOT EXISTS poa_order_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            line_no INTEGER NOT NULL,
            raw TEXT NOT NULL DEFAULT '',
            code TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            qty TEXT NOT NULL DEFAULT '',
            unit TEXT NOT NULL DEFAULT '',
            price TEXT NOT NULL DEFAULT '',
            tax_rate TEXT NOT NULL DEFAULT '',
            amount TEXT NOT NULL DEFAULT '',
            needed_by TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL DEFAULT '',
            score INTEGER NOT NULL DEFAULT 0,
            how TEXT NOT NULL DEFAULT '',
            others_json TEXT NOT NULL DEFAULT '[]',
            confirmed INTEGER NOT NULL DEFAULT 0,
            price_use TEXT NOT NULL DEFAULT ''    -- ours|theirs, when a person chose
        );
        CREATE INDEX IF NOT EXISTS idx_poa_order_lines_order_id ON poa_order_lines (tenant_id, order_id);

        CREATE TABLE IF NOT EXISTS poa_claims (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            po_plain TEXT NOT NULL,
            order_id TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, customer_id, po_plain)
        );

        CREATE TABLE IF NOT EXISTS poa_links (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL,                   -- sales_order|work_order|subcontract_order|purchase_order|requisition
            ref_id TEXT NOT NULL,
            ref_no TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_poa_links_ref_id ON poa_links (tenant_id, ref_id);

        CREATE TABLE IF NOT EXISTS poa_events (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            actor TEXT NOT NULL,
            what TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        "poa_002_people",
        """
        CREATE TABLE IF NOT EXISTS poa_crew (      -- who can run a work centre
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            UNIQUE (tenant_id, work_center_id, employee_id)
        );

        CREATE TABLE IF NOT EXISTS poa_centres (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            people INTEGER NOT NULL DEFAULT 1,     -- at one machine
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, work_center_id)
        );

        CREATE TABLE IF NOT EXISTS poa_work (      -- who does a job card, by day
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            job_card_id TEXT NOT NULL,
            work_center_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            minutes TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_poa_work_order ON poa_work (tenant_id, order_id);
        CREATE INDEX IF NOT EXISTS idx_poa_work_card ON poa_work (tenant_id, job_card_id);
        """,
    ),
    (
        "poa_003_work",
        """
        ALTER TABLE poa_orders ADD COLUMN work_json TEXT NOT NULL DEFAULT '{}';  -- what the background work has found so far
        """,
    ),
]
