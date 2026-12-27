from __future__ import annotations

import hashlib
import io
import json
import zipfile
from typing import Any, Dict, List

from packages.contracts.core_contracts import StorageContract
from packages.core.db.base import DatabaseAdapter
from packages.core.utils import utc_now_iso


def export_tenant_bundle(db: DatabaseAdapter, storage: StorageContract, tenant_id: str, output_path: str) -> Dict[str, Any]:
    """Export all DB rows + attachments for a tenant as a portable Cloud <-> On-Prem ZIP bundle."""
    tables_data: Dict[str, List[Dict[str, Any]]] = {}
    row_counts: Dict[str, int] = {}
    for table in db.list_tables():
        if table == "core_migrations":
            continue
        cols = db.table_columns(table)
        if table == "core_tenants":
            rows = db.fetchall('SELECT * FROM "core_tenants" WHERE id = ?', (tenant_id,))
        elif "tenant_id" in cols:
            rows = db.fetchall(f'SELECT * FROM "{table}" WHERE tenant_id = ?', (tenant_id,))
        else:
            continue
        if rows:
            tables_data[table] = rows
            row_counts[table] = len(rows)

    db_payload = json.dumps(tables_data, sort_keys=True, default=str).encode("utf-8")
    db_sha = hashlib.sha256(db_payload).hexdigest()

    attachments: Dict[str, str] = {}
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.json", db_payload)
        for key in storage.list_keys(tenant_id):
            blob = storage.get(tenant_id, key)
            zf.writestr(f"storage/{key}", blob)
            attachments[key] = hashlib.sha256(blob).hexdigest()
        manifest = {
            "format_version": "1.0",
            "tenant_id": tenant_id,
            "exported_at": utc_now_iso(),
            "database_sha256": db_sha,
            "row_counts": row_counts,
            "attachment_sha256": attachments,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))
    return manifest


def import_tenant_bundle(
    db: DatabaseAdapter,
    storage: StorageContract,
    bundle_path: str,
    target_tenant_id: str = "",
) -> Dict[str, Any]:
    """Import a portable tenant bundle into any SaaS or On-Prem instance (verifies SHA-256)."""
    with zipfile.ZipFile(bundle_path, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        db_payload = zf.read("database.json")
        calc_sha = hashlib.sha256(db_payload).hexdigest()
        if calc_sha != manifest["database_sha256"]:
            raise ValueError("Bundle integrity check failed: database.json SHA-256 mismatch")

        source_tid = manifest["tenant_id"]
        dest_tid = target_tenant_id or source_tid
        tables_data: Dict[str, List[Dict[str, Any]]] = json.loads(db_payload.decode("utf-8"))

        imported_rows = 0
        with db.transaction(dest_tid):
            for table, rows in tables_data.items():
                if not rows:
                    continue
                valid_cols = set(db.table_columns(table))
                if table == "core_tenants":
                    db.execute('DELETE FROM "core_tenants" WHERE id = ?', (dest_tid,))
                elif "tenant_id" in valid_cols:
                    db.execute(f'DELETE FROM "{table}" WHERE tenant_id = ?', (dest_tid,))
                elif table == "core_currencies":
                    # Preserve existing currency rows across instances
                    for row in rows:
                        filtered = {k: v for k, v in row.items() if k in valid_cols}
                        cols = list(filtered.keys())
                        placeholders = ", ".join("?" for _ in cols)
                        col_list = ", ".join(f'"{c}"' for c in cols)
                        db.execute(
                            f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING',
                            [filtered[c] for c in cols],
                        )
                        imported_rows += 1
                    continue
                for row in rows:
                    filtered = {k: v for k, v in row.items() if k in valid_cols}
                    if table == "core_tenants":
                        filtered["id"] = dest_tid
                        if dest_tid != source_tid:
                            filtered["slug"] = dest_tid
                    elif "tenant_id" in filtered:
                        filtered["tenant_id"] = dest_tid
                    cols = list(filtered.keys())
                    placeholders = ", ".join("?" for _ in cols)
                    col_list = ", ".join(f'"{c}"' for c in cols)
                    db.execute(
                        f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders})',
                        [filtered[c] for c in cols],
                    )
                    imported_rows += 1

        imported_files = 0
        for key, expected_hash in manifest.get("attachment_sha256", {}).items():
            blob = zf.read(f"storage/{key}")
            if hashlib.sha256(blob).hexdigest() != expected_hash:
                raise ValueError(f"Bundle integrity check failed for attachment: {key}")
            storage.put(dest_tid, key, blob)
            imported_files += 1

    return {
        "status": "imported",
        "source_tenant_id": source_tid,
        "target_tenant_id": dest_tid,
        "imported_rows": imported_rows,
        "imported_files": imported_files,
        "verified": True,
    }
