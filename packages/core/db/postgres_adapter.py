from __future__ import annotations

import json
import subprocess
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
        self._conn = psycopg2.connect(database_url)
        self._tx_depth = 0

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        pg_sql = _translate_placeholders(sql)
        cur = self._conn.cursor(cursor_factory=self._extras.RealDictCursor)
        cur.execute(pg_sql, tuple(params))
        if self._tx_depth == 0:
            self._conn.commit()
        return cur

    def executescript(self, script: str) -> None:
        statements = [s.strip() for s in script.split(";") if s.strip()]
        cur = self._conn.cursor()
        for stmt in statements:
            cur.execute(_translate_placeholders(stmt))
        self._conn.commit()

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
        if self._tx_depth > 0:
            if tenant_id:
                self.ensure_tenant_rls_context(tenant_id)
            self._tx_depth += 1
            try:
                yield
            finally:
                self._tx_depth -= 1
            return
        self._tx_depth = 1
        try:
            if tenant_id:
                self.ensure_tenant_rls_context(tenant_id)
            yield
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        finally:
            self._tx_depth = 0

    def lock_row(self, table: str, tenant_id: str, row_id: str) -> None:
        safe_table = table.replace('"', '""')
        cur = self._conn.cursor()
        cur.execute(
            f'SELECT id FROM "{safe_table}" WHERE tenant_id = %s AND id = %s FOR UPDATE',
            (tenant_id, row_id),
        )

    def ensure_tenant_rls_context(self, tenant_id: str) -> None:
        cur = self._conn.cursor()
        cur.execute("SELECT set_config('app.current_tenant_id', %s, true)", (tenant_id,))

    def backup_to(self, destination_path: str) -> str:
        res = subprocess.run(
            ["pg_dump", self.database_url, "-f", destination_path],
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            # Fallback logical JSON snapshot if pg_dump is unavailable
            snapshot = {t: self.fetchall(f'SELECT * FROM "{t}"') for t in self.list_tables()}
            with open(destination_path, "w", encoding="utf-8") as fh:
                json.dump(snapshot, fh, default=str)
        return destination_path

    def close(self) -> None:
        self._conn.close()
