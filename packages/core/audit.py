from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Optional

from packages.contracts.core_contracts import AuditContract
from packages.core.db.base import DatabaseAdapter
from packages.core.utils import new_id, utc_now_iso

GENESIS_HASH = "0" * 64


class AuditService(AuditContract):
    """Tamper-evident hash-chained immutable audit log (MCA / financial compliance ready)."""

    def __init__(self, db: DatabaseAdapter) -> None:
        self.db = db

    @staticmethod
    def _compute_hash(
        prev_hash: str,
        tenant_id: str,
        seq: int,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        old_json: str,
        new_json: str,
        created_at: str,
    ) -> str:
        raw = "|".join(
            [prev_hash, tenant_id, str(seq), actor_id, action, entity_type, entity_id, old_json, new_json, created_at]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def log(
        self,
        tenant_id: str,
        actor_id: str,
        action: str,
        entity_type: str,
        entity_id: str,
        old_values: Optional[Dict[str, Any]] = None,
        new_values: Optional[Dict[str, Any]] = None,
        ip_address: str = "",
    ) -> Dict[str, Any]:
        old_json = json.dumps(old_values, sort_keys=True, default=str) if old_values is not None else ""
        new_json = json.dumps(new_values, sort_keys=True, default=str) if new_values is not None else ""
        created_at = utc_now_iso()
        aid = new_id("aud")
        with self.db.transaction(tenant_id):
            self.db.lock_row("core_tenants", tenant_id, tenant_id)
            last = self.db.fetchone(
                "SELECT seq, entry_hash FROM core_audit_logs WHERE tenant_id = ? ORDER BY seq DESC LIMIT 1",
                (tenant_id,),
            )
            seq = int(last["seq"]) + 1 if last else 1
            prev_hash = str(last["entry_hash"]) if last else GENESIS_HASH
            entry_hash = self._compute_hash(
                prev_hash, tenant_id, seq, actor_id, action, entity_type, entity_id, old_json, new_json, created_at
            )
            self.db.execute(
                "INSERT INTO core_audit_logs (id, tenant_id, seq, actor_id, action, entity_type, entity_id, "
                "old_values_json, new_values_json, ip_address, prev_hash, entry_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (aid, tenant_id, seq, actor_id, action, entity_type, entity_id, old_json, new_json, ip_address, prev_hash, entry_hash, created_at),
            )
        return {
            "id": aid,
            "tenant_id": tenant_id,
            "seq": seq,
            "actor_id": actor_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "prev_hash": prev_hash,
            "entry_hash": entry_hash,
            "created_at": created_at,
        }

    def list_logs(
        self,
        tenant_id: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        if entity_type and entity_id:
            rows = self.db.fetchall(
                "SELECT * FROM core_audit_logs WHERE tenant_id = ? AND entity_type = ? AND entity_id = ? "
                "ORDER BY seq DESC LIMIT ?",
                (tenant_id, entity_type, entity_id, limit),
            )
        elif entity_type:
            rows = self.db.fetchall(
                "SELECT * FROM core_audit_logs WHERE tenant_id = ? AND entity_type = ? ORDER BY seq DESC LIMIT ?",
                (tenant_id, entity_type, limit),
            )
        else:
            rows = self.db.fetchall(
                "SELECT * FROM core_audit_logs WHERE tenant_id = ? ORDER BY seq DESC LIMIT ?",
                (tenant_id, limit),
            )
        for r in rows:
            r["old_values"] = json.loads(r["old_values_json"]) if r.get("old_values_json") else None
            r["new_values"] = json.loads(r["new_values_json"]) if r.get("new_values_json") else None
        return rows

    def verify_chain(self, tenant_id: str) -> Dict[str, Any]:
        rows = self.db.fetchall(
            "SELECT * FROM core_audit_logs WHERE tenant_id = ? ORDER BY seq ASC",
            (tenant_id,),
        )
        expected_prev = GENESIS_HASH
        for row in rows:
            if row["prev_hash"] != expected_prev:
                return {"valid": False, "checked": len(rows), "broken_at_seq": row["seq"], "reason": "prev_hash mismatch"}
            calc = self._compute_hash(
                row["prev_hash"],
                row["tenant_id"],
                int(row["seq"]),
                row["actor_id"],
                row["action"],
                row["entity_type"],
                row["entity_id"],
                row["old_values_json"] or "",
                row["new_values_json"] or "",
                row["created_at"],
            )
            if calc != row["entry_hash"]:
                return {"valid": False, "checked": len(rows), "broken_at_seq": row["seq"], "reason": "entry_hash tampered"}
            expected_prev = row["entry_hash"]
        return {"valid": True, "checked": len(rows), "head_hash": expected_prev}
