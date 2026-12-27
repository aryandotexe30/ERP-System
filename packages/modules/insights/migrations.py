from __future__ import annotations

from typing import List, Tuple

MIGRATIONS: List[Tuple[str, str]] = [
    (
        "insights_001_initial",
        """
        CREATE TABLE IF NOT EXISTS insights_answers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            question TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_insights_answers_user ON insights_answers (tenant_id, company_id, user_id, created_at);
        """,
    )
]
