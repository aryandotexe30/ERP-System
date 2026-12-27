from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from apps.api.app import ERPApplication
from apps.api.server import create_server
from packages.core.config import AppConfig


class TestEndToEndHTTP(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        cfg = AppConfig.from_env(
            deployment_mode="onprem",
            db_path=os.path.join(self.tmp.name, "e2e.db"),
            storage_dir=os.path.join(self.tmp.name, "storage"),
        )
        self.app = ERPApplication(cfg)
        self.app.seed_demo_data()
        self.server = create_server(self.app, host="127.0.0.1", port=0)
        self.port = self.server.server_address[1]
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.app.db.close()
        self.tmp.cleanup()

    def _req(self, method: str, path: str, body=None, token: str = "") -> dict:
        url = f"http://127.0.0.1:{self.port}{path}"
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with self.opener.open(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_full_http_flow(self) -> None:
        health = self._req("GET", "/api/v1/health")
        self.assertEqual(health["status"], "healthy")

        spec = self._req("GET", "/api/v1/openapi.json")
        self.assertIn("/api/v1/finance/ar/invoices", spec["paths"])

        login = self._req("POST", "/api/v1/auth/login", {"email": "admin@msme-erp.local", "password": "Admin@1234"})
        token = login["access_token"]
        self.assertTrue(login.get("must_change_password"))

        # Protected routes are blocked until default password is changed
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("GET", "/api/v1/core/bootstrap", token=token)
        self.assertEqual(ctx.exception.code, 403)

        changed = self._req(
            "POST",
            "/api/v1/auth/change-password",
            {"old_password": "Admin@1234", "new_password": "NewAdmin@2026"},
            token=token,
        )
        self.assertFalse(changed["must_change_password"])
        self.assertTrue(changed.get("access_token"))
        token = changed["access_token"]

        boot = self._req("GET", "/api/v1/core/bootstrap", token=token)
        mod_ids = {m["id"] for m in boot["modules"]}
        self.assertTrue({"finance", "inventory", "procurement", "sales_crm_pos", "bi_analytics_ai"}.issubset(mod_ids))
        self.assertGreaterEqual(len(boot["nav_items"]), 5)

        cockpit = self._req("GET", "/api/v1/bi/cockpit?role=ceo", token=token)
        self.assertTrue(cockpit["kpis"]["books_balanced"])

        copilot = self._req("POST", "/api/v1/ai/copilot", {"question": "Show overdue invoices"}, token=token)
        self.assertEqual(copilot["intent"], "ar_overdue")

        audit = self._req("GET", "/api/v1/core/audit-logs", token=token)
        self.assertTrue(audit["integrity"]["valid"])

        # Web SPA serves cleanly
        with self.opener.open(f"http://127.0.0.1:{self.port}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertIn("MSME ERP", html)


if __name__ == "__main__":
    unittest.main()
