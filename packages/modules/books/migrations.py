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
]
