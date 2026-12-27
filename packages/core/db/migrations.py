from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Tuple, Union

from packages.core.db.base import DatabaseAdapter
from packages.core.utils import new_id, utc_now_iso

logger = logging.getLogger(__name__)

MigrationAction = Union[str, Callable[[DatabaseAdapter], None]]


def ensure_warnings_table(db: DatabaseAdapter) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS core_migration_warnings (
            id TEXT PRIMARY KEY,
            migration_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            row_id TEXT NOT NULL,
            original_value TEXT NOT NULL,
            resolved_value TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        """
    )


def record_migration_warning(
    db: DatabaseAdapter,
    migration_id: str,
    table_name: str,
    tenant_id: str,
    row_id: str,
    original_value: str,
    resolved_value: str = "",
    details: str = "",
) -> None:
    ensure_warnings_table(db)
    db.execute(
        "INSERT INTO core_migration_warnings (id, migration_id, table_name, tenant_id, row_id, original_value, resolved_value, details, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (new_id("mw"), migration_id, table_name, tenant_id, row_id, original_value, resolved_value, details, utc_now_iso()),
    )
    logger.warning(
        "Migration %s reported conflict on %s (tenant=%s, row=%s, original=%s, resolved=%s): %s",
        migration_id, table_name, tenant_id, row_id, original_value, resolved_value, details,
    )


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
        ensure_warnings_table(self.db)

    def applied_versions(self, module_id: str) -> set:
        rows = self.db.fetchall(
            "SELECT version_id FROM core_migrations WHERE module_id = ?",
            (module_id,),
        )
        return {str(r["version_id"]) for r in rows}

    def list_warnings(self, migration_id: str = "") -> List[Dict[str, Any]]:
        if migration_id:
            return self.db.fetchall(
                "SELECT * FROM core_migration_warnings WHERE migration_id = ? ORDER BY created_at ASC",
                (migration_id,),
            )
        return self.db.fetchall("SELECT * FROM core_migration_warnings ORDER BY created_at ASC")

    def run(self, module_id: str, migrations: List[Tuple[str, MigrationAction]]) -> List[str]:
        applied = self.applied_versions(module_id)
        executed: List[str] = []
        for version_id, action in migrations:
            if version_id in applied:
                continue
            if callable(action):
                action(self.db)
            else:
                self.db.executescript(action)
            self.db.execute(
                "INSERT INTO core_migrations (module_id, version_id, applied_at) VALUES (?, ?, ?)",
                (module_id, version_id, utc_now_iso()),
            )
            executed.append(version_id)
        return executed
