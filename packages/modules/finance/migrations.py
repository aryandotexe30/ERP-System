from __future__ import annotations

from typing import List, Tuple

from packages.core.db.base import DatabaseAdapter
from packages.core.db.migrations import MigrationAction, record_migration_warning


def _migrate_fin_003_unique_journal_no(db: DatabaseAdapter) -> None:
    dup_groups = db.fetchall(
        "SELECT tenant_id, company_id, journal_no, COUNT(*) AS cnt FROM fin_journals "
        "GROUP BY tenant_id, company_id, journal_no HAVING COUNT(*) > 1"
    )
    if dup_groups:
        cols = set(db.table_columns("fin_journals"))
        if "original_journal_no" not in cols:
            db.execute("ALTER TABLE fin_journals ADD COLUMN original_journal_no TEXT")
        for grp in dup_groups:
            tid = str(grp["tenant_id"])
            cid = str(grp["company_id"])
            orig_no = str(grp["journal_no"])
            rows = db.fetchall(
                "SELECT id, created_at FROM fin_journals WHERE tenant_id = ? AND company_id = ? AND journal_no = ? "
                "ORDER BY created_at ASC, id ASC",
                (tid, cid, orig_no),
            )
            for idx, row in enumerate(rows):
                if idx == 0:
                    record_migration_warning(
                        db,
                        migration_id="fin_003_unique_journal_no",
                        table_name="fin_journals",
                        tenant_id=tid,
                        row_id=str(row["id"]),
                        original_value=orig_no,
                        resolved_value=orig_no,
                        details="Duplicate journal_no group detected; earliest journal kept original number",
                    )
                    continue
                suffix = idx
                candidate = f"{orig_no}-DUP{suffix}"
                while db.fetchone(
                    "SELECT id FROM fin_journals WHERE tenant_id = ? AND company_id = ? AND journal_no = ?",
                    (tid, cid, candidate),
                ):
                    suffix += 1
                    candidate = f"{orig_no}-DUP{suffix}"
                db.execute(
                    "UPDATE fin_journals SET original_journal_no = COALESCE(original_journal_no, journal_no), journal_no = ? "
                    "WHERE tenant_id = ? AND id = ?",
                    (candidate, tid, row["id"]),
                )
                record_migration_warning(
                    db,
                    migration_id="fin_003_unique_journal_no",
                    table_name="fin_journals",
                    tenant_id=tid,
                    row_id=str(row["id"]),
                    original_value=orig_no,
                    resolved_value=candidate,
                    details="Duplicate journal_no disambiguated during upgrade; original_journal_no preserved",
                )

    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_fin_journals_no ON fin_journals(tenant_id, company_id, journal_no)")


FINANCE_MIGRATIONS: List[Tuple[str, MigrationAction]] = [
    (
        "fin_001_initial",
        """
        CREATE TABLE IF NOT EXISTS fin_accounts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            account_type TEXT NOT NULL, -- asset|liability|equity|revenue|cogs|expense
            parent_code TEXT,
            currency TEXT NOT NULL DEFAULT 'INR',
            is_system INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS fin_journals (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            journal_no TEXT NOT NULL,
            entry_date TEXT NOT NULL,
            description TEXT NOT NULL,
            ref_type TEXT,
            ref_id TEXT,
            currency TEXT NOT NULL DEFAULT 'INR',
            fx_rate TEXT NOT NULL DEFAULT '1',
            total_debit TEXT NOT NULL,
            total_credit TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'posted',
            is_recurring INTEGER NOT NULL DEFAULT 0,
            recurrence_rule TEXT,
            auto_reverse_date TEXT,
            posted_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_journal_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            journal_id TEXT NOT NULL,
            account_code TEXT NOT NULL,
            account_name TEXT NOT NULL,
            debit TEXT NOT NULL DEFAULT '0.00',
            credit TEXT NOT NULL DEFAULT '0.00',
            cost_center_id TEXT,
            description TEXT NOT NULL DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS fin_ar_invoices (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            invoice_no TEXT NOT NULL,
            invoice_type TEXT NOT NULL DEFAULT 'tax_invoice', -- tax_invoice|proforma|credit_note|debit_note
            customer_id TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            customer_gstin TEXT NOT NULL DEFAULT '',
            company_state TEXT NOT NULL DEFAULT '27',
            place_of_supply TEXT NOT NULL DEFAULT '27',
            issue_date TEXT NOT NULL,
            due_date TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            subtotal TEXT NOT NULL,
            tax_total TEXT NOT NULL,
            cgst_total TEXT NOT NULL DEFAULT '0.00',
            sgst_total TEXT NOT NULL DEFAULT '0.00',
            igst_total TEXT NOT NULL DEFAULT '0.00',
            grand_total TEXT NOT NULL,
            paid_amount TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'open', -- draft|open|partial|paid|overdue|cancelled
            irn TEXT,
            eway_bill_no TEXT,
            journal_id TEXT,
            ref_type TEXT,
            ref_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_ar_invoice_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            invoice_id TEXT NOT NULL,
            item_id TEXT,
            description TEXT NOT NULL,
            hsn_sac TEXT NOT NULL DEFAULT '',
            qty TEXT NOT NULL,
            unit_price TEXT NOT NULL,
            discount_amount TEXT NOT NULL DEFAULT '0.00',
            tax_rate TEXT NOT NULL DEFAULT '0.00',
            tax_amount TEXT NOT NULL DEFAULT '0.00',
            line_total TEXT NOT NULL,
            account_code TEXT NOT NULL DEFAULT '4000'
        );

        CREATE TABLE IF NOT EXISTS fin_ap_bills (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            bill_no TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            vendor_invoice_no TEXT NOT NULL DEFAULT '',
            po_id TEXT,
            grn_id TEXT,
            match_status TEXT NOT NULL DEFAULT 'direct', -- direct|2way_matched|3way_matched|variance
            bill_date TEXT NOT NULL,
            due_date TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            subtotal TEXT NOT NULL,
            tax_total TEXT NOT NULL,
            tds_rate TEXT NOT NULL DEFAULT '0.00',
            tds_amount TEXT NOT NULL DEFAULT '0.00',
            grand_total TEXT NOT NULL,
            paid_amount TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'open', -- draft|open|partial|paid|overdue|cancelled
            journal_id TEXT,
            ref_type TEXT,
            ref_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_ap_bill_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            bill_id TEXT NOT NULL,
            item_id TEXT,
            description TEXT NOT NULL,
            hsn_sac TEXT NOT NULL DEFAULT '',
            qty TEXT NOT NULL,
            unit_cost TEXT NOT NULL,
            tax_rate TEXT NOT NULL DEFAULT '0.00',
            tax_amount TEXT NOT NULL DEFAULT '0.00',
            line_total TEXT NOT NULL,
            account_code TEXT NOT NULL DEFAULT '5000'
        );

        CREATE TABLE IF NOT EXISTS fin_payments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            payment_no TEXT NOT NULL,
            direction TEXT NOT NULL, -- inbound|outbound
            party_type TEXT NOT NULL, -- customer|vendor
            party_id TEXT NOT NULL,
            invoice_id TEXT,
            bill_id TEXT,
            bank_account_id TEXT,
            payment_mode TEXT NOT NULL DEFAULT 'bank_transfer', -- cash|bank_transfer|upi|card|cheque|pdc
            cheque_no TEXT,
            pdc_maturity_date TEXT,
            amount TEXT NOT NULL,
            payment_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'cleared', -- cleared|pdc_pending|bounced
            journal_id TEXT,
            reference TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_bank_accounts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            account_no TEXT NOT NULL,
            ifsc_swift TEXT NOT NULL DEFAULT '',
            bank_name TEXT NOT NULL DEFAULT '',
            gl_account_code TEXT NOT NULL DEFAULT '1010',
            currency TEXT NOT NULL DEFAULT 'INR',
            is_petty_cash INTEGER NOT NULL DEFAULT 0,
            opening_balance TEXT NOT NULL DEFAULT '0.00',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_bank_statements (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            bank_account_id TEXT NOT NULL,
            txn_date TEXT NOT NULL,
            description TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            amount TEXT NOT NULL, -- positive=credit/inflow, negative=debit/outflow
            reconciled INTEGER NOT NULL DEFAULT 0,
            matched_payment_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_cost_centers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS fin_budgets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            cost_center_id TEXT NOT NULL,
            account_code TEXT NOT NULL,
            period_name TEXT NOT NULL,
            allocated_amount TEXT NOT NULL,
            alert_threshold_pct REAL NOT NULL DEFAULT 80.0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_fixed_assets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_code TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            purchase_date TEXT NOT NULL,
            purchase_cost TEXT NOT NULL,
            salvage_value TEXT NOT NULL DEFAULT '0.00',
            useful_life_years INTEGER NOT NULL DEFAULT 5,
            depreciation_method TEXT NOT NULL DEFAULT 'SLM', -- SLM|WDV
            wdv_rate_pct REAL NOT NULL DEFAULT 15.0,
            accumulated_depreciation TEXT NOT NULL DEFAULT '0.00',
            custodian TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active', -- active|disposed|scrapped
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, asset_code)
        );

        CREATE TABLE IF NOT EXISTS fin_depreciation_entries (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            period_date TEXT NOT NULL,
            amount TEXT NOT NULL,
            book_value_after TEXT NOT NULL,
            journal_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS fin_tax_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT 'IN',
            tax_type TEXT NOT NULL DEFAULT 'GST', -- GST|VAT|SALES_TAX|TDS|TCS
            rate_pct TEXT NOT NULL,
            is_reverse_charge INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS fin_period_locks (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            lock_until_date TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            locked_by TEXT,
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        "fin_002_irp_einvoice",
        """
        ALTER TABLE fin_ar_invoices ADD COLUMN irn_status TEXT NOT NULL DEFAULT 'pending_irp';
        ALTER TABLE fin_ar_invoices ADD COLUMN irp_ack_no TEXT;
        ALTER TABLE fin_ar_invoices ADD COLUMN irp_ack_date TEXT;
        ALTER TABLE fin_ar_invoices ADD COLUMN irp_signed_qr TEXT;
        """,
    ),
    ("fin_003_unique_journal_no", _migrate_fin_003_unique_journal_no),
    (
        "fin_004_bill_type",
        """
        ALTER TABLE fin_ap_bills ADD COLUMN bill_type TEXT NOT NULL DEFAULT 'bill';
        """,
    ),
    (
        "fin_100_indexes",
        """
        CREATE INDEX IF NOT EXISTS idx_fin_journal_lines_journal_id ON fin_journal_lines (tenant_id, journal_id);
        CREATE INDEX IF NOT EXISTS idx_fin_ar_invoice_lines_invoice_id ON fin_ar_invoice_lines (tenant_id, invoice_id);
        CREATE INDEX IF NOT EXISTS idx_fin_ap_bill_lines_bill_id ON fin_ap_bill_lines (tenant_id, bill_id);
        CREATE INDEX IF NOT EXISTS idx_fin_payments_invoice_id ON fin_payments (tenant_id, invoice_id);
        """,
    ),
]
