from __future__ import annotations

import os
import tempfile
import unittest

from apps.api.app import ERPApplication
from packages.core.auth import generate_totp
from packages.core.config import AppConfig
from packages.core.db.postgres_adapter import _translate_placeholders
from packages.core.portability import export_tenant_bundle, import_tenant_bundle


class TestCoreAndDualDeploy(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        cfg = AppConfig.from_env(
            deployment_mode="saas",
            db_path=os.path.join(self.tmp.name, "erp.db"),
            storage_dir=os.path.join(self.tmp.name, "storage"),
            jwt_secret="x9K2mP7qR4tV8wY1zB5nL3jH6fD0sA2cE4gU7iO9pQ",
            license_secret="m3N8bV2cX7zL1kJ6hG4fD9sA5pO0iU3yT8rE2wQ6aZ",
            enforce_license=True,
        )
        self.app = ERPApplication(cfg)

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def test_postgres_placeholder_translator(self) -> None:
        self.assertEqual(
            _translate_placeholders("SELECT * FROM t WHERE a = ? AND b = 'what?' AND c = ?"),
            "SELECT * FROM t WHERE a = %s AND b = 'what?' AND c = %s",
        )

    def test_tenant_isolation_auth_mfa_rbac_abac(self) -> None:
        t1 = self.app.tenancy.create_tenant("alpha", "Alpha Corp")
        t2 = self.app.tenancy.create_tenant("beta", "Beta Corp")
        u1 = self.app.auth.create_user(t1["id"], "boss@alpha.in", "Alpha Boss", "Pass@123", roles=["Admin"], department="Exec")
        u2 = self.app.auth.create_user(t2["id"], "viewer@beta.in", "Beta Viewer", "Pass@123", roles=["Viewer"], department="Sales")

        # RBAC check
        self.assertTrue(self.app.auth.has_permission(t1["id"], u1["id"], "finance.write"))
        self.assertTrue(self.app.auth.has_permission(t2["id"], u2["id"], "finance.read"))
        self.assertFalse(self.app.auth.has_permission(t2["id"], u2["id"], "finance.write"))

        # MFA / TOTP login
        mfa = self.app.auth.enable_mfa(t1["id"], u1["id"])
        with self.assertRaises(PermissionError):
            self.app.auth.authenticate(t1["id"], "boss@alpha.in", "Pass@123")
        auth_ok = self.app.auth.authenticate(t1["id"], "boss@alpha.in", "Pass@123", generate_totp(mfa["secret"]))
        self.assertIsNotNone(auth_ok)

        # API Key auth
        key = self.app.auth.create_api_key(t1["id"], u1["id"], "CI Bot")
        self.assertEqual(self.app.auth.authenticate_api_key(key["api_key"])["id"], u1["id"])

        # ABAC deny policy
        self.app.auth.add_abac_policy(t2["id"], "Limit PO", "po", "approve", {"max_amount": 5000}, effect="allow")
        self.assertTrue(self.app.auth.check_abac(t2["id"], u2["id"], "po", "approve", {"amount": 2000}))
        self.assertFalse(self.app.auth.check_abac(t2["id"], u2["id"], "po", "approve", {"amount": 9000}))

    def test_audit_hash_chain_and_tamper_detection(self) -> None:
        t = self.app.tenancy.ensure_default_tenant()
        self.app.audit.log(t["id"], "u1", "create", "invoice", "i1", new_values={"total": 100})
        self.app.audit.log(t["id"], "u1", "update", "invoice", "i1", old_values={"total": 100}, new_values={"total": 200})
        self.assertTrue(self.app.audit.verify_chain(t["id"])["valid"])

        self.app.db.execute("UPDATE core_audit_logs SET new_values_json = '{\"total\":999}' WHERE seq = 2")
        bad = self.app.audit.verify_chain(t["id"])
        self.assertFalse(bad["valid"])
        self.assertEqual(bad["broken_at_seq"], 2)

    def test_maker_checker_approval_workflow(self) -> None:
        t = self.app.tenancy.ensure_default_tenant()
        maker = self.app.auth.create_user(t["id"], "maker@test.in", "Maker", "Pass@123", roles=["ProcurementManager"])
        checker1 = self.app.auth.create_user(t["id"], "c1@test.in", "Checker 1", "Pass@123", roles=["Admin"])
        checker2 = self.app.auth.create_user(t["id"], "c2@test.in", "Checker 2", "Pass@123", roles=["Admin"])
        viewer = self.app.auth.create_user(t["id"], "v@test.in", "Viewer", "Pass@123", roles=["Viewer"])
        self.app.approvals.create_rule(t["id"], "High PO", "purchase_order", min_amount=10000, approver_role="Admin", levels=2)
        req = self.app.approvals.request_approval(t["id"], "purchase_order", "po_1", maker["id"], amount=50000)
        with self.assertRaises(PermissionError):
            self.app.approvals.decide(t["id"], req["id"], maker["id"], "approved")
        with self.assertRaises(PermissionError):
            self.app.approvals.decide(t["id"], req["id"], viewer["id"], "approved")
        step1 = self.app.approvals.decide(t["id"], req["id"], checker1["id"], "approved")
        self.assertEqual(step1["status"], "pending")
        step2 = self.app.approvals.decide(t["id"], req["id"], checker2["id"], "approved")
        self.assertEqual(step2["status"], "approved")

    def test_offline_licensing_and_cloud_onprem_portability(self) -> None:
        t = self.app.tenancy.create_tenant("migsrc", "Migration Source Corp")
        lic = self.app.licensing.issue_license(t["id"], ["finance", "inventory"], max_users=10, days_valid=30, deployment_mode="onprem")
        self.assertTrue(self.app.licensing.verify_license(lic["token"])["valid"])
        self.assertFalse(self.app.licensing.verify_license(lic["token"] + "x")["valid"])
        self.assertTrue(self.app.licensing.is_module_enabled(t["id"], "finance"))
        self.assertFalse(self.app.licensing.is_module_enabled(t["id"], "manufacturing"))

        # Export -> Import into fresh DB
        self.app.storage.put(t["id"], "docs/kyc.txt", b"MSME-KYC-DATA")
        bundle = os.path.join(self.tmp.name, "tenant.zip")
        export_tenant_bundle(self.app.db, self.app.storage, t["id"], bundle)

        dest = ERPApplication(AppConfig.from_env(
            deployment_mode="onprem",
            db_path=os.path.join(self.tmp.name, "onprem.db"),
            storage_dir=os.path.join(self.tmp.name, "onprem_storage"),
        ))
        try:
            imp = import_tenant_bundle(dest.db, dest.storage, bundle, target_tenant_id="default")
            self.assertTrue(imp["verified"])
            self.assertEqual(dest.storage.get("default", "docs/kyc.txt"), b"MSME-KYC-DATA")
            self.assertEqual(dest.tenancy.get_tenant("default")["name"], "Migration Source Corp")
        finally:
            dest.db.close()


if __name__ == "__main__":
    unittest.main()
