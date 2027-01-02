from __future__ import annotations

from typing import List, Tuple

PROJECTS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "proj_001_core",
        """
        CREATE TABLE IF NOT EXISTS proj_people (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            designation TEXT NOT NULL DEFAULT '',
            user_id TEXT,                 -- login that fills this person's timesheet
            hr_employee_id TEXT,          -- set when the HR module owns this person
            weekly_hours TEXT NOT NULL DEFAULT '48',
            cost_rate TEXT NOT NULL DEFAULT '0', -- per hour
            bill_rate TEXT NOT NULL DEFAULT '0', -- per hour, before GST
            status TEXT NOT NULL DEFAULT 'active', -- active|left
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_people ON proj_people (tenant_id, company_id);

        CREATE TABLE IF NOT EXISTS proj_projects (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_no TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            customer_id TEXT NOT NULL DEFAULT '',
            customer_name TEXT NOT NULL DEFAULT '',
            manager_id TEXT,              -- proj_people.id
            billing_method TEXT NOT NULL, -- fixed|milestone|time_materials|non_billable
            contract_value TEXT NOT NULL DEFAULT '0', -- before GST
            tax_rate TEXT NOT NULL DEFAULT '18',
            sac_code TEXT NOT NULL DEFAULT '9983',
            markup_pct TEXT NOT NULL DEFAULT '0', -- added to billable costs
            work_week INTEGER NOT NULL DEFAULT 6, -- 6 is Monday to Saturday
            start_date TEXT NOT NULL,
            end_date TEXT,
            status TEXT NOT NULL DEFAULT 'planned', -- planned|active|on_hold|completed|cancelled
            cost_center_id TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, project_no)
        );

        CREATE TABLE IF NOT EXISTS proj_budgets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            category TEXT NOT NULL, -- labour|material|expense|subcontract
            amount TEXT NOT NULL,
            UNIQUE (tenant_id, project_id, category)
        );

        CREATE TABLE IF NOT EXISTS proj_tasks (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            parent_id TEXT,
            seq INTEGER NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'task',   -- task|milestone
            status TEXT NOT NULL DEFAULT 'todo', -- todo|in_progress|review|done
            priority TEXT NOT NULL DEFAULT 'normal', -- low|normal|high
            assignee_id TEXT,
            start_date TEXT,
            end_date TEXT,
            baseline_start TEXT, -- the plan when the project was started
            baseline_end TEXT,
            est_hours TEXT NOT NULL DEFAULT '0',
            progress_pct TEXT NOT NULL DEFAULT '0',
            is_billable INTEGER NOT NULL DEFAULT 1,
            bill_amount TEXT NOT NULL DEFAULT '0', -- milestones only
            billing_id TEXT,
            done_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_tasks ON proj_tasks (tenant_id, project_id);

        CREATE TABLE IF NOT EXISTS proj_task_links (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            after_id TEXT NOT NULL, -- must finish before task_id starts
            lag_days INTEGER NOT NULL DEFAULT 0,
            UNIQUE (tenant_id, task_id, after_id)
        );
        CREATE INDEX IF NOT EXISTS idx_proj_task_links ON proj_task_links (tenant_id, project_id);

        CREATE TABLE IF NOT EXISTS proj_time (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            task_id TEXT,
            person_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            hours TEXT NOT NULL,
            is_billable INTEGER NOT NULL DEFAULT 1,
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft', -- draft|submitted|approved|rejected
            reject_reason TEXT NOT NULL DEFAULT '',
            cost_rate TEXT, -- fixed when approved
            bill_rate TEXT, -- fixed when invoiced
            billing_id TEXT,
            decided_by TEXT,
            decided_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_time_project ON proj_time (tenant_id, project_id);
        CREATE INDEX IF NOT EXISTS idx_proj_time_person ON proj_time (tenant_id, person_id, work_date);

        CREATE TABLE IF NOT EXISTS proj_costs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            task_id TEXT,
            category TEXT NOT NULL, -- material|expense|subcontract
            cost_date TEXT NOT NULL,
            description TEXT NOT NULL,
            item_id TEXT,
            warehouse_id TEXT,
            batch_no TEXT,
            qty TEXT NOT NULL DEFAULT '1',
            returned_qty TEXT NOT NULL DEFAULT '0',
            unit_cost TEXT NOT NULL,
            amount TEXT NOT NULL,             -- cost before GST, net of returns
            tax_amount TEXT NOT NULL DEFAULT '0',
            paid_from TEXT NOT NULL DEFAULT '', -- ledger account, empty for stock and supplier bills
            vendor_name TEXT NOT NULL DEFAULT '',
            is_billable INTEGER NOT NULL DEFAULT 0,
            bill_rate TEXT NOT NULL DEFAULT '0', -- per unit, before GST
            billing_id TEXT,
            source_type TEXT NOT NULL, -- stock|paid|ap_bill, or the module that recorded it
            source_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'posted', -- posted|reversed
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_costs ON proj_costs (tenant_id, project_id);

        CREATE TABLE IF NOT EXISTS proj_billings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            invoice_id TEXT NOT NULL,
            invoice_no TEXT NOT NULL,
            issue_date TEXT NOT NULL,
            contract_amount TEXT NOT NULL DEFAULT '0', -- part of the agreed price, before GST
            extras_amount TEXT NOT NULL DEFAULT '0',   -- time and costs charged as used, before GST
            status TEXT NOT NULL DEFAULT 'issued', -- issued|credited
            credit_note_id TEXT,
            credit_note_no TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_billings ON proj_billings (tenant_id, project_id);

        CREATE TABLE IF NOT EXISTS proj_wip_postings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            posted_on TEXT NOT NULL,
            unbilled TEXT NOT NULL, -- balance in the ledger after this posting
            advance TEXT NOT NULL,
            journal_id TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, project_id, seq)
        );
        """,
    ),
    (
        "proj_002_planning",
        """
        CREATE TABLE IF NOT EXISTS proj_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            billing_method TEXT NOT NULL,
            work_week INTEGER NOT NULL DEFAULT 6,
            lines_json TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS proj_allocations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            person_id TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT '',
            hours_per_week TEXT NOT NULL DEFAULT '0',
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            bill_rate TEXT, -- overrides the person's rate on this project
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proj_allocations ON proj_allocations (tenant_id, project_id);
        """,
    ),
    (
        "proj_003_sales_source",
        """
        ALTER TABLE proj_projects ADD COLUMN source_kind TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_projects ADD COLUMN source_id TEXT NOT NULL DEFAULT '';
        ALTER TABLE proj_projects ADD COLUMN source_no TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_proj_source ON proj_projects (tenant_id, source_id);
        """,
    ),
]
