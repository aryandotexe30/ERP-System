from __future__ import annotations

from typing import List, Tuple

DMS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "dms_001_documents_and_notices",
        """
        CREATE TABLE IF NOT EXISTS dms_folders (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            parent_id TEXT,
            name TEXT NOT NULL,
            system_key TEXT NOT NULL DEFAULT '',
            roles_json TEXT NOT NULL DEFAULT '[]', -- role names that may open it, empty means everyone who may read documents
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dms_documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            folder_id TEXT NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            current_version INTEGER NOT NULL DEFAULT 1,
            expiry_date TEXT,
            status TEXT NOT NULL DEFAULT 'active', -- active|archived
            search_text TEXT NOT NULL DEFAULT '',  -- lower-case title, description, tags, file name and contents
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS dms_documents_folder ON dms_documents (tenant_id, company_id, folder_id);

        CREATE TABLE IF NOT EXISTS dms_document_versions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            filename TEXT NOT NULL,
            content_type TEXT NOT NULL,
            size INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            storage_key TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            text_content TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, document_id, version)
        );

        CREATE TABLE IF NOT EXISTS dms_tags (
            tenant_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            tag TEXT NOT NULL,
            PRIMARY KEY (tenant_id, document_id, tag)
        );

        CREATE TABLE IF NOT EXISTS dms_links (
            tenant_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, document_id, entity_type, entity_id)
        );
        CREATE INDEX IF NOT EXISTS dms_links_entity ON dms_links (tenant_id, entity_type, entity_id);

        CREATE TABLE IF NOT EXISTS dms_shares (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            document_id TEXT NOT NULL,
            party_kind TEXT NOT NULL, -- customer|supplier
            party_id TEXT NOT NULL,
            shared_by TEXT NOT NULL,
            shared_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, document_id, party_kind, party_id)
        );

        CREATE TABLE IF NOT EXISTS dms_comments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            body TEXT NOT NULL,
            mentions_json TEXT NOT NULL DEFAULT '[]',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            edited_at TEXT,
            deleted_at TEXT
        );
        CREATE INDEX IF NOT EXISTS dms_comments_entity ON dms_comments (tenant_id, entity_type, entity_id);

        CREATE TABLE IF NOT EXISTS dms_notifications (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            event TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            ref_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            read_at TEXT
        );
        CREATE INDEX IF NOT EXISTS dms_notifications_user ON dms_notifications (tenant_id, user_id, read_at);

        CREATE TABLE IF NOT EXISTS dms_notice_settings (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            event TEXT NOT NULL,
            in_app INTEGER NOT NULL,
            email INTEGER NOT NULL,
            webhook INTEGER NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, event)
        );

        CREATE TABLE IF NOT EXISTS dms_preferences (
            tenant_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            muted_json TEXT NOT NULL DEFAULT '[]',
            digest TEXT NOT NULL DEFAULT 'off', -- off|daily|weekly
            digest_hour INTEGER NOT NULL DEFAULT 9,
            last_digest_on TEXT,
            PRIMARY KEY (tenant_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS dms_outbox (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            channel TEXT NOT NULL, -- email|push|webhook
            recipient TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            event TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL, -- waiting|sent|failed|not_connected
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            sent_at TEXT
        );
        CREATE INDEX IF NOT EXISTS dms_outbox_status ON dms_outbox (status, created_at);
        """,
    ),
    (
        "dms_002_portals",
        """
        CREATE TABLE IF NOT EXISTS dms_portal_settings (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_on INTEGER NOT NULL DEFAULT 0,
            supplier_on INTEGER NOT NULL DEFAULT 0,
            welcome TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS dms_portal_accounts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL, -- customer|supplier
            party_id TEXT NOT NULL,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'invited', -- invited|active|disabled
            last_login_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, email)
        );

        CREATE TABLE IF NOT EXISTS dms_portal_tokens (
            token_hash TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            purpose TEXT NOT NULL, -- invite|session
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dms_portal_attempts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            email TEXT NOT NULL,
            ip_address TEXT NOT NULL,
            attempted_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS dms_portal_attempts_at ON dms_portal_attempts (tenant_id, attempted_at);

        CREATE TABLE IF NOT EXISTS dms_quote_replies (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            quote_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            response TEXT NOT NULL, -- accepted|rejected
            replied_by TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, quote_id)
        );

        CREATE TABLE IF NOT EXISTS dms_portal_requests (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            number TEXT NOT NULL,
            subject TEXT NOT NULL,
            description TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'normal',
            status TEXT NOT NULL DEFAULT 'open', -- open|closed
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dms_portal_messages (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            author TEXT NOT NULL,
            from_customer INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dms_rfq_invites (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            rfq_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            reply_by TEXT,
            status TEXT NOT NULL DEFAULT 'invited', -- invited|replied|declined
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, rfq_id, vendor_id)
        );

        CREATE TABLE IF NOT EXISTS dms_po_replies (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            po_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            response TEXT NOT NULL, -- accepted|question
            promised_date TEXT,
            note TEXT NOT NULL DEFAULT '',
            replied_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, po_id)
        );

        CREATE TABLE IF NOT EXISTS dms_asns (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asn_no TEXT NOT NULL,
            po_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            ship_date TEXT NOT NULL,
            arrival_date TEXT NOT NULL,
            carrier TEXT NOT NULL DEFAULT '',
            tracking_no TEXT NOT NULL DEFAULT '',
            lines_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'on_the_way', -- on_the_way|arrived
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dms_supplier_invoices (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            vendor_id TEXT NOT NULL,
            po_id TEXT NOT NULL,
            invoice_no TEXT NOT NULL,
            invoice_date TEXT NOT NULL,
            amount TEXT NOT NULL,
            document_id TEXT,
            status TEXT NOT NULL DEFAULT 'submitted', -- submitted|accepted|rejected
            bill_id TEXT,
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            decided_by TEXT,
            decided_at TEXT
        );
        """,
    ),
    (
        "dms_003_mail_account",
        """
        CREATE TABLE IF NOT EXISTS dms_mail_accounts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            address TEXT NOT NULL,
            from_name TEXT NOT NULL DEFAULT '',
            provider TEXT NOT NULL,
            smtp_host TEXT NOT NULL,
            smtp_port INTEGER NOT NULL,
            imap_host TEXT NOT NULL DEFAULT '',
            imap_port INTEGER NOT NULL DEFAULT 993,
            username TEXT NOT NULL DEFAULT '',
            password_sealed TEXT NOT NULL,         -- never sent back or logged
            read_on INTEGER NOT NULL DEFAULT 0,
            folder TEXT NOT NULL DEFAULT 'INBOX',
            uid_validity TEXT NOT NULL DEFAULT '', -- where reading has got to
            last_uid BIGINT NOT NULL DEFAULT 0,
            looked_at INTEGER NOT NULL DEFAULT 0,  -- how many messages
            checked_at TEXT NOT NULL DEFAULT '',
            read_error TEXT NOT NULL DEFAULT '',
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS dms_mail_taken ( -- only messages something was made of
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            sender TEXT NOT NULL,
            subject TEXT NOT NULL,
            outcome TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """,
    ),
]
