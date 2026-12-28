from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import stat
import tempfile
import threading
import unittest
from typing import List
from unittest import mock

from apps.api.app import ERPApplication
from packages.core.config import AppConfig

STRONG_JWT = "a7B9cD2eF4gH6iJ8kL0mN3pQ5rS7tU9vW1xY3zA5bC7dE9fG"
STRONG_LIC = "z8Y6xW4vU2tS0rQ9pO7nM5lK3jH1gF8eD6cB4aZ2yX0wV9uT"


def _forge_jwt(secret: str, sub: str, tenant_id: str, email: str) -> str:
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(
        json.dumps(
            {
                "sub": sub,
                "tenant_id": tenant_id,
                "email": email,
                "roles": ["Admin"],
                "iat": 1700000000,
                "exp": 4000000000,
            }
        ).encode()
    )
    msg = f"{header}.{payload}"
    sig = b64(hmac.new(secret.encode("utf-8"), msg.encode("ascii"), hashlib.sha256).digest())
    return f"{msg}.{sig}"


class TestSignInPace(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.addCleanup(self.app.db.close)
        tid = self.app.tenancy.ensure_default_tenant()["id"]
        for name in ("owner", "other"):
            self.app.auth.create_user(tid, f"{name}@t.t", name, "Right@1234", roles=["Admin"])
        self.time = 1000.0
        self.app.sign_in_pace._now = lambda: self.time

    def sign_in(self, password: str, email: str = "owner@t.t", ip: str = "10.0.0.1", device: str = "") -> tuple:
        status, _, body = self.app.handle_api("POST", "/api/v1/auth/login", {}, {}, {"email": email, "password": password, "device": device}, ip)
        return status, json.loads(body)

    def test_wrong_tries_wait_longer_but_nobody_is_locked_out(self) -> None:
        self.assertEqual([self.sign_in("no")[0] for _ in range(7)], [401] * 5 + [429] * 2)
        self.assertEqual(self.sign_in("Right@1234", email=" OWNER@t.t ")[0], 429)
        self.assertEqual(self.sign_in("Right@1234", email="other@t.t")[0], 200)
        self.assertEqual(self.sign_in("Right@1234", ip="10.0.0.2")[0], 200)
        waits = []
        for _ in range(6):
            wait = self.app.sign_in_pace.begin("default", "owner@t.t", "10.0.0.1")
            waits.append(wait)
            self.time += wait - 0.5
            self.assertEqual(self.sign_in("no")[0], 429)
            self.time += 0.5
            self.assertEqual(self.sign_in("no")[0], 401)
        self.assertEqual(waits, [5, 10, 20, 40, 60, 60])
        self.time += 60
        self.assertEqual(self.sign_in("Right@1234")[0], 200)
        self.assertEqual([self.sign_in("no")[0] for _ in range(6)], [401] * 5 + [429])
        self.time += 15 * 60 + 1
        self.assertEqual([self.sign_in("no")[0] for _ in range(6)], [401] * 5 + [429])

    def test_a_browser_that_signed_in_before_is_counted_on_its_own(self) -> None:
        device = self.sign_in("Right@1234")[1]["device"]
        for _ in range(8):
            self.sign_in("no")
        self.assertEqual(self.sign_in("Right@1234")[0], 429)
        self.assertEqual(self.sign_in("Right@1234", device=device)[0], 200)
        self.assertEqual([self.sign_in("no", device=device)[0] for _ in range(6)], [401] * 5 + [429])
        for made_up in ("x", "x.y", device[:-1], device + "é"):
            self.assertEqual(self.sign_in("no", device=made_up)[0], 429)
        for _ in range(5):
            self.sign_in("no", email="other@t.t")
        self.assertEqual(self.sign_in("no", email="other@t.t", device=device)[0], 429)  # the mark is for one email only

    def test_many_places_and_many_at_once(self) -> None:
        self.assertEqual([self.sign_in("no", ip=f"10.1.0.{n}")[0] for n in range(51)], [401] * 50 + [429])
        answers: List[int] = []
        threads = [threading.Thread(target=lambda: answers.append(self.app.sign_in_pace.begin("default", "other@t.t", "10.0.0.9"))) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(answers.count(0), 5)

    def test_made_up_emails_do_not_wipe_a_count(self) -> None:
        for _ in range(5):
            self.sign_in("no")
        for n in range(6000):
            self.app.sign_in_pace.begin("default", f"{n}@x.x", "10.0.0.1")
        self.assertLessEqual(len(self.app.sign_in_pace._wrong), 10_000)
        self.assertEqual(self.sign_in("no")[0], 429)


class TestSecurityAndIntegrity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # ── 1. Atomicity & Concurrent Oversell Protection ──────────────────────
    def test_failed_delivery_rolls_back_stock_reservation_and_invoice(self) -> None:
        app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "atomic.db")))
        try:
            tid = app.tenancy.ensure_default_tenant()["id"]
            cid = app.tenancy.ensure_default_company(tid)["id"]
            inv = app.services["inventory"]
            sales = app.services["sales"]
            fin = app.services["finance"]

            wh = inv.ensure_default_warehouses(tid, cid)["MAIN"]["id"]
            item = inv.create_item(tid, cid, "ATOM-1", "Precision Gear", standard_cost=100, selling_price=250)
            inv.record_stock_movement(tid, cid, item["id"], wh, 10, unit_cost=100, movement_type="opening")
            cust = sales.create_customer(tid, cid, "CUST-A", "Atom Buyer")
            so = sales.create_sales_order(tid, cid, cust["id"], [{"item_id": item["id"], "qty": 4}], warehouse_id=wh)

            # Force accounting journal posting to fail mid-delivery
            with mock.patch.object(fin, "post_journal_entry", side_effect=RuntimeError("Simulated GL outage")):
                with self.assertRaises(RuntimeError):
                    sales.deliver_and_invoice(tid, cid, so["id"], wh)

            # Zero partial state: stock still 10, reservation still active, 0 invoices, 0 deliveries
            bal = inv.get_stock_balance(tid, cid, item["id"], wh)
            self.assertEqual(bal["on_hand"], 10.0)
            self.assertEqual(bal["reserved"], 4.0)
            self.assertEqual(bal["available"], 6.0)
            self.assertEqual(len(fin.list_ar_invoices(tid, cid)), 0)
            self.assertEqual(
                len(app.db.fetchall("SELECT id FROM sales_deliveries WHERE tenant_id = ?", (tid,))),
                0,
            )
            self.assertEqual(sales.get_sales_order(tid, so["id"])["status"], "confirmed")
        finally:
            app.db.close()

    def test_failed_grn_rolls_back_stock_and_po_status(self) -> None:
        app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "grn_atomic.db")))
        try:
            tid = app.tenancy.ensure_default_tenant()["id"]
            cid = app.tenancy.ensure_default_company(tid)["id"]
            inv = app.services["inventory"]
            proc = app.services["procurement"]
            fin = app.services["finance"]

            wh = inv.ensure_default_warehouses(tid, cid)["MAIN"]["id"]
            item = inv.create_item(tid, cid, "RAW-1", "Copper Coil", standard_cost=200)
            vnd = proc.create_vendor(tid, cid, "VND-A", "Metal Corp")
            po = proc.create_po(tid, cid, vnd["id"], [{"item_id": item["id"], "qty": 5, "unit_cost": 200}])

            with mock.patch.object(fin, "post_journal_entry", side_effect=RuntimeError("Simulated GL outage")):
                with self.assertRaises(RuntimeError):
                    proc.receive_grn(tid, cid, po["id"], wh, [{"item_id": item["id"], "qty_received": 5}])

            self.assertEqual(inv.get_stock_balance(tid, cid, item["id"], wh)["on_hand"], 0.0)
            self.assertEqual(proc.get_po(tid, po["id"])["status"], "approved")
            self.assertEqual(len(app.db.fetchall("SELECT id FROM proc_grns WHERE tenant_id = ?", (tid,))), 0)
        finally:
            app.db.close()

    def test_concurrent_buyers_cannot_oversell_stock(self) -> None:
        app = ERPApplication(AppConfig.from_env(db_path=os.path.join(self.tmp.name, "race.db")))
        try:
            tid = app.tenancy.ensure_default_tenant()["id"]
            cid = app.tenancy.ensure_default_company(tid)["id"]
            inv = app.services["inventory"]
            sales = app.services["sales"]

            wh = inv.ensure_default_warehouses(tid, cid)["MAIN"]["id"]
            item = inv.create_item(tid, cid, "HOT-1", "Limited Motor", standard_cost=100, selling_price=300)
            inv.record_stock_movement(tid, cid, item["id"], wh, 10, unit_cost=100, movement_type="opening")
            cust = sales.create_customer(tid, cid, "C-RACE", "Fast Buyer")

            barrier = threading.Barrier(10)
            successes: List[str] = []
            failures: List[str] = []
            lock = threading.Lock()

            def buy(idx: int) -> None:
                try:
                    barrier.wait()
                    sales.create_sales_order(
                        tid, cid, cust["id"], [{"item_id": item["id"], "qty": 2}], warehouse_id=wh
                    )
                    with lock:
                        successes.append(f"buyer_{idx}")
                except ValueError as exc:
                    with lock:
                        failures.append(str(exc))

            threads = [threading.Thread(target=buy, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            bal = inv.get_stock_balance(tid, cid, item["id"], wh)
            self.assertEqual(len(successes), 5)
            self.assertEqual(len(failures), 5)
            self.assertEqual(bal["reserved"], 10.0)
            self.assertEqual(bal["available"], 0.0)
            self.assertGreaterEqual(bal["on_hand"], 0.0)

            # Unreserved POS sale also cannot steal stock reserved by Sales Orders
            with self.assertRaises(ValueError):
                inv.record_stock_movement(tid, cid, item["id"], wh, -2, movement_type="sale")
        finally:
            app.db.close()

    # ── 2. Strict Multi-Tenant SaaS Isolation ──────────────────────────────
    def test_saas_tenant_isolation_blocks_viewer_and_cross_tenant_admin(self) -> None:
        cfg = AppConfig.from_env(
            deployment_mode="saas",
            db_path=os.path.join(self.tmp.name, "saas.db"),
            storage_dir=os.path.join(self.tmp.name, "storage"),
            jwt_secret=STRONG_JWT,
            license_secret=STRONG_LIC,
        )
        app = ERPApplication(cfg)
        try:
            t_alpha = app.tenancy.create_tenant("alpha", "Alpha Industries")
            t_beta = app.tenancy.create_tenant("beta", "Beta Manufacturing")

            viewer = app.auth.create_user(t_alpha["id"], "view@alpha.in", "Viewer", "Pass@123", roles=["Viewer"])
            alpha_admin = app.auth.create_user(t_alpha["id"], "admin@alpha.in", "Alpha Admin", "Pass@123", roles=["Admin"])
            plat_admin = app.auth.create_platform_admin(t_alpha["id"], "ops@platform.io", "Platform Ops", "Pass@123")

            viewer_tok = app.auth.issue_jwt(viewer)
            alpha_tok = app.auth.issue_jwt(alpha_admin)
            plat_tok = app.auth.issue_jwt(plat_admin)

            # Public health endpoint does NOT leak tenant_count
            st, _, body = app.handle_api("GET", "/api/v1/health", {}, {}, None)
            self.assertEqual(st, 200)
            self.assertNotIn("tenant_count", json.loads(body))

            # Viewer cannot view control plane status or tenant list
            st, _, _ = app.handle_api("GET", "/api/v1/control-plane/status", {}, {"Authorization": f"Bearer {viewer_tok}"}, None)
            self.assertEqual(st, 403)
            st, _, _ = app.handle_api("GET", "/api/v1/control-plane/tenants", {}, {"Authorization": f"Bearer {viewer_tok}"}, None)
            self.assertEqual(st, 403)

            # Tenant Admin sees ONLY their own tenant in /control-plane/status
            st, _, body = app.handle_api("GET", "/api/v1/control-plane/status", {}, {"Authorization": f"Bearer {alpha_tok}"}, None)
            self.assertEqual(st, 200)
            tenants_seen = json.loads(body)["tenants"]
            self.assertEqual([t["id"] for t in tenants_seen], [t_alpha["id"]])

            # Tenant Admin CANNOT list all tenants, create tenants, backup shared DB, or spoof X-Tenant-ID
            st, _, _ = app.handle_api("GET", "/api/v1/control-plane/tenants", {}, {"Authorization": f"Bearer {alpha_tok}"}, None)
            self.assertEqual(st, 403)
            st, _, _ = app.handle_api("POST", "/api/v1/control-plane/backup", {}, {"Authorization": f"Bearer {alpha_tok}"}, {})
            self.assertEqual(st, 403)
            st, _, _ = app.handle_api("POST", "/api/v1/control-plane/license/issue", {}, {"Authorization": f"Bearer {alpha_tok}"}, {"tenant_id": t_beta["id"]})
            self.assertEqual(st, 403)
            st, _, _ = app.handle_api(
                "GET", "/api/v1/finance/accounts", {},
                {"Authorization": f"Bearer {alpha_tok}", "X-Tenant-ID": t_beta["id"]}, None,
            )
            self.assertEqual(st, 403)

            # Explicit Platform Admin CAN list all tenants
            st, _, body = app.handle_api("GET", "/api/v1/control-plane/tenants", {}, {"Authorization": f"Bearer {plat_tok}"}, None)
            self.assertEqual(st, 200)
            self.assertEqual(len(json.loads(body)["tenants"]), 2)
        finally:
            app.db.close()

    # ── 3. Non-Forgeable Secrets ───────────────────────────────────────────
    def test_secrets_fail_fast_in_saas_and_autogenerate_in_onprem(self) -> None:
        with self.assertRaises(RuntimeError):
            AppConfig.from_env(deployment_mode="saas", jwt_secret="", license_secret="")
        with self.assertRaises(RuntimeError):
            AppConfig.from_env(
                deployment_mode="saas",
                jwt_secret="dev-erp-jwt-secret-change-in-production",
                license_secret=STRONG_LIC,
            )

        db_file = os.path.join(self.tmp.name, "onprem_sec", "erp.db")
        cfg1 = AppConfig.from_env(deployment_mode="onprem", db_path=db_file)
        cfg2 = AppConfig.from_env(deployment_mode="onprem", db_path=db_file)
        self.assertGreaterEqual(len(cfg1.jwt_secret), 32)
        self.assertNotIn("dev-erp", cfg1.jwt_secret)
        self.assertEqual(cfg1.jwt_secret, cfg2.jwt_secret)  # persisted across restarts

        sec_file = os.path.join(self.tmp.name, "onprem_sec", ".erp_secrets.json")
        mode = stat.S_IMODE(os.stat(sec_file).st_mode)
        self.assertEqual(mode, 0o600)

        # Token forged with old hardcoded secret MUST be rejected
        app = ERPApplication(cfg1)
        try:
            tid = app.tenancy.ensure_default_tenant()["id"]
            admin = app.auth.create_user(tid, "a@local.test", "Admin", "Pass@123", roles=["Admin"])
            forged = _forge_jwt("dev-erp-jwt-secret-change-in-production", admin["id"], tid, admin["email"])
            self.assertIsNone(app.auth.verify_jwt(forged))
            st, _, _ = app.handle_api("GET", "/api/v1/core/bootstrap", {}, {"Authorization": f"Bearer {forged}"}, None)
            self.assertEqual(st, 401)
        finally:
            app.db.close()

    # ── 4. Genuine Government IRP e-Invoice Workflow (No Fabricated IRNs) ─
    def test_einvoice_never_fabricates_irn_and_validates_irp_ack(self) -> None:
        app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        try:
            tid = app.tenancy.ensure_default_tenant()["id"]
            cid = app.tenancy.ensure_default_company(tid)["id"]
            fin = app.services["finance"]

            inv = fin.create_ar_invoice(
                tid, cid, "c1", "Real GST Buyer",
                [{"description": "Pump", "qty": 1, "unit_price": 10000, "tax_rate": 18, "hsn_sac": "8413"}],
                customer_gstin="27AABCU9603R1ZM",
            )
            self.assertIsNone(inv["irn"])
            self.assertEqual(inv["irn_status"], "pending_irp")

            payload = fin.build_einvoice_irp_payload(tid, cid, inv["id"])
            self.assertEqual(payload["Version"], "1.1")
            self.assertEqual(payload["TranDtls"]["SupTyp"], "B2B")
            self.assertEqual(payload["DocDtls"]["No"], inv["invoice_no"])
            self.assertEqual(payload["ValDtls"]["TotInvVal"], 11800.0)

            # Reject short / fake IRN
            with self.assertRaises(ValueError):
                fin.record_irp_acknowledgement(tid, inv["id"], "FAKE1234", "11223344", "2026-12-27 12:00:00")

            # Accept genuine 64-hex SHA-256 IRP response & audit it
            valid_irn = hashlib.sha256(b"irp-official-response-1").hexdigest()
            reg = fin.record_irp_acknowledgement(
                tid, inv["id"], valid_irn, "112026000012345", "2026-12-27 12:05:00", signed_qr="SIGNED_QR_TOKEN"
            )
            self.assertEqual(reg["irn"], valid_irn)
            self.assertEqual(reg["irn_status"], "registered")
            self.assertEqual(reg["irp_ack_no"], "112026000012345")

            cancelled = fin.cancel_irn(tid, inv["id"], "Data entry mistake")
            self.assertEqual(cancelled["irn_status"], "cancelled")
        finally:
            app.db.close()


if __name__ == "__main__":
    unittest.main()
