from __future__ import annotations

from typing import List, Tuple

QMS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "qms_001_inspections",
        """
        CREATE TABLE IF NOT EXISTS qms_templates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            gate TEXT NOT NULL, -- incoming|in_process|final|pre_dispatch
            item_id TEXT,
            category TEXT NOT NULL DEFAULT '',  -- used when item_id is empty; both empty means every item
            operation TEXT NOT NULL DEFAULT '', -- in_process only; empty means every operation
            hold_stock INTEGER NOT NULL DEFAULT 1,
            sample_method TEXT NOT NULL DEFAULT 'all', -- all|percent|fixed
            sample_value TEXT NOT NULL DEFAULT '0',
            version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'active', -- active|retired
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS qms_template_checks (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            template_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL, -- numeric|pass_fail
            unit TEXT NOT NULL DEFAULT '',
            target TEXT,
            min_value TEXT,
            max_value TEXT,
            method TEXT NOT NULL DEFAULT '',
            is_critical INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_qms_template_checks ON qms_template_checks (tenant_id, template_id);

        CREATE TABLE IF NOT EXISTS qms_inspections (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            insp_no TEXT NOT NULL,
            gate TEXT NOT NULL,
            template_id TEXT,
            template_version INTEGER,
            ref_type TEXT NOT NULL DEFAULT 'manual', -- grn|mfg_job_card|mfg_work_order|sales_order|qms_ncr|manual
            ref_id TEXT NOT NULL DEFAULT '',
            ref_line_id TEXT NOT NULL DEFAULT '',
            ref_no TEXT NOT NULL DEFAULT '',
            origin_ref_type TEXT NOT NULL DEFAULT '', -- on a re-inspection, what was inspected first
            origin_ref_id TEXT NOT NULL DEFAULT '',
            party_type TEXT NOT NULL DEFAULT '', -- vendor|customer
            party_id TEXT,
            party_name TEXT NOT NULL DEFAULT '',
            item_id TEXT NOT NULL,
            batch_no TEXT,
            serial_nos TEXT NOT NULL DEFAULT '[]',
            operation TEXT NOT NULL DEFAULT '',
            qty TEXT NOT NULL,
            sample_qty TEXT NOT NULL,
            qty_accepted TEXT NOT NULL DEFAULT '0',
            qty_rejected TEXT NOT NULL DEFAULT '0',
            warehouse_id TEXT,               -- where accepted stock belongs
            held_qty TEXT NOT NULL DEFAULT '0', -- in the quarantine warehouse for this inspection
            unit_cost TEXT,                  -- supplier price, for returns
            status TEXT NOT NULL DEFAULT 'pending', -- pending|passed|partial|failed|waived|missed
            remarks TEXT NOT NULL DEFAULT '',
            inspected_by TEXT,
            inspected_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, insp_no)
        );
        CREATE INDEX IF NOT EXISTS idx_qms_inspections_ref ON qms_inspections (tenant_id, ref_type, ref_id);
        CREATE INDEX IF NOT EXISTS idx_qms_inspections_item ON qms_inspections (tenant_id, item_id, batch_no);

        CREATE TABLE IF NOT EXISTS qms_inspection_checks (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            inspection_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            unit TEXT NOT NULL DEFAULT '',
            target TEXT,
            min_value TEXT,
            max_value TEXT,
            method TEXT NOT NULL DEFAULT '',
            is_critical INTEGER NOT NULL DEFAULT 0,
            readings TEXT NOT NULL DEFAULT '[]',
            result TEXT NOT NULL DEFAULT '', -- pass|fail, empty until recorded
            remark TEXT NOT NULL DEFAULT '',
            equipment_id TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_qms_inspection_checks ON qms_inspection_checks (tenant_id, inspection_id);

        CREATE TABLE IF NOT EXISTS qms_ncrs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            ncr_no TEXT NOT NULL,
            source TEXT NOT NULL, -- inspection|dispatch|complaint|manual
            inspection_id TEXT,
            ref_type TEXT NOT NULL DEFAULT '',
            ref_id TEXT NOT NULL DEFAULT '',
            ref_no TEXT NOT NULL DEFAULT '',
            gate TEXT NOT NULL DEFAULT '',
            party_type TEXT NOT NULL DEFAULT '',
            party_id TEXT,
            party_name TEXT NOT NULL DEFAULT '',
            item_id TEXT,
            batch_no TEXT,
            batch_blocked INTEGER NOT NULL DEFAULT 0, -- this NCR blocked the whole batch in Inventory
            serial_nos TEXT NOT NULL DEFAULT '[]',
            qty TEXT NOT NULL DEFAULT '0',
            held_qty TEXT NOT NULL DEFAULT '0',
            warehouse_id TEXT,
            unit_cost TEXT,
            severity TEXT NOT NULL DEFAULT 'major', -- minor|major|critical
            defect TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open', -- open|rework|closed
            disposition TEXT, -- use_as_is|rework|return_to_vendor|scrap
            disposition_note TEXT NOT NULL DEFAULT '',
            decided_by TEXT,
            decided_at TEXT,
            loss_value TEXT NOT NULL DEFAULT '0',
            journal_id TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, ncr_no)
        );
        CREATE INDEX IF NOT EXISTS idx_qms_ncrs_item ON qms_ncrs (tenant_id, item_id, batch_no);
        """,
    ),
]
