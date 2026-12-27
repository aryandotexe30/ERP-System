from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence

from packages.core.db.base import DatabaseAdapter


class SQLiteAdapter(DatabaseAdapter):
    backend_name = "sqlite"

    def __init__(self, db_path: str = "./data/erp.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            parent = os.path.dirname(os.path.abspath(db_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.RLock()
        self._in_memory_conn: Optional[sqlite3.Connection] = None
        if db_path == ":memory:":
            self._in_memory_conn = self._create_conn()

    def _create_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def _conn(self) -> sqlite3.Connection:
        if self._in_memory_conn is not None:
            return self._in_memory_conn
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._create_conn()
            self._local.conn = conn
        return conn

    def _tx_depth(self) -> int:
        return int(getattr(self._local, "tx_depth", 0))

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self._lock:
            conn = self._conn()
            return conn.execute(sql, tuple(params))

    def executescript(self, script: str) -> None:
        with self._lock:
            conn = self._conn()
            conn.executescript(script)

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn().execute(sql, tuple(params))
            row = cur.fetchone()
            return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn().execute(sql, tuple(params))
            return [dict(r) for r in cur.fetchall()]

    def list_tables(self) -> List[str]:
        rows = self.fetchall(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [str(r["name"]) for r in rows]

    def table_columns(self, table_name: str) -> List[str]:
        safe_name = table_name.replace('"', '""')
        rows = self.fetchall(f'PRAGMA table_info("{safe_name}")')
        return [str(r["name"]) for r in rows]

    @contextmanager
    def transaction(self, tenant_id: Optional[str] = None) -> Iterator[None]:
        if tenant_id:
            self.ensure_tenant_rls_context(tenant_id)
        depth = self._tx_depth()
        if depth > 0:
            self._local.tx_depth = depth + 1
            try:
                yield
            finally:
                self._local.tx_depth = depth
            return
        with self._lock:
            conn = self._conn()
            conn.execute("BEGIN IMMEDIATE")
            self._local.tx_depth = 1
            try:
                yield
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self._local.tx_depth = 0

    def lock_row(self, table: str, tenant_id: str, row_id: str) -> None:
        # BEGIN IMMEDIATE + self._lock already serialize concurrent writers on SQLite.
        return None

    def ensure_tenant_rls_context(self, tenant_id: str) -> None:
        self._local.tenant_id = tenant_id

    def backup_to(self, destination_path: str) -> str:
        parent = os.path.dirname(os.path.abspath(destination_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with self._lock:
            src = self._conn()
            dst = sqlite3.connect(destination_path)
            try:
                src.backup(dst)
            finally:
                dst.close()
        return destination_path

    def close(self) -> None:
        with self._lock:
            if self._in_memory_conn is not None:
                self._in_memory_conn.close()
                self._in_memory_conn = None
                return
            conn = getattr(self._local, "conn", None)
            if conn is not None:
                conn.close()
                self._local.conn = None
