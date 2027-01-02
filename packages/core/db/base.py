from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence


class DatabaseAdapter(ABC):
    backend_name: str = "abstract"

    @abstractmethod
    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        """Execute a single SQL statement."""

    @abstractmethod
    def executescript(self, script: str) -> None:
        """Execute multiple DDL statements separated by semicolons."""

    @abstractmethod
    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        """Execute query and return single row dict or None."""

    @abstractmethod
    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        """Execute query and return list of row dicts."""

    @abstractmethod
    def list_tables(self) -> List[str]:
        """Return all user table names."""

    @abstractmethod
    def table_columns(self, table_name: str) -> List[str]:
        """Return column names for a given table."""

    @abstractmethod
    @contextmanager
    def transaction(self, tenant_id: Optional[str] = None) -> Iterator[None]:
        """Run a block inside an atomic DB transaction (sets RLS context on Postgres)."""

    @contextmanager
    def remembering(self) -> Iterator[None]:
        """Within one request, a far-away database may answer the same question once. A local one has no need to."""
        yield

    @abstractmethod
    def lock_row(self, table: str, tenant_id: str, row_id: str) -> None:
        """Acquire a row/write lock before balance checks to prevent concurrent oversell races."""

    @abstractmethod
    def ensure_tenant_rls_context(self, tenant_id: str) -> None:
        """Set active tenant context for row-level security where supported."""

    @abstractmethod
    def backup_to(self, destination_path: str) -> str:
        """Create a consistent database backup file."""

    @abstractmethod
    def close(self) -> None:
        """Close underlying connections."""
