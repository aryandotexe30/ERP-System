from __future__ import annotations

from typing import List, Tuple

AI_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "ai_001_initial",
        """
        CREATE TABLE IF NOT EXISTS ai_settings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL UNIQUE,
            key_sealed TEXT NOT NULL DEFAULT '',
            key_saved_at TEXT,
            model TEXT NOT NULL DEFAULT '',
            research_on INTEGER NOT NULL DEFAULT 0,
            company_data_on INTEGER NOT NULL DEFAULT 0,
            monthly_limit TEXT NOT NULL DEFAULT '10',
            roles_json TEXT NOT NULL DEFAULT '',
            about_business TEXT NOT NULL DEFAULT '',
            updated_by TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ai_usage (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            month TEXT NOT NULL,
            purpose TEXT NOT NULL,
            model TEXT NOT NULL,
            status TEXT NOT NULL,
            tokens_in INTEGER NOT NULL DEFAULT 0,
            tokens_out INTEGER NOT NULL DEFAULT 0,
            searches INTEGER NOT NULL DEFAULT 0,
            cost TEXT NOT NULL DEFAULT '0',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ai_usage_month ON ai_usage (tenant_id, month);

        CREATE TABLE IF NOT EXISTS ai_research (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            topic TEXT NOT NULL,
            question TEXT NOT NULL,
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            is_example INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ai_research_company ON ai_research (tenant_id, company_id, created_at);

        CREATE TABLE IF NOT EXISTS ai_research_links (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            research_id TEXT NOT NULL,
            record_type TEXT NOT NULL,
            record_id TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, research_id, record_type, record_id)
        );
        """,
    ),
    (
        "ai_002_questions",
        """
        CREATE TABLE IF NOT EXISTS ai_questions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            question TEXT NOT NULL,
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            result_json TEXT NOT NULL DEFAULT '{}',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_ai_questions_person ON ai_questions (tenant_id, company_id, created_by, created_at);
        """,
    ),
    (
        "ai_003_google",
        """
        ALTER TABLE ai_settings ADD COLUMN provider TEXT NOT NULL DEFAULT 'anthropic';
        ALTER TABLE ai_research ADD COLUMN private INTEGER NOT NULL DEFAULT 0;
        """,
    ),
]
