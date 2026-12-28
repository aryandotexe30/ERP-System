from __future__ import annotations

from typing import List, Tuple

PROCUREMENT_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "proc_001_initial",
        """
        CREATE TABLE IF NOT EXISTS proc_vendors (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            gstin_tax_id TEXT NOT NULL DEFAULT '',
            msme_reg_no TEXT NOT NULL DEFAULT '',
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            on_time_rate REAL NOT NULL DEFAULT 100.0,
            quality_score REAL NOT NULL DEFAULT 100.0,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS proc_vendor_kyc (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            doc_type TEXT NOT NULL, -- tax_cert|bank_proof|msme_udyam|iso_cert
            doc_number TEXT NOT NULL DEFAULT '',
            storage_key TEXT NOT NULL DEFAULT '',
            verified INTEGER NOT NULL DEFAULT 0,
            expiry_date TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_requisitions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            req_no TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            department TEXT NOT NULL DEFAULT 'Procurement',
            items_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'open', -- open|approved|converted|rejected
            source TEXT NOT NULL DEFAULT 'manual', -- manual|auto_reorder|mrp
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_rfqs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            rfq_no TEXT NOT NULL,
            title TEXT NOT NULL,
            items_json TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'open', -- open|awarded|closed
            awarded_vendor_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_rfq_quotes (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            rfq_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            unit_price_total TEXT NOT NULL,
            freight_cost TEXT NOT NULL DEFAULT '0.00',
            lead_time_days INTEGER NOT NULL DEFAULT 7,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_purchase_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            po_no TEXT NOT NULL,
            po_type TEXT NOT NULL DEFAULT 'standard', -- standard|blanket
            vendor_id TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            order_date TEXT NOT NULL,
            expected_date TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'INR',
            subtotal TEXT NOT NULL,
            tax_total TEXT NOT NULL,
            grand_total TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft', -- draft|pending_approval|approved|partial_received|received|billed|cancelled
            approval_request_id TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_po_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            po_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            description TEXT NOT NULL,
            qty TEXT NOT NULL,
            received_qty TEXT NOT NULL DEFAULT '0',
            unit_cost TEXT NOT NULL,
            tax_rate TEXT NOT NULL DEFAULT '18.00',
            line_total TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_grns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            grn_no TEXT NOT NULL,
            po_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            qc_hold INTEGER NOT NULL DEFAULT 0,
            receipt_date TEXT NOT NULL,
            on_time INTEGER NOT NULL DEFAULT 1,
            journal_id TEXT,
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_grn_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            grn_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            qty_received TEXT NOT NULL,
            unit_cost TEXT NOT NULL,
            batch_no TEXT,
            expiry_date TEXT
        );

        CREATE TABLE IF NOT EXISTS proc_returns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            return_no TEXT NOT NULL,
            grn_id TEXT,
            vendor_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            unit_cost TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS proc_landed_costs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            grn_id TEXT NOT NULL,
            freight_cost TEXT NOT NULL DEFAULT '0.00',
            customs_duty TEXT NOT NULL DEFAULT '0.00',
            insurance_cost TEXT NOT NULL DEFAULT '0.00',
            other_charges TEXT NOT NULL DEFAULT '0.00',
            total_landed_cost TEXT NOT NULL,
            hs_code TEXT NOT NULL DEFAULT '',
            lc_reference TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        "proc_002_requisition_and_grn_links",
        """
        ALTER TABLE proc_po_lines ADD COLUMN requisition_id TEXT;
        ALTER TABLE proc_grn_lines ADD COLUMN po_line_id TEXT;
        """,
    ),
    (
        "proc_100_vendor_address",
        """
        ALTER TABLE proc_vendors ADD COLUMN address TEXT NOT NULL DEFAULT '';
        ALTER TABLE proc_vendors ADD COLUMN state_code TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        "proc_102_indexes",
        """
        CREATE INDEX IF NOT EXISTS idx_proc_po_lines_po_id ON proc_po_lines (tenant_id, po_id);
        CREATE INDEX IF NOT EXISTS idx_proc_grn_lines_grn_id ON proc_grn_lines (tenant_id, grn_id);
        """,
    ),
    (
        "proc_103_purchase_requests",
        """
        ALTER TABLE proc_requisitions ADD COLUMN note TEXT NOT NULL DEFAULT '';
        ALTER TABLE proc_requisitions ADD COLUMN needed_by TEXT;
        ALTER TABLE proc_requisitions ADD COLUMN approval_request_id TEXT;
        ALTER TABLE proc_requisitions ADD COLUMN decided_by TEXT;
        ALTER TABLE proc_requisitions ADD COLUMN decided_at TEXT;
        ALTER TABLE proc_requisitions ADD COLUMN decision_note TEXT NOT NULL DEFAULT '';
        ALTER TABLE proc_rfqs ADD COLUMN requisition_id TEXT;
        ALTER TABLE proc_purchase_orders ADD COLUMN rfq_id TEXT;
        CREATE INDEX IF NOT EXISTS idx_proc_po_lines_requisition_id ON proc_po_lines (tenant_id, requisition_id);
        """,
    ),
    (
        "proc_104_advances_and_call_offs",
        """
        ALTER TABLE proc_vendors ADD COLUMN advance_pct TEXT NOT NULL DEFAULT '0';
        CREATE TABLE IF NOT EXISTS proc_po_calls (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            po_id TEXT NOT NULL,
            po_line_id TEXT NOT NULL,
            due_date TEXT NOT NULL,
            qty TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_proc_po_calls_po_id ON proc_po_calls (tenant_id, po_id);
        """,
    ),
]
