from __future__ import annotations

import base64
import datetime as dt
import json

from packages.modules.books.bank import read_statement
from packages.modules.books.gst import GstReturns, to_decimal
from packages.modules.documents.india import gstin_check_digit
from tests.test_business_flows import FlowCase

YEAR = ("2026-04-01", "2027-03-31")


def b64(text):
    return base64.b64encode(text.encode()).decode()


def gstin(state):
    first = f"{state}ABCDE1234F1Z"
    return first + gstin_check_digit(first)


class BooksCase(FlowCase):
    def setUp(self) -> None:
        super().setUp()
        s = self.app.services
        self.books, self.gst, self.bank = s["books"], s["gst_returns"], s["bank_matching"]

    def journal(self, on, debit, credit, amount, what="Entry", **kw):
        return self.fin.post_journal_entry(*self.k, [{"account_code": debit, "debit": amount, "credit": 0}, {"account_code": credit, "debit": 0, "credit": amount}], what, entry_date=on, **kw)

    def invoice(self, on, amount, rate=18, customer_gstin="", pos="27", kind="tax_invoice", **line):
        return self.fin.create_ar_invoice(*self.k, self.cust, "Customer", [{"description": "Work", "qty": 1, "unit_price": amount, "tax_rate": rate, "hsn_sac": "9987", **line}], issue_date=on, place_of_supply=pos, company_state="27", customer_gstin=customer_gstin, invoice_type=kind)


class TestLedgerReports(BooksCase):
    def test_reports_agree_with_the_ledger_and_carry_profit_forward(self) -> None:
        self.journal("2026-03-01", "1010", "3000", 100000)
        self.journal("2026-03-20", "6100", "1010", 7000)  # last year's rent
        self.journal("2026-05-02", "1400", "1010", 40000)
        self.journal("2026-05-03", "1010", "1000", 500)  # between two cash accounts: no flow
        inv = self.invoice("2026-05-10", 10000)
        self.fin.record_payment(*self.k, "inbound", "customer", self.cust, 5900, invoice_id=inv["id"], payment_date="2026-06-01")

        tb = self.books.trial_balance(*self.k, *YEAR)
        self.assertTrue(tb["balanced"])
        for row in self.fin.trial_balance(*self.k)["accounts"]:
            mine = next(a for a in tb["accounts"] if a["code"] == row["account_code"])
            self.assertAlmostEqual(mine["closing"], row["debit"] - row["credit"], places=2)

        sheet = self.books.balance_sheet(*self.k, "2026-06-30")
        self.assertTrue(sheet["balanced"])
        self.assertEqual([(r["name"], r["amount"]) for r in sheet["groups"]["capital"]], [("Share Capital / Owner Equity", 100000), ("Loss of earlier years", -7000), ("Profit of this year so far", 10000)])
        self.assertEqual((sheet["assets"], sheet["totals"]["fixed"]), (104800, 40000))
        self.assertEqual(self.books.balance_sheet(*self.k, "2026-03-31")["profit_this_year"], -7000)
        self.assertEqual(self.books.balance_sheet(*self.k, "2026-12-31")["assets"], self.fin.financial_statements(*self.k)["balance_sheet"]["total_assets"])

        flow = self.books.cash_flow(*self.k, *YEAR)
        self.assertTrue(flow["agrees"])
        self.assertEqual((flow["opening"], flow["closing"]), (93000, 58900))
        self.assertEqual((flow["parts"]["operating"]["total"], flow["parts"]["investing"]["total"]), (5900, -40000))

        ledger = self.books.account_ledger(*self.k, "1010", "2026-05-01", "2026-05-31")
        self.assertEqual((ledger["opening"], ledger["closing"], [e["balance"] for e in ledger["entries"]]), (93000, 53500, [53000, 53500]))
        book = self.books.day_book(*self.k, "2026-05-01", "2026-05-31")
        self.assertEqual((len(book["entries"]), book["debit"], book["credit"]), (3, 52300, 52300))

    def test_mixed_entry_is_split_exactly(self) -> None:
        lines = [("6000", 900, 0), ("2200", 0, 100), ("1010", 0, 700), ("1000", 0, 100)]
        self.fin.post_journal_entry(*self.k, [{"account_code": c, "debit": d, "credit": cr} for c, d, cr in lines], "Pay", entry_date="2026-05-01")
        flow = self.books.cash_flow(*self.k, *YEAR)
        self.assertEqual((flow["net"], flow["agrees"]), (-800, True))

    def test_another_company_can_not_be_read(self) -> None:
        j = self.journal("2026-05-01", "1010", "3000", 5)
        with self.assertRaises(KeyError):
            self.books.journal(self.tid, "cmp_other", j["id"])


class TestGstReturns(BooksCase):
    def setUp(self) -> None:
        super().setUp()
        self.app.services["documents"].update_profile(*self.k, {"gstin": gstin("27")}, "t")

    def test_gstr1_puts_each_sale_in_its_table_and_agrees_with_the_ledger(self) -> None:
        self.invoice("2026-05-01", 1000, customer_gstin=gstin("29"), pos="29")
        self.invoice("2026-05-02", 100000, pos="29")  # above one lakh with GST, to a consumer in another state
        self.invoice("2026-05-03", 333.35, pos="29")
        self.invoice("2026-05-04", 111.15, rate=5)
        self.invoice("2026-05-05", 50, rate=0)
        self.invoice("2026-05-06", 200, customer_gstin=gstin("29"), pos="29", kind="credit_note")
        self.fin.create_ar_invoice(*self.k, self.cust, "Customer", [{"description": "a", "qty": 1, "unit_price": p, "tax_rate": r, "hsn_sac": "8483"} for p, r in ((10.55, 5), (33.35, 18), (7.77, 5))], issue_date="2026-05-07", company_state="27", place_of_supply="27")
        self.invoice("2026-05-08", 999, kind="proforma")
        self.invoice("2026-06-01", 777)
        g = self.gst.gstr1(*self.k, "2026-05")
        self.assertTrue(g["agrees"]["ok"], g["agrees"])
        self.assertEqual({k: len(v) for k, v in g["parts"].items()}, {"b2b": 1, "b2cl": 1, "cdnr": 1, "cdnur": 0})
        self.assertEqual(g["nil"], {"INTRAB2C": 50})
        self.assertEqual([(r["place"], r["rate"]) for r in g["b2cs"]], [("27", 5), ("27", 18), ("29", 18)])
        # The tables together, and the HSN summary, both add up to the totals
        for head in ("taxable", "igst", "cgst", "sgst"):
            tables = sum(r[head] for r in g["parts"]["b2b"] + g["parts"]["b2cl"] + g["b2cs"]) - sum(r[head] for r in g["parts"]["cdnr"])
            self.assertAlmostEqual(tables + (50 if head == "taxable" else 0), g["totals"][head], places=2)
            self.assertAlmostEqual(sum(r[head] for part in g["hsn"].values() for r in part), g["totals"][head], places=2)
        self.assertEqual([(d["kind"], d["count"], d["cancelled"]) for d in g["documents"]], [(1, 6, 0), (5, 1, 0)])
        old = self.app.services["reports"].gst(*self.k, "2026-05-01", "2026-05-31")["sales"]
        self.assertEqual((old["taxable"], old["igst"], old["cgst"]), (g["totals"]["taxable"], g["totals"]["igst"], g["totals"]["cgst"]))

        out = json.loads(json.dumps(self.gst.gstr1_file(*self.k, "2026-05")))
        self.assertEqual((out["fp"], out["b2cl"][0]["pos"], out["b2b"][0]["inv"][0]["idt"], out["cdnr"][0]["nt"][0]["ntty"]), ("052026", "29", "01-05-2026", "C"))
        self.assertEqual(out["b2b"][0]["inv"][0]["itms"][0]["itm_det"], {"txval": 1000, "rt": 18, "iamt": 180, "csamt": 0})
        self.assertNotIn("irn", json.dumps(out).lower())

    def test_limit_for_large_sales_follows_the_date(self) -> None:
        for on, large in (("2024-07-31", 0), ("2024-08-01", 1)):
            self.invoice(on, 150000, pos="29")
            self.assertEqual(len(self.gst.gstr1(*self.k, on[:7])["parts"]["b2cl"]), large)

    def test_file_is_refused_until_the_mistakes_are_fixed(self) -> None:
        self.invoice("2026-05-01", 100, hsn_sac="")
        with self.assertRaisesRegex(ValueError, "HSN"):
            self.gst.gstr1_file(*self.k, "2026-05")
        with self.assertRaisesRegex(ValueError, "month"):
            self.gst.gstr1(*self.k, "2026-13")

    def test_gst_on_the_ledger_outside_invoices_is_shown(self) -> None:
        self.invoice("2026-05-01", 100)
        self.journal("2026-05-02", "1000", "2110", 9)
        g = self.gst.gstr1(*self.k, "2026-05")
        self.assertEqual((g["agrees"]["ok"], [e["amount"] for e in g["other_entries"]]), (True, [9]))

    def test_gstr3b_credit_by_supplier_and_ledger(self) -> None:
        near = self.proc.create_vendor(*self.k, "V2", "Near", gstin_tax_id=gstin("27"))["id"]
        far = self.proc.create_vendor(*self.k, "V3", "Far", gstin_tax_id=gstin("29"))["id"]
        for vendor, amount in ((near, 1000), (far, 2000), (self.vendor, 500)):  # the last has no GSTIN
            self.fin.create_ap_bill(*self.k, vendor, "S", [{"qty": 1, "unit_cost": amount, "tax_rate": 18, "account_code": "6400"}], bill_date="2026-05-09")
        self.fin.create_ap_bill(*self.k, far, "S", [{"qty": 1, "unit_cost": 100, "tax_rate": 18, "account_code": "6400"}], bill_date="2026-05-19", bill_type="debit_note")
        self.journal("2026-05-20", "1300", "1010", 45, "Tyres")
        self.invoice("2026-05-21", 10000)
        g = self.gst.gstr3b(*self.k, "2026-05")
        self.assertEqual(g["credit"], {"taxable": 2900, "igst": 342, "cgst": 90, "sgst": 90})
        self.assertEqual(sorted(r["amount"] for r in g["held"]), [45, 90])
        self.assertEqual((g["agrees"]["sales"], g["agrees"]["purchases"]), (True, True))
        self.assertEqual((g["cash"], g["cash_total"]), ({"igst": 0, "cgst": 468, "sgst": 810}, 1278))
        # Everything on the credit account is either claimed or listed as left out
        self.assertEqual(self.balance("1300"), sum(g["credit"][h] for h in ("igst", "cgst", "sgst")) + sum(r["amount"] for r in g["held"]))
        g = self.gst.save_credit(*self.k, "2026-05", {"sgst": 800, "cgst": 0}, "t")
        self.assertEqual((g["cash"]["sgst"], g["brought_saved"]), (10, True))

    def test_credit_is_used_in_the_legal_order(self) -> None:
        d = lambda i, c, s: {"igst": to_decimal(i), "cgst": to_decimal(c), "sgst": to_decimal(s)}
        out = GstReturns.set_off(d(100, 50, 50), d(120, 10, 200))
        self.assertEqual((out["cash"], out["left"]), ({"igst": 0, "cgst": 20, "sgst": 0}, {"igst": 0, "cgst": 0, "sgst": 150}))  # SGST never pays CGST
        self.assertEqual(GstReturns.set_off(d(100, 0, 0), d(0, 30, 40))["cash"]["igst"], 30)
        self.assertEqual(GstReturns.set_off(d(-5, 0, 0), d(0, 0, 0))["cash_total"], 0)


STATEMENT = """HDFC style statement
Account No,50100

Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal Amt.,Deposit Amt.,Closing Balance
02/05/26,UPI-CUSTOMER,000412345678,02/05/26,,"5,900.00","1,05,900.00"
03/05/26,NEFT DR RENT,N123456,03/05/26,"7,000.00",,"98,900.00"
04/05/26,SMS CHARGES,,04/05/26,17.70,,"98,882.30"
05/05/26,NEFT CR CUSTOMER,N777777,05/05/26,,"1,180.00","1,00,062.30"

Opening Balance,Debits
"""


class TestBank(BooksCase):
    def setUp(self) -> None:
        super().setUp()
        self.acc = self.bank.add_account(*self.k, {"name": "HDFC", "account_no": "50100 1234"}, "t")["id"]

    def load(self, text, acc=None):
        return self.bank.import_statement(*self.k, acc or self.acc, "s.csv", b64(text), "t")

    def test_statement_is_matched_recorded_and_explained(self) -> None:
        self.journal("2026-04-01", "1010", "3000", 100000)
        self.journal("2026-05-01", "1010", "4200", 5900, "Received UPI 412345678")
        self.journal("2026-05-02", "1010", "4200", 5900, "Received by cheque 991")  # same amount: only the reference can tell
        self.journal("2026-05-03", "6100", "1010", 7000, "Rent")
        inv = self.invoice("2026-05-01", 1000)
        out = self.load(STATEMENT)
        self.assertEqual((out["added"], out["matched"], out["gaps"]), (4, 2, 0))
        self.assertEqual(self.load(STATEMENT)["added"], 0)
        r = self.bank.reconciliation(*self.k, self.acc, "2026-05-31")
        self.assertEqual((r["book"], r["bank"], r["opening_gap"], r["agrees"]), (104800, 100062.3, 0, True))
        self.assertEqual(([e["amount"] for e in r["not_at_bank"]], [e["amount"] for e in r["not_in_books"]]), ([5900], [-17.7, 1180]))

        fee, receipt = r["not_in_books"]
        with self.assertRaisesRegex(ValueError, "kept from invoices"):
            self.bank.record(*self.k, fee["id"], {"account_code": "1100"}, "t")
        self.bank.record(*self.k, fee["id"], {"account_code": "6400"}, "t")
        self.bank.record(*self.k, receipt["id"], {"against": inv["id"]}, "t")
        self.assertEqual(self.fin.get_ar_invoice(self.tid, inv["id"])["balance_due"], 0)
        r = self.bank.reconciliation(*self.k, self.acc, "2026-05-31")
        self.assertEqual((r["not_in_books"], r["agrees"], r["book"] - 5900), ([], True, r["bank"]))

        line = r["matched"][0]
        self.bank.unmatch(*self.k, line["id"], "t")
        with self.assertRaisesRegex(ValueError, "same amount"):
            self.bank.match(*self.k, line["id"], self.bank._book_lines(*self.k, "1010")[0]["id"], "t")
        self.bank.match(*self.k, line["id"], self.bank.choices(*self.k, line["id"])[0]["id"], "t")
        with self.assertRaisesRegex(ValueError, "matched already"):
            self.bank.record(*self.k, line["id"], {"account_code": "6400"}, "t")

    def test_two_that_look_alike_are_left_to_the_user(self) -> None:
        for _ in range(2):
            self.journal("2026-05-03", "6100", "1010", 7000, "Rent")
        self.assertEqual(self.load("Date,Description,Amount\n2026-05-03,Rent,-7000\n")["matched"], 0)

    def test_opening_difference_is_named(self) -> None:
        self.journal("2026-04-01", "1010", "3000", 90000)
        self.load(STATEMENT)
        r = self.bank.reconciliation(*self.k, self.acc, "2026-05-31")
        self.assertEqual((r["opening_gap"], r["expected"], r["agrees"]), (10000, 100062.3, True))
        self.assertEqual(self.bank.reconciliation(*self.k, self.acc, "2026-04-30")["started"], "")

    def test_statement_layouts(self) -> None:
        rows = read_statement("a.csv", b64("Txn Date;Description;Ref No;Debit;Credit;Balance\n4 May 2026;B;1;10.00;;90 Cr\n3 May 2026;A;2; ;100;100 Cr\n"))
        self.assertEqual([(r["date"], float(r["amount"])) for r in rows], [("2026-05-03", 100), ("2026-05-04", -10)])
        rows = read_statement("a.csv", b64("Date,Details,Amount,Dr/Cr,Balance\n01-05-2026,A,50,DR,50\n01-05-2026,B,20,CR,70\n"))
        self.assertEqual([float(r["amount"]) for r in rows], [-50, 20])
        with self.assertRaisesRegex(ValueError, "heading"):
            read_statement("a.csv", b64("hello\nworld\n"))

    def test_second_bank_has_its_own_ledger_and_cash_stays_cash(self) -> None:
        other = self.bank.add_account(*self.k, {"name": "SBI", "account_no": "99"}, "t")
        self.assertEqual(other["gl_account_code"], "1011")
        self.assertEqual((self.fin.money_account(*self.k, "cash"), self.fin.money_account(*self.k, "upi"), self.fin.money_account(*self.k, "upi", "1011")), ("1000", "1010", "1011"))
        with self.assertRaisesRegex(ValueError, "cash or bank"):
            self.fin.money_account(*self.k, "upi", "4000")
        self.journal("2026-05-01", "1011", "1010", 100)
        self.assertEqual(self.books.cash_flow(*self.k, *YEAR)["net"], 0)


del BooksCase, FlowCase  # not to be collected here
