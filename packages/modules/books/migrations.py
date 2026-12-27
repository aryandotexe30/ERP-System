from __future__ import annotations

MIGRATIONS = [
    (
        "books_001_initial",
        """
        CREATE TABLE IF NOT EXISTS books_gst_periods (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            period TEXT NOT NULL, -- 2026-04
            credit_igst TEXT NOT NULL DEFAULT '0.00',
            credit_cgst TEXT NOT NULL DEFAULT '0.00',
            credit_sgst TEXT NOT NULL DEFAULT '0.00',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, period)
        );
        CREATE TABLE IF NOT EXISTS books_bank_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            bank_account_id TEXT NOT NULL,
            line_date TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            reference TEXT NOT NULL DEFAULT '',
            amount TEXT NOT NULL, -- above zero came in, below zero went out
            balance_after TEXT NOT NULL DEFAULT '',
            fingerprint TEXT NOT NULL,
            position INTEGER NOT NULL DEFAULT 0,
            journal_line_id TEXT,
            matched_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, bank_account_id, fingerprint),
            UNIQUE (tenant_id, journal_line_id)
        );
        CREATE INDEX IF NOT EXISTS idx_books_bank_lines ON books_bank_lines (tenant_id, company_id, bank_account_id, line_date);
        """,
    ),
    (
        "books_002_tds",
        """
        CREATE TABLE IF NOT EXISTS books_tds_rates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            rate_person TEXT NOT NULL,
            rate_other TEXT NOT NULL,
            bill_limit TEXT NOT NULL,
            period_limit TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, kind, starts_on)
        );
        CREATE TABLE IF NOT EXISTS books_tds_bills (
            bill_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL
        );
        """,
    ),
    (
        "books_003_gstr2b",
        """
        CREATE TABLE IF NOT EXISTS books_2b_files (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            period TEXT NOT NULL,
            file_name TEXT NOT NULL,
            not_read TEXT NOT NULL DEFAULT '', -- parts of the file that are left to the user
            imported_by TEXT NOT NULL DEFAULT '',
            imported_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, period)
        );
        CREATE TABLE IF NOT EXISTS books_2b_docs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            period TEXT NOT NULL,
            gstin TEXT NOT NULL,
            supplier TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL, -- invoice|credit|debit
            doc_no TEXT NOT NULL,
            doc_date TEXT NOT NULL,
            taxable TEXT NOT NULL,
            igst TEXT NOT NULL,
            cgst TEXT NOT NULL,
            sgst TEXT NOT NULL,
            available INTEGER NOT NULL DEFAULT 1,
            reason TEXT NOT NULL DEFAULT '',
            reverse_charge INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_books_2b_docs ON books_2b_docs (tenant_id, company_id, period);
        """,
    ),
    (
        "books_004_reverse_charge",
        """
        CREATE TABLE IF NOT EXISTS books_reverse_bills (
            bill_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            rate TEXT NOT NULL,
            taxable TEXT NOT NULL,
            igst TEXT NOT NULL,
            cgst TEXT NOT NULL,
            sgst TEXT NOT NULL
        );
        """,
    ),
    (
        "books_005_assets",
        """
        CREATE TABLE IF NOT EXISTS books_assets (
            asset_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            starts_on TEXT NOT NULL, -- the first day that is charged here
            opening TEXT NOT NULL DEFAULT '0.00', -- charged before that day, in earlier books
            sold_on TEXT,
            sold_for TEXT
        );
        """,
    ),
    (
        "books_006_regular_and_budgets",
        """
        CREATE TABLE IF NOT EXISTS books_regular (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            debit_code TEXT NOT NULL,
            credit_code TEXT NOT NULL,
            amount TEXT NOT NULL,
            every_months INTEGER NOT NULL,
            first_on TEXT NOT NULL,
            ends_on TEXT,
            cost_center_id TEXT,
            active INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS books_regular_runs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            regular_id TEXT NOT NULL,
            due_on TEXT NOT NULL,
            journal_id TEXT, -- empty when it was skipped
            UNIQUE (tenant_id, regular_id, due_on)
        );
        CREATE TABLE IF NOT EXISTS books_budgets (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            year TEXT NOT NULL, -- 2026 for April 2026 to March 2027
            account_code TEXT NOT NULL,
            cost_center_id TEXT NOT NULL DEFAULT '', -- empty for the whole business
            amount TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, year, account_code, cost_center_id)
        );
        """,
    ),
    (
        "books_007_small_suppliers",
        """
        CREATE TABLE IF NOT EXISTS books_supplier_kinds (
            vendor_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL, -- micro|small|other
            agreed_days INTEGER NOT NULL DEFAULT 0, -- 0 when nothing is agreed in writing
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        """,
    ),
]
