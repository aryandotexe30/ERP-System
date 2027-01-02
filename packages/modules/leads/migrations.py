from __future__ import annotations

from typing import List, Tuple

MIGRATIONS: List[Tuple[str, str]] = [
    (
        "lead_001_initial",
        """
        CREATE TABLE IF NOT EXISTS lead_profiles (
            id TEXT PRIMARY KEY, -- the id of the lead in sales_leads
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_id TEXT,
            need TEXT NOT NULL DEFAULT '',
            item_id TEXT,
            product_name TEXT NOT NULL DEFAULT '',
            qty TEXT NOT NULL DEFAULT '0',
            needed_by TEXT NOT NULL DEFAULT '',
            city TEXT NOT NULL DEFAULT '',
            state_code TEXT NOT NULL DEFAULT '',
            website TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '',
            source_title TEXT NOT NULL DEFAULT '',
            source_dated TEXT NOT NULL DEFAULT '',
            found_on TEXT NOT NULL DEFAULT '',
            by_ai INTEGER NOT NULL DEFAULT 0,
            no_contact INTEGER NOT NULL DEFAULT 0,
            is_sample INTEGER NOT NULL DEFAULT 0,
            received_on TEXT NOT NULL,
            lost_reason TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lead_profiles_company ON lead_profiles (tenant_id, company_id);

        CREATE TABLE IF NOT EXISTS lead_contacts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            lead_id TEXT NOT NULL,
            kind TEXT NOT NULL, -- call|message|email|meeting|note
            outcome TEXT NOT NULL DEFAULT '', -- interested|reached|no_answer|not_now, empty for a note
            note TEXT NOT NULL DEFAULT '',
            happened_on TEXT NOT NULL,
            ask_again_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lead_contacts_lead ON lead_contacts (tenant_id, company_id, lead_id);

        CREATE TABLE IF NOT EXISTS lead_steps (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            lead_id TEXT NOT NULL,
            step TEXT NOT NULL,
            due_on TEXT NOT NULL DEFAULT '',
            done_on TEXT NOT NULL DEFAULT '',
            skipped INTEGER NOT NULL DEFAULT 0,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, lead_id, step)
        );

        CREATE TABLE IF NOT EXISTS lead_found (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            job_id TEXT NOT NULL DEFAULT '',
            origin TEXT NOT NULL,
            name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            what TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            unsure INTEGER NOT NULL DEFAULT 0,
            source_url TEXT NOT NULL DEFAULT '',
            source_title TEXT NOT NULL DEFAULT '',
            source_dated TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new', -- new|added|dismissed
            lead_id TEXT,
            created_at TEXT NOT NULL,
            decided_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_lead_found_company ON lead_found (tenant_id, company_id, status);

        CREATE TABLE IF NOT EXISTS lead_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            lead_id TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL, -- find|ideas|read|research|advice|nearby
            question TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL, -- running|done|failed
            error TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lead_jobs_lead ON lead_jobs (tenant_id, company_id, lead_id, kind);
        """,
    ),
    (
        "lead_002_nearby",
        """
        ALTER TABLE lead_found ADD COLUMN phone TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_found ADD COLUMN email TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_found ADD COLUMN website TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_found ADD COLUMN lat TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_found ADD COLUMN lon TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_found ADD COLUMN km TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_profiles ADD COLUMN km TEXT NOT NULL DEFAULT '';
        ALTER TABLE lead_profiles ADD COLUMN km_from TEXT NOT NULL DEFAULT '';
        CREATE TABLE IF NOT EXISTS lead_places (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            words TEXT NOT NULL,
            name TEXT NOT NULL,
            lat TEXT NOT NULL,
            lon TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, words)
        );
        """,
    ),
]
