from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from packages.core.audit import AuditService
from packages.core.db.base import DatabaseAdapter


def flag(value: Any) -> int:
    """Store a yes/no value sent as a boolean, number or text."""
    if isinstance(value, str):
        return 0 if value.strip().lower() in ("", "0", "false", "no", "off") else 1
    return 1 if value else 0


def text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def required_text(label: str) -> Callable[[Any], str]:
    def convert(value: Any) -> str:
        out = text(value)
        if not out:
            raise ValueError(f"{label} is required")
        return out
    return convert


def update_record(
    db: DatabaseAdapter,
    audit: AuditService,
    table: str,
    label: str,
    tenant_id: str,
    company_id: str,
    record_id: str,
    changes: Dict[str, Any],
    fields: Dict[str, Callable[[Any], Any]],
    actor_id: str,
    unique: Optional[str] = None,
) -> Dict[str, Any]:
    """Change only the fields sent, and write an audit entry. `fields` maps each column to its converter.

    `unique` names a column that no other record of the company may share. Table and column names come from code, never from the request.
    """
    unknown = sorted(set(changes) - set(fields))
    if unknown:
        raise ValueError(f"These can't be changed here: {', '.join(unknown)}")
    with db.transaction(tenant_id):
        old = db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ? AND id = ?", (tenant_id, company_id, record_id))
        if not old:
            raise KeyError(f"{label} not found")
        new = {name: fields[name](value) for name, value in changes.items()}
        new = {name: value for name, value in new.items() if str(value) != str(old[name])}
        if new:
            if unique in new:
                ensure_unique(db, table, label, tenant_id, company_id, unique, new[unique])
            columns = ", ".join(f"{name} = ?" for name in new)
            db.execute(f"UPDATE {table} SET {columns} WHERE tenant_id = ? AND id = ?", (*new.values(), tenant_id, record_id))
            audit.log(tenant_id, actor_id, f"{table}.updated", table, record_id, old_values={name: old[name] for name in new}, new_values=new)
        row = db.fetchone(f"SELECT * FROM {table} WHERE tenant_id = ? AND id = ?", (tenant_id, record_id))
    assert row is not None
    return row


def ensure_unique(db: DatabaseAdapter, table: str, label: str, tenant_id: str, company_id: str, column: str, value: str) -> None:
    if db.fetchone(f"SELECT id FROM {table} WHERE tenant_id = ? AND company_id = ? AND {column} = ?", (tenant_id, company_id, value)):
        raise ValueError(f"{label} code '{value}' is already used")
