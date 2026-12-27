from __future__ import annotations

import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from apps.api.app import ERPApplication
from packages.core.config import AppConfig

OWNER = {"company_name": "Shree Pumps", "gstin": "27aabcu9603r1zn", "state_code": "24", "full_name": "Meera Shah", "email": "meera@example.in", "password": "Own-Pass-1"}


class FirstRunTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.app = self.start("onprem")

    def tearDown(self) -> None:
        self.app.db.close()
        self.tmp.cleanup()

    def start(self, mode):
        return ERPApplication(AppConfig.from_env(deployment_mode=mode, db_path=os.path.join(self.tmp.name, f"{mode}.db"), storage_dir=os.path.join(self.tmp.name, "s"), jwt_secret="t9-Xq" * 10, license_secret="w7-Zk" * 10))

    def call(self, method, path, body=None, expect=200, token="", app=None):
        status, _, raw = (app or self.app).handle_api(method, path, {}, {"Authorization": f"Bearer {token}"} if token else {}, body)
        data = json.loads(raw)
        self.assertEqual(status, expect, data)
        return data

    def test_owner_sets_up_a_clean_company_once(self) -> None:
        self.assertEqual(self.call("GET", "/api/v1/setup"), {"needed": True, "sample_company": False})
        for wrong in ({"password": "short"}, {"email": "meera"}, {"company_name": " "}, {"gstin": "27AAB"}, {"state_code": ""}):
            with self.subTest(wrong):
                self.call("POST", "/api/v1/setup", {**OWNER, **wrong}, expect=400)
                self.assertTrue(self.call("GET", "/api/v1/setup")["needed"])
        token = self.call("POST", "/api/v1/setup", OWNER)["access_token"]
        boot = self.call("GET", "/api/v1/core/bootstrap", token=token)
        self.assertEqual((boot["company"]["name"], boot["company"]["state_code"], boot["user"]["full_name"]), ("Shree Pumps", "27", "Meera Shah"))
        self.assertNotIn("Acme", json.dumps(boot))
        self.assertEqual(self.call("GET", "/api/v1/inventory/items", token=token)["items"], [])
        self.assertEqual(len(self.call("GET", "/api/v1/inventory/warehouses", token=token)["warehouses"]), 4)
        self.assertFalse(self.call("GET", "/api/v1/setup")["needed"])
        self.call("POST", "/api/v1/setup", {**OWNER, "email": "other@example.in"}, expect=403)
        self.call("POST", "/api/v1/auth/login", {"email": "MEERA@example.in", "password": "Own-Pass-1"})

    def test_two_people_setting_up_at_once_make_one_company(self) -> None:
        def attempt(n):
            return self.app.handle_api("POST", "/api/v1/setup", {}, {}, {**OWNER, "email": f"owner{n}@example.in"})[0]
        with ThreadPoolExecutor(6) as pool:
            answers = sorted(pool.map(attempt, range(6)))
        self.assertEqual(answers, [200] + [403] * 5)
        self.assertEqual(self.app.db.fetchone("SELECT COUNT(*) AS c FROM core_users")["c"], 1)
        self.assertEqual(self.app.db.fetchone("SELECT COUNT(*) AS c FROM core_companies")["c"], 1)

    def test_sample_sign_in_is_offered_until_its_password_changes(self) -> None:
        self.app.seed_demo_data()
        self.assertEqual(self.call("GET", "/api/v1/setup"), {"needed": False, "sample_company": True})
        token = self.call("POST", "/api/v1/auth/login", {"email": "admin@msme-erp.local", "password": "Admin@1234"})["access_token"]
        self.call("POST", "/api/v1/auth/change-password", {"old_password": "Admin@1234", "new_password": "Another@99"}, token=token)
        self.assertFalse(self.call("GET", "/api/v1/setup")["sample_company"])

    def test_cloud_accounts_are_not_created_here(self) -> None:
        cloud = self.start("saas")
        self.addCleanup(cloud.db.close)
        self.assertFalse(self.call("GET", "/api/v1/setup", app=cloud)["needed"])
        self.call("POST", "/api/v1/setup", OWNER, expect=403, app=cloud)


if __name__ == "__main__":
    unittest.main()
