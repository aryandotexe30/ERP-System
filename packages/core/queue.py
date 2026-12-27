from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional

from packages.core.db.base import DatabaseAdapter
from packages.core.utils import new_id, utc_now_iso


class InProcessJobQueue:
    """Lightweight synchronous/in-process job runner ideal for single-node On-Premise."""

    def __init__(self) -> None:
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self.history: List[Dict[str, Any]] = []

    def register(self, job_type: str, handler: Callable[[Dict[str, Any]], Any]) -> None:
        self._handlers[job_type] = handler

    def enqueue(self, tenant_id: str, job_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        job_id = new_id("job")
        handler = self._handlers.get(job_type)
        status = "queued"
        result = None
        if handler is not None:
            result = handler({"tenant_id": tenant_id, **payload})
            status = "completed"
        record = {
            "id": job_id,
            "tenant_id": tenant_id,
            "job_type": job_type,
            "payload": payload,
            "status": status,
            "result": result,
            "created_at": utc_now_iso(),
        }
        self.history.append(record)
        return record


class PersistentJobQueue:
    """DB-backed durable job queue for distributed Cloud SaaS workers."""

    def __init__(self, db: DatabaseAdapter) -> None:
        self.db = db
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}

    def register(self, job_type: str, handler: Callable[[Dict[str, Any]], Any]) -> None:
        self._handlers[job_type] = handler

    def enqueue(self, tenant_id: str, job_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        job_id = new_id("job")
        now = utc_now_iso()
        self.db.execute(
            "INSERT INTO core_jobs (id, tenant_id, job_type, payload_json, status, attempts, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'pending', 0, ?, ?)",
            (job_id, tenant_id, job_type, json.dumps(payload), now, now),
        )
        return {"id": job_id, "tenant_id": tenant_id, "job_type": job_type, "status": "pending", "created_at": now}

    def run_pending(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.db.fetchall(
            "SELECT * FROM core_jobs WHERE status = 'pending' ORDER BY created_at ASC LIMIT ?",
            (limit,),
        )
        processed: List[Dict[str, Any]] = []
        for row in rows:
            handler = self._handlers.get(row["job_type"])
            if handler is None:
                continue
            now = utc_now_iso()
            try:
                payload = json.loads(row["payload_json"])
                res = handler({"tenant_id": row["tenant_id"], **payload})
                self.db.execute(
                    "UPDATE core_jobs SET status='completed', result_json=?, attempts=attempts+1, updated_at=? WHERE id=?",
                    (json.dumps(res, default=str), now, row["id"]),
                )
                processed.append({"id": row["id"], "status": "completed"})
            except Exception as exc:
                self.db.execute(
                    "UPDATE core_jobs SET status='failed', last_error=?, attempts=attempts+1, updated_at=? WHERE id=?",
                    (str(exc), now, row["id"]),
                )
                processed.append({"id": row["id"], "status": "failed", "error": str(exc)})
        return processed

    def list_jobs(self, tenant_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if tenant_id:
            return self.db.fetchall(
                "SELECT * FROM core_jobs WHERE tenant_id = ? ORDER BY created_at DESC LIMIT 100",
                (tenant_id,),
            )
        return self.db.fetchall("SELECT * FROM core_jobs ORDER BY created_at DESC LIMIT 100")
