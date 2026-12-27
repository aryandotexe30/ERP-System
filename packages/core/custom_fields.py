from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from typing import Any, Dict, List, Optional

from packages.core.db.base import DatabaseAdapter
from packages.core.utils import new_id, utc_now_iso


class CustomFieldService:
    """Low-code custom fields, numbering series, print templates & CSV import/export."""

    def __init__(self, db: DatabaseAdapter) -> None:
        self.db = db

    def define_field(
        self,
        tenant_id: str,
        entity_type: str,
        field_key: str,
        label: str,
        field_type: str = "text",
        options: Optional[List[str]] = None,
        required: bool = False,
    ) -> Dict[str, Any]:
        fid = new_id("cf")
        self.db.execute(
            "INSERT INTO core_custom_fields (id, tenant_id, entity_type, field_key, label, field_type, options_json, required, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(tenant_id, entity_type, field_key) DO UPDATE SET "
            "label = excluded.label, field_type = excluded.field_type, options_json = excluded.options_json, required = excluded.required",
            (fid, tenant_id, entity_type, field_key, label, field_type, json.dumps(options or []), 1 if required else 0, utc_now_iso()),
        )
        row = self.db.fetchone(
            "SELECT * FROM core_custom_fields WHERE tenant_id = ? AND entity_type = ? AND field_key = ?",
            (tenant_id, entity_type, field_key),
        )
        assert row is not None
        row["options"] = json.loads(row.pop("options_json") or "[]")
        return row

    def list_fields(self, tenant_id: str, entity_type: Optional[str] = None) -> List[Dict[str, Any]]:
        if entity_type:
            rows = self.db.fetchall(
                "SELECT * FROM core_custom_fields WHERE tenant_id = ? AND entity_type = ? ORDER BY created_at ASC",
                (tenant_id, entity_type),
            )
        else:
            rows = self.db.fetchall("SELECT * FROM core_custom_fields WHERE tenant_id = ? ORDER BY entity_type, created_at ASC", (tenant_id,))
        for r in rows:
            r["options"] = json.loads(r.pop("options_json") or "[]")
        return rows

    def set_values(self, tenant_id: str, entity_type: str, entity_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        for key, val in values.items():
            self.db.execute(
                "INSERT INTO core_custom_values (tenant_id, entity_type, entity_id, field_key, value_json, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(tenant_id, entity_type, entity_id, field_key) DO UPDATE SET "
                "value_json = excluded.value_json, updated_at = excluded.updated_at",
                (tenant_id, entity_type, entity_id, key, json.dumps(val), now),
            )
        return self.get_values(tenant_id, entity_type, entity_id)

    def get_values(self, tenant_id: str, entity_type: str, entity_id: str) -> Dict[str, Any]:
        rows = self.db.fetchall(
            "SELECT field_key, value_json FROM core_custom_values WHERE tenant_id = ? AND entity_type = ? AND entity_id = ?",
            (tenant_id, entity_type, entity_id),
        )
        return {r["field_key"]: json.loads(r["value_json"]) for r in rows}

    def next_number(self, tenant_id: str, company_id: str, series_key: str, prefix: Optional[str] = None, padding: int = 4) -> str:
        """The next number in a series. Series restart each financial year (April to March), as GST invoices need: INV-26-27-0001.

        A series given its own prefix never restarts.
        """
        today = dt.date.today()
        start = today.year - (today.month < 4)
        default_prefix = prefix or f"{series_key.upper()}-{start % 100:02d}-{(start + 1) % 100:02d}-"
        with self.db.transaction(tenant_id):
            self.db.lock_row("core_tenants", tenant_id, tenant_id)
            row = self.db.fetchone(
                "SELECT prefix, padding, next_value FROM core_number_series WHERE tenant_id = ? AND company_id = ? AND series_key = ?",
                (tenant_id, company_id, series_key),
            )
            if not row:
                self.db.execute(
                    "INSERT INTO core_number_series (tenant_id, company_id, series_key, prefix, padding, next_value) "
                    "VALUES (?, ?, ?, ?, ?, 2)",
                    (tenant_id, company_id, series_key, default_prefix, padding),
                )
                return f"{default_prefix}{str(1).zfill(padding)}"
            by_year = re.fullmatch(re.escape(series_key.upper()) + r"-(?:20)?(\d\d)(?:-\d\d)?-", row["prefix"])
            if not prefix and by_year and int(by_year.group(1)) < start % 100:
                self.db.execute(
                    "UPDATE core_number_series SET prefix = ?, next_value = 2 WHERE tenant_id = ? AND company_id = ? AND series_key = ?",
                    (default_prefix, tenant_id, company_id, series_key),
                )
                return f"{default_prefix}{str(1).zfill(int(row['padding']))}"
            val = int(row["next_value"])
            self.db.execute(
                "UPDATE core_number_series SET next_value = ? WHERE tenant_id = ? AND company_id = ? AND series_key = ?",
                (val + 1, tenant_id, company_id, series_key),
            )
            return f"{row['prefix']}{str(val).zfill(int(row['padding']))}"

    def save_print_template(self, tenant_id: str, entity_type: str, name: str, html_template: str, is_default: bool = True) -> Dict[str, Any]:
        tid = new_id("tpl")
        if is_default:
            self.db.execute("UPDATE core_print_templates SET is_default = 0 WHERE tenant_id = ? AND entity_type = ?", (tenant_id, entity_type))
        self.db.execute(
            "INSERT INTO core_print_templates (id, tenant_id, entity_type, name, html_template, is_default, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (tid, tenant_id, entity_type, name, html_template, 1 if is_default else 0, utc_now_iso()),
        )
        row = self.db.fetchone("SELECT * FROM core_print_templates WHERE id = ?", (tid,))
        assert row is not None
        return row

    def list_print_templates(self, tenant_id: str, entity_type: Optional[str] = None) -> List[Dict[str, Any]]:
        if entity_type:
            return self.db.fetchall(
                "SELECT * FROM core_print_templates WHERE tenant_id = ? AND entity_type = ? ORDER BY is_default DESC",
                (tenant_id, entity_type),
            )
        return self.db.fetchall("SELECT * FROM core_print_templates WHERE tenant_id = ? ORDER BY entity_type, name", (tenant_id,))

    @staticmethod
    def export_csv(rows: List[Dict[str, Any]]) -> str:
        if not rows:
            return ""
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in row.items()})
        return buf.getvalue()

    @staticmethod
    def parse_csv(csv_text: str) -> List[Dict[str, str]]:
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        return [dict(row) for row in reader]
