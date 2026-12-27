from __future__ import annotations

from typing import List, Tuple

BI_AI_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "bi_001_initial",
        """
        CREATE TABLE IF NOT EXISTS bi_saved_reports (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            dataset TEXT NOT NULL,
            group_by TEXT,
            metric TEXT NOT NULL DEFAULT 'count',
            filters_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bi_scheduled_reports (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            report_id TEXT NOT NULL,
            cron_expr TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'email',
            recipients_json TEXT NOT NULL DEFAULT '[]',
            export_format TEXT NOT NULL DEFAULT 'csv',
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bi_ai_queries (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            user_id TEXT,
            question TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT 'local',
            intent TEXT NOT NULL DEFAULT '',
            answer_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS bi_anomalies (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            severity TEXT NOT NULL, -- high|medium|low
            category TEXT NOT NULL, -- duplicate_bill|high_discount|overdue_ar|stock_variance
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL
        );
        """,
    )
]
