"""The company's email account, with a stand-in mailbox. Nothing here opens a connection."""
from __future__ import annotations

import imaplib
import smtplib
from email.message import EmailMessage
from unittest import mock

from packages.modules.dms_portals import mail_account
from tests.test_po_automation import Case
from tests.test_po_messages import FakeSmtp


class FakeBox:
    """The few things asked of an IMAP server. It notes every command, so a test can tell that nothing was changed."""

    def __init__(self) -> None:
        self.mails, self.validity, self.said, self.next = {}, b"7", [], 1

    def add(self, mail) -> None:
        self.mails[self.next] = bytes(mail)
        self.next += 1

    def __call__(self, account, password):
        if password != "secret":
            raise imaplib.IMAP4.error("LOGIN failed for " + password)
        return self

    def select(self, folder, readonly=False):
        self.said.append(("select", readonly))
        return ("OK" if folder == '"INBOX"' else "NO"), [b""]

    def response(self, what):
        return what, [self.validity if what == "UIDVALIDITY" else str(self.next).encode()]

    def uid(self, command, *args):
        self.said.append((command, args[-1]))
        if command == "SEARCH":
            first = int(args[-1].split()[1].split(":")[0])
            found = [u for u in self.mails if u >= first] or list(self.mails)[-1:]  # a server always names the last one
            return "OK", [" ".join(map(str, found)).encode()]
        raw = self.mails[int(args[0])]
        if "SIZE" in args[-1]:
            return "OK", [b"%s (UID %s RFC822.SIZE %d)" % (args[0].encode(), args[0].encode(), len(raw))]
        return "OK", [(b"1 (BODY[] {%d}" % len(raw), raw), b")"]

    def logout(self) -> None:
        pass


def mail(subject="Purchase order", body="Please see the attached order.", sender="Agro <agro@traders.in>", files=(), html=""):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = sender, "orders@works.in", subject
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    for name, content in files:
        m.add_attachment(content, maintype="application", subtype="octet-stream", filename=name)
    return m


class MailCase(Case):
    def setUp(self) -> None:
        super().setUp()
        self.dms = self.app.services["dms"]
        self.dms.send_in_background = False
        self.smtp, self.box = FakeSmtp(), FakeBox()
        self.dms.connect_smtp, self.dms.connect_imap = self.smtp, self.box
        self.app.db.execute("UPDATE sales_customers SET email = 'agro@traders.in'")

    def connect(self, **more):
        return self.dms.save_mail_account(*self.k, self.dms.actor(self.boss), {"provider": "other", "address": "orders@works.in", "from_name": "Works", "smtp_host": "mail.works.in", "imap_host": "mail.works.in", "password": "secret", "read_on": True, **more})

    def read(self):
        self.dms.read_new_mail(*self.k)
        return [(t["sender"], t["outcome"]) for t in self.dms.mail_account(*self.k)["taken"]]

    def orders(self):
        return self.svc.list_orders(*self.k)["orders"]


class TestAccount(MailCase):
    def test_connecting_signs_in_and_sends_nothing(self) -> None:
        shown = self.connect()
        self.assertEqual((self.smtp.sent, shown["connected"], shown["account"]["read_on"]), ([], True, True))
        row = self.app.db.fetchone("SELECT * FROM dms_mail_accounts")
        self.assertNotIn("secret", str(shown) + str(row) + str(self.app.db.fetchall("SELECT * FROM core_audit_logs")))
        self.assertEqual(self.dms._secret(self.tid, row), "secret")

    def test_a_wrong_password_saves_nothing_and_is_not_repeated(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self.connect(password="wr0ng")
        self.assertNotIn("wr0ng", str(caught.exception))
        self.dms.connect_smtp = mock.Mock(side_effect=smtplib.SMTPAuthenticationError(535, b"no"))
        with self.assertRaisesRegex(ValueError, "app password"):
            self.connect()
        self.assertEqual(self.count("dms_mail_accounts"), 0)

    def test_a_saved_password_never_goes_to_another_server(self) -> None:
        self.connect()
        self.connect(password="", from_name="Works Ltd")
        for other in ({"smtp_host": "evil.in"}, {"imap_host": "evil.in"}, {"username": "x"}):
            with self.assertRaisesRegex(ValueError, "Enter the password"):
                self.connect(password="", **other)

    def test_ports_hosts_and_odd_names(self) -> None:
        for wrong in ({"smtp_port": 25}, {"imap_port": 143}, {"smtp_host": "a b"}, {"address": "nobody"}, {"folder": 'x" y'}, {"from_name": "A\r\nBcc: x@y.in"}, {"provider": "constructor"}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                self.connect(**wrong)
        with mock.patch.object(type(self.app.config), "is_saas", True), mock.patch.object(mail_account.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.5", 0))]):
            with self.assertRaisesRegex(ValueError, "not a public mail server"):
                self.connect()

    def test_disconnecting(self) -> None:
        self.connect()
        self.dms.send_email(*self.k, "a@b.in", "s", "b", "x")
        self.assertFalse(self.dms.remove_mail_account(*self.k, self.dms.actor(self.boss))["connected"])
        self.dms.tick()
        self.assertEqual(self.smtp.sent, [])

    def test_made_up_addresses(self) -> None:
        for address, real in (("a@b.in", True), ("a@myexample.com", True), ("a@example.com", False), ("a@x.example", False), ("a@shop.local", False), ("a b@c.in", False), ("", False)):
            self.assertEqual(mail_account.real_address(address), real, address)


class TestReadingMail(MailCase):
    def test_off_until_switched_on_and_only_new_mail(self) -> None:
        self.box.add(mail("PO old", self.text(("VALVE", "", 1, "Nos", 500), number="OLD-1")))
        self.connect(read_on=False)
        self.assertEqual(self.read(), [])
        self.connect()
        self.assertEqual((self.read(), self.orders()), ([], []))  # what was there before is left alone
        self.box.add(mail("PO A-1", self.text(("VALVE", "", 2, "Nos", 500), number="A-1")))
        self.assertEqual(self.read(), [("agro@traders.in", "Taken in as CPO-26-27-0001")])
        self.read()
        [order] = self.orders()
        self.assertEqual((order["source"], order["status"], order["possible"], order["waits_for"]), ("email", "review", True, []))
        self.assertTrue(all(ro for what, ro in self.box.said if what == "select"))
        self.assertEqual({a for c, a in self.box.said if c == "FETCH"}, {"(RFC822.SIZE)", "(BODY.PEEK[])"})

    def test_files_are_read_and_the_same_order_is_taken_once(self) -> None:
        self.connect()
        sheet = "Example Agro Traders\nPO No,A-7\nItem code,Description,Qty,Unit,Rate\nVALVE,,3,Nos,500\n".encode()
        self.box.add(mail(files=[("PO A-7.csv", sheet), ("PO A-7 copy.txt", self.text(("VALVE", "", 3, "Nos", 500), number="A-7").encode()), ("terms.txt", b"Our usual terms apply to this purchase order.")]))
        self.read()
        self.assertEqual([o["po_number"] for o in self.orders()], ["A-7"])
        self.box.add(mail(files=[("PO A-7.csv", sheet)]))
        self.assertEqual(sum("Already here" in said for _, said in self.read()), 1)
        self.assertEqual(len(self.orders()), 1)

    def test_a_table_in_the_words_of_the_message(self) -> None:
        self.connect()
        self.box.add(mail("New order", "See the table", html="<p>Example Agro Traders<br>PO No: H-1</p><table><tr><th>Item code</th><th>Description</th><th>Qty</th><th>Unit</th><th>Rate</th></tr><tr><td>VALVE</td><td>Valve &amp; seal</td><td>4</td><td>Nos</td><td>500</td></tr></table>"))
        html_only = EmailMessage()
        html_only["From"], html_only["Subject"] = "agro@traders.in", "New order"
        html_only.set_content("<div>Example Agro Traders</div><div>PO No: H-2</div><table><tr><th>Item code</th><th>Description</th><th>Qty</th><th>Unit</th><th>Rate</th></tr><tr><td>VALVE</td><td>Valve</td><td>4</td><td>Nos</td><td>500</td></tr></table>", subtype="html")
        self.box.add(html_only)
        self.read()
        self.assertEqual([o["po_number"] for o in self.orders()], ["H-2"])

    def test_other_mail_is_left_alone(self) -> None:
        self.connect()
        self.app.db.execute("UPDATE proc_vendors SET email = 'motor@house.in'")
        rows = self.text(("VALVE", "", 2, "Nos", 500), number="B-1")
        for m in (mail("Lunch?", "Shall we meet at 2? Bring 3 pcs of cake."), mail("Tax invoice 55", "Tax invoice\n" + rows.replace("PO No", "Invoice No")), mail("Order", rows, sender="motor@house.in"),
                  mail("PO", rows, sender="orders@works.in"), mail("Re: PO B-1", "Thanks, received.\n\nOn 1 Jan 2027 at 10:00, Works <orders@works.in> wrote:\n" + rows)):
            self.box.add(m)
        self.assertEqual((self.read(), self.orders()), ([], []))

    def test_it_never_goes_ahead_without_a_person_and_an_unknown_sender_is_asked_about(self) -> None:
        self.connect()
        self.svc.save_settings(*self.k, {"automatic": True, "max_value": 100000}, self.boss["id"])
        self.box.add(mail("PO A-1", self.text(("VALVE", "", 2, "Nos", 500), number="A-1")))
        self.box.add(mail("PO A-2", self.text(("VALVE", "", 2, "Nos", 500), number="A-2"), sender="someone@elsewhere.in"))
        self.read()
        orders = {o["po_number"]: o for o in self.orders()}
        self.assertEqual((orders["A-1"]["status"], orders["A-2"]["status"]), ("review", "review"))
        self.assertIn("someone@elsewhere.in", " ".join(orders["A-2"]["waits_for"]))
        self.assertEqual(self.count("sales_orders"), 1)

    def test_one_bad_message_does_not_hold_up_the_next(self) -> None:
        self.connect()
        self.dms.mail_readers.insert(0, lambda t, c, m, u: 1 / 0 if "bad" in m.subject else "")
        self.box.add(mail("bad", "x"))
        self.box.mails[self.box.next] = b"\xff\xfe not a message at all"
        self.box.next += 1
        self.box.add(mail("PO A-3", self.text(("VALVE", "", 2, "Nos", 500), number="A-3")))
        with self.assertLogs("packages.modules.dms_portals.mail_account", "ERROR"):
            self.read()
        self.assertEqual([o["po_number"] for o in self.orders()], ["A-3"])

    def test_a_mailbox_that_fails_says_so_and_carries_on_later(self) -> None:
        self.connect()
        self.dms.connect_imap = mock.Mock(side_effect=OSError("down"))
        self.read()
        self.assertIn("could not be reached", self.dms.mail_account(*self.k)["account"]["read_error"])
        self.box.add(mail("PO A-4", self.text(("VALVE", "", 2, "Nos", 500), number="A-4")))
        self.dms.connect_imap = self.box
        self.read()
        self.assertEqual((self.dms.mail_account(*self.k)["account"]["read_error"], len(self.orders())), ("", 1))

    def test_a_mailbox_that_was_rebuilt_starts_from_now(self) -> None:
        self.connect()
        self.box.add(mail("PO A-5", self.text(("VALVE", "", 2, "Nos", 500), number="A-5")))
        self.box.validity = b"8"
        self.read()
        self.assertEqual(self.orders(), [])

    def test_an_order_in_a_picture_waits_to_be_typed_in(self) -> None:
        self.connect()
        self.box.add(mail("Purchase order 88", files=[("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 30000)]))
        self.read()
        self.assertEqual([(o["status"], o["source"]) for o in self.orders()], [("unread", "email")])

    def test_a_name_with_a_comma(self) -> None:
        self.assertEqual(mail_account.read_mail(b"From: Nilesh, Agro <agro@traders.in>\r\nSubject: x\r\n\r\nhello").sender, "agro@traders.in")
