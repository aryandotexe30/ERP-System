from __future__ import annotations

import re
import time
from typing import Any, Dict, List, NamedTuple, Optional

from packages.modules.dms_portals import channels
from packages.modules.dms_portals.common import Actor, choice, dt, json, long_date, new_id, required, text, to_decimal, utc_now_iso
from packages.modules.dms_portals.documents import DocumentsMixin


class Notice(NamedTuple):
    label: str
    audience: str    # permission that decides who is told, "" when the event names the people
    in_app: bool     # on by default
    subject: str
    body: str
    to_party: str = ""  # customer: the email goes to them instead of to staff


NOTICES: Dict[str, Notice] = {
    "mention": Notice("Someone mentions you", "", True, "{who} mentioned you on {record}", "{text}"),
    "approval_requested": Notice("Something needs your approval", "approvals.write", True, "Approval needed: {summary}", "Amount {amount}"),
    "approval_decided": Notice("Your request is approved or rejected", "", True, "{summary}: {decision}", "{comment}"),
    "stock_low": Notice("An item is running low", "inventory.write", True, "{item} is running low", "{available} left. The reorder level is {reorder_level}."),
    "quality_failed": Notice("A quality check fails", "qms.approve", True, "Quality check {number} failed", "{rejected} rejected"),
    "ticket_created": Notice("A new support ticket", "cmms.ticket", True, "New ticket: {subject}", ""),
    "payment_received": Notice("A customer pays", "finance.write", True, "{amount} received", "{party}, {number}"),
    "order_confirmed": Notice("A new sales order", "sales.write", False, "New order {number} from {party}", "{amount}"),
    "customer_po": Notice("A customer's purchase order comes in", "sales.write", True, "{subject}", "{body}"),
    "team_message": Notice("Your team's part of an approved order", "", True, "{subject}", "{body}"),
    "goods_received": Notice("Goods arrive", "procurement.write", False, "Goods received: {number}", ""),
    "document_expiring": Notice("A document is about to expire", "dms.write", True, "{title} expires on {date}", "Add the renewed copy as a new version."),
    "portal_quote": Notice("A customer answers a quote", "dms.portal", True, "{party} {response} quote {number}", "{note}"),
    "portal_request": Notice("A customer asks for help on the portal", "dms.portal", True, "{party}: {subject}", "{text}"),
    "portal_price": Notice("A supplier answers a price request", "dms.portal", True, "{party} answered {number}", "{text}"),
    "portal_order": Notice("A supplier answers a purchase order", "dms.portal", True, "{party} answered {number}", "{text}"),
    "portal_shipment": Notice("A supplier sends goods", "dms.portal", True, "{party} has sent goods for {number}", "Expected {date}"),
    "portal_invoice": Notice("A supplier sends an invoice", "dms.portal", True, "{party} sent invoice {number}", "{amount}"),
    "customer_dispatch": Notice("Tell the customer when goods are sent", "", False, "Your order {number} is on its way", "Dear {party},\n\nWe have sent your order {number}. {carrier}\n\n{company}", "customer"),
    "customer_invoice": Notice("Send the customer a note of each invoice", "", False, "Invoice {number} from {company}", "Dear {party},\n\nInvoice {number} for {amount} is due on {date}.\n\n{company}", "customer"),
}
OTHER = Notice("Other notices", "", True, "{subject}", "{body}")


def fill(template: str, values: Dict[str, Any]) -> str:
    """Put values into {places}. Anything unknown is left out."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), "") if values.get(m.group(1)) is not None else ""), template).strip()


def rupees(value: Any) -> str:
    """₹12,34,567.00, grouped the Indian way."""
    whole, _, paise = f"{abs(to_decimal(value)):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ("−" if to_decimal(value) < 0 else "") + "₹" + ",".join([*groups, tail]) + "." + paise


class NotificationsMixin(DocumentsMixin):
    """Notices in the app, a queue for outside channels, wording, and summaries."""

    def connected(self, channel: str, tid: str, cid: str) -> bool:
        return channels.connected(channel)

    def _deliver(self, row: Dict[str, Any]) -> None:
        channels.send(row["channel"], row)

    def read_all_mail(self) -> None:
        """Nothing to read without a mail account."""

    # ── Sending ────────────────────────────────────────────────────────────
    def notify(self, tenant_id: str, company_id: str, event: str, subject: str, body: str = "", link: str = "", user_ids: Optional[List[str]] = None,
               permission: Optional[str] = None, ref_id: str = "") -> int:
        """For other modules: tell these users, or everyone holding the permission. Returns how many were told."""
        return self.notice(tenant_id, company_id, event, {"subject": subject, "body": body}, user_ids=user_ids, permission=permission, link=link, ref_id=ref_id)

    def dispatch(self, tenant_id: str, channel: str, recipient: str, subject: str, body: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """NotificationContract: one message to one recipient."""
        meta = metadata or {}
        cid = text(meta.get("company_id")) or self.services["tenancy"].ensure_default_company(tenant_id)["id"]
        choice(channel, "Channel", ("in_app", *channels.SETUP))
        if channel == "in_app":
            if not self.auth.get_user(tenant_id, recipient):
                raise KeyError("User not found")
            return {"channel": channel, "status": "sent", "told": self._tell(tenant_id, cid, recipient, text(meta.get("event")) or "other", subject, body, text(meta.get("link")), text(meta.get("ref_id")))}
        return {"channel": channel, "status": self._queue(tenant_id, cid, channel, recipient, subject, body, text(meta.get("event")) or "other")}

    def notice(self, tid: str, cid: str, event: str, values: Dict[str, Any], user_ids: Optional[List[str]] = None, permission: Optional[str] = None,
               link: str = "", ref_id: str = "", party_email: str = "", skip: str = "") -> int:
        setting = self._setting(tid, cid, event)
        subject, body = fill(setting["subject"], values), fill(setting["body"], values)
        told = 0
        if setting["to_party"]:
            if setting["email"] and party_email:
                self._queue(tid, cid, "email", party_email, subject, body, event)
        else:
            people = self._audience(tid, user_ids, permission or setting["audience"])
            for person in people:
                if person["id"] == skip:
                    continue
                if setting["in_app"]:
                    told += self._tell(tid, cid, person["id"], event, subject, body, link, ref_id)
                if setting["email"] and event not in self._preferences(tid, person["id"])["muted"]:
                    self._queue(tid, cid, "email", person["email"], subject, body, event)
        if setting["webhook"]:
            self._queue(tid, cid, "webhook", "", subject, body, event)
        return told

    def _audience(self, tid: str, user_ids: Optional[List[str]], permission: str) -> List[Dict[str, Any]]:
        if user_ids is not None:
            users = [self.auth.get_user(tid, uid) for uid in dict.fromkeys(user_ids)]
        else:
            users = [u for u in self.auth.list_users(tid) if permission and self.auth.scopes_allow(u["permissions"], permission)]
        return [u for u in users if u and u["is_active"]]

    def _tell(self, tid: str, cid: str, user_id: str, event: str, subject: str, body: str, link: str, ref_id: str) -> int:
        if event in self._preferences(tid, user_id)["muted"]:
            return 0
        # One unread notice per matter is enough, such as an item that stays low while it sells.
        if ref_id and self.db.fetchone("SELECT id FROM dms_notifications WHERE tenant_id = ? AND user_id = ? AND event = ? AND ref_id = ? AND read_at IS NULL", (tid, user_id, event, ref_id)):
            return 0
        self._insert("dms_notifications", {"id": new_id("ntf"), "tenant_id": tid, "company_id": cid, "user_id": user_id, "event": event, "subject": subject[:300],
                                           "body": body[:2000], "link": link if link.startswith("#/") else "", "ref_id": ref_id, "created_at": utc_now_iso()})
        return 1

    def _queue(self, tid: str, cid: str, channel: str, recipient: str, subject: str, body: str, event: str) -> str:
        status = "waiting" if self.connected(channel, tid, cid) else "not_connected"
        self._insert("dms_outbox", {"id": new_id("out"), "tenant_id": tid, "company_id": cid, "channel": channel, "recipient": recipient, "subject": subject[:300],
                                    "body": body, "event": event, "status": status, "created_at": utc_now_iso()})
        return status

    def send_waiting(self) -> int:
        """Deliver queued messages, three tries each. Runs in the background."""
        sent = 0
        for row in self.db.fetchall("SELECT * FROM dms_outbox WHERE status = 'waiting' ORDER BY created_at LIMIT 100"):
            tid, tries = row["tenant_id"], int(row["attempts"]) + 1
            # Counted before it is sent, so that two programs working side by side never send the same one.
            if self.db.execute("UPDATE dms_outbox SET attempts = ? WHERE tenant_id = ? AND id = ? AND status = 'waiting' AND attempts = ?", (tries, tid, row["id"], tries - 1)).rowcount != 1:
                continue
            try:
                self._deliver(row)
                values = {"status": "sent", "attempts": tries, "sent_at": utc_now_iso(), "last_error": ""}
                sent += 1
            except Exception as exc:
                values = {"status": "failed" if tries >= 3 else "waiting", "attempts": tries, "last_error": str(exc)[:300]}
            self._update("dms_outbox", tid, row["id"], values)
        return sent

    def tick(self) -> None:
        self.send_waiting()
        if time.monotonic() >= self.__dict__.get("_mail_due", 0.0):
            self._mail_due = time.monotonic() + 120
            self.read_all_mail()
        for row in self.db.fetchall("SELECT tenant_id, user_id FROM dms_preferences WHERE digest <> 'off'"):
            cid = self.services["tenancy"].ensure_default_company(row["tenant_id"])["id"]
            user = self.auth.get_user(row["tenant_id"], row["user_id"])
            if user and user["is_active"]:
                self.summary_if_due(row["tenant_id"], cid, self.actor(user))

    # ── Settings and wording ───────────────────────────────────────────────
    def _setting(self, tid: str, cid: str, event: str) -> Dict[str, Any]:
        base = NOTICES.get(event, OTHER)
        row = self._row("dms_notice_settings", tid, company_id=cid, event=event)
        return {
            "event": event, "label": base.label, "audience": base.audience, "to_party": base.to_party, "in_app": bool(row["in_app"]) if row else base.in_app,
            "email": bool(row and row["email"]), "webhook": bool(row and row["webhook"]), "subject": row["subject"] if row else base.subject, "body": row["body"] if row else base.body,
        }

    def notice_settings(self, tid: str, cid: str) -> Dict[str, Any]:
        out = []
        for event, base in NOTICES.items():
            places = sorted(set(re.findall(r"\{(\w+)\}", base.subject + base.body)))
            out.append({**self._setting(tid, cid, event), "places": places})
        recent = self.db.fetchall("SELECT channel, recipient, subject, status, last_error, created_at FROM dms_outbox WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC, id LIMIT 50", (tid, cid))
        return {"notices": out, "channels": [{"channel": c, "name": name, "connected": self.connected(c, tid, cid), "how": how} for c, (name, how) in channels.SETUP.items()], "outbox": recent}

    def save_notice_setting(self, tid: str, cid: str, who: Actor, event: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if event not in NOTICES:
            raise KeyError("Notice not found")
        required(data, subject="A subject")
        values = {"in_app": bool(data.get("in_app")), "email": bool(data.get("email")), "webhook": bool(data.get("webhook")), "subject": text(data["subject"], 300),
                  "body": text(data.get("body"), 4000), "updated_by": who.id, "updated_at": utc_now_iso()}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM dms_notice_settings WHERE tenant_id = ? AND company_id = ? AND event = ?", (tid, cid, event))
            self._insert("dms_notice_settings", {"tenant_id": tid, "company_id": cid, "event": event, **values})
            self._log(tid, who.id, "notice_changed", "dms_notice", event, values)
        return self._setting(tid, cid, event)

    # ── One person's inbox ─────────────────────────────────────────────────
    def _preferences(self, tid: str, user_id: str) -> Dict[str, Any]:
        row = self._row("dms_preferences", tid, user_id=user_id)
        if not row:
            return {"muted": [], "digest": "off", "digest_hour": 9, "last_digest_on": None}
        return {"muted": json.loads(row["muted_json"]), **{k: row[k] for k in ("digest", "digest_hour", "last_digest_on")}}

    def my_preferences(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        mine = [{"event": e, "label": n.label} for e, n in NOTICES.items() if not n.to_party and (not n.audience or who.can(n.audience)) and self._setting(tid, cid, e)["in_app"]]
        prefs = self._preferences(tid, who.id)
        return {"notices": [{**m, "on": m["event"] not in prefs["muted"]} for m in mine], "digest": prefs["digest"], "digest_hour": prefs["digest_hour"]}

    def save_preferences(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        muted = data.get("muted") or []
        if not isinstance(muted, list) or any(m not in NOTICES for m in muted):
            raise ValueError("Unknown notice")
        try:
            hour = int(data.get("digest_hour", 9))
        except (TypeError, ValueError):
            raise ValueError("Choose an hour from 0 to 23") from None
        if not 0 <= hour <= 23:
            raise ValueError("Choose an hour from 0 to 23")
        with self.db.transaction(tid):
            last = self._preferences(tid, who.id)["last_digest_on"]
            self.db.execute("DELETE FROM dms_preferences WHERE tenant_id = ? AND user_id = ?", (tid, who.id))
            self._insert("dms_preferences", {"tenant_id": tid, "user_id": who.id, "muted_json": muted, "digest": choice(data.get("digest", "off"), "Summary", ("off", "daily", "weekly")),
                                             "digest_hour": hour, "last_digest_on": last})
        return self.my_preferences(tid, cid, who)

    def unread_count(self, tid: str, cid: str, who: Actor) -> int:
        self.summary_if_due(tid, cid, who)
        self._watch_expiry(tid, cid)
        row = self.db.fetchone("SELECT COUNT(*) AS c FROM dms_notifications WHERE tenant_id = ? AND user_id = ? AND read_at IS NULL", (tid, who.id))
        return int(row["c"]) if row else 0

    def inbox(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        unread = self.unread_count(tid, cid, who)
        rows = self.db.fetchall("SELECT id, event, subject, body, link, created_at, read_at FROM dms_notifications WHERE tenant_id = ? AND user_id = ? ORDER BY created_at DESC, id LIMIT 200", (tid, who.id))
        return {"unread": unread, "notifications": rows}

    def mark_read(self, tid: str, who: Actor, notification_id: str = "") -> Dict[str, Any]:
        clause, params = (" AND id = ?", [notification_id]) if notification_id else ("", [])
        self.db.execute(f"UPDATE dms_notifications SET read_at = ? WHERE tenant_id = ? AND user_id = ? AND read_at IS NULL{clause}", [utc_now_iso(), tid, who.id, *params])
        return {"read": True}

    # ── Summaries and reminders ────────────────────────────────────────────
    def summary_if_due(self, tid: str, cid: str, who: Actor, now: Optional[dt.datetime] = None) -> bool:
        """Once a day or week, from the chosen hour on the server's clock."""
        prefs, now = self._preferences(tid, who.id), now or dt.datetime.now()
        if prefs["digest"] == "off" or now.hour < int(prefs["digest_hour"]):
            return False
        today = now.date()
        if prefs["last_digest_on"] and (today - dt.date.fromisoformat(prefs["last_digest_on"])).days < (7 if prefs["digest"] == "weekly" else 1):
            return False
        with self.db.transaction(tid):
            changed = self.db.execute("UPDATE dms_preferences SET last_digest_on = ? WHERE tenant_id = ? AND user_id = ? AND (last_digest_on IS NULL OR last_digest_on = ?)",
                                      (today.isoformat(), tid, who.id, prefs["last_digest_on"] or ""))
            if changed.rowcount != 1:  # another request got here first
                return False
            lines = self.summary_lines(tid, cid, who)
            subject = "Your summary for " + f"{today.day} {today:%B}"
            body = "\n".join(lines) or "Nothing is waiting for you."
            self._tell(tid, cid, who.id, "summary", subject, body, "#/module/inbox", "")
            user = self.auth.get_user(tid, who.id)
            if user and self.connected("email", tid, cid):
                self._queue(tid, cid, "email", user["email"], subject, body, "summary")
        return True

    def summary_lines(self, tid: str, cid: str, who: Actor) -> List[str]:
        def count(sql: str, *params: Any) -> int:
            return int((self.db.fetchone(sql, params) or {"c": 0})["c"])

        today, lines = dt.date.today(), []
        unread = count("SELECT COUNT(*) AS c FROM dms_notifications WHERE tenant_id = ? AND user_id = ? AND read_at IS NULL", tid, who.id)
        if unread:
            lines.append(f"Unread notices: {unread}")
        if who.can("approvals.write"):
            waiting = count("SELECT COUNT(*) AS c FROM core_approval_requests WHERE tenant_id = ? AND status = 'pending' AND requested_by <> ?", tid, who.id)
            if waiting:
                lines.append(f"Waiting for approval: {waiting}")
        if who.can("finance.read") and self.has_table("fin_ar_invoices"):
            late = self.db.fetchall("SELECT grand_total, paid_amount FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ? AND due_date < ? AND status IN ('open', 'partial', 'overdue') "
                                    "AND invoice_type IN ('tax_invoice', 'debit_note')", (tid, cid, today.isoformat()))
            if late:
                lines.append(f"Late customer invoices: {len(late)}, {rupees(sum(to_decimal(r['grand_total']) - to_decimal(r['paid_amount']) for r in late))}")
        if who.can("inventory.read") and self.services.get("inventory"):
            low = len(self.services["inventory"].get_low_stock_items(tid, cid))
            if low:
                lines.append(f"Items running low: {low}")
        if who.can("dms.read"):
            expiring = len(self.list_documents(tid, cid, who, expiring=True))
            if expiring:
                lines.append(f"Documents expired or expiring within 30 days: {expiring}")
        return lines

    def _watch_expiry(self, tid: str, cid: str) -> None:
        """Tell those who manage documents once about each date that is near, checked once a day."""
        today = dt.date.today().isoformat()
        done = self.__dict__.setdefault("_expiry_checked", {})
        if done.get((tid, cid)) == today:
            return
        done[(tid, cid)] = today
        limit = (dt.date.today() + dt.timedelta(days=30)).isoformat()
        rows = self.db.fetchall("SELECT * FROM dms_documents WHERE tenant_id = ? AND company_id = ? AND status = 'active' AND expiry_date IS NOT NULL AND expiry_date <= ?", (tid, cid, limit))
        if not rows:
            return
        folders, managers = self._folders(tid, cid), self._audience(tid, None, NOTICES["document_expiring"].audience)
        for doc in rows:
            ref, links = f"{doc['id']}:{doc['expiry_date']}", self._links(tid, doc["id"])
            told = {r["user_id"] for r in self._rows("dms_notifications", tid, event="document_expiring", ref_id=ref)}
            ids = [u["id"] for u in managers if u["id"] not in told and self._may_read(self.actor(u), folders, doc, links)]
            if ids:
                self.notice(tid, cid, "document_expiring", {"title": doc["title"], "date": long_date(doc["expiry_date"])}, user_ids=ids, link=f"#/module/documents/all?open={doc['id']}", ref_id=ref)
