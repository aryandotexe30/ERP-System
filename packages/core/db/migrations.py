from __future__ import annotations

from typing import List, Tuple

from packages.core.db.base import DatabaseAdapter
from packages.core.utils import utc_now_iso


class MigrationRunner:
    """Tracks and executes ordered versioned migrations per module."""

    def __init__(self, db: DatabaseAdapter) -> None:
        self.db = db
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS core_migrations (
                module_id TEXT NOT NULL,
                version_id TEXT NOT NULL,
                applied_at TEXT NOT NULL,
                PRIMARY KEY (module_id, version_id)
            );
            """
        )

    def applied_versions(self, module_id: str) -> set:
        rows = self.db.fetchall(
            "SELECT version_id FROM core_migrations WHERE module_id = ?",
            (module_id,),
        )
        return {str(r["version_id"]) for r in rows}

    def run(self, module_id: str, migrations: List[Tuple[str, str]]) -> List[str]:
        applied = self.applied_versions(module_id)
        executed: List[str] = []
        for version_id, ddl in migrations:
            if version_id in applied:
                continue
            self.db.executescript(ddl)
            self.db.execute(
                "INSERT INTO core_migrations (module_id, version_id, applied_at) VALUES (?, ?, ?)",
                (module_id, version_id, utc_now_iso()),
            )
            executed.append(version_id)
        return executed
