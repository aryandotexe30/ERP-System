from __future__ import annotations

import base64
import io
import unittest
import zipfile

from packages.modules.reports.importer import day, read_rows
from tests.test_business_flows import FlowCase

SPAN = ("2026-01-01", "2027-12-31")


def b64(text):
    return base64.b64encode(text.encode() if isinstance(text, str) else text).decode()


class TestReports(FlowCase):
    def setUp(self) -> None:
        super().setUp()
        self.rep = self.app.services["reports"]
        self.load = self.app.services["importer"]

    def test_gst_statement_and_profit_agree_with_the_books(self) -> None:
        _, grn = self.buy(20, 100)
        bill = self.proc.create_3way_matched_bill(*self.k, grn["id"], "A-1")
        order = self.order(10)
        sold = self.sales.deliver_and_invoice(*self.k, order["id"], self.wh)["invoice"]
        self.sales.process_rma(*self.k, self.cust, self.item, self.wh, 2, order_id=order["id"])
        self.sales.sync_pos_batch(*self.k, self.wh, [self.bill("p1", 1)])
        self.fin.record_payment(*self.k, "inbound", "customer", self.cust, 500, invoice_id=sold["id"])

        gst, books = self.rep.gst(*self.k, *SPAN), self.fin.get_gst_summary(*self.k)
        self.assertEqual((gst["sales"]["tax"], gst["net"]), (books["gstr1_outward_supplies"]["total_output_tax"], books["gstr3b_net_payable"]))
        self.assertEqual((gst["sales"]["igst"], gst["sales"]["cgst"]), (80, 5))  # 10 - 2 to another state, 1 over the counter
        self.assertEqual([(h["hsn"], h["qty"], h["taxable"]) for h in gst["hsn"]], [("8483", 9, 1800)])
        self.assertEqual((len(gst["registered"]), len(gst["consumers"]), len(gst["credit_notes"])), (0, 2, 1))

        st = self.rep.statement(*self.k, "customer", self.cust, *SPAN)
        self.assertEqual([(e["what"][:8], e["balance"]) for e in st["entries"]], [("Invoice", 2100), ("Credit n", 1680), ("Received", 1180)])
        later = self.rep.statement(*self.k, "customer", self.cust, "2027-12-01", "2027-12-31")
        self.assertEqual((later["opening"], later["closing"], later["entries"]), (1180, 1180, []))
        self.assertEqual(self.rep.balances(*self.k, "vendor")[0]["balance"], float(bill["grand_total"]))

        profit, pl = self.rep.profit(*self.k, *SPAN), self.fin.financial_statements(*self.k)["profit_and_loss"]
        self.assertEqual((profit["revenue"], profit["net"]), (pl["revenue"], pl["net_profit"]))
        self.assertEqual([(i["qty"], i["sales"], i["cost"], i["margin"]) for i in profit["items"]], [(9, 1800, 900, 50)])
        self.assertEqual(sum(r["total"] for r in self.rep.sales_register(*self.k, *SPAN)), 1890)
        with self.assertRaisesRegex(ValueError, "before the first"):
            self.rep.gst(*self.k, "2026-02-01", "2026-01-01")

    def test_every_paisa_of_gst_is_the_same_everywhere(self) -> None:
        for n in range(12):
            lines = [{"description": f"Part {i}", "hsn_sac": f"84{i}0", "qty": n + 1.5, "unit_price": 33.37 + 7.01 * i + n, "discount_amount": 0.33 * n, "tax_rate": rate} for i, rate in enumerate((5, 18, 12, 18))]
            inv = self.fin.create_ar_invoice(*self.k, self.cust, "Customer", lines, company_state="27", place_of_supply="29" if n % 4 == 0 else "27")
            paper = self.app.services["documents"].build(*self.k, "invoice", inv["id"])
            self.assertEqual(paper["totals"]["grand"], float(inv["grand_total"]))
            for tax in ("cgst", "sgst", "igst"):
                self.assertEqual(round(sum(r[tax] for r in paper["tax_summary"]), 2), float(inv[f"{tax}_total"]))
        gst = self.rep.gst(*self.k, *SPAN)
        for tax, account in (("cgst", "2110"), ("sgst", "2120"), ("igst", "2130")):
            for part in ("hsn", "consumers"):
                self.assertEqual(round(sum(r[tax] for r in gst[part]), 2), gst["sales"][tax])
            self.assertEqual(abs(self.balance(account)), gst["sales"][tax])
        self.fin.post_journal_entry(*self.k, [{"account_code": "1300", "debit": 90}, {"account_code": "1000", "credit": 90}], "Tyres", ref_type="fleet_expense")
        self.assertEqual(self.rep.gst(*self.k, *SPAN)["purchases"], {"taxable": 0, "credit": 0, "unbilled": 90})

    def test_bringing_in_a_business(self) -> None:
        def load(kind, text, **kw):
            return self.load.save(*self.k, kind, "f.csv", b64(text), **kw)

        load("items", "Item list of an example company\n\nItem code,Name,Unit,GST %,Rate,Cost,Stock in hand,Colour\nb1,Bolt,PCS,18%,\"1,200.50\",800,10,Red\nB2,Nut,PCS,5,3,2,,\n", warehouse_id=self.wh)
        bolt = next(i for i in self.inv.list_items(*self.k) if i["sku"] == "B1")
        self.assertEqual((bolt["selling_price"], bolt["on_hand"], bolt["stock_value"]), ("1200.50", 10, 8000))
        load("customers", "Party Name;GST No;Phone\nRao & Sons;27AAPFU0939F1ZV;98\nKiran Stores;;\n")
        rao = next(c for c in self.sales.list_customers(*self.k) if c["name"] == "Rao & Sons")
        self.assertEqual((rao["state_code"], rao["code"]), ("27", "CUST-001"))
        load("vendors", "Supplier,State\nMehta Steel,Gujarat\n")
        load("receivables", "Customer,Invoice No,Date,Pending Amount\nRao & Sons,OLD/7,01/04/2026,5900\n")
        load("payables", "Supplier,Bill No,Date,Balance\nMehta Steel,M-9,15-03-2026,1180\n")
        self.assertEqual((self.balance("1100"), self.balance("2000"), self.balance("4000")), (5900, 1180, 0))
        self.assertEqual(self.fin.get_gst_summary(*self.k)["gstr1_outward_supplies"]["taxable_value"], 0)
        self.assertEqual(self.rep.sales_register(*self.k, *SPAN), [])
        inv = next(i for i in self.fin.list_ar_invoices(*self.k) if i["invoice_no"] == "OLD/7")
        self.fin.record_payment(*self.k, "inbound", "customer", rao["id"], 5900, invoice_id=inv["id"])
        self.assertEqual(self.rep.statement(*self.k, "customer", rao["id"], *SPAN)["closing"], 0)
        first = self.order(1, reserve_stock=False)  # the number series of real invoices is untouched
        self.buy(1, 100)
        self.assertTrue(self.sales.deliver_and_invoice(*self.k, first["id"], self.wh)["invoice"]["invoice_no"].endswith("-0001"))

    def test_a_file_with_mistakes_saves_nothing(self) -> None:
        text = "Item code,Name,Cost,Stock in hand\nGEAR,Again,1,1\nX1,Good,5,1\nX1,Twice,5,1\nX2,,5,1\nX3,No cost,,4\nX4,Bad,abc,1\n"
        out = self.load.check(*self.k, "items", "f.csv", b64(text))
        self.assertEqual([(p["row"], p["problem"]) for p in out["problems"]], [
            (2, "The code GEAR is already used"), (4, "The same as row 3"), (5, "Name is empty"), (6, "Stock in hand needs a cost, so that its value is known"), (7, "Cost: 'abc' is not a number")])
        with self.assertRaisesRegex(ValueError, "5 rows need correcting"):
            self.load.save(*self.k, "items", "f.csv", b64(text), self.wh)
        self.assertEqual(len(self.inv.list_items(*self.k)), 1)
        for bad, reason in (("Name\nx\n", "Item code"), ("Item code,Name\n", "no rows")):
            with self.subTest(bad), self.assertRaisesRegex(ValueError, reason):
                self.load.check(*self.k, "items", "f.csv", b64(bad))

    def test_reading_excel(self) -> None:
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("xl/sharedStrings.xml", f"<sst {ns}><si><t>Na</t></si><si><r><t>Bo</t></r><r><t>lt</t></r></si></sst>")
            z.writestr("xl/worksheets/sheet1.xml", f'<worksheet {ns}><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>Phone</t></is></c></row><row><c r="A2" t="s"><v>1</v></c><c r="C2"><v>9.820011223E9</v></c></row></sheetData></worksheet>')
        self.assertEqual(read_rows("a.xlsx", b64(out.getvalue())), [["Na", "", "Phone"], ["Bolt", "", "9820011223"]])
        self.assertEqual([day(d) for d in ("46112", "31/03/2026", "31-Mar-26")], ["2026-03-31"] * 3)


del FlowCase  # its own tests run from its own file

if __name__ == "__main__":
    unittest.main()
