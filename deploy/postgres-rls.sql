-- PostgreSQL Row-Level Security template for Cloud SaaS multi-tenant isolation.
-- Execute after running module migrations via: python3 erp_cli.py migrate

DO $$
DECLARE
    tbl RECORD;
BEGIN
    FOR tbl IN
        SELECT table_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND column_name = 'tenant_id'
    LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl.table_name);
        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', tbl.table_name);
        EXECUTE format(
            'CREATE POLICY tenant_isolation ON %I USING (tenant_id = current_setting(''app.current_tenant_id'', true))',
            tbl.table_name
        );
    END LOOP;
END $$;
