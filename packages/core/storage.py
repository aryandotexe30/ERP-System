from __future__ import annotations

import os
from typing import Any, Dict, List

from packages.contracts.core_contracts import StorageContract
from packages.core.db.base import DatabaseAdapter
from packages.core.utils import utc_now_iso


def _safe_key(key: str) -> str:
    cleaned = key.replace("\\", "/").lstrip("/")
    parts = [p for p in cleaned.split("/") if p not in ("", ".", "..")]
    if not parts:
        raise ValueError("Invalid storage key")
    return "/".join(parts)


class LocalStorageAdapter(StorageContract):
    """Filesystem storage adapter for On-Premise & local development."""

    def __init__(self, base_dir: str = "./data/storage") -> None:
        self.base_dir = os.path.abspath(base_dir)
        os.makedirs(self.base_dir, exist_ok=True)

    def _path(self, tenant_id: str, key: str) -> str:
        safe_tenant = _safe_key(tenant_id)
        safe_k = _safe_key(key)
        full = os.path.abspath(os.path.join(self.base_dir, safe_tenant, safe_k))
        if not full.startswith(self.base_dir + os.sep):
            raise ValueError("Path traversal blocked")
        return full

    def put(self, tenant_id: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> Dict[str, Any]:
        target = self._path(tenant_id, key)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as fh:
            fh.write(data)
        return {
            "backend": "local",
            "tenant_id": tenant_id,
            "key": _safe_key(key),
            "size": len(data),
            "content_type": content_type,
            "stored_at": utc_now_iso(),
        }

    def get(self, tenant_id: str, key: str) -> bytes:
        target = self._path(tenant_id, key)
        with open(target, "rb") as fh:
            return fh.read()

    def delete(self, tenant_id: str, key: str) -> bool:
        target = self._path(tenant_id, key)
        if os.path.exists(target):
            os.remove(target)
            return True
        return False

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[str]:
        root = os.path.abspath(os.path.join(self.base_dir, _safe_key(tenant_id)))
        if not os.path.isdir(root):
            return []
        keys: List[str] = []
        for dirpath, _, filenames in os.walk(root):
            for fname in filenames:
                rel = os.path.relpath(os.path.join(dirpath, fname), root).replace("\\", "/")
                if not prefix or rel.startswith(prefix):
                    keys.append(rel)
        return sorted(keys)


class DatabaseStorageAdapter(StorageContract):
    """Keeps files in the database itself, for hosting without a disk that lasts."""

    TABLE = "stored_files"

    def __init__(self, db: DatabaseAdapter) -> None:
        self.db = db
        kind = "BYTEA" if db.backend_name == "postgres" else "BLOB"
        db.execute(f"CREATE TABLE IF NOT EXISTS {self.TABLE} (owner_id TEXT NOT NULL, file_key TEXT NOT NULL, content {kind} NOT NULL, "
                   "content_type TEXT NOT NULL, stored_at TEXT NOT NULL, PRIMARY KEY (owner_id, file_key))")

    def put(self, tenant_id: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> Dict[str, Any]:
        now = utc_now_iso()
        self.db.execute(
            f"INSERT INTO {self.TABLE} (owner_id, file_key, content, content_type, stored_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (owner_id, file_key) DO UPDATE SET content = excluded.content, content_type = excluded.content_type, stored_at = excluded.stored_at",
            (_safe_key(tenant_id), _safe_key(key), bytes(data), content_type, now),
        )
        return {"backend": "database", "tenant_id": tenant_id, "key": _safe_key(key), "size": len(data), "content_type": content_type, "stored_at": now}

    def get(self, tenant_id: str, key: str) -> bytes:
        row = self.db.fetchone(f"SELECT content FROM {self.TABLE} WHERE owner_id = ? AND file_key = ?", (_safe_key(tenant_id), _safe_key(key)))
        if not row:
            raise FileNotFoundError(key)  # as a missing file on disk does
        return bytes(row["content"])

    def delete(self, tenant_id: str, key: str) -> bool:
        return self.db.execute(f"DELETE FROM {self.TABLE} WHERE owner_id = ? AND file_key = ?", (_safe_key(tenant_id), _safe_key(key))).rowcount > 0

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[str]:
        rows = self.db.fetchall(f"SELECT file_key FROM {self.TABLE} WHERE owner_id = ? ORDER BY file_key", (_safe_key(tenant_id),))
        return [r["file_key"] for r in rows if r["file_key"].startswith(prefix)]


class S3StorageAdapter(StorageContract):
    """Amazon S3 / MinIO compatible storage adapter for Cloud SaaS & HA On-Prem."""

    def __init__(self, bucket: str, region: str = "ap-south-1") -> None:
        try:
            import boto3  # type: ignore
        except ImportError as exc:
            raise RuntimeError("S3 storage backend requires boto3. Install via: pip install boto3") from exc
        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region)

    def _s3_key(self, tenant_id: str, key: str) -> str:
        return f"{_safe_key(tenant_id)}/{_safe_key(key)}"

    def put(self, tenant_id: str, key: str, data: bytes, content_type: str = "application/octet-stream") -> Dict[str, Any]:
        obj_key = self._s3_key(tenant_id, key)
        self.client.put_object(Bucket=self.bucket, Key=obj_key, Body=data, ContentType=content_type)
        return {
            "backend": "s3",
            "tenant_id": tenant_id,
            "key": _safe_key(key),
            "size": len(data),
            "content_type": content_type,
            "stored_at": utc_now_iso(),
        }

    def get(self, tenant_id: str, key: str) -> bytes:
        res = self.client.get_object(Bucket=self.bucket, Key=self._s3_key(tenant_id, key))
        return res["Body"].read()

    def delete(self, tenant_id: str, key: str) -> bool:
        self.client.delete_object(Bucket=self.bucket, Key=self._s3_key(tenant_id, key))
        return True

    def list_keys(self, tenant_id: str, prefix: str = "") -> List[str]:
        base_prefix = f"{_safe_key(tenant_id)}/"
        full_prefix = base_prefix + prefix
        resp = self.client.list_objects_v2(Bucket=self.bucket, Prefix=full_prefix)
        items = resp.get("Contents", [])
        return sorted(item["Key"][len(base_prefix):] for item in items)
