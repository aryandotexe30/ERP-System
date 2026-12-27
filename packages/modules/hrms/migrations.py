from __future__ import annotations

from typing import List, Tuple

HRMS_MIGRATIONS: List[Tuple[str, str]] = [
    (
        "hrms_001_people_and_time",
        """
        CREATE TABLE IF NOT EXISTS hrms_settings (
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            data_json TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (tenant_id, company_id)
        );

        CREATE TABLE IF NOT EXISTS hrms_departments (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            cost_center_id TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS hrms_sites (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            latitude REAL NOT NULL,
            longitude REAL NOT NULL,
            radius_m INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS hrms_shifts (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,   -- earlier than start_time for a night shift
            break_minutes INTEGER NOT NULL DEFAULT 0,
            grace_minutes INTEGER NOT NULL DEFAULT 10,
            half_day_hours TEXT NOT NULL DEFAULT '4',
            full_day_hours TEXT NOT NULL DEFAULT '7',
            weekly_offs_json TEXT NOT NULL DEFAULT '[6]',   -- 0 is Monday, 6 is Sunday
            off_saturdays_json TEXT NOT NULL DEFAULT '[]',  -- [2, 4] means second and fourth Saturday
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS hrms_employees (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            employee_no TEXT NOT NULL,
            full_name TEXT NOT NULL,
            work_email TEXT NOT NULL DEFAULT '',
            work_phone TEXT NOT NULL DEFAULT '',
            designation TEXT NOT NULL DEFAULT '',
            department_id TEXT,
            branch_id TEXT,
            manager_id TEXT,
            employment_type TEXT NOT NULL DEFAULT 'permanent',
            joined_on TEXT NOT NULL,
            probation_until TEXT,
            contract_until TEXT,
            status TEXT NOT NULL DEFAULT 'active', -- active|exited
            exit_date TEXT,
            exit_reason TEXT NOT NULL DEFAULT '',
            user_id TEXT,
            shift_id TEXT,
            site_id TEXT,
            biometric_id TEXT NOT NULL DEFAULT '',
            track_attendance INTEGER NOT NULL DEFAULT 1,
            overtime_eligible INTEGER NOT NULL DEFAULT 0,
            work_state TEXT NOT NULL DEFAULT '',
            -- Personal details, shown only to people with hrms.write and to the employee
            date_of_birth TEXT,
            gender TEXT NOT NULL DEFAULT '',
            personal_email TEXT NOT NULL DEFAULT '',
            personal_phone TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            blood_group TEXT NOT NULL DEFAULT '',
            emergency_name TEXT NOT NULL DEFAULT '',
            emergency_phone TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, employee_no)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_hrms_employee_user ON hrms_employees(tenant_id, company_id, user_id);

        CREATE TABLE IF NOT EXISTS hrms_holidays (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            holiday_date TEXT NOT NULL,
            name TEXT NOT NULL,
            state_code TEXT NOT NULL DEFAULT '', -- empty means every state
            UNIQUE (tenant_id, company_id, holiday_date, state_code)
        );

        CREATE TABLE IF NOT EXISTS hrms_roster (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            shift_id TEXT, -- empty means a day off
            UNIQUE (tenant_id, employee_id, work_date)
        );

        CREATE TABLE IF NOT EXISTS hrms_punches (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            punched_at TEXT NOT NULL, -- local wall-clock time
            work_date TEXT NOT NULL,
            source TEXT NOT NULL,     -- biometric|self
            latitude REAL,
            longitude REAL,
            distance_m INTEGER,
            outside_site INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, employee_id, punched_at)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_punches_day ON hrms_punches(tenant_id, employee_id, work_date);

        CREATE TABLE IF NOT EXISTS hrms_attendance (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            status TEXT NOT NULL, -- present|half_day|absent
            check_in TEXT NOT NULL DEFAULT '',
            check_out TEXT NOT NULL DEFAULT '',
            hours TEXT NOT NULL DEFAULT '0',
            late_minutes INTEGER NOT NULL DEFAULT 0,
            overtime_minutes INTEGER NOT NULL DEFAULT 0,
            overtime_approved INTEGER NOT NULL DEFAULT 0, -- minutes
            source TEXT NOT NULL,  -- punches|manual|correction
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, employee_id, work_date)
        );

        CREATE TABLE IF NOT EXISTS hrms_corrections (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            work_date TEXT NOT NULL,
            check_in TEXT NOT NULL,
            check_out TEXT NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            decided_by TEXT,
            decided_at TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_leave_types (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            paid INTEGER NOT NULL DEFAULT 1,
            days_per_year TEXT NOT NULL DEFAULT '0',
            accrual TEXT NOT NULL DEFAULT 'yearly', -- yearly|monthly|none
            carry_forward TEXT NOT NULL DEFAULT '0',
            encashable INTEGER NOT NULL DEFAULT 0,
            allow_negative INTEGER NOT NULL DEFAULT 0,
            starts_on TEXT NOT NULL, -- entitlement counts from this date
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, code)
        );

        CREATE TABLE IF NOT EXISTS hrms_leave_ledger (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            leave_type_id TEXT NOT NULL,
            entry_date TEXT NOT NULL,
            kind TEXT NOT NULL,    -- accrual|lapse|adjustment|taken|restored|encashed
            period TEXT NOT NULL,  -- makes each automatic entry happen once
            days TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, employee_id, leave_type_id, kind, period)
        );

        CREATE TABLE IF NOT EXISTS hrms_leave_requests (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            request_no TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            leave_type_id TEXT NOT NULL,
            from_date TEXT NOT NULL,
            to_date TEXT NOT NULL,
            half_day INTEGER NOT NULL DEFAULT 0,
            days TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', -- pending|approved|rejected|cancelled
            decided_by TEXT,
            decided_at TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_leave_employee ON hrms_leave_requests(tenant_id, employee_id, from_date);
        """,
    ),
    (
        "hrms_002_payroll",
        """
        CREATE TABLE IF NOT EXISTS hrms_rules (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL, -- wage|pf|esi|pt|tds|gratuity
            state_code TEXT NOT NULL DEFAULT '',
            effective_from TEXT NOT NULL,
            source TEXT NOT NULL,
            values_json TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, kind, state_code, effective_from)
        );

        CREATE TABLE IF NOT EXISTS hrms_structures (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            components_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, name)
        );

        CREATE TABLE IF NOT EXISTS hrms_pay_profiles (
            employee_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            pan TEXT NOT NULL DEFAULT '',
            uan TEXT NOT NULL DEFAULT '',
            esi_no TEXT NOT NULL DEFAULT '',
            bank_name TEXT NOT NULL DEFAULT '',
            account_no TEXT NOT NULL DEFAULT '',
            ifsc TEXT NOT NULL DEFAULT '',
            pf_mode TEXT NOT NULL DEFAULT 'auto',       -- auto|member|none
            pf_on_actual INTEGER NOT NULL DEFAULT 0,
            pension_mode TEXT NOT NULL DEFAULT 'auto',  -- auto|yes|no
            voluntary_pf_pct TEXT NOT NULL DEFAULT '0',
            esi_mode TEXT NOT NULL DEFAULT 'auto',      -- auto|covered|none
            disabled INTEGER NOT NULL DEFAULT 0,
            pt_exempt INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_tax_declarations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            tax_year INTEGER NOT NULL, -- 2026 means April 2026 to March 2027
            regime TEXT NOT NULL DEFAULT 'new',
            declared_json TEXT NOT NULL DEFAULT '{}',
            verified_json TEXT,        -- empty until HR has checked the proofs
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, employee_id, tax_year)
        );

        CREATE TABLE IF NOT EXISTS hrms_salaries (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            effective_from TEXT NOT NULL,
            basis TEXT NOT NULL,        -- ctc|gross
            annual_ctc TEXT NOT NULL,
            monthly_gross TEXT NOT NULL,
            structure_name TEXT NOT NULL,
            lines_json TEXT NOT NULL,   -- full-month amounts, fixed when the salary is set
            reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, employee_id, effective_from)
        );

        CREATE TABLE IF NOT EXISTS hrms_pay_inputs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            period TEXT NOT NULL, -- 2026-12
            name TEXT NOT NULL,
            kind TEXT NOT NULL,   -- earning|deduction
            wage TEXT NOT NULL DEFAULT 'excluded',
            taxable INTEGER NOT NULL DEFAULT 1,
            amount TEXT NOT NULL,
            slip_id TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_loans (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            loan_no TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            kind TEXT NOT NULL,     -- loan|advance
            amount TEXT NOT NULL,
            instalment TEXT NOT NULL,
            balance TEXT NOT NULL,
            recover_from TEXT NOT NULL, -- 2027-01
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,   -- requested|active|closed|rejected
            decided_by TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_claims (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            claim_no TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            project_id TEXT, -- proj_projects.id, when Projects is installed
            spent_on TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            amount TEXT NOT NULL,
            receipt_key TEXT,
            receipt_name TEXT NOT NULL DEFAULT '',
            receipt_type TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending', -- pending|approved|rejected|paid
            slip_id TEXT,
            decided_by TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_pay_runs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            run_no TEXT NOT NULL,
            period TEXT NOT NULL,
            kind TEXT NOT NULL,       -- regular|settlement
            employee_id TEXT,         -- settlement only
            status TEXT NOT NULL DEFAULT 'draft', -- draft|posted|paid
            totals_json TEXT NOT NULL DEFAULT '{}',
            journal_id TEXT,
            payment_journal_id TEXT,
            paid_on TEXT,
            prepared_by TEXT NOT NULL,
            approved_by TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_payslips (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            run_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            period TEXT NOT NULL,
            gross TEXT NOT NULL,
            deductions TEXT NOT NULL,
            reimbursements TEXT NOT NULL,
            net TEXT NOT NULL,
            data_json TEXT NOT NULL,
            UNIQUE (tenant_id, run_id, employee_id)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_payslips_employee ON hrms_payslips(tenant_id, employee_id, period);
        """,
    ),
    (
        "hrms_003_records",
        """
        CREATE TABLE IF NOT EXISTS hrms_documents (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            number TEXT NOT NULL DEFAULT '',
            expires_on TEXT,
            file_key TEXT,
            file_name TEXT NOT NULL DEFAULT '',
            file_type TEXT NOT NULL DEFAULT '',
            shared INTEGER NOT NULL DEFAULT 1,
            added_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_documents_employee ON hrms_documents(tenant_id, employee_id);
        CREATE INDEX IF NOT EXISTS ix_hrms_documents_expiry ON hrms_documents(tenant_id, company_id, expires_on);

        CREATE TABLE IF NOT EXISTS hrms_checklists (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            items_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, kind)
        );

        CREATE TABLE IF NOT EXISTS hrms_tasks (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            due_on TEXT NOT NULL,
            position INTEGER NOT NULL,
            done_on TEXT,
            done_by TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_tasks_employee ON hrms_tasks(tenant_id, employee_id);
        CREATE INDEX IF NOT EXISTS ix_hrms_tasks_open ON hrms_tasks(tenant_id, company_id, done_on, due_on);

        CREATE TABLE IF NOT EXISTS hrms_assets (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_no TEXT NOT NULL,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            serial_no TEXT NOT NULL DEFAULT '',
            bought_on TEXT,
            value TEXT NOT NULL DEFAULT '0',
            status TEXT NOT NULL DEFAULT 'available',
            employee_id TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, asset_no)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_assets_holder ON hrms_assets(tenant_id, employee_id);

        CREATE TABLE IF NOT EXISTS hrms_asset_moves (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            issued_on TEXT NOT NULL,
            returned_on TEXT,
            issue_note TEXT NOT NULL DEFAULT '',
            return_note TEXT NOT NULL DEFAULT '',
            issued_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_asset_moves_asset ON hrms_asset_moves(tenant_id, asset_id);
        """,
    ),
    (
        "hrms_004_hiring",
        """
        CREATE TABLE IF NOT EXISTS hrms_jobs (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            job_no TEXT NOT NULL,
            title TEXT NOT NULL,
            department_id TEXT,
            openings INTEGER NOT NULL,
            needed_by TEXT,
            reason TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'requested',
            requested_by TEXT NOT NULL,
            decided_by TEXT,
            decision_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, job_no)
        );

        CREATE TABLE IF NOT EXISTS hrms_candidates (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            job_id TEXT NOT NULL,
            full_name TEXT NOT NULL,
            phone TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            current_employer TEXT NOT NULL DEFAULT '',
            experience_years TEXT NOT NULL DEFAULT '0',
            expected_ctc TEXT NOT NULL DEFAULT '0',
            notice_days INTEGER NOT NULL DEFAULT 0,
            file_key TEXT,
            file_name TEXT NOT NULL DEFAULT '',
            file_type TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'applied',
            note TEXT NOT NULL DEFAULT '',
            employee_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_candidates_job ON hrms_candidates(tenant_id, job_id);

        CREATE TABLE IF NOT EXISTS hrms_interviews (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            interviewer_id TEXT NOT NULL,
            starts_at TEXT NOT NULL,
            place TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            rating INTEGER,
            recommend TEXT NOT NULL DEFAULT '',
            feedback TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_interviews_candidate ON hrms_interviews(tenant_id, candidate_id);
        CREATE INDEX IF NOT EXISTS ix_hrms_interviews_interviewer ON hrms_interviews(tenant_id, interviewer_id);

        CREATE TABLE IF NOT EXISTS hrms_offers (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            offer_no TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            designation TEXT NOT NULL,
            joining_on TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            structure_id TEXT NOT NULL,
            annual_ctc TEXT NOT NULL,
            salary_json TEXT NOT NULL,
            terms TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'sent',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant_id, company_id, offer_no)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_offers_candidate ON hrms_offers(tenant_id, candidate_id);
        """,
    ),
    (
        "hrms_005_reviews_and_training",
        """
        CREATE TABLE IF NOT EXISTS hrms_review_cycles (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            name TEXT NOT NULL,
            from_date TEXT NOT NULL,
            to_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_reviews (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            cycle_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            reviewer_id TEXT,
            status TEXT NOT NULL DEFAULT 'goals',
            own_comment TEXT NOT NULL DEFAULT '',
            comment TEXT NOT NULL DEFAULT '',
            rating TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE (tenant_id, cycle_id, employee_id)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_reviews_employee ON hrms_reviews(tenant_id, employee_id);
        CREATE INDEX IF NOT EXISTS ix_hrms_reviews_reviewer ON hrms_reviews(tenant_id, reviewer_id);

        CREATE TABLE IF NOT EXISTS hrms_goals (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            review_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            objective TEXT NOT NULL DEFAULT '',
            measure TEXT NOT NULL,
            target TEXT NOT NULL,
            achieved TEXT NOT NULL DEFAULT '0',
            unit TEXT NOT NULL DEFAULT '',
            weight TEXT NOT NULL,
            own_rating INTEGER,
            rating INTEGER,
            note TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_goals_review ON hrms_goals(tenant_id, review_id);

        CREATE TABLE IF NOT EXISTS hrms_courses (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            title TEXT NOT NULL,
            trainer TEXT NOT NULL DEFAULT '',
            held_on TEXT NOT NULL,
            hours TEXT NOT NULL DEFAULT '0',
            place TEXT NOT NULL DEFAULT '',
            valid_months INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS hrms_course_people (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            course_id TEXT NOT NULL,
            employee_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'invited',
            score TEXT NOT NULL DEFAULT '',
            expires_on TEXT,
            UNIQUE (tenant_id, course_id, employee_id)
        );
        CREATE INDEX IF NOT EXISTS ix_hrms_course_people_employee ON hrms_course_people(tenant_id, employee_id);
        """,
    ),
]
