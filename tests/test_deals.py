from __future__ import annotations

import datetime as dt

from tests.test_manufacturing import ManufacturingCase

BASE = "/api/v1/crm/opportunities"


class TestDeals(ManufacturingCase):
    def setUp(self) -> None:
        super().setUp()
        self.sales = self.app.services["sales"]

    def deal(self, **more):
        return self.sales.create_deal(*self.ctx, {"company_name": "Gulmohar Bakers", "name": "T. Joshi", "phone": "98", "application": "Closing bags", "product_name": "Bag Tape", "qty": 600, "uom": "ROLL", "target_price": 11, **more}, self.maker)

    def stage(self, deal):
        return self.sales.get_deal(*self.ctx, deal["id"])["stage"]

    def test_an_enquiry_becomes_an_order_without_typing_anything_twice(self) -> None:
        deal = self.deal()
        self.assertEqual((deal["stage"], float(deal["value"]), deal["customer"], deal["item"]), ("prospecting", 6600, None, None))
        deal = self.sales.save_trial(*self.ctx, deal["id"], {"kind": "sample", "description": "12mm", "qty": "20"}, self.maker)
        self.assertEqual((deal["stage"], deal["trials"][0]["result"]), ("proposal", "waiting"))
        deal = self.sales.save_trial(*self.ctx, deal["id"], {"result": "passed", "remarks": "Holds"}, self.maker, deal["trials"][0]["id"])
        self.assertEqual((deal["trials"][0]["result"], deal["trials"][0]["remarks"]), ("passed", "Holds"))
        order = self.sales.receive_deal_po(*self.ctx, deal["id"], {"customer_po_no": "GB/7", "deliver_by": "2099-01-05", "state_code": "24", "tax_rate": 12}, self.maker)
        line = order["lines"][0]
        self.assertEqual((order["customer_name"], order["customer_po_no"], line["description"], float(line["qty"]), float(line["unit_price"]), float(line["tax_rate"]), line["promised_date"]), ("Gulmohar Bakers", "GB/7", "Bag Tape", 600, 11, 12, "2099-01-05"))
        deal = self.sales.get_deal(*self.ctx, deal["id"])
        self.assertEqual((deal["stage"], deal["probability_pct"], deal["order"]["order_no"], deal["customer"]["phone"], deal["customer"]["state_code"], deal["item"]["uom"]), ("won", 100, order["order_no"], "98", "24", "ROLL"))
        with self.assertRaisesRegex(ValueError, "closed"):
            self.sales.receive_deal_po(*self.ctx, deal["id"], {"customer_po_no": "GB/8"}, self.maker)

    def test_a_quote_at_any_stage_and_its_order_closes_the_deal(self) -> None:
        deal = self.deal(item_id=self.fg)
        quote = self.sales.quote_deal(*self.ctx, deal["id"], {"unit_price": 10, "state_code": "27"}, self.maker)
        self.assertEqual((self.stage(deal), float(quote["subtotal"])), ("prospecting", 6000))
        order = self.sales.receive_deal_po(*self.ctx, deal["id"], {"customer_po_no": "GB/7", "quote_id": quote["id"]}, self.maker)
        self.assertEqual((float(order["subtotal"]), self.stage(deal)), (6000, "won"))
        other = self.deal(item_id=self.fg)  # the same name is the same customer
        quote = self.sales.quote_deal(*self.ctx, other["id"], {}, self.maker)
        self.assertEqual(quote["customer_id"], order["customer_id"])
        self.sales.convert_quotation(*self.ctx, quote["id"], reserve_stock=False)  # from the Quotes tab
        self.assertEqual(self.stage(other), "won")

    def test_a_po_that_comes_in_another_way_closes_the_only_matching_deal(self) -> None:
        cust = self.sales.create_customer(*self.ctx, "C1", "Known")["id"]
        first = self.deal(customer_id=cust, item_id=self.fg)
        order = lambda qty=500, **more: self.sales.create_sales_order(*self.ctx, cust, [{"item_id": self.fg, "qty": qty, "unit_price": 5}, {"item_id": self.raw, "qty": 1, "unit_price": 9}], reserve_stock=False, **more)  # noqa: E731
        order()  # no PO number, so it is an ordinary order
        self.assertEqual(self.stage(first), "prospecting")
        second = self.deal(customer_id=cust, item_id=self.fg)
        order(customer_po_no="A")
        self.assertEqual((self.stage(first), self.stage(second)), ("prospecting", "prospecting"))  # which one? a person decides
        self.sales.update_opportunity(*self.ctx, second["id"], {"stage": "lost", "lost_reason": "Price"})
        order(qty=299, customer_po_no="B")
        order(qty=1201, customer_po_no="C")
        self.assertEqual(self.stage(first), "prospecting")  # the deal is for 600, so these are other orders
        order(customer_po_no="D")
        won = self.sales.get_deal(*self.ctx, first["id"])
        self.assertEqual((won["stage"], float(won["value"])), ("won", 2500))  # the other product on the order isn't part of the deal
        self.sales.update_opportunity(*self.ctx, first["id"], {"stage": "negotiation"})
        self.assertIsNone(self.sales.get_deal(*self.ctx, first["id"])["order"])

    def test_the_order_for_one_deal_never_closes_another(self) -> None:
        cust = self.sales.create_customer(*self.ctx, "C1", "Known")["id"]
        first = self.deal(customer_id=cust, item_id=self.fg)
        quote = self.sales.quote_deal(*self.ctx, first["id"], {}, self.maker)
        self.sales.update_opportunity(*self.ctx, first["id"], {"stage": "lost", "lost_reason": "No answer"})
        second = self.deal(customer_id=cust, item_id=self.fg)
        self.sales.convert_quotation(*self.ctx, quote["id"], reserve_stock=False, customer_po_no="A")
        self.assertEqual((self.stage(first), self.stage(second)), ("won", "prospecting"))

    def test_nothing_is_left_behind_when_the_order_fails(self) -> None:
        deal = self.deal(target_price=0)
        with self.assertRaisesRegex(ValueError, "price"):
            self.sales.receive_deal_po(*self.ctx, deal["id"], {"customer_po_no": "X", "state_code": "27"}, self.maker)
        with self.assertRaisesRegex(ValueError, "state"):
            self.sales.quote_deal(*self.ctx, deal["id"], {"unit_price": 5}, self.maker)
        self.assertEqual(self.sales.list_customers(*self.ctx), [])
        self.assertIsNone(self.sales.get_deal(*self.ctx, deal["id"])["item"])

    def test_a_lost_deal_needs_a_reason_and_is_counted(self) -> None:
        deal = self.deal()
        with self.assertRaisesRegex(ValueError, "why"):
            self.sales.update_opportunity(*self.ctx, deal["id"], {"stage": "lost"})
        self.sales.update_opportunity(*self.ctx, deal["id"], {"stage": "lost", "lost_reason": "Price"})
        found = self.sales.deal_summary(*self.ctx)
        self.assertEqual((found["lost"], found["reasons"]), (1, [{"reason": "Price", "deals": 1, "value": 6600.0}]))

    def test_the_date_and_cost_for_a_quote(self) -> None:
        self.assertFalse(self.sales.deal_promise(*self.ctx, self.deal()["id"])["ok"])  # not one of our products yet
        deal = self.deal(item_id=self.fg)
        self.bom(self.fg, [{"item_id": self.raw, "qty": 1}])  # RAW costs 10 and 1,000 are there
        found = self.sales.deal_promise(*self.ctx, deal["id"])
        self.assertTrue(found["ok"])
        self.assertEqual((found["unit_cost"], found["price"], found["margin"]), (10, 11, 1))
        self.assertGreater(found["ready"], dt.date.today().isoformat())

    def test_only_people_who_may_add_items_make_new_products(self) -> None:
        user = self.app.auth.create_user(self.tid, "s@x.in", "S", "Password1", ["SalesManager"])["id"]
        may = self.app.auth.has_permission(self.tid, user, "inventory.write")
        deal = self.deal()
        if may:
            self.skipTest("Sales managers may add items")
        with self.assertRaises(PermissionError):
            self.sales.quote_deal(*self.ctx, deal["id"], {"state_code": "27"}, user)


del ManufacturingCase
