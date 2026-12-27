from __future__ import annotations

import base64
import datetime as dt
import io
import json
import zipfile
from decimal import Decimal
from unittest.mock import patch

from packages.modules.books.assets import charged_by
from packages.modules.books.gstr2b import loose, match, read_2b
from packages.modules.books.regular import due_dates
from packages.modules.books.small import pay_by
from packages.modules.documents.india import gstin_check_digit
from tests.books_base import BooksCase, b64, gstin


def workbook(sheets):
    """A small Excel file with named sheets."""
    cells = lambda row, n: "".join(f'<c r="{chr(65 + i)}{n}" t="inlineStr"><is><t>{v}</t></is></c>' for i, v in enumerate(row) if v != "")
    main, rel = "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>' + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, n in enumerate(sheets, 1)) + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>" + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1)) + "</Relationships>")
        for i, rows in enumerate(sheets.values(), 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", f'<worksheet xmlns="{main}"><sheetData>' + "".join(f'<row r="{n}">{cells(r, n)}</row>' for n, r in enumerate(rows, 1)) + "</sheetData></worksheet>")
    return base64.b64encode(out.getvalue()).decode()


NEAR, FAR = gstin("27"), "29ABCFE1234F1Z" + gstin_check_digit("29ABCFE1234F1Z")


def inv(no, on, taxable, igst=0, cgst=0, sgst=0, **kw):
    return {"inum": no, "dt": on, "val": 0, "typ": "R", "pos": "27", "rev": "N", "itcavl": "Y", "rsn": "", "items": [{"num": 1, "rt": 18, "txval": taxable, "igst": igst, "cgst": cgst, "sgst": sgst, "cess": 0}], **kw}


def file_2b(period="052026", own="", notes=(), **suppliers):
    names = {"near": NEAR, "far": FAR}
    return b64(json.dumps({"chksum": "x", "data": {"gstin": own, "rtnprd": period, "docdata": {
        "b2b": [{"ctin": names[k], "trdnm": k, "supprd": period, "inv": v} for k, v in suppliers.items()],
        "cdnr": [{"ctin": FAR, "trdnm": "far", "nt": list(notes)}] if notes else [], "impg": [{"boe": [{"boenum": 1}, {"boenum": 2}]}]}}}))


class TestGstr2b(BooksCase):
    def setUp(self) -> None:
        super().setUp()
        self.app.services["documents"].update_profile(*self.k, {"gstin": gstin("27")}, "t")
        self.g2b = self.app.services["gstr2b"]
        self.near = self.proc.create_vendor(*self.k, "N", "Near", gstin_tax_id=NEAR)["id"]
        self.far = self.proc.create_vendor(*self.k, "F", "Far", gstin_tax_id=FAR)["id"]

    def bill(self, vendor, no, on, amount, kind="bill"):
        return self.fin.create_ap_bill(*self.k, vendor, "S", [{"qty": 1, "unit_cost": amount, "tax_rate": 18, "account_code": "6400"}], bill_date=on, vendor_invoice_no=no, bill_type=kind)

    def test_every_invoice_gets_its_place_and_the_sums_add_up(self) -> None:
        self.bill(self.near, "INV/26-27/007", "2026-05-02", 1000)  # written in another way in 2B
        self.bill(self.near, "8", "2026-05-03", 2000)  # 2B says 2,100
        self.bill(self.far, "typo", "2026-05-04", 500)  # another number in 2B
        self.bill(self.near, "11", "2026-05-05", 700)  # not in 2B
        self.bill(self.far, "C1", "2026-05-06", 100, "debit_note")
        self.bill(self.near, "3", "2026-04-20", 300)  # last month's bill, reported late
        self.fin.create_ap_bill(*self.k, self.vendor, "S", [{"qty": 1, "unit_cost": 50, "tax_rate": 18}], bill_date="2026-05-07")  # no GSTIN
        out = self.g2b.add_file(*self.k, "2026-05", "2b.json", file_2b(
            own=gstin("27"), near=[inv("inv-2627-7", "02-05-2026", 1000, cgst=90, sgst=90), inv("8", "03-05-2026", 2100, cgst=189, sgst=189), inv("3", "20-04-2026", 300.4, cgst=27.04, sgst=27.04), inv("R9", "09-05-2026", 400, cgst=10, sgst=10, rev="Y")],
            far=[inv("F-77", "04-05-2026", 500, igst=90), inv("F-99", "08-05-2026", 1000, igst=180, itcavl="N", rsn="P")],
            notes=[{"ntnum": "C-1", "typ": "C", "dt": "06-05-2026", "items": [{"txval": 100, "igst": 18}]}]), "t")
        self.assertEqual({r["doc"]["no"]: r["how"] for r in out["rows"]}, {"inv-2627-7": "same", "8": "amount", "3": "same", "F-77": "number", "F-99": "missing", "C-1": "same"})
        self.assertEqual([r["difference"] for r in out["rows"] if r["how"] == "amount"], [18])
        self.assertEqual([b["their_no"] for b in out["waiting"]], ["11"])
        self.assertEqual((out["credit"], out["blocked"], out["file"]["not_read"]), ({"igst": 72, "cgst": 306.04, "sgst": 306.04}, 180, "IMPG (2)"))
        # The file adds up to itself, and the month's bills to the credit in GSTR-3B, which agrees with the ledger
        self.assertAlmostEqual(out["credit_total"] + out["blocked"], out["in_books"] + out["missing"], places=2)
        three = self.gst.gstr3b(*self.k, "2026-05")
        self.assertTrue(three["agrees"]["purchases"])
        self.assertEqual((out["month_bills"], out["month_found"], out["month_waiting"]), (sum(three["credit"][h] for h in ("igst", "cgst", "sgst")), 612, 126))
        # The next month brings the missing one, and the same file twice changes nothing
        self.g2b.add_file(*self.k, "2026-06", "2b.json", file_2b("062026", near=[inv("11", "05-05-2026", 700, cgst=63, sgst=63)]), "t")
        self.assertEqual(self.g2b.compare(*self.k, "2026-05")["waiting"], [])
        self.g2b.add_file(*self.k, "2026-06", "2b.json", file_2b("062026", near=[inv("11", "05-05-2026", 700, cgst=63, sgst=63)]), "t")
        self.assertEqual(len(self.g2b.compare(*self.k, "2026-06")["rows"]), 1)

    def test_excel_with_two_heading_rows_and_a_row_for_each_rate(self) -> None:
        head = ["GSTIN of supplier", "Trade/Legal name", "Invoice Details", "", "", "", "Place of supply", "Supply Attract Reverse Charge", "Taxable Value (₹)", "Tax Amount", "", "", "", "ITC Availability", "Reason"]
        under = ["", "", "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", "", "", "", "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)", "", ""]
        row = lambda no, value, tax: [NEAR, "Near", no, "Regular", "02/05/2026", "1,234.00", "Maharashtra", "No", value, "0", tax, tax, "0", "Yes", ""]
        sheets = {"Read me": [["Financial Year", "2026-27"], ["Tax Period", "May"], ["GSTIN", gstin("27")]], "ITC Available": [["S.no.", "Heading"]], "B2B": [["Goods and Services Tax"], [], head, under, row("A1", "1,000.00", "90"), row("A1", "200", "5")], "B2BA": [head, under, row("Z", "1", "1")]}
        got = read_2b("a.xlsx", workbook(sheets))
        self.assertEqual((got["period"], got["gstin"], got["not_read"], len(got["docs"])), ("2026-05", gstin("27"), {"B2BA": 1}, 1))
        d = got["docs"][0]
        self.assertEqual((d["date"], d["taxable"], d["cgst"], d["kind"], d["available"]), ("2026-05-02", 1200, 95, "invoice", True))
        with self.assertRaisesRegex(ValueError, "May 2026"):
            self.g2b.add_file(*self.k, "2026-06", "a.xlsx", workbook(sheets), "t")

    def test_wrong_files_are_refused(self) -> None:
        for content, words in ((file_2b(own=FAR), "yours is"), (b64("{}"), "not a GSTR-2B"), (b64("hello"), "Choose the GSTR-2B"), (workbook({"Other": [["a"]]}), "B2B sheet")):
            with self.assertRaisesRegex(ValueError, words):
                self.g2b.add_file(*self.k, "2026-05", "f", content, "t")
        self.assertIsNone(self.g2b.compare(*self.k, "2026-05")["file"])

    def test_two_that_could_be_the_same_are_left_alone(self) -> None:
        doc = lambda no, on="2026-05-01", amount=100, g=NEAR: {"gstin": g, "kind": "invoice", "no": no, "their_no": no, "date": on, "taxable": Decimal(amount), "igst": Decimal(0), "cgst": Decimal(9), "sgst": Decimal(9)}
        self.assertEqual(match([doc("A")], [doc("B"), doc("C")]), [])  # only the amounts agree, with two bills
        self.assertEqual(match([doc("A"), doc("B")], [doc("B"), doc("X")]), [(1, 0, "same"), (0, 1, "number")])
        self.assertEqual(match([doc("1", "2026-03-31")], [doc("1", "2026-04-01", 500)]), [])  # numbers start again each year
        self.assertEqual(match([doc("1", g="29" + NEAR[2:])], [doc("1")]), [(0, 0, "gstin")])
        self.assertEqual([loose(x) for x in ("INV/26-27/007", "inv-2627-7", "0012", "")], ["INV26277", "INV26277", "12", ""])


class TestReverseCharge(BooksCase):
    def bill(self, amount, rate, on="2026-05-10", state="", tax=0, **kw):
        vendor = self.proc.create_vendor(*self.k, f"T{amount}{state}", "Transport", state_code=state)["id"]
        return self.app.services["tds"].save_bill(*self.k, {"vendor_id": vendor, "vendor_invoice_no": "1", "bill_date": on, "reverse_rate": rate, "lines": [{"description": "Freight", "qty": 1, "unit_cost": amount, "tax_rate": tax, "account_code": "6400"}], **kw}, "t")

    def test_paid_in_cash_and_claimed_as_credit(self) -> None:
        self.assertEqual(float(self.bill(10000, 5)["grand_total"]), 10000)  # the supplier gets no GST
        self.bill(333.33, 18, state="29")
        self.bill(100.10, 5)  # 2.5% is 2.5025 each
        self.invoice("2026-05-21", 1000)
        g = self.gst.gstr3b(*self.k, "2026-05")
        self.assertEqual({h: g["reverse"][h] for h in ("igst", "cgst", "sgst")}, {"igst": 60, "cgst": 252.5, "sgst": 252.5})
        # Sales owe 90 + 90, all covered by the new credit; the 565 itself is still paid in cash
        self.assertEqual((g["cash"], g["cash_total"], g["left_total"]), ({"igst": 0, "cgst": 0, "sgst": 0}, 565, 385))
        self.assertEqual((g["agrees"]["reverse"], g["agrees"]["purchases"], self.balance("2140"), self.balance("1300")), (True, True, 565, 565))
        self.journal("2026-06-18", "2140", "1010", 565, ref_type="tax_payment")
        self.assertEqual((self.balance("2140"), self.gst.gstr3b(*self.k, "2026-06")["agrees"]["reverse"]), (0, True))
        self.journal("2026-05-30", "6400", "2140", 7)  # by hand, without a bill
        self.assertFalse(self.gst.gstr3b(*self.k, "2026-05")["agrees"]["reverse"])

    def test_a_refused_bill_leaves_nothing(self) -> None:
        for amount, rate, tax, words in ((100, 5, 18, "charged GST"), (101, 41, 0, "up to 40"), (102, -1, 0, "above 0")):
            with self.assertRaisesRegex(ValueError, words):
                self.bill(amount, rate, tax=tax)
        self.assertEqual((self.fin.list_ap_bills(*self.k), self.balance("1300"), self.balance("2000")), ([], 0, 0))


class TestAssets(BooksCase):
    def setUp(self) -> None:
        super().setUp()
        self.assets = self.app.services["assets"]

    def add(self, **kw):
        return self.assets.add(*self.k, {"name": "Lathe", "kind": "Machinery", "bought": "2025-10-01", "cost": 110000, "salvage": 10000, "life": 10, "paid_from": "1010", **kw}, "t")["id"]

    def test_even_charge_by_days(self) -> None:
        # 1 lakh over the 3,652 days from 1 October 2025 to 30 September 2035
        a = {"bought": "2025-10-01", "starts_on": "2025-10-01", "opening": Decimal(0), "cost": Decimal(110000), "salvage": Decimal(10000), "life": 10, "method": "SLM", "rate": Decimal(0)}
        expect = {"2025-09-30": "0", "2025-10-01": "27.38", "2026-03-31": "4983.57", "2027-03-31": "14978.09", "2035-09-29": "99972.62", "2035-09-30": "100000", "2099-01-01": "100000"}
        self.assertEqual({d: charged_by(a, d) for d in expect}, {d: Decimal(v) for d, v in expect.items()})

    def test_reducing_charge_by_days(self) -> None:
        # 182 of 365 days at 20% on 1,00,000, then a whole year on what is left, and never below the value at the end
        a = {"bought": "2025-10-01", "starts_on": "2025-10-01", "opening": Decimal(0), "cost": Decimal(100000), "salvage": Decimal(60000), "life": 1, "method": "WDV", "rate": Decimal(20)}
        expect = {"2026-03-31": "9972.60", "2027-03-31": "27978.08", "2028-03-31": "40000"}
        self.assertEqual({d: charged_by(a, d) for d in expect}, {d: Decimal(v) for d, v in expect.items()})

    def test_never_charged_twice_and_each_year_gets_its_own(self) -> None:
        self.add()
        out = self.assets.depreciate(*self.k, "2026-06-30", "t")
        self.assertEqual((out["total"], out["assets"]), (7475.36, 1))  # 273 days
        self.assertEqual([(e["period_date"], e["amount"]) for e in self.app.services["db"].fetchall("SELECT * FROM fin_depreciation_entries ORDER BY period_date")], [("2026-03-31", "4983.57"), ("2026-06-30", "2491.79")])
        for on in ("2026-06-30", "2026-04-30"):
            self.assertEqual(self.assets.depreciate(*self.k, on, "t")["total"], 0)
        self.assertEqual(self.assets.depreciate(*self.k, "2026-07-31", "t")["total"], 848.85)  # 304 days are 8,324.21
        r = self.assets.register(*self.k, "2026-07-31")
        self.assertEqual((r["agrees"], r["schedule"]["agrees"], r["value"], r["schedule"]["rows"][0]["charged_start"], r["schedule"]["rows"][0]["charge"]), (True, True, 101675.79, 4983.57, 3340.64))
        self.assertTrue(self.books.balance_sheet(*self.k, "2026-07-31")["balanced"])

    def test_sale_with_gain_loss_and_invoice(self) -> None:
        one, two, three = self.add(), self.add(), self.add()
        # On 30 June 2026 the value left is 1,10,000 less 7,475.36
        self.assertEqual(self.assets.dispose(*self.k, one, {"on": "2026-06-30", "price": 105000}, "t"), {"code": "FA-001", "value": 102524.64, "gain": 2475.36})
        self.assertEqual(self.assets.dispose(*self.k, two, {"on": "2026-06-30"}, "t")["gain"], -102524.64)
        self.invoice("2026-06-30", 102524.64)
        self.assets.dispose(*self.k, three, {"on": "2026-06-30", "price": 102524.64, "into": "invoice"}, "t")
        self.assertEqual([self.balance(c) for c in ("1400", "1410", "4200", "6210", "4000")], [0, 0, 2475.36, 102524.64, 0])
        with self.assertRaisesRegex(ValueError, "left the books"):
            self.assets.dispose(*self.k, one, {"on": "2026-06-30"}, "t")
        s = self.assets.schedule(*self.k, "2026-06-30")
        self.assertEqual((s["agrees"], s["total"]["sold"], s["total"]["cost_end"], s["total"]["charged_sold"]), (True, 330000, 0, 22426.08))
        self.assertEqual(self.assets.schedule(*self.k, "2026-06-29")["total"]["cost_end"], 330000)

    def test_from_earlier_books_and_refusals(self) -> None:
        self.app.services["closing"].save_opening(*self.k, {"date": "2026-03-31", "lines": [{"account_code": "1400", "debit": 110000}, {"account_code": "1410", "credit": 5000}]}, "t")
        asset = self.add(paid_from="", opening=5000, opening_on="2026-03-31")
        r = self.assets.register(*self.k, "2027-03-31")
        # 95,000 is left for the 3,470 days up to 30 September 2035
        self.assertEqual((r["agrees"], r["assets"][0]["to_post"], r["schedule"]["total"]["cost_start"]), (True, 9992.80, 110000))
        self.assets.depreciate(*self.k, "2026-12-01", "t")
        with self.assertRaisesRegex(ValueError, "beyond that day"):
            self.assets.dispose(*self.k, asset, {"on": "2026-11-30"}, "t")
        for bad, words in (({"cost": 0}, "cost"), ({"salvage": 110000}, "lower"), ({"life": 0}, "years"), ({"method": "WDV"}, "rate"), ({"opening": 5}, "day up to"), ({"opening_on": "2026-03-31"}, "paid for already"), ({"bought": "2099-01-01"}, "still to come"), ({"code": "FA-001"}, "in the list")):
            with self.assertRaisesRegex(ValueError, words):
                self.add(**bad)
        self.app.services["closing"].lock(*self.k, {"until": "2026-04-30"}, "t")
        self.add(paid_from="")  # not charged for the locked year
        with self.assertRaisesRegex(ValueError, "locked"):
            self.assets.depreciate(*self.k, "2026-12-01", "t")


class TestRegularAndBudgets(BooksCase):
    def setUp(self) -> None:
        super().setUp()
        self.regular, self.budgets = self.app.services["regular"], self.app.services["budgets"]

    def test_due_dates_keep_their_day(self) -> None:
        self.assertEqual(due_dates("2027-12-31", 1, "2028-04-30"), ["2027-12-31", "2028-01-31", "2028-02-29", "2028-03-31", "2028-04-30"])
        self.assertEqual(due_dates("2026-11-30", 3, "2027-08-29"), ["2026-11-30", "2027-02-28", "2027-05-30"])
        self.assertEqual(due_dates("2028-02-29", 12, "2030-01-01"), ["2028-02-29", "2029-02-28"])
        self.assertEqual(due_dates("2026-05-02", 1, "2026-05-01"), [])

    def test_each_due_date_is_used_once(self) -> None:
        first = (dt.date.today().replace(day=1) - dt.timedelta(days=62)).replace(day=1).isoformat()  # due three or four times by now
        got = self.regular.add(*self.k, {"name": "Rent", "debit_code": "6100", "credit_code": "1010", "amount": 1000, "every": 1, "first_on": first}, "t")
        count, rid = len(got["due"]), got["entries"][0]["id"]
        self.assertIn(count, (3, 4))
        self.assertGreater(got["entries"][0]["next"], dt.date.today().isoformat())
        self.regular.enter(*self.k, rid, {"on": first, "amount": 1200}, "t")
        with self.assertRaisesRegex(ValueError, "done already"):
            self.regular.enter(*self.k, rid, {"on": first}, "t")
        with self.assertRaisesRegex(ValueError, "not due"):
            self.regular.enter(*self.k, rid, {"on": got["entries"][0]["next"]}, "t")
        self.regular.enter(*self.k, rid, {"on": got["due"][1]["on"], "skip": True}, "t")
        self.assertEqual([self.regular.enter_all(*self.k, "t")["entered"] for _ in range(2)], [count - 2, 0])
        self.assertEqual(self.balance("6100"), 1200 + 1000 * (count - 2))
        self.assertEqual(self.regular.stop(*self.k, rid, "t")["entries"], [])
        for bad in ({"credit_code": "2000"}, {"credit_code": "6100"}, {"amount": 0}, {"every": 2}, {"ends_on": "2000-01-01"}, {"name": ""}, {"first_on": "2001-01-01"}, {"cost_center_id": "x"}):
            with self.assertRaises(ValueError):
                self.regular.add(*self.k, {"name": "Rent", "debit_code": "6100", "credit_code": "1010", "amount": 1000, "every": 1, "first_on": first, **bad}, "t")

    def test_all_due_or_none(self) -> None:
        self.regular.add(*self.k, {"name": "Rent", "debit_code": "6100", "credit_code": "1010", "amount": 10, "every": 12, "first_on": "2024-01-31"}, "t")
        self.app.services["closing"].lock(*self.k, {"until": "2025-06-30"}, "t")
        with self.assertRaisesRegex(ValueError, "locked"):
            self.regular.enter_all(*self.k, "t")
        self.assertEqual(self.balance("6100"), 0)

    def test_budget_against_the_ledger_and_centres_add_up(self) -> None:
        pune = self.budgets.add_centre(*self.k, {"name": "Pune"}, "t")["id"]
        # The year 2024-25 is over, so its plan is the whole budget
        self.app.services["closing"].add_expense(*self.k, {"account_code": "6300", "amount": 700, "note": "Fuel", "date": "2024-06-01", "cost_center_id": pune}, "t")
        self.app.services["closing"].add_expense(*self.k, {"account_code": "6300", "amount": 500, "note": "Fuel", "date": "2025-03-31"}, "t")
        self.app.services["closing"].add_expense(*self.k, {"account_code": "6300", "amount": 999, "note": "Fuel", "date": "2025-04-01"}, "t")
        self.app.services["tds"].save_bill(*self.k, {"vendor_id": self.vendor, "bill_date": "2024-07-01", "cost_center_id": pune, "lines": [{"qty": 1, "unit_cost": 100, "tax_rate": 18, "account_code": "6400"}]}, "t")
        self.invoice("2024-08-01", 2000)
        for code, centre, amount in (("6300", "", 1500), ("6300", pune, 600), ("4000", "", 4000), ("6400", "", 5), ("6400", "", 0)):
            out = self.budgets.save(*self.k, {"year": "2024", "account_code": code, "cost_center_id": centre, "amount": amount}, "t")
        self.assertEqual([(r["code"], r["centre"], r["plan"], r["actual"], r["state"]) for r in out["rows"]], [("4000", "", 4000, 2000, "behind"), ("6300", "", 1500, 1200, "good"), ("6300", "Pune", 600, 700, "over")])
        got = self.budgets.by_centre(*self.k, "2024-04-01", "2025-03-31")
        self.assertEqual([(r["name"], r["income"], r["costs"]) for r in got["rows"]], [("Pune", 0, 800), ("No cost centre", 2000, 500)])
        self.assertEqual(got["result"], self.books.balance_sheet(*self.k, "2025-03-31")["profit_this_year"])

    def test_plan_is_the_share_of_days(self) -> None:
        self.budgets.save(*self.k, {"year": "2026", "account_code": "6100", "amount": 36500}, "t")
        with patch("packages.modules.books.budgets.today_iso", return_value="2026-04-10"):
            self.assertEqual(self.budgets.compare(*self.k, "2026")["rows"][0]["plan"], 1000)
        with self.assertRaisesRegex(ValueError, "income or cost"):
            self.budgets.save(*self.k, {"year": "2026", "account_code": "1010", "amount": 1}, "t")


class TestSmallSuppliers(BooksCase):
    def test_last_day_to_pay(self) -> None:
        self.assertEqual([pay_by("2026-12-01", d) for d in (0, 30, 45, 60)], ["2026-12-16", "2026-12-31", "2027-01-15", "2027-01-15"])

    def test_only_unpaid_bills_of_micro_and_small_suppliers(self) -> None:
        small = self.app.services["small_suppliers"]
        medium = self.proc.create_vendor(*self.k, "M", "Medium", msme_reg_no="UDYAM-1")["id"]
        ago = lambda n: (dt.date.today() - dt.timedelta(days=n)).isoformat()
        bill = lambda vendor, on, kind="bill": self.fin.create_ap_bill(*self.k, vendor, "S", [{"qty": 1, "unit_cost": 100, "tax_rate": 18}], bill_date=on, bill_type=kind)
        late, soon, paid = bill(self.vendor, ago(16)), bill(self.vendor, ago(15)), bill(self.vendor, ago(20))
        bill(medium, ago(90))
        bill(self.vendor, ago(30), "debit_note")
        self.fin.record_payment(*self.k, "outbound", "vendor", self.vendor, 118, bill_id=paid["id"])
        self.fin.record_payment(*self.k, "outbound", "vendor", self.vendor, 18, bill_id=late["id"])
        first = small.list(*self.k)
        self.assertEqual((first["bills"], [s["name"] for s in first["suppliers"] if s["ask"]]), ([], ["Medium"]))
        small.save(*self.k, medium, {"kind": "other"}, "t")
        got = small.save(*self.k, self.vendor, {"kind": "micro"}, "t")
        self.assertEqual([(b["no"], b["days"], b["state"], b["left"]) for b in got["bills"]], [(late["bill_no"], -1, "late", 100), (soon["bill_no"], 0, "soon", 118)])
        self.assertEqual([(b["days"], b["state"]) for b in small.save(*self.k, self.vendor, {"kind": "small", "agreed_days": 45}, "t")["bills"]], [(29, "open"), (30, "open")])
        with self.assertRaises(ValueError):
            small.save(*self.k, self.vendor, {"kind": "big"}, "t")
        with self.assertRaises(KeyError):
            small.save(self.tid, "cmp_other", self.vendor, {"kind": "micro"}, "t")

    def test_days_are_counted_from_the_goods_receipt(self) -> None:
        _, grn = self.buy(10, 100)
        self.proc.create_3way_matched_bill(*self.k, grn["id"], "A-1")
        got = self.app.services["small_suppliers"].save(*self.k, self.vendor, {"kind": "micro"}, "t")
        self.assertEqual(got["bills"][0]["delivered"], self.app.services["db"].fetchone("SELECT receipt_date FROM proc_grns WHERE id = ?", (grn["id"],))["receipt_date"][:10])


del BooksCase  # not to be collected here
