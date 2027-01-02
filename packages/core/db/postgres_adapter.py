from __future__ import annotations

import json
import subprocess
import threading
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence

from packages.core.db.base import DatabaseAdapter


def _translate_placeholders(sql: str) -> str:
    """Convert SQLite '?' placeholders to psycopg2 '%s' outside string literals."""
    out: List[str] = []
    in_single = False
    i = 0
    length = len(sql)
    while i < length:
        ch = sql[i]
        if ch == "'":
            if in_single and i + 1 < length and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_single = not in_single
            out.append(ch)
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


IDLE_SECONDS = 20  # an unused connection older than this may have been cut off at the other end


class PostgresAdapter(DatabaseAdapter):
    backend_name = "postgres"

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        try:
            import psycopg2  # type: ignore
            import psycopg2.extras  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "PostgreSQL backend requires psycopg2-binary. Install via: pip install psycopg2-binary"
            ) from exc
        self._psycopg2 = psycopg2
        self._extras = psycopg2.extras
        self._local = threading.local()
        self._conns_lock = threading.Lock()
        self._all_conns: List[Any] = []
        self._idle: List[Any] = []  # (connection, when it was handed back)
        # Verify connectivity eagerly on startup
        self._conn()

    def _conn(self) -> Any:
        conn = getattr(self._local, "conn", None)
        if conn is None or getattr(conn, "closed", 0):
            conn = self._take_idle() or self._psycopg2.connect(self.database_url)
            self._local.conn = conn
            self._local.tx_depth = 0
            with self._conns_lock:
                if conn not in self._all_conns:
                    self._all_conns.append(conn)
        return conn

    def _take_idle(self) -> Any:
        with self._conns_lock:
            while self._idle:
                conn, since = self._idle.pop()
                if time.time() - since < IDLE_SECONDS and not conn.closed:
                    return conn
                self._all_conns.remove(conn)
                conn.close()
        return None

    def hand_back(self) -> None:
        """This thread is done with its connection, so another one may use it. Without this, each thread keeps one open."""
        conn = getattr(self._local, "conn", None)
        self._local.conn, self._local.tx_depth = None, 0
        if conn is None or conn.closed:
            return
        conn.rollback()
        with self._conns_lock:
            self._idle.append((conn, time.time()))

    @contextmanager
    def only_one(self, name: str, wait: bool = True) -> Iterator[bool]:
        """Hold a named lock that all servers on this database share. Without `wait`, says at once whether it was free."""
        conn = self._psycopg2.connect(self.database_url)  # of its own, since the work inside commits
        try:
            cur = conn.cursor()
            cur.execute(f"SELECT {'pg_advisory_xact_lock' if wait else 'pg_try_advisory_xact_lock'}(hashtext(%s))", (name,))
            yield wait or bool(cur.fetchone()[0])
        finally:
            conn.close()

    def _tx_depth(self) -> int:
        return int(getattr(self._local, "tx_depth", 0))

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        # With values to fill in, the driver reads % as the start of one, so a % of our own (LIKE 'a%') is doubled.
        pg_sql = _translate_placeholders(sql.replace("%", "%%") if params else sql)
        conn = self._conn()
        cur = conn.cursor(cursor_factory=self._extras.RealDictCursor)
        try:
            cur.execute(pg_sql, tuple(params) or None)
        except Exception:
            if self._tx_depth() == 0:
                conn.rollback()  # or every later statement on this connection is refused
            raise
        if self._tx_depth() == 0:
            conn.commit()
        return cur

    def executescript(self, script: str) -> None:
        conn = self._conn()
        statements = [s.strip() for s in script.split(";") if s.strip()]
        cur = conn.cursor()
        for stmt in statements:
            cur.execute(_translate_placeholders(stmt))
        conn.commit()

    def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
        cur = self.execute(sql, params)
        row = cur.fetchone()
        return dict(row) if row is not None else None

    def fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
        cur = self.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]

    def list_tables(self) -> List[str]:
        rows = self.fetchall(
            "SELECT tablename AS name FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        )
        return [str(r["name"]) for r in rows]

    def table_columns(self, table_name: str) -> List[str]:
        rows = self.fetchall(
            "SELECT column_name AS name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = ? ORDER BY ordinal_position",
            (table_name,),
        )
        return [str(r["name"]) for r in rows]

    @contextmanager
    def transaction(self, tenant_id: Optional[str] = None) -> Iterator[None]:
        conn = self._conn()
        depth = self._tx_depth()
        if depth > 0:
            if tenant_id:
                self.ensure_tenant_rls_context(tenant_id)
            self._local.tx_depth = depth + 1
            try:
                yield
            finally:
                self._local.tx_depth = depth
            return
        self._local.tx_depth = 1
        try:
            if tenant_id:
                self.ensure_tenant_rls_context(tenant_id)
            yield
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._local.tx_depth = 0

    def lock_row(self, table: str, tenant_id: str, row_id: str) -> None:
        safe_table = table.replace('"', '""')
        cur = self._conn().cursor()
        if table == "core_tenants":
            cur.execute(f'SELECT id FROM "{safe_table}" WHERE id = %s FOR UPDATE', (row_id,))
        else:
            cur.execute(
                f'SELECT id FROM "{safe_table}" WHERE tenant_id = %s AND id = %s FOR UPDATE',
                (tenant_id, row_id),
            )

    def ensure_tenant_rls_context(self, tenant_id: str) -> None:
        cur = self._conn().cursor()
        cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tenant_id,))

    def backup_to(self, destination_path: str) -> str:
        res = subprocess.run(
            ["pg_dump", self.database_url, "-f", destination_path],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            snapshot = {t: self.fetchall(f'SELECT * FROM "{t}"') for t in self.list_tables()}
            with open(destination_path, "w", encoding="utf-8") as fh:
                json.dump(snapshot, fh, default=str)
        return destination_path

    def close(self) -> None:
        with self._conns_lock:
            for conn in self._all_conns:
                try:
                    if not getattr(conn, "closed", 0):
                        conn.close()
                except Exception:
                    pass
            self._all_conns.clear()
            self._idle.clear()
        self._local.conn = None
        self._local.tx_depth = 0
