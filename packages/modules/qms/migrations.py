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
            category TEXT NOT NULL DEFAULT '',  -- used when item_id is empty, and both empty means every item
            operation TEXT NOT NULL DEFAULT '', -- in_process only, empty means every operation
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
    (
        "qms_002_improvement",
        """
        CREATE TABLE IF NOT EXISTS qms_capas (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            capa_no TEXT NOT NULL,
            capa_type TEXT NOT NULL, -- corrective|preventive
            title TEXT NOT NULL,
            problem TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'manual', -- ncr|complaint|manual
            source_id TEXT NOT NULL DEFAULT '',
            source_no TEXT NOT NULL DEFAULT '',
            whys TEXT NOT NULL DEFAULT '[]',
            root_cause TEXT NOT NULL DEFAULT '',
            cause_area TEXT NOT NULL DEFAULT '', -- people|machine|method|material|measurement|environment
            owner_name TEXT NOT NULL DEFAULT '',
            due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', -- open|in_progress|verification|closed
            verification TEXT NOT NULL DEFAULT '',
            verified_by TEXT,
            verified_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, capa_no)
        );

        CREATE TABLE IF NOT EXISTS qms_capa_actions (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            capa_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            kind TEXT NOT NULL, -- containment|corrective|preventive
            description TEXT NOT NULL,
            owner_name TEXT NOT NULL DEFAULT '',
            due_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', -- open|done
            done_note TEXT NOT NULL DEFAULT '',
            done_by TEXT,
            done_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_qms_capa_actions ON qms_capa_actions (tenant_id, capa_id);

        CREATE TABLE IF NOT EXISTS qms_complaints (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            complaint_no TEXT NOT NULL,
            customer_id TEXT,
            customer_name TEXT NOT NULL,
            item_id TEXT,
            batch_no TEXT,
            qty TEXT NOT NULL DEFAULT '0',
            ref_no TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL, -- minor|major|critical
            received_on TEXT NOT NULL,
            respond_by TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open', -- open|resolved
            findings TEXT NOT NULL DEFAULT '',
            resolution TEXT NOT NULL DEFAULT '', -- replaced|refunded|repaired|explained|not_accepted
            resolution_note TEXT NOT NULL DEFAULT '',
            resolved_by TEXT,
            resolved_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, complaint_no)
        );

        CREATE TABLE IF NOT EXISTS qms_equipment (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            serial_no TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            measuring_range TEXT NOT NULL DEFAULT '',
            interval_days INTEGER NOT NULL,
            next_due TEXT, -- empty until the first calibration
            status TEXT NOT NULL DEFAULT 'active', -- active|out_of_service|retired
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS qms_calibrations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            equipment_id TEXT NOT NULL,
            calibrated_on TEXT NOT NULL,
            result TEXT NOT NULL, -- passed|adjusted|failed
            error_found TEXT NOT NULL DEFAULT '',
            agency TEXT NOT NULL DEFAULT '',
            certificate_no TEXT NOT NULL DEFAULT '',
            next_due TEXT,
            notes TEXT NOT NULL DEFAULT '',
            actor_id TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_qms_calibrations ON qms_calibrations (tenant_id, equipment_id);

        CREATE TABLE IF NOT EXISTS qms_certificates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            coa_no TEXT NOT NULL,
            inspection_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            batch_no TEXT,
            customer_name TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL, -- JSON copy of everything printed, so later edits do not change it
            status TEXT NOT NULL DEFAULT 'issued', -- issued|revoked
            revoke_reason TEXT NOT NULL DEFAULT '',
            issued_by TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, coa_no)
        );
        """,
    ),
    (
        "qms_003_receipt_batch_block",
        """
        -- 1 when the goods receipt itself blocked the batch in Inventory (QC hold)
        ALTER TABLE qms_inspections ADD COLUMN batch_blocked INTEGER NOT NULL DEFAULT 0;
        """,
    ),
]
