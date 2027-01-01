from __future__ import annotations

from typing import List, Tuple

MIGRATIONS: List[Tuple[str, str]] = [
    (
        "plan_001_initial",
        """
        CREATE TABLE IF NOT EXISTS plan_settings (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            values_json TEXT NOT NULL DEFAULT '{}',
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS plan_rules (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            customer_id TEXT NOT NULL DEFAULT '',
            policy TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, item_id, customer_id)
        );

        CREATE TABLE IF NOT EXISTS plan_customer_forecasts (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            customer_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            month TEXT NOT NULL,
            qty TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, customer_id, item_id, month)
        );
        """,
    ),
    (
        "plan_002_days",
        """
        CREATE TABLE IF NOT EXISTS plan_days (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            day TEXT NOT NULL,
            values_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id, day)
        );

        CREATE TABLE IF NOT EXISTS plan_answers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            question TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        "plan_003_simulation",
        """
        CREATE TABLE IF NOT EXISTS plan_simulations (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            values_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id)
        );
        """,
    ),
]
