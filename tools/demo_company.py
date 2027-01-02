"""Build the demo company: an invented pump maker with nine months of trading, in a new database of its own.

    python3 -m tools.demo_company
    python3 erp_cli.py serve --db ./data/demo/demo.db --port 8090 --host 127.0.0.1

It never writes to a database that already exists. Every name, GSTIN and phone number is made up.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import re
import sys
from typing import Any, Callable, Dict, List, Optional

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.documents.india import gstin_check_digit
from packages.modules.ai_assistant.demo import load_sample_data as research_samples
from packages.modules.dms_portals.demo import load_portal_activity, load_sample_data as document_samples
from packages.modules.fleet.demo import load_sample_data as fleet_samples
from packages.modules.hrms.demo import load_sample_data as hr_samples
from packages.modules.projects.demo import load_sample_data as project_samples
from packages.modules.support_cmms.demo import load_sample_data as support_samples
from tools.demo_bank import write_statement
from tools.demo_books import add_samples as books_samples
from tools.demo_gstr2b import write_gstr2b
from tools.demo_factory import add_factory_story, plan_materials

DAYS = 272
PASSWORD = "Admin@1234"
PEOPLE = [  # the last column is the same person in the staff list
    ("owner", "admin@msme-erp.local", "Anand Rane", "Admin", "Management", ""),
    ("plant", "plant@navrang.example", "Meera Kulkarni", "ProductionManager", "Production", "TA-01"),
    ("accounts", "accounts@navrang.example", "Kavita Rao", "Accountant", "Accounts", "TA-06"),
    ("sales", "sales@navrang.example", "Nikhil Joshi", "SalesManager", "Sales", "TA-07"),
    ("stores", "stores@navrang.example", "Farida Khan", "WarehouseManager", "Stores", "TA-08"),
    ("buyer", "purchase@navrang.example", "Lakshmi Iyer", "ProcurementManager", "Purchase", ""),
]


class Clock:
    """Makes the rest of the program believe it is another day, so that each record gets its own date."""

    def __init__(self) -> None:
        self.real_date, self.real_datetime = dt.date, dt.datetime
        self.now = dt.datetime.now(dt.timezone.utc)
        self.day = self.real_date.today()
        self.limit: Any = None  # nothing may be recorded later than this
        clock = self

        class Date(self.real_date):
            @classmethod
            def today(cls) -> Any:
                return cls(clock.day.year, clock.day.month, clock.day.day)

        class DateTime(self.real_datetime):
            @classmethod
            def now(cls, tz: Any = None) -> Any:
                clock.wait(7)
                return clock.now.astimezone(tz) if tz else clock.now.replace(tzinfo=None)

        self.fakes = Date, DateTime

    def __enter__(self) -> "Clock":
        dt.date, dt.datetime = self.fakes  # type: ignore[misc]
        return self

    def __exit__(self, *_: Any) -> None:
        dt.date, dt.datetime = self.real_date, self.real_datetime  # type: ignore[misc]

    def go(self, day: Any, hour: int = 4) -> None:
        self.day = day
        self.now = self.real_datetime(day.year, day.month, day.day, hour, 30, tzinfo=dt.timezone.utc)
        if self.limit and self.now > self.limit - dt.timedelta(hours=1):  # built early in the morning
            self.now = self.limit - dt.timedelta(hours=1)

    def wait(self, seconds: float) -> None:
        """Move on. Close to the limit the steps get shorter, so the order of events stays right without passing it."""
        if self.limit:
            left = (self.limit - self.now).total_seconds()
            seconds = min(seconds, left * min(0.5, seconds / 10000))
        self.now += dt.timedelta(seconds=seconds)


def gstin(state: str, letters: str, number: int) -> str:
    """A number that passes the check digit but belongs to no one: no real PAN starts with ZZZ."""
    first = f"{state}ZZZ{letters}{number:04d}Z1Z"
    return first + gstin_check_digit(first)


class Demo:
    def __init__(self, app: ERPApplication, clock: Clock) -> None:
        self.app, self.clock, self.rng = app, clock, random.Random(7)
        self.tid = app.tenancy.ensure_default_tenant()["id"]
        self.cid = app.tenancy.ensure_default_company(self.tid)["id"]
        self.k = (self.tid, self.cid)
        s = app.services
        self.fin, self.inv, self.proc, self.sales, self.mfg, self.qms = (s[n] for n in ("finance", "inventory", "procurement", "sales", "manufacturing", "qms"))
        self.later: List[Any] = []  # (day, what to do)
        self.count = 0
        self.returned = False
        self.months_left = 0
        self.bill_no = 1200
        self.items: Dict[str, str] = {}
        self.price: Dict[str, float] = {}

    def on(self, day: Any, run: Callable[[], Any]) -> None:
        self.count += 1
        self.later.append((day, self.count, run))

    def free(self, sku: str) -> float:
        return self.inv.get_stock_balance(*self.k, self.items[sku], self.main)["available"]

    # ── Setting up ────────────────────────────────────────────────────────
    def company(self) -> None:
        app, k = self.app, self.k
        app.auth.ensure_system_roles(self.tid)
        self.mfg.setup(*k)
        self.qms.setup(*k)
        roles = {row["name"] for row in app.auth.list_roles(self.tid)}
        self.user = {key: app.auth.create_user(self.tid, email, name, PASSWORD, roles=[role], department=team)["id"] for key, email, name, role, team, _ in PEOPLE if role in roles}
        app.services["documents"].update_profile(*k, {
            "name": "Navrang Pumps (Demo)", "legal_name": "Navrang Pumps (Demo Company)", "gstin": gstin("27", "NP", 1), "line1": "Plot 00, Navrang Industrial Estate", "line2": "Bhosari",
            "city": "Pune", "pincode": "411026", "phone": "00000 00000", "email": "accounts@navrang.example", "pan": "ZZZNP0001Z", "udyam_no": "UDYAM-MH-00-0000000",
            "bank_name": "Sample Bank", "bank_account_name": "Navrang Pumps (Demo Company)", "bank_account_no": "000000000000", "bank_ifsc": "SMPL0000000", "bank_branch": "Bhosari", "upi_id": "navrangpumps.demo@example",  # not a real bank handle, so it pays no one
            "signatory_name": "Anand Rane", "invoice_terms": "Goods once sold are taken back within 15 days in original packing.\nInterest at 18% a year is charged on late payment.",
            "quotation_terms": "Delivery within 10 days of order. Freight extra at actuals.", "purchase_terms": "Send the test certificate with the goods.",
        }, self.user["owner"])
        app.licensing.issue_license(self.tid, ["*"], max_users=25, days_valid=365, customer_name="Navrang Pumps (Demo)")
        self.fin.ensure_default_coa(*k)
        self.main = self.inv.ensure_default_warehouses(*k)["MAIN"]["id"]
        self.shop = self.inv.create_warehouse(*k, "SHOP", "Station Road Shop", city="Pune")["id"]
        self.fin.post_journal_entry(*k, [{"account_code": "1010", "debit": 5200000, "credit": 0}, {"account_code": "1000", "debit": 40000, "credit": 0}, {"account_code": "3000", "debit": 0, "credit": 5240000}],
                                    description="Opening bank and cash balance", ref_type="opening", actor_id=self.user["owner"])

    def catalogue(self) -> None:
        rows = [  # code, name, group, unit, HSN, cost, price, opening stock, reorder at, sold
            ("RM-SHEET", "MS Sheet 2mm", "Raw material", "KG", "7208", 68, 0, 3600, 1200, 0),
            ("RM-ROD", "SS Shaft Rod 20mm", "Raw material", "MTR", "7222", 305, 0, 180, 80, 0),
            ("BO-MOTOR1", "Motor 1HP", "Bought out", "PCS", "8501", 2350, 0, 180, 70, 0),
            ("BO-MOTOR2", "Motor 2HP", "Bought out", "PCS", "8501", 3480, 0, 80, 50, 0),
            ("BO-SEAL", "Mechanical Seal 20mm", "Bought out", "PCS", "8484", 138, 240, 500, 200, 1),
            ("BO-BOLT", "Hex Bolt M8 x 40", "Hardware", "PCS", "7318", 3.2, 0, 8000, 3000, 0),
            ("SA-CASING", "Pump Casing", "Sub-assembly", "PCS", "8413", 0, 1150, 0, 0, 1),
            ("FG-PUMP1", "Monoblock Pump 1HP", "Pumps", "PCS", "8413", 0, 5250, 0, 0, 1),
            ("FG-PUMP2", "Monoblock Pump 2HP", "Pumps", "PCS", "8413", 0, 7100, 0, 0, 1),
            ("TR-GATE25", "Brass Gate Valve 25mm", "Valves", "PCS", "8481", 340, 520, 440, 160, 1),
            ("TR-BALL50", "SS Ball Valve 50mm", "Valves", "PCS", "8481", 790, 1190, 240, 80, 1),
            ("TR-FOOT", "Foot Valve 40mm", "Valves", "PCS", "8481", 210, 345, 320, 100, 1),
            ("SC-SCRAP", "MS Scrap", "Scrap", "KG", "7204", 0, 28, 0, 0, 1),
        ]
        for sku, name, group, unit, hsn, cost, price, stock, reorder, sold in rows:
            self.items[sku] = self.inv.create_item(*self.k, sku, name, category=group, uom=unit, hsn_sac=hsn, standard_cost=cost, selling_price=price, tax_rate=18, reorder_level=reorder, can_be_sold=bool(sold))["id"]
            self.price[sku] = price
            if stock:
                self.inv.record_manual_movement(*self.k, self.items[sku], self.main, stock, unit_cost=cost, movement_type="opening", actor_id=self.user["stores"])
        for sku, qty in (("TR-GATE25", 60), ("TR-BALL50", 25), ("TR-FOOT", 40), ("BO-SEAL", 40)):
            self.inv.transfer_stock(*self.k, self.items[sku], self.main, self.shop, qty, actor_id=self.user["stores"])

        self.customers = [self.sales.create_customer(
            *self.k, f"C-{i:03d}", name, phone="", email=f"{name.split()[0].lower()}@customer.example", gstin=gstin(state, "CU", i) if taxed else "", state_code=state,
            credit_limit=limit, billing_address=address, payment_terms_days=days) | {"delay": delay, "weight": weight}
            for i, (name, state, taxed, limit, address, days, delay, weight) in enumerate([
                ("Ekvani Agro Traders", "27", True, 2200000, "Market Yard, Pune", 30, 4, 5),
                ("Suvarnika Irrigation Stores", "27", True, 1700000, "Station Road, Satara", 30, 12, 4),
                ("Pelvani Builders", "27", True, 1500000, "Baner, Pune", 45, 35, 3),
                ("Sharvika Farm Supplies", "29", True, 1500000, "Hubballi, Karnataka", 30, 8, 3),
                ("Indravali Hydro Systems", "24", True, 2000000, "Vatva, Ahmedabad", 45, -5, 3),
                ("Falgun Vihar Housing Society", "27", False, 0, "Kothrud, Pune", 7, 2, 1)], 1)]
        self.vendors = {key: self.proc.create_vendor(
            *self.k, f"S-{i:03d}", name, email=f"{key}@supplier.example", gstin_tax_id=gstin(state, "SU", i), msme_reg_no=msme, payment_terms_days=days, address=address, state_code=state)
            for i, (key, name, state, msme, days, address) in enumerate([
                ("steel", "Ekdara Steel Centre", "27", "", 30, "Chakan, Pune"), ("motor", "Sarvani Motors and Drives", "33", "", 45, "Coimbatore, Tamil Nadu"),
                ("valve", "Palvika Valve Works", "24", "UDYAM-GJ-00-0000000", 30, "Rajkot, Gujarat"), ("coat", "Sparvi Powder Coaters", "27", "UDYAM-MH-00-0000001", 15, "Bhosari, Pune")], 1)}
        self.buys = {"steel": ("RM-SHEET", "RM-ROD", "BO-BOLT"), "motor": ("BO-MOTOR1", "BO-MOTOR2"), "valve": ("TR-GATE25", "TR-BALL50", "TR-FOOT", "BO-SEAL")}
        self.level = {"RM-SHEET": 5200, "RM-ROD": 260, "BO-BOLT": 12000, "BO-MOTOR1": 240, "BO-MOTOR2": 100, "BO-SEAL": 600, "TR-GATE25": 520, "TR-BALL50": 260, "TR-FOOT": 360}
        self.cost = {r[0]: r[5] for r in rows}

    def factory(self) -> None:
        m, t, c, who = self.mfg, self.tid, self.cid, self.user["owner"]
        i = self.items
        shift = m.create_shift(t, c, {"code": "GEN", "name": "General shift", "start_time": "09:00", "end_time": "17:30", "break_minutes": 30}, who)["id"]
        centre = {code: m.create_work_center(t, c, {"code": code, "name": name, "center_type": kind, "labour_rate": labour, "machine_rate": machine, "overhead_rate": over, "efficiency_pct": 90, "shift_ids": [shift]}, who)["id"]
                  for code, name, kind, labour, machine, over in (("FAB", "Fabrication", "machine", 120, 160, 50), ("CNC", "CNC Machining", "machine", 150, 380, 80), ("ASM", "Assembly Line", "assembly", 110, 0, 40))}
        for wc, code, name in (("FAB", "PRESS-1", "Hydraulic Press"), ("CNC", "CNC-1", "CNC Lathe 1"), ("CNC", "CNC-2", "CNC Lathe 2")):
            m.create_machine(t, c, {"work_center_id": centre[wc], "code": code, "name": name}, who)
        casing = m.create_routing(t, c, {"code": "RT-CASING", "name": "Casing", "operations": [
            {"seq": 10, "name": "Cut and press", "work_center_id": centre["FAB"], "setup_minutes": 20, "run_minutes": 3}, {"seq": 20, "name": "Bore and face", "work_center_id": centre["CNC"], "setup_minutes": 25, "run_minutes": 6}]}, who)["id"]
        pump = m.create_routing(t, c, {"code": "RT-PUMP", "name": "Pump assembly", "operations": [
            {"seq": 10, "name": "Turn shaft", "work_center_id": centre["CNC"], "setup_minutes": 15, "run_minutes": 4},
            {"seq": 20, "name": "Assemble", "work_center_id": centre["ASM"], "setup_minutes": 5, "run_minutes": 14, "instructions": "Fit the seal dry. Tighten the casing bolts to 22 Nm in a cross pattern."},
            {"seq": 30, "name": "Pressure test", "work_center_id": centre["ASM"], "run_minutes": 4, "qc_required": True}]}, who)["id"]
        # Written per usual batch, so that machine setting time is shared over the batch in the standard cost.
        recipes = [{"item_id": i["SA-CASING"], "routing_id": casing, "base_qty": 120, "lines": [{"item_id": i["RM-SHEET"], "qty": 780, "scrap_pct": 4, "operation_seq": 10}],
                    "outputs": [{"item_id": i["SC-SCRAP"], "output_type": "scrap", "qty": 30, "unit_value": 28}]}]
        for size, lot in ((1, 60), (2, 28)):
            recipes.append({"item_id": i[f"FG-PUMP{size}"], "routing_id": pump, "base_qty": lot, "lines": [
                {"item_id": i["RM-ROD"], "qty": 0.35 * lot, "operation_seq": 10}, {"item_id": i["SA-CASING"], "qty": lot, "operation_seq": 20}, {"item_id": i[f"BO-MOTOR{size}"], "qty": lot, "operation_seq": 20},
                {"item_id": i["BO-SEAL"], "qty": lot, "operation_seq": 20}, {"item_id": i["BO-BOLT"], "qty": 8 * lot, "operation_seq": 20}]})
        for body in recipes:
            m.activate_bom(t, c, m.create_bom(t, c, body, who)["id"], who)
        for body in (
            {"code": "IQC-MOTOR", "name": "Motor check", "gate": "incoming", "item_id": i["BO-MOTOR1"], "sample_method": "percent", "sample_value": 10, "checks": [
                {"name": "No-load current", "kind": "numeric", "unit": "A", "max_value": 3.2, "method": "Clamp meter", "is_critical": True}, {"name": "Name plate and test certificate"}]},
            {"code": "IPQC-PRESSURE", "name": "Pressure test", "gate": "in_process", "operation": "Pressure test", "checks": [
                {"name": "Test pressure held", "kind": "numeric", "unit": "bar", "min_value": 6, "method": "Hold for 2 minutes", "is_critical": True}, {"name": "No leaks at the seal", "is_critical": True}]},
        ):
            self.qms.create_template(t, c, body, who)
        today = dt.date.today()
        for code, name, reach, months in (("PG-01", "Pressure Gauge", "0 to 16 bar", 9), ("CM-01", "Clamp Meter", "0 to 40 A", 10), ("MIC-01", "Outside Micrometer", "0 to 25 mm", 12)):
            gauge = self.qms.create_equipment(t, c, {"code": code, "name": name, "measuring_range": reach, "location": "Test bench", "interval_days": round(months * 30.4)}, who)["id"]
            self.qms.record_calibration(t, c, gauge, {"calibrated_on": today.isoformat(), "result": "passed", "agency": "Sutavi Calibration Laboratory"}, who)

    # ── Things that happen ────────────────────────────────────────────────
    def inspect(self, limit: int = 99) -> None:
        for row in self.qms.list_inspections(self.tid, self.cid, status="pending")[:limit]:
            insp = self.qms.get_inspection(self.tid, self.cid, row["id"])
            results = []
            for check in insp["checks"]:
                if check["kind"] != "numeric":
                    results.append({"id": check["id"], "result": "pass"})
                    continue
                low = float(check["min_value"]) + 0.3 if check["min_value"] not in (None, "") else float(check["max_value"]) - 0.7
                results.append({"id": check["id"], "readings": ", ".join(f"{low + self.rng.random() * 0.4:.1f}" for _ in range(3))})
            self.qms.decide_inspection(self.tid, self.cid, insp["id"], {"checks": results}, self.user["stores"])

    def buy(self, key: str, bill_in: int = 2) -> None:
        lines = [{"item_id": self.items[s], "description": "", "qty": round(self.level[s] - self.free(s)), "unit_cost": round(self.cost[s] * self.rng.uniform(0.98, 1.03), 2), "tax_rate": 18} for s in self.buys[key] if self.free(s) < self.level[s] * 0.62
                 and not (s.startswith("TR-") and dt.date.today() > self.last_day - dt.timedelta(days=28))]  # left to run low, so What to buy has work to do
        if not lines:
            return
        for line in lines:
            line["description"] = self.inv.get_item(self.tid, line["item_id"])["name"]
        po = self.proc.create_po(*self.k, self.vendors[key]["id"], lines, actor_id=self.user["buyer"])
        if po["approval_request_id"]:
            self.app.approvals.decide(self.tid, po["approval_request_id"], self.user["owner"], "approved", "Go ahead")
        self.on(dt.date.today() + dt.timedelta(days=self.rng.randint(2, 5)), lambda: self.receive(key, po, lines, bill_in))

    def receive(self, key: str, po: Dict[str, Any], lines: List[Dict[str, Any]], bill_in: int) -> None:
        grn = self.proc.receive_grn(*self.k, po["id"], self.main, [{"item_id": ln["item_id"], "qty_received": ln["qty"]} for ln in lines], actor_id=self.user["stores"])
        self.inspect()
        self.on(dt.date.today() + dt.timedelta(days=bill_in), lambda: self.bill(key, grn))

    def bill(self, key: str, grn: Dict[str, Any]) -> None:
        self.bill_no += 1
        bill = self.proc.create_3way_matched_bill(*self.k, grn["id"], f"{key.upper()}/{self.bill_no}", actor_id=self.user["accounts"])
        self.pay_bill_later(bill, int(self.vendors[key]["payment_terms_days"]))

    def pay_bill_later(self, bill: Dict[str, Any], days: int) -> None:
        self.on(dt.date.today() + dt.timedelta(days=days - 2), lambda: self.fin.record_payment(
            *self.k, "outbound", "vendor", bill["vendor_id"], self.fin.get_ap_bill(self.tid, bill["id"])["balance_due"], bill_id=bill["id"], reference=f"NEFT {self.rng.randint(100000, 999999)}", actor_id=self.user["accounts"]))

    def make(self, sku: str, qty: int, reject: int = 0) -> None:
        t, c, who = self.tid, self.cid, self.user["owner"]
        wo = self.mfg.create_work_order(t, c, {"item_id": self.items[sku], "qty": qty}, who)
        self.mfg.release_work_order(t, c, wo["id"], {}, who)
        self.mfg.issue_materials(t, c, wo["id"], {}, self.user["stores"])
        planned = {"Cut and press": (20, 3), "Bore and face": (25, 6), "Turn shaft": (15, 4), "Assemble": (5, 14), "Pressure test": (0, 4)}
        for card in self.mfg.get_work_order(t, c, wo["id"])["job_cards"]:
            bad = reject if card["name"] == "Bore and face" else 0
            setup, run = planned[card["name"]]
            good = qty - bad if sku == "SA-CASING" and card["name"] == "Bore and face" else qty
            self.mfg.report_job_card(t, c, card["id"], {
                "minutes": round((setup + run * qty) * self.rng.uniform(0.95, 1.15)), "qty_good": good, "qty_rejected": bad, "reject_reason": "Bore oversize" if bad else "",
                "operator_name": self.rng.choice(("Suresh", "Meena", "Imran")), "complete": True}, who)
        self.inspect()
        self.mfg.receive_production(t, c, wo["id"], {"qty_good": qty - reject}, self.user["stores"])
        self.mfg.close_work_order(t, c, wo["id"], who)

    def sell(self) -> None:
        cust = self.rng.choices(self.customers, [c["weight"] for c in self.customers])[0]
        wanted = []
        for sku, low, high in self.rng.sample([("FG-PUMP1", 6, 16), ("FG-PUMP1", 5, 12), ("FG-PUMP2", 3, 9), ("TR-GATE25", 15, 45), ("TR-BALL50", 8, 22), ("TR-FOOT", 10, 30)], self.rng.choice((1, 2, 2, 3))):
            qty = min(self.rng.randint(low, high), int(self.free(sku)))
            if qty > 0 and all(w["item_id"] != self.items[sku] for w in wanted):
                wanted.append({"item_id": self.items[sku], "qty": qty, "unit_price": round(self.price[sku] * self.rng.choice((1, 1, 0.97, 0.95)), 2)})
        if not wanted:
            return
        try:
            order = self.sales.create_sales_order(*self.k, cust["id"], wanted, warehouse_id=self.main, actor_id=self.user["sales"])
        except ValueError:  # over the credit limit: the salesperson waits for a payment
            return
        self.on(dt.date.today() + dt.timedelta(days=self.rng.randint(1, 3)), lambda: self.deliver(order, cust))

    def deliver(self, order: Dict[str, Any], cust: Dict[str, Any]) -> None:
        inv = self.sales.deliver_and_invoice(*self.k, order["id"], self.main, "Sindoori Roadlines", f"LR-{self.rng.randint(10000, 99999)}", actor_id=self.user["stores"])["invoice"]
        due = dt.date.today() + dt.timedelta(days=max(1, int(cust["payment_terms_days"]) + cust["delay"] + self.rng.randint(-3, 6)))
        total = float(inv["grand_total"])
        parts = [total] if self.rng.random() > 0.15 else [round(total * 0.6), total - round(total * 0.6)]
        for n, amount in enumerate(parts):
            self.on(due + dt.timedelta(days=12 * n), lambda amount=amount: self.collect(cust, inv["id"], amount))

    def collect(self, cust: Dict[str, Any], invoice_id: str, amount: float) -> None:
        amount = min(amount, self.fin.get_ar_invoice(self.tid, invoice_id)["balance_due"])  # less after a return
        if amount > 0:
            self.fin.record_payment(*self.k, "inbound", "customer", cust["id"], amount, invoice_id=invoice_id, payment_mode=self.rng.choice(("bank_transfer", "bank_transfer", "upi", "cheque")),
                                    reference=f"UTR {self.rng.randint(10**7, 10**8)}", actor_id=self.user["accounts"])

    def counter(self) -> None:
        for n in range(self.rng.randint(1, 3)):
            sku = self.rng.choice(("TR-GATE25", "TR-BALL50", "TR-FOOT", "BO-SEAL"))
            if self.inv.get_stock_balance(*self.k, self.items[sku], self.shop)["available"] < 12:
                move = min(40, int(self.free(sku)))
                if move > 0:
                    self.inv.transfer_stock(*self.k, self.items[sku], self.main, self.shop, move, actor_id=self.user["stores"])
            qty = self.rng.randint(1, 4)
            self.sales.sync_pos_batch(*self.k, self.shop, [{"client_txn_id": f"demo-{dt.date.today()}-{n}", "items": [{"item_id": self.items[sku], "qty": qty, "unit_price": self.price[sku]}],
                                                           "payments": [{"mode": self.rng.choice(("cash", "upi", "upi")), "amount": 10**6}]}], actor_id=self.user["sales"])

    def month_end(self) -> None:
        self.months_left -= 1
        for code, amount, what in (("6000", 338000, "Salaries and wages"), ("6100", 60000, "Factory rent"), ("6100", self.rng.randint(26000, 34000), "Electricity bill"), ("6300", self.rng.randint(6000, 9000), "Courier and outside transport"), ("6400", self.rng.randint(5000, 9000), "Telephone, internet and office costs")):
            if code == "6000" and self.months_left < 2 and "hrms" in self.app.services:
                continue  # these two months are paid through HR
            self.fin.record_expense(*self.k, code, amount, what, actor_id=self.user["accounts"])
        cash = float(self.fin.get_account_balance(*self.k, "1000")["balance"])
        if cash > 40000:
            banked = round(cash - 25000)
            self.fin.post_journal_entry(*self.k, [{"account_code": "1010", "debit": banked, "credit": 0}, {"account_code": "1000", "debit": 0, "credit": banked}], description="Counter cash paid into the bank", ref_type="deposit", actor_id=self.user["accounts"])
        owed = {code: float(self.fin.get_account_balance(*self.k, code)["balance"]) for code in ("1300", "2110", "2120", "2130")}
        self.on((dt.date.today().replace(day=1) + dt.timedelta(days=32)).replace(day=20), lambda: self.pay_gst(owed))

    def pay_gst(self, owed: Dict[str, float]) -> None:
        """Pay last month's GST: tax charged on sales, less the credit on purchases."""
        tax = {code: owed[code] for code in ("2110", "2120", "2130") if owed[code] > 0}
        net = round(sum(tax.values()) - owed["1300"], 2)
        if net > 0:
            lines = [{"account_code": code, "debit": amount, "credit": 0} for code, amount in tax.items()]
            lines += [{"account_code": code, "debit": 0, "credit": amount} for code, amount in (("1300", owed["1300"]), ("1010", net)) if amount]
            self.fin.post_journal_entry(*self.k, lines, description="GST paid for last month", ref_type="tax_payment", actor_id=self.user["accounts"])

    # ── Nine months, then today ───────────────────────────────────────────
    def run(self, today: Any, days: int = DAYS) -> None:
        self.last_day = today
        start = today - dt.timedelta(days=days)
        self.months_left = (today.year - start.year) * 12 + today.month - start.month
        self.clock.go(start)
        self.company()
        self.catalogue()
        self.factory()
        add_factory_story(self, today)
        machine = self.fin.create_fixed_asset(*self.k, "FA-CNC-01", "CNC Lathe 1", "Machinery", start.isoformat(), 950000, 95000, 10, "SLM", location="Machine shop", post_capitalization=True)
        for n in range(days):
            day = start + dt.timedelta(days=n)
            self.clock.go(day)
            for job in sorted(j for j in self.later if j[0] <= day):
                self.later.remove(job)
                job[2]()
            if day.weekday() == 6:
                continue
            if day.weekday() == 0:
                for key in self.buys:
                    self.buy(key)
            self.build_stock()
            for _ in range(self.rng.choice((1, 1, 2, 2))):
                self.sell()
            if self.rng.random() < 0.45:
                self.counter()
            if (day + dt.timedelta(days=1)).day == 1 or ((day + dt.timedelta(days=2)).day == 1 and day.weekday() == 5):
                self.month_end()
            if n >= days // 2 and not self.returned:
                self.returned = True
                self.goods_back()
        self.fin.run_depreciation(*self.k, machine["id"], actor_id=self.user["accounts"])
        self.clock.go(today)
        self.today()
        self.prices_and_till()
        plan_materials(self)
        self.other_modules()

    def prices_and_till(self) -> None:
        """One customer on the wholesale list, with a better rate for more pieces, and a till that was counted ₹20 short."""
        self.sales.update_customer(*self.k, self.customers[2]["id"], {"price_tier": "wholesale"}, self.user["owner"])
        for sku, least, price in (("TR-GATE25", 1, 500), ("TR-GATE25", 50, 475), ("TR-BALL50", 1, 1140), ("TR-BALL50", 25, 1090)):
            self.sales.set_price_rule(*self.k, "wholesale", self.items[sku], price, least)
        till = self.sales.open_pos_shift(*self.k, "Shop counter", self.user["sales"], 2000)
        self.sales.sync_pos_batch(*self.k, self.shop, [{"client_txn_id": f"demo-till-{n}", "shift_id": till["id"], "items": [{"item_id": self.items["TR-GATE25"], "name": "Brass Gate Valve 25mm", "qty": qty, "unit_price": self.price["TR-GATE25"], "tax_rate": 18}],
                                                        "payments": [{"mode": mode, "amount": 10**6}]} for n, (qty, mode) in enumerate(((1, "cash"), (2, "upi"), (2, "cash")))], actor_id=self.user["sales"])
        expected = float(self.sales.list_pos_shifts(*self.k)[0]["expected_cash"])
        self.sales.close_pos_shift(self.tid, till["id"], expected - 150 - 20, 150, "₹150 for courier")

    def other_modules(self) -> None:
        """People, vehicles and projects bring their own sample data. Each is skipped if its module is not installed."""
        services, k = self.app.services, self.k
        if "hrms" in services:
            hr = services["hrms"]
            hr_samples(hr, *k, self.user["plant"])
            staff = {e["employee_no"]: e["id"] for e in self.app.db.fetchall("SELECT id, employee_no FROM hrms_employees WHERE tenant_id = ?", (self.tid,))}
            for key, _, _, _, _, number in PEOPLE:
                if number and key != "plant":
                    hr.link_login(*k, staff[number], {"user_id": self.user[key]}, self.user["owner"])
        if "fleet" in services:
            fleet_samples(services["fleet"], *k, self.user["owner"])
            self.app.db.execute("UPDATE fleet_drivers SET phone = '0000000000' WHERE tenant_id = ?", (self.tid,))  # numbers that reach no one
        if "projects" in services:
            project_samples(services["projects"], *k, self.user["owner"])
        if "cmms" in services:
            support_samples(services["cmms"], *k, self.user["owner"])
        if "ai" in services:
            research_samples(services["ai"], *k, self.user["owner"])
        if "po_automation" in services:
            self.customer_orders(services["po_automation"])
        self.number_in_date_order()
        if "dms" in services:
            document_samples(services["dms"], *k, services["dms"].actor(self.app.auth.get_user(self.tid, self.user["owner"])))
            load_portal_activity(services["dms"], *k, services["dms"].actor(self.app.auth.get_user(self.tid, self.user["owner"])))
            # Nine months of notices were read as they came. The last few are still new.
            fresh = [n["id"] for n in self.app.db.fetchall("SELECT id FROM dms_notifications WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT 6", (self.tid, self.user["owner"]))]
            marks = ", ".join("?" for _ in fresh) or "''"
            self.app.db.execute(f"UPDATE dms_notifications SET read_at = created_at WHERE tenant_id = ? AND id NOT IN ({marks})", (self.tid, *fresh))

    def customer_orders(self, incoming: Any) -> None:
        """Three purchase orders customers sent: one set up, one that needs a person's eye, one ready for the go-ahead."""
        user = {k: self.app.auth.get_user(self.tid, self.user[k]) for k in ("owner", "sales")}
        incoming.background = False  # each order is planned before the next line runs
        today = dt.date.today()

        def add(who: Dict[str, Any], number: str, days: int, *rows: str) -> Dict[str, Any]:
            return incoming.take_in(*self.k, {"text": "\n".join([
                who["name"], *([f"GSTIN: {who['gstin']}"] if who["gstin"] else []), "PURCHASE ORDER", f"PO No: {number}", f"PO Date: {today:%d/%m/%Y}", f"Delivery date: {today + dt.timedelta(days=days):%d/%m/%Y}", "",
                "Sl\tItem code\tDescription\tQty\tUnit\tRate", *(f"{n}\t{row}" for n, row in enumerate(rows, 1)), "", "Freight extra. Payment as agreed."])}, user["sales"])

        agro, irrigation, _, _, hydro, _ = self.customers
        first = add(agro, "EAT/PO/1182", 24, "FG-PUMP1\tMonoblock Pump 1HP\t90\tNos\t5250", "TR-FOOT\tFoot Valve 40mm\t60\tNos\t345")
        if first["plan"]["possible"] and not any(c["level"] == "stop" for c in first["checks"]):
            incoming.go_ahead(*self.k, first["id"], first["plan"]["key"], user["owner"])
        add(irrigation, "SIS-2291", 18, "SIS-4410\t2 HP pump set, monoblock\t12\tNos\t7100", "TR-GATE25\tBrass Gate Valve 25mm\t50\tNos\t490")
        add(hydro, "IHS/26/077", 30, "FG-PUMP2\tMonoblock Pump 2HP\t125\tNos\t7100", "TR-BALL50\tSS Ball Valve 50mm\t40\tNos\t1190")

    def number_in_date_order(self) -> None:
        """The other modules add invoices with earlier dates. Number them all again in date order, by financial year."""
        db = self.app.db
        new: Dict[str, str] = {}
        last: Dict[str, int] = {}
        for row in db.fetchall("SELECT invoice_no, issue_date FROM fin_ar_invoices WHERE tenant_id = ? ORDER BY issue_date, created_at, invoice_no", (self.tid,)):
            start = int(row["issue_date"][2:4]) - (row["issue_date"][5:7] < "04")
            series = f"{row['invoice_no'].split('-')[0]}-{start:02d}-{start + 1:02d}-"
            last[series] = last.get(series, 0) + 1
            new[row["invoice_no"]] = f"{series}{last[series]:04d}"
        for series, count in last.items():
            db.execute("UPDATE core_number_series SET next_value = ? WHERE tenant_id = ? AND prefix = ?", (count + 1, self.tid, series))
        for table, column in (("fin_ar_invoices", "invoice_no"), ("fin_journals", "description"), ("dms_notifications", "subject"), ("dms_notifications", "body"),
                              ("fleet_trips", "invoice_no"), ("proj_billings", "invoice_no"), ("cmms_jobs", "invoice_no"), ("cmms_contract_bills", "invoice_no")):
            for row in db.fetchall(f"SELECT id, {column} AS words FROM {table} WHERE tenant_id = ?", (self.tid,)):
                words = re.sub(r"\b[A-Z]+-\d\d-\d\d-\d{4}\b", lambda m: new.get(m.group(), m.group()), row["words"])
                if words != row["words"]:
                    # A number still in use can't be taken twice, so invoices first get a mark that is removed below.
                    db.execute(f"UPDATE {table} SET {column} = ? WHERE id = ?", ("*" + words if table == "fin_ar_invoices" else words, row["id"]))
        db.execute("UPDATE fin_ar_invoices SET invoice_no = SUBSTR(invoice_no, 2) WHERE tenant_id = ? AND invoice_no LIKE '*%'", (self.tid,))

    def build_stock(self) -> None:
        if self.free("SA-CASING") < 60 and self.free("RM-SHEET") > 900:
            self.make("SA-CASING", 120, self.rng.choice((0, 0, 1, 2)))
        for sku, motor, low, lot in (("FG-PUMP1", "BO-MOTOR1", 36, 60), ("FG-PUMP2", "BO-MOTOR2", 18, 28)):
            if self.free(sku) < low and min(self.free(motor), self.free("SA-CASING"), self.free("BO-SEAL"), self.free("RM-ROD") / 0.36, self.free("BO-BOLT") / 8) >= lot:
                self.make(sku, lot)

    def goods_back(self) -> None:
        done = [o for o in self.sales.list_sales_orders(*self.k) if o["status"] == "invoiced"][3]
        line = done["lines"][0]
        self.sales.process_rma(*self.k, done["customer_id"], line["item_id"], self.main, 1, reason="Wrong size supplied", order_id=done["id"], actor_id=self.user["stores"])
        grn = self.app.db.fetchone("SELECT g.id, g.vendor_id, l.item_id FROM proc_grns g JOIN proc_grn_lines l ON l.grn_id = g.id JOIN inv_items i ON i.id = l.item_id WHERE i.sku = 'TR-FOOT' ORDER BY g.created_at DESC LIMIT 1")
        self.proc.create_purchase_return(*self.k, grn["vendor_id"], grn["item_id"], self.main, 2, reason="Damaged in transit", grn_id=grn["id"], actor_id=self.user["stores"])
        pump = next(c for c in self.customers if c["id"] == done["customer_id"])
        complaint = self.qms.create_complaint(self.tid, self.cid, {"customer_id": pump["id"], "subject": "Pump hums but does not start", "item_id": self.items["FG-PUMP1"], "qty": 1, "severity": "major"}, self.user["sales"])
        self.qms.resolve_complaint(self.tid, self.cid, complaint["id"], {"findings": "Capacitor loose in the terminal box", "resolution": "repaired", "resolution_note": "Refitted at site the same day"}, self.user["owner"])

    def today(self) -> None:
        """What the owner finds this morning."""
        k, i = self.k, self.items
        t, c = k
        agro, irrigation, builders, _, hydro, _ = self.customers
        for name, firm, value in (("R. Kadam", "Sagvani Resort", 285000), ("S. Iyer", "Ekdara School Trust", 96000), ("M. Thakur", "Phoolmati Nurseries", 142000)):
            lead = self.sales.create_lead(*k, name, firm, source="referral", estimated_value=value)
            if value > 100000:
                self.sales.convert_lead_to_opportunity(*k, lead["id"], stage="proposal" if value > 200000 else "qualification")
        until = (dt.date.today() + dt.timedelta(days=15)).isoformat()
        self.sales.create_quotation(*k, hydro["id"], [{"item_id": i["FG-PUMP2"], "qty": 12, "unit_price": 7100}, {"item_id": i["TR-BALL50"], "qty": 12, "unit_price": 1190}], discount_pct=5, actor_id=self.user["sales"], valid_until=until)
        for cust, sku, qty in ((agro, "FG-PUMP1", 10), (irrigation, "TR-FOOT", 20)):
            qty = min(qty, int(self.free(sku)))
            if qty:
                self.sales.create_sales_order(*k, cust["id"], [{"item_id": i[sku], "qty": qty, "unit_price": self.price[sku]}], warehouse_id=self.main, enforce_credit_limit=False, actor_id=self.user["sales"])
        self.proc.create_po(*k, self.vendors["motor"]["id"], [{"item_id": i["BO-MOTOR1"], "description": "Motor 1HP", "qty": 80, "unit_cost": 2350, "tax_rate": 18}], actor_id=self.user["buyer"])  # waits for the owner
        self.proc.ask_for_items(*k, self.user["stores"], {"department": "Stores", "note": "Running low before the festival orders", "needed_by": until, "items": [{"item_id": i["TR-FOOT"], "qty": 60}, {"item_id": i["TR-BALL50"], "qty": 40}]})
        asked = self.proc.ask_for_items(*k, self.user["stores"], {"department": "Pump assembly", "note": "For the next batch of pumps", "items": [{"item_id": i["BO-MOTOR1"], "qty": 25}]})
        self.proc.decide_requisition(*k, asked["id"], self.user["owner"], "approved")
        work = self.mfg.create_work_order(t, c, {"item_id": i["SA-CASING"], "qty": 20, "due_date": (dt.date.today() + dt.timedelta(days=4)).isoformat()}, self.user["owner"])
        self.mfg.release_work_order(t, c, work["id"], {}, self.user["owner"])
        self.mfg.issue_materials(t, c, work["id"], {}, self.user["stores"])
        first = self.mfg.get_work_order(t, c, work["id"])["job_cards"][0]
        self.mfg.report_job_card(t, c, first["id"], {"minutes": 85, "qty_good": 20, "operator_name": "Suresh", "complete": True}, self.user["owner"])
        for week, qty in enumerate((35, 30, 40, 35, 45, 40)):
            self.mfg.set_forecast(t, c, {"item_id": i["FG-PUMP1"], "week": (dt.date.today() + dt.timedelta(days=7 * week)).isoformat(), "qty": qty}, self.user["owner"])
        self.qms.create_complaint(t, c, {"customer_id": builders["id"], "subject": "Two valves arrived with damaged threads", "item_id": i["TR-GATE25"], "qty": 2, "severity": "major"}, self.user["sales"])


def build(db_path: str, days: int = DAYS, today: Any = None) -> Dict[str, Any]:
    if os.path.exists(db_path):
        raise SystemExit(f"{db_path} already exists. Delete it or choose another path with --db.")
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    clock = Clock()
    today = today or clock.real_date.today()
    if today <= clock.real_date.today():
        clock.limit = clock.now
    try:
        with clock:
            clock.go(today - dt.timedelta(days=days))
            app = ERPApplication(AppConfig.from_env(db_path=db_path))
            demo = Demo(app, clock)
            with app.db.transaction(demo.tid):
                demo.run(today, days)
        fin = app.services["finance"]
        held = sum(i["stock_value"] for i in app.services["inventory"].list_items(*demo.k))
        summary = {"balanced": fin.trial_balance(*demo.k)["balanced"], "stock_account": fin.get_account_balance(*demo.k, "1200")["balance"], "stock_value": round(held, 2), "statements": fin.financial_statements(*demo.k)}
        if "bank_matching" in app.services:
            app.services["bank_matching"].add_account(*demo.k, {"name": "Current account", "bank_name": "Sample Bank", "account_no": "000000001234"}, demo.user["accounts"])
            books_samples(app, *demo.k, demo.user["accounts"], today)
            summary["bank"] = write_statement(app, *demo.k, os.path.splitext(db_path)[0] + "-bank-statement.csv", today)
            summary["gstr2b"] = write_gstr2b(app, *demo.k, os.path.splitext(db_path)[0] + "-gstr-2b.json", today)
        app.db.close()
    except BaseException:
        for end in ("", "-wal", "-shm"):  # only what this run made: the file did not exist before
            if os.path.exists(db_path + end):
                os.remove(db_path + end)
        raise
    return summary


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build the demo company in a new database")
    parser.add_argument("--db", default="./data/demo/demo.db")
    args = parser.parse_args(argv)
    out = build(args.db)
    print(f"Ready: {args.db}\nBooks balance: {out['balanced']}. Stock in the accounts {out['stock_account']}, in the store {out['stock_value']}.")
    if out.get("bank"):
        print(f"To show bank matching, add {out['bank']['path']} under Books & Tax, Bank.")
        print(f"To show the GSTR-2B check, choose {out['gstr2b']['period']} and add {out['gstr2b']['path']} under Books & Tax, GSTR-2B.")
    print("Sign in with " + ", ".join(email for _, email, *_ in PEOPLE) + f"\nPassword for all of them: {PASSWORD}")
    print(f"Start it: python3 erp_cli.py serve --db {args.db} --port 8090 --host 127.0.0.1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
