from __future__ import annotations

from typing import List, Tuple

CMMS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "cmms_001_core",
        """
        CREATE TABLE IF NOT EXISTS cmms_settings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            labour_cost_rate TEXT NOT NULL DEFAULT '0',   -- what an hour costs the company
            labour_charge_rate TEXT NOT NULL DEFAULT '0', -- what a customer pays for an hour
            visit_charge TEXT NOT NULL DEFAULT '0',
            tax_rate TEXT NOT NULL DEFAULT '18',
            sac_code TEXT NOT NULL DEFAULT '9987',
            renewal_days INTEGER NOT NULL DEFAULT 60,
            autoclose_days INTEGER NOT NULL DEFAULT 7,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS cmms_sla_policies (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            round_the_clock INTEGER NOT NULL DEFAULT 0,
            day_start TEXT NOT NULL DEFAULT '09:30',
            day_end TEXT NOT NULL DEFAULT '18:30',
            working_days TEXT NOT NULL DEFAULT '1,2,3,4,5,6', -- ISO weekdays, Monday is 1
            holidays TEXT NOT NULL DEFAULT '[]',              -- JSON list of dates
            targets TEXT NOT NULL,                            -- JSON {priority: [respond hours, resolve hours]}
            escalations TEXT NOT NULL DEFAULT '[]',           -- JSON [{clock, at_pct, action, user_id}]
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS cmms_assets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_no TEXT NOT NULL,
            kind TEXT NOT NULL, -- customer|plant
            name TEXT NOT NULL,
            serial_no TEXT NOT NULL DEFAULT '',
            item_id TEXT,
            customer_id TEXT,
            customer_name TEXT NOT NULL DEFAULT '',
            contact_name TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            site_address TEXT NOT NULL DEFAULT '', -- for plant machines, where it stands
            mfg_machine_id TEXT,
            status TEXT NOT NULL DEFAULT 'in_service', -- in_service|down|retired
            is_critical INTEGER NOT NULL DEFAULT 0,
            installed_on TEXT,
            warranty_start TEXT,
            warranty_end TEXT,
            source_ref TEXT NOT NULL DEFAULT '', -- the delivery it came from
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, asset_no)
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_assets_serial ON cmms_assets (tenant_id, serial_no);
        CREATE INDEX IF NOT EXISTS idx_cmms_assets_customer ON cmms_assets (tenant_id, customer_id);

        CREATE TABLE IF NOT EXISTS cmms_warranty_terms (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            months INTEGER NOT NULL,
            UNIQUE (tenant_id, company_id, item_id)
        );

        CREATE TABLE IF NOT EXISTS cmms_tickets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            ticket_no TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'phone', -- phone|walk_in|portal|email|chat|internal
            external_id TEXT NOT NULL DEFAULT '',  -- the message's own id, so one message never makes two tickets
            customer_id TEXT,
            customer_name TEXT NOT NULL DEFAULT '',
            contact_name TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            contact_email TEXT NOT NULL DEFAULT '',
            asset_id TEXT,
            contract_id TEXT,
            subject TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'breakdown', -- breakdown|installation|service|question|billing|other
            priority TEXT NOT NULL DEFAULT 'normal',    -- low|normal|high|urgent
            status TEXT NOT NULL DEFAULT 'open',        -- open|in_progress|waiting|resolved|closed
            assigned_to TEXT,
            policy_id TEXT NOT NULL,
            respond_due TEXT NOT NULL,
            resolve_due TEXT NOT NULL,
            first_response_at TEXT,
            waiting_since TEXT,
            paused_minutes INTEGER NOT NULL DEFAULT 0, -- working minutes the resolve clock stood still
            resolved_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            rating INTEGER,
            reopened INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, ticket_no)
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_tickets_status ON cmms_tickets (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS cmms_ticket_messages (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL, -- incoming|reply|note|event
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            external_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_messages ON cmms_ticket_messages (tenant_id, ticket_id);

        CREATE TABLE IF NOT EXISTS cmms_escalations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            ticket_id TEXT NOT NULL,
            rule_key TEXT NOT NULL, -- clock:percent:action, each fires once per ticket
            message TEXT NOT NULL,
            user_id TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, ticket_id, rule_key)
        );

        CREATE TABLE IF NOT EXISTS cmms_contracts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            contract_no TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            coverage TEXT NOT NULL, -- comprehensive (labour and parts)|labour_only
            start_on TEXT NOT NULL,
            end_on TEXT NOT NULL,
            value TEXT NOT NULL,
            tax_rate TEXT NOT NULL DEFAULT '18',
            bill_months INTEGER NOT NULL DEFAULT 12, -- one bill every so many months, in advance
            visits_per_year INTEGER NOT NULL DEFAULT 0,
            checklist TEXT NOT NULL DEFAULT '[]',
            policy_id TEXT,
            status TEXT NOT NULL DEFAULT 'draft', -- draft|active|cancelled, and expiry follows from end_on
            renewed_from TEXT,
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, contract_no)
        );

        CREATE TABLE IF NOT EXISTS cmms_contract_assets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            contract_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            UNIQUE (tenant_id, contract_id, asset_id)
        );

        CREATE TABLE IF NOT EXISTS cmms_contract_bills (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            contract_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            due_on TEXT NOT NULL,
            amount TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending', -- pending|billed|cancelled
            invoice_id TEXT,
            invoice_no TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS cmms_plans (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            contract_id TEXT,
            every_n INTEGER NOT NULL DEFAULT 0, -- 0 when only a meter triggers it
            every_unit TEXT NOT NULL DEFAULT 'months', -- days|weeks|months
            basis TEXT NOT NULL DEFAULT 'done', -- done: count from the day it was done, fixed: keep to the calendar
            next_due_on TEXT,
            end_on TEXT,
            point_id TEXT,               -- the meter, when hours or cycles trigger it
            every_reading TEXT,
            next_due_reading TEXT,
            lead_days INTEGER NOT NULL DEFAULT 7,
            checklist TEXT NOT NULL DEFAULT '[]',
            est_minutes INTEGER NOT NULL DEFAULT 60,
            assigned_to TEXT,
            status TEXT NOT NULL DEFAULT 'active', -- active|paused|ended
            last_done_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_plans ON cmms_plans (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS cmms_points (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            name TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL, -- meter (only goes up)|condition
            min_value TEXT,
            max_value TEXT,
            horizon_days INTEGER NOT NULL DEFAULT 14, -- warn when the trend reaches a limit within this time
            last_value TEXT,
            last_read_at TEXT,
            trend_from TEXT NOT NULL DEFAULT '', -- readings before the last repair do not count
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS cmms_readings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            point_id TEXT NOT NULL,
            value TEXT NOT NULL,
            read_at TEXT NOT NULL,
            job_id TEXT,
            actor_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_readings ON cmms_readings (tenant_id, point_id, read_at);

        CREATE TABLE IF NOT EXISTS cmms_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            job_no TEXT NOT NULL,
            kind TEXT NOT NULL, -- breakdown|preventive|predictive|installation|inspection
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            asset_id TEXT,
            ticket_id TEXT,
            plan_id TEXT,
            point_id TEXT,
            contract_id TEXT,
            customer_id TEXT, -- empty for the company's own machines
            customer_name TEXT NOT NULL DEFAULT '',
            contact_name TEXT NOT NULL DEFAULT '',
            contact_phone TEXT NOT NULL DEFAULT '',
            site_address TEXT NOT NULL DEFAULT '',
            cover TEXT NOT NULL DEFAULT 'none', -- warranty|comprehensive|labour_only|none|internal, fixed when the job opens
            priority TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'open', -- open|assigned|travelling|working|on_hold|completed|closed|cancelled
            assigned_to TEXT,
            due_on TEXT,
            scheduled_on TEXT,
            scheduled_time TEXT NOT NULL DEFAULT '',
            est_minutes INTEGER NOT NULL DEFAULT 60,
            checklist TEXT NOT NULL DEFAULT '[]', -- JSON [{text, result, note}]
            hold_reason TEXT NOT NULL DEFAULT '',
            down_from TEXT,
            down_to TEXT,
            downtime_minutes INTEGER NOT NULL DEFAULT 0,
            mfg_downtime_id TEXT,
            cause TEXT NOT NULL DEFAULT '',
            work_done TEXT NOT NULL DEFAULT '',
            labour_minutes INTEGER NOT NULL DEFAULT 0,
            labour_cost TEXT NOT NULL DEFAULT '0',
            parts_cost TEXT NOT NULL DEFAULT '0',
            signed_by TEXT NOT NULL DEFAULT '',
            unsigned_reason TEXT NOT NULL DEFAULT '',
            signature_key TEXT NOT NULL DEFAULT '',
            completed_by TEXT,
            completed_at TEXT,
            invoice_id TEXT,
            invoice_no TEXT NOT NULL DEFAULT '',
            closed_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, job_no)
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_jobs_status ON cmms_jobs (tenant_id, company_id, status);
        CREATE INDEX IF NOT EXISTS idx_cmms_jobs_asset ON cmms_jobs (tenant_id, asset_id);

        CREATE TABLE IF NOT EXISTS cmms_job_visits (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            travel_at TEXT,
            check_in_at TEXT,
            check_in_place TEXT NOT NULL DEFAULT '', -- latitude,longitude when the phone shared it
            check_out_at TEXT,
            minutes INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_visits ON cmms_job_visits (tenant_id, job_id);

        CREATE TABLE IF NOT EXISTS cmms_job_parts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            batch_no TEXT,
            serial_no TEXT,
            qty TEXT NOT NULL,
            qty_returned TEXT NOT NULL DEFAULT '0',
            unit_cost TEXT NOT NULL,
            cost TEXT NOT NULL,       -- ledger value still on the job
            unit_price TEXT NOT NULL DEFAULT '0',
            chargeable INTEGER NOT NULL DEFAULT 0,
            account_code TEXT NOT NULL,
            issued_by TEXT NOT NULL,
            issued_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_cmms_parts ON cmms_job_parts (tenant_id, job_id);

        CREATE TABLE IF NOT EXISTS cmms_job_photos (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            caption TEXT NOT NULL DEFAULT '',
            content_type TEXT NOT NULL,
            storage_key TEXT NOT NULL,
            added_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS cmms_articles (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            item_id TEXT,
            ticket_id TEXT, -- the ticket it was learned from
            status TEXT NOT NULL DEFAULT 'published', -- draft|published|archived
            helped INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """,
    ),
]
