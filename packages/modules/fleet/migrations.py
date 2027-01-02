from __future__ import annotations

from typing import List, Tuple

FLEET_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "fleet_001_core",
        """
        CREATE TABLE IF NOT EXISTS fleet_vehicles (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            reg_no TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL,
            ownership TEXT NOT NULL DEFAULT 'own', -- own|leased|hired
            owner_name TEXT NOT NULL DEFAULT '',
            fuel_type TEXT NOT NULL,
            capacity_kg TEXT NOT NULL DEFAULT '0',
            tank_size TEXT NOT NULL DEFAULT '0',
            expected_mileage TEXT NOT NULL DEFAULT '0',
            odometer TEXT NOT NULL DEFAULT '0',
            segment INTEGER NOT NULL DEFAULT 1, -- goes up when the odometer is corrected or replaced
            driver_id TEXT,
            chassis_no TEXT NOT NULL DEFAULT '',
            engine_no TEXT NOT NULL DEFAULT '',
            bought_on TEXT,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active', -- active|retired
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, reg_no)
        );

        CREATE TABLE IF NOT EXISTS fleet_readings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            segment INTEGER NOT NULL,
            day TEXT NOT NULL,
            odometer TEXT NOT NULL,
            source_type TEXT NOT NULL, -- opening|trip_start|trip_end|fuel|service
            source_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_readings ON fleet_readings (tenant_id, vehicle_id, segment);

        CREATE TABLE IF NOT EXISTS fleet_drivers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            licence_no TEXT NOT NULL DEFAULT '',
            licence_class TEXT NOT NULL DEFAULT '',
            user_id TEXT, -- the login that sees My trips
            joined_on TEXT,
            emergency_contact TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active', -- active|left
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_drivers ON fleet_drivers (tenant_id, company_id);

        CREATE TABLE IF NOT EXISTS fleet_assignments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            driver_id TEXT NOT NULL,
            from_date TEXT NOT NULL,
            to_date TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_assignments ON fleet_assignments (tenant_id, vehicle_id);

        CREATE TABLE IF NOT EXISTS fleet_documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            owner_type TEXT NOT NULL, -- vehicle|driver
            owner_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            number TEXT NOT NULL DEFAULT '',
            issuer TEXT NOT NULL DEFAULT '',
            issued_on TEXT,
            expires_on TEXT, -- empty when it never expires
            remind_days INTEGER NOT NULL DEFAULT 30,
            file_key TEXT,
            file_name TEXT NOT NULL DEFAULT '',
            file_type TEXT NOT NULL DEFAULT '',
            expense_id TEXT,
            status TEXT NOT NULL DEFAULT 'current', -- current|replaced|removed
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_documents ON fleet_documents (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS fleet_trips (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            trip_no TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            driver_id TEXT NOT NULL,
            helper_name TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL,
            destination TEXT NOT NULL,
            goods TEXT NOT NULL DEFAULT '',
            load_kg TEXT NOT NULL DEFAULT '0',
            planned_start TEXT NOT NULL,
            planned_end TEXT NOT NULL,
            planned_km TEXT NOT NULL DEFAULT '0',
            started_at TEXT,
            ended_at TEXT,
            start_odometer TEXT,
            end_odometer TEXT,
            customer_id TEXT,
            customer_name TEXT NOT NULL DEFAULT '',
            freight_amount TEXT NOT NULL DEFAULT '0',
            invoice_id TEXT,
            invoice_no TEXT NOT NULL DEFAULT '',
            lr_no TEXT NOT NULL DEFAULT '',
            eway_bill_no TEXT NOT NULL DEFAULT '',
            eway_valid_until TEXT,
            override_note TEXT NOT NULL DEFAULT '', -- why it left with an expired paper
            cancel_reason TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned', -- planned|on_road|completed|settled|cancelled
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, trip_no)
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_trips ON fleet_trips (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS fleet_stops (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            trip_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            place TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'delivery', -- delivery|pickup|other
            party_name TEXT NOT NULL DEFAULT '',
            consignment_id TEXT,
            status TEXT NOT NULL DEFAULT 'pending', -- pending|done|failed
            done_at TEXT,
            received_by TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_stops ON fleet_stops (tenant_id, trip_id);

        CREATE TABLE IF NOT EXISTS fleet_route_log (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            trip_id TEXT NOT NULL,
            happened_at TEXT NOT NULL,
            kind TEXT NOT NULL,
            place TEXT NOT NULL DEFAULT '',
            odometer TEXT,
            note TEXT NOT NULL DEFAULT '',
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_route_log ON fleet_route_log (tenant_id, trip_id);

        CREATE TABLE IF NOT EXISTS fleet_consignments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            delivery_id TEXT NOT NULL,
            challan_no TEXT NOT NULL,
            customer_name TEXT NOT NULL DEFAULT '',
            value TEXT NOT NULL DEFAULT '0',
            dispatched_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'waiting', -- waiting|on_trip|delivered|not_ours
            trip_id TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, delivery_id)
        );

        CREATE TABLE IF NOT EXISTS fleet_expenses (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            expense_no TEXT NOT NULL,
            kind TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            trip_id TEXT,
            driver_id TEXT,
            amount TEXT NOT NULL,                 -- the cost, without GST that can be claimed back
            tax_amount TEXT NOT NULL DEFAULT '0', -- GST claimed back
            spent_on TEXT NOT NULL,
            paid_from TEXT NOT NULL, -- cash|bank|fastag|driver|supplier
            vendor_id TEXT,
            vendor_name TEXT NOT NULL DEFAULT '',
            bill_ref TEXT NOT NULL DEFAULT '',
            bill_id TEXT,
            journal_id TEXT,
            void_journal_id TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'posted', -- posted|voided
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, expense_no)
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_expenses ON fleet_expenses (tenant_id, company_id, vehicle_id);

        CREATE TABLE IF NOT EXISTS fleet_fuel (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            expense_id TEXT NOT NULL,
            segment INTEGER NOT NULL,
            filled_on TEXT NOT NULL,
            odometer TEXT NOT NULL,
            quantity TEXT NOT NULL,
            rate TEXT NOT NULL,
            full_tank INTEGER NOT NULL DEFAULT 1,
            station TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'posted', -- posted|voided
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_fuel ON fleet_fuel (tenant_id, company_id, vehicle_id);

        CREATE TABLE IF NOT EXISTS fleet_driver_money (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            driver_id TEXT NOT NULL,
            trip_id TEXT,
            kind TEXT NOT NULL, -- advance|returned|paid
            amount TEXT NOT NULL,
            via TEXT NOT NULL, -- cash|bank
            happened_on TEXT NOT NULL,
            journal_id TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_driver_money ON fleet_driver_money (tenant_id, driver_id);

        CREATE TABLE IF NOT EXISTS fleet_tag_recharges (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            amount TEXT NOT NULL,
            via TEXT NOT NULL,
            happened_on TEXT NOT NULL,
            journal_id TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fleet_reminders (
            tenant_id TEXT NOT NULL,
            reminder_key TEXT NOT NULL,
            sent_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, reminder_key)
        );
        """,
    ),
    (
        "fleet_002_maintenance",
        """
        CREATE TABLE IF NOT EXISTS fleet_service_plans (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            task TEXT NOT NULL,
            every_km TEXT NOT NULL DEFAULT '0',
            every_days INTEGER NOT NULL DEFAULT 0,
            last_done_on TEXT NOT NULL,
            last_done_km TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active', -- active|stopped
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_service_plans ON fleet_service_plans (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS fleet_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            job_no TEXT NOT NULL,
            vehicle_id TEXT NOT NULL,
            trip_id TEXT,
            kind TEXT NOT NULL, -- service|breakdown|accident|tyres|other
            problem TEXT NOT NULL,
            plan_ids TEXT NOT NULL DEFAULT '[]',
            off_road INTEGER NOT NULL DEFAULT 1, -- the vehicle cannot be sent out while the job is open
            opened_on TEXT NOT NULL,
            closed_on TEXT,
            odometer TEXT,
            workshop TEXT NOT NULL DEFAULT '',
            work_done TEXT NOT NULL DEFAULT '',
            expense_id TEXT,
            status TEXT NOT NULL DEFAULT 'open', -- open|done|cancelled
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, job_no)
        );
        CREATE INDEX IF NOT EXISTS idx_fleet_jobs ON fleet_jobs (tenant_id, company_id, status);
        """,
    ),
]
