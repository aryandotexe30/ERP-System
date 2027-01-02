from __future__ import annotations

import os
from typing import List, Tuple

from packages.core.db.base import DatabaseAdapter
from packages.core.db.migrations import MigrationAction, record_migration_warning


def _migrate_core_002_hardening(db: DatabaseAdapter) -> None:
    user_cols = set(db.table_columns("core_users"))
    if "must_change_password" not in user_cols:
        db.execute("ALTER TABLE core_users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")

    dup_groups = db.fetchall(
        "SELECT tenant_id, seq, COUNT(*) AS cnt FROM core_audit_logs "
        "GROUP BY tenant_id, seq HAVING COUNT(*) > 1"
    )
    if not dup_groups:
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_core_audit_tenant_seq ON core_audit_logs(tenant_id, seq)")
        return

    # Preserve original audit rows and seq numbers without rewriting immutable history.
    audit_cols = set(db.table_columns("core_audit_logs"))
    if "legacy_dup" not in audit_cols:
        db.execute("ALTER TABLE core_audit_logs ADD COLUMN legacy_dup INTEGER NOT NULL DEFAULT 0")

    for grp in dup_groups:
        rows = db.fetchall(
            "SELECT id, created_at FROM core_audit_logs WHERE tenant_id = ? AND seq = ? ORDER BY created_at ASC, id ASC",
            (grp["tenant_id"], grp["seq"]),
        )
        for idx, row in enumerate(rows):
            is_extra = idx > 0
            if is_extra:
                db.execute("UPDATE core_audit_logs SET legacy_dup = 1 WHERE id = ?", (row["id"],))
            record_migration_warning(
                db,
                migration_id="core_002_hardening",
                table_name="core_audit_logs",
                tenant_id=str(grp["tenant_id"]),
                row_id=str(row["id"]),
                original_value=f"seq={grp['seq']}",
                resolved_value="legacy_dup=1 (original seq preserved)" if is_extra else "kept primary",
                details="Pre-existing duplicate audit sequence detected during upgrade; original audit entry left unmodified",
            )

    db.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_core_audit_tenant_seq "
        "ON core_audit_logs(tenant_id, seq) WHERE legacy_dup = 0"
    )


def _migrate_core_003_demo_pw_flag(db: DatabaseAdapter) -> None:
    from packages.core.auth import verify_password

    demo_admin_pw = os.environ.get("ERP_DEMO_ADMIN_PASSWORD", "Admin@1234")
    demo_user_pw = os.environ.get("ERP_DEMO_USER_PASSWORD", "Demo@1234")
    checks = [
        ("admin@msme-erp.local", demo_admin_pw),
        ("cfo@msme-erp.local", demo_user_pw),
        ("sales@msme-erp.local", demo_user_pw),
    ]
    for email, default_pw in checks:
        rows = db.fetchall(
            "SELECT id, password_hash, must_change_password FROM core_users WHERE email = ?",
            (email,),
        )
        for row in rows:
            if int(row.get("must_change_password") or 0) == 0 and verify_password(default_pw, str(row["password_hash"])):
                db.execute("UPDATE core_users SET must_change_password = 1 WHERE id = ?", (row["id"],))


def _migrate_core_004_token_version(db: DatabaseAdapter) -> None:
    user_cols = set(db.table_columns("core_users"))
    if "token_version" not in user_cols:
        db.execute("ALTER TABLE core_users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0")


def _migrate_core_005_sign_in(db: DatabaseAdapter) -> None:
    if "sso_subject" not in set(db.table_columns("core_users")):
        db.execute("ALTER TABLE core_users ADD COLUMN sso_subject TEXT")
    db.execute(
        "CREATE TABLE IF NOT EXISTS core_sessions (id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, user_id TEXT NOT NULL, "
        "method TEXT NOT NULL, created_at TEXT NOT NULL, expires_at INTEGER NOT NULL)"
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_core_sessions_user ON core_sessions (tenant_id, user_id)")
    db.execute(
        "CREATE TABLE IF NOT EXISTS core_sign_in_providers (tenant_id TEXT NOT NULL, provider TEXT NOT NULL, client_id TEXT NOT NULL, "
        "secret_sealed TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (tenant_id, provider))"
    )


CORE_MIGRATIONS: List[Tuple[str, MigrationAction]] = [
    (
        "core_001_initial",
        """
        CREATE TABLE IF NOT EXISTS core_tenants (
            id TEXT PRIMARY KEY,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            deployment_mode TEXT NOT NULL DEFAULT 'onprem',
            plan TEXT NOT NULL DEFAULT 'enterprise',
            status TEXT NOT NULL DEFAULT 'active',
            enabled_modules_json TEXT NOT NULL DEFAULT '["*"]',
            max_users INTEGER NOT NULL DEFAULT 500,
            max_companies INTEGER NOT NULL DEFAULT 20,
            storage_quota_mb INTEGER NOT NULL DEFAULT 10240,
            settings_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_companies (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            legal_name TEXT NOT NULL DEFAULT '',
            tax_id TEXT NOT NULL DEFAULT '',
            state_code TEXT NOT NULL DEFAULT '27',
            country TEXT NOT NULL DEFAULT 'IN',
            base_currency TEXT NOT NULL DEFAULT 'INR',
            default_language TEXT NOT NULL DEFAULT 'en',
            address_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, code)
        );

        CREATE TABLE IF NOT EXISTS core_branches (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            city TEXT NOT NULL DEFAULT '',
            state_code TEXT NOT NULL DEFAULT '',
            is_head_office INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS core_fiscal_years (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            is_closed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_currencies (
            code TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            symbol TEXT NOT NULL,
            decimal_places INTEGER NOT NULL DEFAULT 2
        );

        CREATE TABLE IF NOT EXISTS core_fx_rates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            from_currency TEXT NOT NULL,
            to_currency TEXT NOT NULL,
            rate TEXT NOT NULL,
            effective_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_users (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            email TEXT NOT NULL,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            branch_id TEXT,
            department TEXT NOT NULL DEFAULT 'General',
            language TEXT NOT NULL DEFAULT 'en',
            is_active INTEGER NOT NULL DEFAULT 1,
            mfa_enabled INTEGER NOT NULL DEFAULT 0,
            mfa_secret TEXT,
            sso_provider TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, email)
        );

        CREATE TABLE IF NOT EXISTS core_roles (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            permissions_json TEXT NOT NULL DEFAULT '[]',
            is_system INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, name)
        );

        CREATE TABLE IF NOT EXISTS core_user_roles (
            tenant_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            role_id TEXT NOT NULL,
            PRIMARY KEY (tenant_id, user_id, role_id)
        );

        CREATE TABLE IF NOT EXISTS core_api_keys (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            name TEXT NOT NULL,
            key_prefix TEXT NOT NULL,
            key_hash TEXT NOT NULL,
            scopes_json TEXT NOT NULL DEFAULT '["*"]',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_abac_policies (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            resource TEXT NOT NULL,
            action TEXT NOT NULL,
            effect TEXT NOT NULL DEFAULT 'allow',
            conditions_json TEXT NOT NULL DEFAULT '{}',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_audit_logs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            actor_id TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            old_values_json TEXT,
            new_values_json TEXT,
            ip_address TEXT NOT NULL DEFAULT '',
            prev_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_approval_rules (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            name TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            min_amount REAL NOT NULL DEFAULT 0,
            min_discount_pct REAL NOT NULL DEFAULT 0,
            department TEXT NOT NULL DEFAULT '',
            approver_role TEXT NOT NULL DEFAULT 'Admin',
            levels INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_approval_requests (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            rule_id TEXT,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0,
            discount_pct REAL NOT NULL DEFAULT 0,
            department TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            current_level INTEGER NOT NULL DEFAULT 1,
            required_levels INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_approval_actions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            request_id TEXT NOT NULL,
            approver_id TEXT NOT NULL,
            decision TEXT NOT NULL,
            level INTEGER NOT NULL DEFAULT 1,
            comment TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_custom_fields (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            field_key TEXT NOT NULL,
            label TEXT NOT NULL,
            field_type TEXT NOT NULL DEFAULT 'text',
            options_json TEXT NOT NULL DEFAULT '[]',
            required INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, entity_type, field_key)
        );

        CREATE TABLE IF NOT EXISTS core_custom_values (
            tenant_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            field_key TEXT NOT NULL,
            value_json TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, entity_type, entity_id, field_key)
        );

        CREATE TABLE IF NOT EXISTS core_number_series (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            series_key TEXT NOT NULL,
            prefix TEXT NOT NULL,
            padding INTEGER NOT NULL DEFAULT 4,
            next_value INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (tenant_id, company_id, series_key)
        );

        CREATE TABLE IF NOT EXISTS core_print_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            name TEXT NOT NULL,
            html_template TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            job_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            result_json TEXT,
            last_error TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS core_licenses (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            license_token TEXT NOT NULL,
            issued_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        );
        """,
    ),
    ("core_002_hardening", _migrate_core_002_hardening),
    ("core_003_demo_pw_flag", _migrate_core_003_demo_pw_flag),
    ("core_004_token_version", _migrate_core_004_token_version),
    ("core_005_sign_in", _migrate_core_005_sign_in),
]
