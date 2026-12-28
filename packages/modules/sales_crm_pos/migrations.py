from __future__ import annotations

from typing import List, Tuple

SALES_CRM_POS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "sales_001_initial",
        """
        CREATE TABLE IF NOT EXISTS sales_customers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            gstin TEXT NOT NULL DEFAULT '',
            state_code TEXT NOT NULL DEFAULT '27',
            territory TEXT NOT NULL DEFAULT 'West',
            price_tier TEXT NOT NULL DEFAULT 'standard',
            credit_limit TEXT NOT NULL DEFAULT '0.00',
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS sales_leads (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            company_name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'manual', -- web|email|referral|campaign|manual
            territory TEXT NOT NULL DEFAULT 'West',
            score INTEGER NOT NULL DEFAULT 50,
            estimated_value TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'new', -- new|qualified|converted|lost
            assigned_to TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_opportunities (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            lead_id TEXT,
            customer_id TEXT,
            title TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'prospecting', -- prospecting|qualification|proposal|negotiation|won|lost
            value TEXT NOT NULL DEFAULT '0.00',
            probability_pct INTEGER NOT NULL DEFAULT 25,
            owner_id TEXT,
            expected_close_date TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_activities (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            activity_type TEXT NOT NULL, -- call|email|meeting|note
            summary TEXT NOT NULL,
            due_date TEXT,
            owner_id TEXT,
            completed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_campaigns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'digital',
            budget TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_price_lists (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            tier TEXT NOT NULL, -- standard|wholesale|retail|distributor
            item_id TEXT NOT NULL,
            min_qty REAL NOT NULL DEFAULT 1,
            unit_price TEXT NOT NULL,
            discount_pct REAL NOT NULL DEFAULT 0,
            UNIQUE (tenant_id, company_id, tier, item_id, min_qty)
        );

        CREATE TABLE IF NOT EXISTS sales_quotations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            quote_no TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            customer_id TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            lines_json TEXT NOT NULL,
            subtotal TEXT NOT NULL,
            discount_pct REAL NOT NULL DEFAULT 0,
            tax_total TEXT NOT NULL,
            grand_total TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft', -- draft|sent|accepted|converted|rejected
            e_signed_by TEXT,
            approval_request_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            order_no TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            order_date TEXT NOT NULL,
            subtotal TEXT NOT NULL,
            tax_total TEXT NOT NULL,
            grand_total TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'confirmed', -- confirmed|partial_delivered|delivered|invoiced|cancelled
            is_recurring INTEGER NOT NULL DEFAULT 0,
            recurrence_interval TEXT,
            sales_rep_id TEXT,
            commission_amount TEXT NOT NULL DEFAULT '0.00',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_order_lines (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            order_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            description TEXT NOT NULL,
            qty TEXT NOT NULL,
            delivered_qty TEXT NOT NULL DEFAULT '0',
            unit_price TEXT NOT NULL,
            tax_rate TEXT NOT NULL DEFAULT '18.00',
            line_total TEXT NOT NULL,
            reservation_id TEXT
        );

        CREATE TABLE IF NOT EXISTS sales_deliveries (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            challan_no TEXT NOT NULL,
            order_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            dispatch_date TEXT NOT NULL,
            carrier TEXT NOT NULL DEFAULT '',
            tracking_no TEXT NOT NULL DEFAULT '',
            invoice_id TEXT,
            cogs_journal_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_rmas (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            rma_no TEXT NOT NULL,
            order_id TEXT,
            customer_id TEXT NOT NULL,
            customer_name TEXT NOT NULL,
            item_id TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            qty TEXT NOT NULL,
            refund_unit_price TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            credit_note_id TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sales_pos_terminals (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            warehouse_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS sales_pos_shifts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            terminal_id TEXT NOT NULL,
            cashier_id TEXT NOT NULL,
            opening_cash TEXT NOT NULL,
            closing_cash TEXT,
            expected_cash TEXT,
            variance_cash TEXT,
            status TEXT NOT NULL DEFAULT 'open', -- open|closed
            opened_at TEXT NOT NULL,
            closed_at TEXT
        );

        CREATE TABLE IF NOT EXISTS sales_pos_orders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            client_txn_id TEXT NOT NULL,
            receipt_no TEXT NOT NULL,
            terminal_id TEXT,
            shift_id TEXT,
            customer_id TEXT,
            items_json TEXT NOT NULL,
            payments_json TEXT NOT NULL,
            subtotal TEXT NOT NULL,
            tax_total TEXT NOT NULL,
            grand_total TEXT NOT NULL,
            loyalty_earned INTEGER NOT NULL DEFAULT 0,
            loyalty_redeemed INTEGER NOT NULL DEFAULT 0,
            invoice_id TEXT,
            synced_at TEXT NOT NULL,
            UNIQUE (tenant_id, client_txn_id)
        );

        CREATE TABLE IF NOT EXISTS sales_loyalty_accounts (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            points_balance INTEGER NOT NULL DEFAULT 0,
            tier TEXT NOT NULL DEFAULT 'silver',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, customer_id)
        );
        """,
    ),
    (
        "sales_002_promised_date",
        """
        ALTER TABLE sales_order_lines ADD COLUMN promised_date TEXT;
        """,
    ),
    (
        "sales_100_addresses_and_quotes",
        """
        ALTER TABLE sales_customers ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1;
        ALTER TABLE sales_customers ADD COLUMN billing_address TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_customers ADD COLUMN shipping_address TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_quotations ADD COLUMN valid_until TEXT;
        ALTER TABLE sales_quotations ADD COLUMN order_id TEXT;
        """,
    ),
    (
        "sales_101_return_source",
        """
        ALTER TABLE sales_rmas ADD COLUMN invoice_id TEXT;
        """,
    ),
    (
        "sales_102_indexes",
        """
        CREATE INDEX IF NOT EXISTS idx_sales_order_lines_order_id ON sales_order_lines (tenant_id, order_id);
        """,
    ),
    (
        "sales_103_customer_po",
        """
        ALTER TABLE sales_orders ADD COLUMN customer_po_no TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_orders ADD COLUMN customer_po_date TEXT NOT NULL DEFAULT '';
        """,
    ),
    (
        "sales_104_counter_tills",
        """
        ALTER TABLE sales_pos_shifts ADD COLUMN paid_out TEXT NOT NULL DEFAULT '0';
        ALTER TABLE sales_pos_shifts ADD COLUMN note TEXT NOT NULL DEFAULT '';
        CREATE INDEX IF NOT EXISTS idx_sales_pos_orders_shift ON sales_pos_orders (tenant_id, shift_id);
        """,
    ),
    (
        "sales_105_firm_orders",
        """
        ALTER TABLE sales_orders ADD COLUMN non_cancellable INTEGER NOT NULL DEFAULT 0;
        """,
    ),
    (
        "sales_106_deals",
        """
        ALTER TABLE sales_opportunities ADD COLUMN application TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_opportunities ADD COLUMN item_id TEXT;
        ALTER TABLE sales_opportunities ADD COLUMN product_name TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_opportunities ADD COLUMN qty TEXT NOT NULL DEFAULT '0';
        ALTER TABLE sales_opportunities ADD COLUMN uom TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_opportunities ADD COLUMN target_price TEXT NOT NULL DEFAULT '0';
        ALTER TABLE sales_opportunities ADD COLUMN needed_by TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_opportunities ADD COLUMN lost_reason TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_opportunities ADD COLUMN order_id TEXT;
        ALTER TABLE sales_opportunities ADD COLUMN closed_at TEXT NOT NULL DEFAULT '';
        ALTER TABLE sales_quotations ADD COLUMN opportunity_id TEXT;

        CREATE TABLE IF NOT EXISTS sales_deal_trials (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            opportunity_id TEXT NOT NULL,
            kind TEXT NOT NULL, -- sample|data_sheet|trial
            description TEXT NOT NULL,
            qty TEXT NOT NULL DEFAULT '',
            sent_on TEXT NOT NULL,
            follow_up_on TEXT NOT NULL DEFAULT '',
            result TEXT NOT NULL DEFAULT 'waiting', -- waiting|passed|failed
            remarks TEXT NOT NULL DEFAULT '',
            result_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sales_deal_trials_opportunity ON sales_deal_trials (tenant_id, opportunity_id);
        """,
    ),
]
