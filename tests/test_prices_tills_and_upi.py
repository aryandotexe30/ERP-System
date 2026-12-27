from __future__ import annotations

import unittest
from urllib.parse import parse_qs, urlsplit

from apps.api.app import ERPApplication
from packages.core.config import AppConfig
from packages.modules.documents import qr, upi


def read_qr(rows: list) -> str:
    """Read a clean QR code the way a phone does: format, mask, zigzag, blocks. Written apart from the encoder's drawing code."""
    size = len(rows)
    version = (size - 17) // 4
    dark = [[c == "1" for c in row] for row in rows]
    info = int("".join("1" if dark[8][c] else "0" for c in (0, 1, 2, 3, 4, 5, 7, 8)), 2) ^ (0x5412 >> 7)
    assert info >> 6 == 0, "expected error correction level M"
    flip = qr.MASKS[info >> 3 & 7]
    centres = qr.ALIGNMENT[version]

    def fixed(r: int, c: int) -> bool:
        if r == 6 or c == 6 or (r < 9 and (c < 9 or c >= size - 8)) or (r >= size - 8 and c < 9):
            return True
        if version >= 7 and ((r < 6 and c >= size - 11) or (c < 6 and r >= size - 11)):
            return True
        return any(abs(r - a) <= 2 and abs(c - b) <= 2 for a in centres for b in centres if not ((a, b) in ((6, centres[-1]), (centres[-1], 6), (6, 6))))

    bits = ""
    columns = [c for c in range(size - 1, 6, -2)] + [5, 3, 1]
    for turn, right in enumerate(columns):
        for r in range(size) if turn % 2 else range(size - 1, -1, -1):
            for c in (right, right - 1):
                if not fixed(r, c):
                    bits += str(int(dark[r][c] ^ (flip(r, c) == 0)))
    words = [int(bits[i:i + 8], 2) for i in range(0, len(bits) - 7, 8)]
    sizes = [length for count, length in qr.BLOCKS[version][1] for _ in range(count)]
    blocks: list = [[] for _ in sizes]
    at = 0
    for i in range(max(sizes)):
        for block, length in zip(blocks, sizes):
            if i < length:
                block.append(words[at])
                at += 1
    stream = "".join(format(b, "08b") for block in blocks for b in block)
    assert stream[:4] == "0100"
    start = 12 if version < 10 else 20
    length = int(stream[4:start], 2)
    return bytes(int(stream[start + i * 8:start + i * 8 + 8], 2) for i in range(length)).decode()


class TestPricesTillsAndUpi(unittest.TestCase):
    def setUp(self) -> None:
        self.app = ERPApplication(AppConfig.from_env(db_path=":memory:"))
        self.tid = self.app.tenancy.ensure_default_tenant()["id"]
        self.cid = self.app.tenancy.ensure_default_company(self.tid)["id"]
        self.inv = self.app.services["inventory"]
        self.sales = self.app.services["sales"]
        self.docs = self.app.services["documents"]
        self.wh = self.inv.ensure_default_warehouses(self.tid, self.cid)["MAIN"]["id"]
        self.item = self.inv.create_item(self.tid, self.cid, "PUMP", "Pump", standard_cost=100, selling_price=250)
        self.inv.record_stock_movement(self.tid, self.cid, self.item["id"], self.wh, 500, unit_cost=100, movement_type="opening")
        self.trade = self.sales.create_customer(self.tid, self.cid, "C1", "Apex Traders", price_tier="wholesale")

    def tearDown(self) -> None:
        self.app.db.close()

    def bill(self, ref: str, payments: list, shift: str = "", price: float = 100) -> dict:
        return self.sales.sync_pos_batch(self.tid, self.cid, self.wh, [{"client_txn_id": ref, "shift_id": shift, "items": [{"item_id": self.item["id"], "qty": 1, "unit_price": price, "tax_rate": 18}], "payments": payments}])

    def test_price_list_gives_what_the_server_charges(self) -> None:
        for tier, min_qty, price, cut in (("wholesale", 1, 230, 0), ("wholesale", 10, 220, 5), ("wholesale", 100, 199.99, 0), ("standard", 50, 240, 0)):
            self.sales.set_price_rule(self.tid, self.cid, tier, self.item["id"], price, min_qty, cut)
        entries = self.sales.list_prices(self.tid, self.cid)
        self.assertEqual([(e["tier"], e["min_qty"], e["price"]) for e in entries], [("standard", 50, 240), ("wholesale", 1, 230), ("wholesale", 10, 209), ("wholesale", 100, 199.99)])
        for tier in ("wholesale", "standard", "retail"):
            for qty in (0.5, 1, 9.99, 10, 49, 50, 99, 100, 1000):
                fits = [e["price"] for e in entries if e["tier"] == tier and e["min_qty"] <= qty]
                self.assertEqual(fits[-1] if fits else 250, self.sales.resolve_unit_price(self.tid, self.cid, self.item["id"], qty, tier), (tier, qty))
        order = self.sales.create_sales_order(self.tid, self.cid, self.trade["id"], [{"item_id": self.item["id"], "qty": 10}], warehouse_id=self.wh)
        self.assertEqual(float(order["subtotal"]), 2090)

    def test_till_counts_only_the_cash_that_stayed(self) -> None:
        shift = self.sales.open_pos_shift(self.tid, self.cid, "Counter 1", "u1", 1000)["id"]
        with self.assertRaisesRegex(ValueError, "already open"):
            self.sales.open_pos_shift(self.tid, self.cid, "Counter 1", "u1", 0)
        self.bill("A", [{"mode": "cash", "amount": 500}], shift)  # ₹118 bill, ₹382 change
        self.bill("B", [{"mode": "upi", "amount": 100}, {"mode": "cash", "amount": 18}], shift)
        self.bill("C", [{"mode": "cash", "amount": 118}])  # not billed into this till
        live = self.sales.list_pos_shifts(self.tid, self.cid)[0]
        self.assertEqual((live["taken"], live["bills"], live["expected_cash"]), ({"cash": 136.0, "upi": 100.0}, 2, "1136.00"))
        for bad in ({"counted_cash": -1}, {"counted_cash": 10, "paid_out": -5}, {"counted_cash": float("nan")}):
            with self.assertRaises(ValueError):
                self.sales.close_pos_shift(self.tid, shift, **bad)
        closed = self.sales.close_pos_shift(self.tid, shift, 1030.5, 100, "Tea and courier")
        self.assertEqual((closed["expected_cash"], closed["variance_cash"], closed["note"]), ("1036.00", "-5.50", "Tea and courier"))
        with self.assertRaisesRegex(ValueError, "already counted"):
            self.sales.close_pos_shift(self.tid, shift, 9999)

        self.bill("D", [{"mode": "cash", "amount": 118}], shift)  # saved offline, and sent after closing
        late = self.sales.list_pos_shifts(self.tid, self.cid)[0]
        self.assertEqual((late["expected_cash"], late["variance_cash"], late["closing_cash"]), ("1154.00", "-123.50", "1030.50"))
        self.assertEqual(self.bill("E", [{"mode": "cash", "amount": 118}], "shf_unknown")["failed"][0]["error"], "That till can't be found")
        self.sales.open_pos_shift(self.tid, self.cid, "Counter 1", "u1", 0)  # a closed till can be opened again
        self.assertTrue(self.app.services["finance"].trial_balance(self.tid, self.cid)["balanced"])

    def test_every_size_of_code_reads_back(self) -> None:
        for version in qr.BLOCKS:
            for length in (qr.capacity(version), qr.capacity(version) - 5):
                text = ("upi://pay?pa=shop@bank&am=1234.50&" * 8)[:length]
                self.assertEqual(read_qr(["".join(map(str, row)) for row in qr.encode(text)]), text)
        with self.assertRaises(ValueError):
            qr.encode("x" * 214)

    def test_invoice_code_asks_for_the_balance(self) -> None:
        order = self.sales.create_sales_order(self.tid, self.cid, self.trade["id"], [{"item_id": self.item["id"], "qty": 2}], warehouse_id=self.wh)
        inv = self.sales.deliver_and_invoice(self.tid, self.cid, order["id"], self.wh)["invoice"]

        def printed() -> dict:
            return self.docs.build(self.tid, self.cid, "invoice", inv["id"])

        self.assertIsNone(printed()["upi_qr"])
        with self.assertRaisesRegex(ValueError, "name@bank"):
            self.docs.update_profile(self.tid, self.cid, {"upi_id": "9876543210"}, "u1")
        self.docs.update_profile(self.tid, self.cid, {"upi_id": "tarasai-test@example", "legal_name": "Rao & Sons, Pumps + Motors"}, "u1")
        self.app.services["finance"].record_payment(self.tid, self.cid, "inbound", "customer", self.trade["id"], 89.75, invoice_id=inv["id"])
        link = read_qr(printed()["upi_qr"]["rows"])
        self.assertEqual({k: v[0] for k, v in parse_qs(urlsplit(link).query).items()}, {"pa": "tarasai-test@example", "pn": "Rao & Sons, Pumps + Motors", "am": "500.25", "cu": "INR", "tn": f"Invoice {inv['invoice_no']}"})
        self.app.services["finance"].record_payment(self.tid, self.cid, "inbound", "customer", self.trade["id"], 500.25, invoice_id=inv["id"])
        self.assertNotIn("upi_qr", printed())

    def test_a_long_name_never_cuts_the_amount(self) -> None:
        code = upi.payment_qr("shop@bank", "श्री गणेश इंजीनियरिंग वर्क्स " * 4, 1234567.5, "INV-2026-00001")
        assert code
        self.assertTrue(read_qr(code["rows"]).endswith("&am=1234567.50&cu=INR&tn=Invoice%20INV-2026-00001"))


if __name__ == "__main__":
    unittest.main()
