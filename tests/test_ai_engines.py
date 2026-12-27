from __future__ import annotations

import datetime as dt
import json
import math
import random
import unittest
from typing import Any

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.ai_assistant import engines
from packages.modules.ai_assistant.advice import rupees


class TestEngines(unittest.TestCase):
    def test_too_little_history_gives_no_forecast(self) -> None:
        for weeks in ([], [5] * 5, [0] * 30, [0] * 20 + [9, 9]):
            self.assertFalse(engines.forecast(weeks)["ok"])
            self.assertIn("full weeks of history", engines.forecast(weeks)["why"])

    def test_forecast_of_steady_changed_and_random_use(self) -> None:
        steady = engines.forecast([10] * 20)
        self.assertEqual((steady["per_week"], steady["spread"], steady["miss"], steady["trust"]), (10, 0, 0, "good"))
        moved = engines.forecast([10] * 20 + [30] * 8)
        self.assertAlmostEqual(moved["per_week"], 30, delta=1)
        rng = random.Random(4)
        noisy = engines.forecast([max(0, rng.gauss(100, 20)) for _ in range(52)])
        self.assertAlmostEqual(noisy["per_week"], 100, delta=12)
        self.assertAlmostEqual(noisy["spread"], 20, delta=9)
        self.assertEqual(engines.forecast([0, 0, 40, 0, 0, 0, 0, 50, 0, 0, 0, 0, 0, 60, 0, 0])["trust"], "rough")

    def test_a_forecast_is_tested_only_on_weeks_it_had_not_seen(self) -> None:
        weeks = [float(w) for w in (4, 9, 3, 8, 5, 7, 6, 2, 9, 4, 8, 5)]
        got = engines.forecast(weeks)
        spreads = [math.sqrt(sum((weeks[i] - m(weeks[:i])) ** 2 for i in range(4, 12)) / 8) for _, m in engines.METHODS]
        self.assertAlmostEqual(got["spread"], min(spreads))

    def test_reorder_by_hand(self) -> None:
        demand = {"ok": True, "per_week": 70.0, "spread": 14.0}
        delivery = {"days": 14.0, "varies": 3.5, "receipts": 5}
        r = engines.reorder(150, 20, demand, delivery)
        safety = 1.645 * math.sqrt(2 * 14 ** 2 + 35 ** 2)  # 66.09
        self.assertAlmostEqual(r["order_point"], 140 + safety)
        self.assertEqual((r["buy"], r["late"]), (True, False))
        self.assertEqual(r["qty"], math.ceil(140 + safety + 280 - 170))
        self.assertTrue(engines.reorder(100, 0, demand, delivery)["late"])
        enough = engines.reorder(300, 0, demand, delivery)
        self.assertEqual((enough["buy"], enough["qty"], enough["order_in"]), (False, 0, math.floor(300 - 140 - safety) // 10))

    def test_stock_lasts_until_delivery_about_19_times_in_20(self) -> None:
        rng, lasted = random.Random(11), 0
        for _ in range(4000):
            demand = {"ok": True, "per_week": 100.0, "spread": 25.0}
            point = engines.reorder(0, 0, demand, {"days": 21.0, "varies": 0.0, "receipts": 5})["order_point"]
            lasted += sum(rng.gauss(100, 25) for _ in range(3)) <= point
        self.assertAlmostEqual(lasted / 4000, 0.95, delta=0.015)

    def test_reorder_without_history_uses_the_typed_level(self) -> None:
        none, delivery = {"ok": False}, {"days": 7.0, "varies": 0.0, "receipts": 0}
        self.assertEqual(engines.reorder(30, 0, none, delivery, 50)["qty"], 70)
        self.assertFalse(engines.reorder(30, 30, none, delivery, 50)["buy"])
        self.assertEqual(engines.reorder(0, 0, none, delivery)["basis"], "none")
        self.assertEqual(engines.reorder(30, 0, {"ok": True, "per_week": 0.0, "spread": 0.0}, delivery, 50)["basis"], "level")

    def test_delivery_habit_and_tone(self) -> None:
        self.assertEqual(engines.delivery_time([3, 4], 9), {"days": 9.0, "varies": 0.0, "receipts": 0})
        self.assertEqual(engines.delivery_time([3, 4, 5], 9), {"days": 4, "varies": 1.0, "receipts": 3})
        self.assertFalse(engines.paying_habit([5, 6])["ok"])
        self.assertEqual(engines.paying_habit([-2, 10, 12, 90])["usual"], 11)
        self.assertEqual([engines.reminder_tone(d) for d in (1, 7, 8, 30, 31)], ["gentle", "gentle", "firm", "firm", "final"])

    def test_rejection_rates(self) -> None:
        low, high = engines.likely_range(5, 50)  # published Wilson values
        self.assertAlmostEqual(low, 0.0435, places=3)
        self.assertAlmostEqual(high, 0.2136, places=3)
        self.assertFalse(engines.rejection(3, 9, 0, 50)["ok"])
        self.assertEqual(engines.rejection(12, 40, 3, 40)["change"], "worse")
        self.assertEqual(engines.rejection(3, 40, 12, 40)["change"], "better")
        self.assertEqual(engines.rejection(5, 40, 3, 40)["change"], "same")
        self.assertEqual(engines.rejection(0, 40, 0, 40)["change"], "same")
        self.assertEqual(engines.rejection(5, 40, 0, 2)["change"], "unknown")

    def test_rupees(self) -> None:
        self.assertEqual([rupees(v) for v in (0, 999.5, "1234567.891", -100000)], ["Rs 0.00", "Rs 999.50", "Rs 12,34,567.89", "Rs -1,00,000.00"])


class TestAdvice(unittest.TestCase):
    """The figures are gathered from real records, with AI never connected."""

    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.db = self.app.db
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.stock, self.finance = self.app.services["inventory"], self.app.services["finance"]
        self.warehouse = self.stock.create_warehouse(self.tid, self.cid, "W1", "Main store")["id"]
        self.tokens = {}
        for role in ("Admin", "SalesManager", "ProcurementManager"):
            self.tokens[role] = self.app.auth.issue_jwt(self.app.auth.create_user(self.tid, f"{role}@x.example", role, "Password@1", roles=[role]))

    def tearDown(self) -> None:
        self.db.close()

    def call(self, method: str, path: str, body: Any = None, who: str = "Admin", status: int = 200, query: Any = None) -> Any:
        code, _, raw = self.app.handle_api(method, "/api/v1/assistant" + path, query or {}, {"Authorization": f"Bearer {self.tokens[who]}"}, body)
        self.assertEqual(code, status, raw)
        return json.loads(raw)

    def ledger(self, item: str, kind: str, qty: float, days_ago: int) -> None:
        self.stock.record_stock_movement(self.tid, self.cid, item, self.warehouse, qty, 10, kind, ref_type="test", ref_id=f"t{days_ago}")
        when = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
        last = self.db.fetchone("SELECT id FROM inv_stock_ledger WHERE item_id = ? AND movement_type = ? AND ref_id = ?", (item, kind, f"t{days_ago}"))
        self.db.execute("UPDATE inv_stock_ledger SET created_at = ? WHERE id = ?", (when.isoformat(), last["id"]))

    def test_weeks_of_use_count_sales_and_not_transfers(self) -> None:
        item = self.stock.create_item(self.tid, self.cid, "X1", "Bearing", reorder_level=5)["id"]
        self.ledger(item, "opening", 500, 71)
        for week in range(10):
            self.ledger(item, "sale", -7, 7 * week + 3)
        self.ledger(item, "transfer_out", -50, 5)
        self.ledger(item, "sale", -40, 0)  # today is not a full day yet
        self.assertEqual(self.app.services["ai"].weekly_use(self.tid, self.cid)[item], [7.0] * 10)
        row = self.call("GET", "/buying")["items"][0]
        self.assertEqual((row["available"], row["demand"]["per_week"], row["basis"], row["buy"]), (340, 7, "history", False))

    def test_purchase_request_from_advice(self) -> None:
        item = self.stock.create_item(self.tid, self.cid, "X2", "Seal", reorder_level=10)["id"]
        advice = self.call("GET", "/buying", who="ProcurementManager")["items"][0]
        self.assertEqual((advice["basis"], advice["buy"], advice["qty"]), ("level", True, 20))
        made = self.call("POST", "/buying/request", {"items": [{"item_id": item, "qty": 25}]}, who="ProcurementManager")
        line = self.app.services["procurement"].get_requisition(self.tid, made["id"])["items"][0]
        self.assertEqual((line["item_id"], line["qty"]), (item, 25))
        again = self.call("GET", "/buying")["items"][0]  # what is already asked for is not advised twice
        self.assertEqual((again["on_order"], again["buy"]), (25, False))
        for bad in ([], [{"item_id": "nope", "qty": 1}], [{"item_id": item, "qty": -1}], [{"item_id": item, "qty": "nan"}], ["x"]):
            self.call("POST", "/buying/request", {"items": bad}, status=400)
        self.call("GET", "/buying", who="SalesManager", status=403)

    def test_late_payments_and_reminder(self) -> None:
        def invoice(no: str, due_ago: int, total: float, paid_after: Any = None) -> None:
            due = dt.date.today() - dt.timedelta(days=due_ago)
            self.db.execute("INSERT INTO fin_ar_invoices (id, tenant_id, company_id, invoice_no, customer_id, customer_name, issue_date, due_date, subtotal, tax_total, grand_total, paid_amount, status, created_at) VALUES (?, ?, ?, ?, 'c1', 'Asha Stores', ?, ?, ?, '0', ?, ?, ?, ?)",
                            (no, self.tid, self.cid, no, due.isoformat(), due.isoformat(), str(total), str(total), str(total if paid_after is not None else 0), "paid" if paid_after is not None else "open", due.isoformat()))
            if paid_after is not None:
                self.finance_payment(no, due + dt.timedelta(days=paid_after), total)
        for n, delay in enumerate((4, 6, 8)):
            invoice(f"P{n}", 100, 1000, delay)
        invoice("L1", 20, 2500.5)
        invoice("L2", 3, 100)
        invoice("NOTDUE", 0, 999)
        got = self.call("GET", "/late-payments")
        c = got["customers"][0]
        self.assertEqual((c["owed"], c["days_late"], c["tone"], c["habit"]["usual"], c["unusual"], len(c["invoices"])), (2600.5, 20, "firm", 6, True, 2))
        words = self.call("GET", "/late-payments/c1/message")["message"]
        for part in ("Asha Stores", "L1: Rs 2,500.50", "20 days late", "Total: Rs 2,600.50"):
            self.assertIn(part, words)
        self.assertNotIn("NOTDUE", words)
        self.assertIn("कुल: Rs 2,600.50", self.call("GET", "/late-payments/c1/message", query={"language": "hi", "tone": "final"})["message"])
        self.call("GET", "/late-payments/nobody/message", status=404)
        self.call("GET", "/late-payments", who="ProcurementManager", status=403)

    def finance_payment(self, invoice: str, day: dt.date, total: float) -> None:
        self.db.execute("INSERT INTO fin_payments (id, tenant_id, company_id, payment_no, direction, party_type, party_id, payment_mode, amount, payment_date, invoice_id, status, created_at) VALUES (?, ?, ?, ?, 'inbound', 'customer', 'c1', 'cash', ?, ?, ?, 'cleared', ?)",
                        (f"pay{invoice}", self.tid, self.cid, f"PAY{invoice}", str(total), day.isoformat(), invoice, day.isoformat()))

    def test_quality_without_records(self) -> None:
        got = self.call("GET", "/quality")
        self.assertEqual((got["overall"]["ok"], got["groups"], got["problems"]), (False, [], []))


if __name__ == "__main__":
    unittest.main()
