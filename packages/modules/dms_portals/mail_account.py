"""The company's own email account, entered in the app: for sending, and for reading what arrives when that is switched on.

The password is kept sealed, and is never sent back, logged or shown. Reading leaves the mailbox exactly as it was.
"""
from __future__ import annotations

import email
import email.policy
import html
import imaplib
import ipaddress
import logging
import re
import smtplib
import socket
import ssl
import threading
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime, localtime, make_msgid, parseaddr
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple

from packages.core.sealing import seal, unseal
from packages.modules.dms_portals import channels
from packages.modules.dms_portals.common import Actor, new_id, text, utc_now_iso

logger = logging.getLogger(__name__)
ADDRESS = re.compile(r"[^@\s<>,;\"']+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
NOT_REAL = ("local", "example", "invalid", "test", "localhost", "example.com", "example.org", "example.net", "example.in")  # set aside for made-up addresses, as in the demo companies
SMTP_PORTS, IMAP_PORTS = (587, 465), (993,)
MOST_AT_ONCE, LARGEST = 20, 15_000_000

PROVIDERS = {  # name, sending server and port, reading server, what the person needs
    "gmail": ("Gmail or Google Workspace", "smtp.gmail.com", 587, "imap.gmail.com", "Switch on 2-Step Verification in the Google account, make an app password there, and enter that instead of the usual password."),
    "zoho": ("Zoho Mail (India), own domain", "smtppro.zoho.in", 465, "imappro.zoho.in", "Switch on IMAP access in Zoho Mail's settings, and use an app password if two-step sign-in is on."),
    "other": ("Another provider", "", 587, "", "Your provider's help page lists these. Microsoft 365 and Outlook.com are ending plain passwords, so they may refuse."),
}


class Mail(NamedTuple):
    sender: str
    sender_name: str
    subject: str
    body: str
    files: Tuple[Tuple[str, str, bytes], ...]  # name, kind, content


class MailRefused(ValueError):
    """Something the person can put right."""


def real_address(address: str) -> bool:
    return bool(ADDRESS.fullmatch(address or "")) and not ("." + address.lower().rpartition("@")[2]).endswith(tuple("." + d for d in NOT_REAL))


def open_smtp(a: Dict[str, Any], password: str) -> smtplib.SMTP:
    context = ssl.create_default_context()
    if int(a["smtp_port"]) == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(a["smtp_host"], 465, timeout=20, context=context)
    else:
        server = smtplib.SMTP(a["smtp_host"], int(a["smtp_port"]), timeout=20)
    try:
        if int(a["smtp_port"]) != 465:
            server.starttls(context=context)
        server.login(a["username"] or a["address"], password)
    except Exception:
        server.close()
        raise
    return server


def open_imap(a: Dict[str, Any], password: str) -> Any:
    box = imaplib.IMAP4_SSL(a["imap_host"], int(a["imap_port"]), ssl_context=ssl.create_default_context(), timeout=30)
    try:
        box.login(a["username"] or a["address"], password)
    except Exception:
        box.shutdown()
        raise
    return box


def read_mail(raw: bytes) -> Mail:
    """Words and files of one message. A message that can't be taken apart fully gives what can be read."""
    m = email.message_from_bytes(raw, policy=email.policy.default)
    name, sender = parseaddr(str(m.get("From", "")))
    if not sender:  # a name with an unquoted comma
        sender = next((a.group() for a in ADDRESS.finditer(str(m.get("From", "")))), "")
    body, files = "", []
    part = m.get_body(preferencelist=("plain", "html"))
    if part is not None:
        try:
            body = str(part.get_content())
        except (LookupError, ValueError):
            body = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")  # type: ignore[union-attr]
        if part.get_content_type() == "text/html":
            body = re.sub(r"(?is)<(script|style).*?</\1>", "", body)
            body = re.sub(r"(?i)</t[dh]>", "\t", re.sub(r"(?i)<br[^>]*>|</(p|div|tr|li|h\d)>", "\n", body))
            body = html.unescape(re.sub(r"<[^>]+>", "", body))
    for a in m.iter_attachments():
        content = a.get_payload(decode=True)
        logo = a.get_content_maintype() == "image" and (a.get("Content-ID") or len(content or b"") < 20_000)
        if isinstance(content, bytes) and content and not logo:
            files.append((a.get_filename() or "", a.get_content_type(), content))
    return Mail(sender.strip().lower(), name.strip(), str(m.get("Subject", ""))[:300], body[:200_000], tuple(files[:10]))


class MailAccountMixin:
    """One account for each company. `mail_readers` are told of each new message and answer with what they made of it, or nothing."""

    mail_readers: List[Callable[[str, str, Mail, str], str]]
    send_in_background = True  # tests call `tick` themselves
    connect_smtp = staticmethod(open_smtp)  # tests put a stand-in here
    connect_imap = staticmethod(open_imap)

    def start_sending(self) -> None:
        """Begin sending and reading in the background, once there is something to send with."""
        if self.send_in_background and not self.services["config"].hosted_function and not self.__dict__.get("_sending"):  # type: ignore[attr-defined]
            self._sending = True
            channels.start_worker(self.tick)  # type: ignore[attr-defined]

    def _account(self, tid: str, cid: str) -> Optional[Dict[str, Any]]:
        return self._row("dms_mail_accounts", tid, company_id=cid)  # type: ignore[attr-defined]

    def _secret(self, tid: str, account: Dict[str, Any]) -> str:
        try:
            return unseal(self.services["config"].jwt_secret, f"mail:{tid}", account["password_sealed"])  # type: ignore[attr-defined]
        except ValueError:
            raise MailRefused("The saved email password can't be read on this computer. Enter it again") from None

    def connected(self, channel: str, tid: str, cid: str) -> bool:
        return channels.connected(channel) or (channel == "email" and bool(self._account(tid, cid)))

    def mail_account(self, tid: str, cid: str) -> Dict[str, Any]:
        """The account without its password."""
        a = self._account(tid, cid)
        taken = self._rows("dms_mail_taken", tid, "created_at DESC, id", company_id=cid)[:20] if a else []  # type: ignore[attr-defined]
        shown = ("address", "from_name", "provider", "smtp_host", "smtp_port", "username", "imap_host", "imap_port", "folder", "checked_at", "read_error", "looked_at")
        return {"connected": bool(a) or channels.connected("email"), "by_server": not a and channels.connected("email"), "account": {**{k: a[k] for k in shown}, "read_on": bool(a["read_on"])} if a else None,
                "providers": [{"id": k, "name": p[0], "smtp_host": p[1], "smtp_port": p[2], "imap_host": p[3], "help": p[4]} for k, p in PROVIDERS.items()],
                "taken": [{k: t[k] for k in ("sender", "subject", "outcome", "created_at")} for t in taken]}

    def save_mail_account(self, tid: str, cid: str, who: Actor, data: Dict[str, Any]) -> Dict[str, Any]:
        """Keep an account once it has let us sign in. Nothing is sent to find that out."""
        before = self._account(tid, cid)
        provider = text(data.get("provider")) or "other"
        if provider not in PROVIDERS:
            raise ValueError("Choose the provider")
        _, smtp_host, smtp_port, imap_host, _ = PROVIDERS[provider]
        a: Dict[str, Any] = {"address": text(data.get("address")).lower(), "from_name": text(data.get("from_name"), 100), "provider": provider, "username": text(data.get("username"), 200), "read_on": int(bool(data.get("read_on"))), "folder": text(data.get("folder"), 200) or "INBOX",
                             "smtp_host": smtp_host or text(data.get("smtp_host"), 200).lower(), "imap_host": imap_host or text(data.get("imap_host"), 200).lower()}
        try:
            a["smtp_port"], a["imap_port"] = smtp_port if smtp_host else int(data.get("smtp_port") or 587), int(data.get("imap_port") or 993)
        except (TypeError, ValueError):
            raise ValueError("A port is a number, such as 587") from None
        if not ADDRESS.fullmatch(a["address"]):
            raise ValueError("Enter the email address")
        if any(ord(c) < 32 or c in '"\\' for c in a["from_name"] + a["username"] + a["folder"]) or not (a["username"] + a["folder"]).isascii():
            raise ValueError("The name, sign-in name or folder has a character that a mail server can't take")
        if a["smtp_port"] not in SMTP_PORTS or a["imap_port"] not in IMAP_PORTS:
            raise ValueError("Sending needs port 587 or 465, and reading needs 993, so that the password travels encrypted")
        hosts = [a["smtp_host"], *([a["imap_host"]] if a["read_on"] else [])]
        for host in hosts:
            self._check_host(host)
        password = str(data.get("password") or "")
        if provider == "gmail":
            password = password.replace(" ", "")  # Google shows app passwords in groups of four
        if not password:
            # A saved password only ever goes back to the servers it was entered for.
            if not before or any(before[k] != a[k] for k in ("address", "username", "smtp_host")) or (a["read_on"] and before["imap_host"] not in ("", a["imap_host"])):
                raise ValueError("Enter the password")
            password = self._secret(tid, before)
        self._try(lambda: self.connect_smtp(a, password).quit(), "sending")
        place: Dict[str, Any] = {k: before[k] if before else d for k, d in (("uid_validity", ""), ("last_uid", 0), ("looked_at", 0))}
        if a["read_on"]:
            def start() -> Tuple[str, int]:
                box = self.connect_imap(a, password)
                try:
                    return self._newest(box, a["folder"])
                finally:
                    _leave(box)
            validity, newest = self._try(start, "reading")
            if not before or not before["read_on"] or before["uid_validity"] != validity or before["folder"] != a["folder"] or before["address"] != a["address"]:
                place = {"uid_validity": validity, "last_uid": newest, "looked_at": 0}  # older mail is left alone
        with self.db.transaction(tid):  # type: ignore[attr-defined]
            self.db.execute("DELETE FROM dms_mail_accounts WHERE tenant_id = ? AND company_id = ?", (tid, cid))  # type: ignore[attr-defined]
            self._insert("dms_mail_accounts", {"id": new_id("mac"), "tenant_id": tid, "company_id": cid, **a, **place, "password_sealed": seal(self.services["config"].jwt_secret, f"mail:{tid}", password),  # type: ignore[attr-defined]
                                               "checked_at": "", "read_error": "", "updated_by": who.id, "updated_at": utc_now_iso()})
            self._log(tid, who.id, "mail_account_saved", "dms_mail_account", cid, {"address": a["address"], "reads": bool(a["read_on"])})  # type: ignore[attr-defined]
        self.start_sending()
        return self.mail_account(tid, cid)

    def remove_mail_account(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        with self.db.transaction(tid):  # type: ignore[attr-defined]
            self.db.execute("DELETE FROM dms_mail_accounts WHERE tenant_id = ? AND company_id = ?", (tid, cid))  # type: ignore[attr-defined]
            if not channels.connected("email"):
                self.db.execute("UPDATE dms_outbox SET status = 'not_connected' WHERE tenant_id = ? AND company_id = ? AND channel = 'email' AND status = 'waiting'", (tid, cid))  # type: ignore[attr-defined]
            self._log(tid, who.id, "mail_account_removed", "dms_mail_account", cid)  # type: ignore[attr-defined]
        return self.mail_account(tid, cid)

    def _check_host(self, host: str) -> None:
        if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?", host):
            raise ValueError("Enter the mail server, such as smtp.yourcompany.in")
        if not self.services["config"].is_saas:  # type: ignore[attr-defined]
            return  # a company's own server may well be on its own network
        try:
            found = {row[4][0] for row in socket.getaddrinfo(host, None)}
        except OSError:
            raise ValueError(f"There is no server called {host}") from None
        if not found or any(not ipaddress.ip_address(ip.split("%")[0]).is_global for ip in found):
            raise ValueError(f"{host} is not a public mail server")

    @staticmethod
    def _try(action: Callable[[], Any], what: str) -> Any:
        try:
            return action()
        except MailRefused:
            raise
        except imaplib.IMAP4.abort:  # a kind of IMAP4.error, but the connection broke and the password is not to blame
            raise MailRefused(f"The mail server for {what} broke off. Try again in a minute") from None
        except (smtplib.SMTPAuthenticationError, imaplib.IMAP4.error):
            raise MailRefused(f"The mail server for {what} did not accept the address and password. Many providers want an app password here") from None
        except ssl.SSLError:
            raise MailRefused(f"The mail server for {what} could not prove who it is, so the password was not sent") from None
        except (OSError, smtplib.SMTPException):
            raise MailRefused(f"The mail server for {what} could not be reached. Check its name, the port and the internet connection") from None

    # ── Sending ───────────────────────────────────────────────────────────
    def send_email(self, tid: str, cid: str, recipient: str, subject: str, body: str, event: str) -> str:
        """Put an email in the queue, which goes out within a minute. Returns its id, or nothing when it can't go anywhere."""
        if not self.connected("email", tid, cid) or not real_address(recipient):
            return ""
        mail_id = new_id("out")
        self._insert("dms_outbox", {"id": mail_id, "tenant_id": tid, "company_id": cid, "channel": "email", "recipient": recipient, "subject": subject[:300], "body": body, "event": event, "status": "waiting", "created_at": utc_now_iso()})  # type: ignore[attr-defined]
        return mail_id

    def _deliver(self, row: Dict[str, Any]) -> None:
        a = self._account(row["tenant_id"], row["company_id"]) if row["channel"] == "email" else None
        if not a:
            channels.send(row["channel"], row)
            return
        mail = EmailMessage()
        user, _, domain = a["address"].rpartition("@")
        mail["From"] = Address(a["from_name"], user, domain)
        mail["To"], mail["Subject"] = row["recipient"], " ".join(row["subject"].split())
        mail["Date"], mail["Message-ID"] = format_datetime(localtime()), make_msgid(domain=domain)  # without these, mail is often taken for junk
        mail.set_content(row["body"] or row["subject"], cte="quoted-printable")
        server = self._try(lambda: self.connect_smtp(a, self._secret(row["tenant_id"], a)), "sending")
        with server:
            server.send_message(mail)

    def try_mail(self, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
        """One email to the person who asks for it, at once."""
        user = self.auth.get_user(tid, who.id) or {}  # type: ignore[attr-defined]
        if not self._account(tid, cid):
            raise ValueError("Connect an email account first")
        if not real_address(user.get("email", "")):
            raise ValueError("Your own sign-in address is not a real email address, so a test can't reach you")
        self._deliver({"tenant_id": tid, "company_id": cid, "channel": "email", "recipient": user["email"], "subject": "Test from TarasAI", "body": "Emails from TarasAI work."})
        return {"sent_to": user["email"]}

    # ── Reading ───────────────────────────────────────────────────────────
    @staticmethod
    def _newest(box: Any, folder: str) -> Tuple[str, int]:
        state, _ = box.select(f'"{folder}"', readonly=True)
        if state != "OK":
            raise MailRefused(f"The mailbox has no folder called {folder}")
        validity = str((box.response("UIDVALIDITY")[1] or [b""])[0] or b"", "ascii")
        following = str((box.response("UIDNEXT")[1] or [b""])[0] or b"", "ascii")
        if following.isdigit():
            return validity, int(following) - 1
        _, found = box.uid("SEARCH", None, "ALL")  # a few servers leave the next number out
        return validity, max((int(u) for u in (found[0] or b"").split()), default=0)

    def read_new_mail(self, tid: str, cid: str) -> int:
        """Show each message that came since the last time to the readers. Returns how many something was made of."""
        a = self._account(tid, cid)
        if not a or not a["read_on"]:
            return 0
        lock = self.__dict__.setdefault("_mail_locks", {}).setdefault((tid, cid), threading.Lock())
        if not lock.acquire(blocking=False):
            return 0
        taken, problem = 0, ""
        try:
            box = self._try(lambda: self.connect_imap(a, self._secret(tid, a)), "reading")
            try:
                validity, newest = self._newest(box, a["folder"])
                last = int(a["last_uid"]) if validity == a["uid_validity"] else newest  # the mailbox was rebuilt, so begin again from now
                if validity != a["uid_validity"]:
                    self._update("dms_mail_accounts", tid, a["id"], {"uid_validity": validity, "last_uid": newest})  # type: ignore[attr-defined]
                _, found = box.uid("SEARCH", None, f"UID {last + 1}:*")
                for uid in sorted(u for u in (int(x) for x in (found[0] or b"").split()) if u > last)[:MOST_AT_ONCE]:
                    taken += self._show(tid, cid, a, box, uid)
            finally:
                _leave(box)
        except Exception as exc:
            if not isinstance(exc, MailRefused):
                logger.warning("Reading the mailbox failed: %s", type(exc).__name__)
            problem = str(exc) if isinstance(exc, MailRefused) else "The mailbox could not be read. It is tried again in a few minutes"
        finally:
            lock.release()
        self._update("dms_mail_accounts", tid, a["id"], {"checked_at": utc_now_iso(), "read_error": problem})  # type: ignore[attr-defined]
        return taken

    def _show(self, tid: str, cid: str, a: Dict[str, Any], box: Any, uid: int) -> int:
        """One message, looked at once. A message that breaks a reader is noted and never holds up the next one."""
        outcomes: List[str] = []
        sender = subject = ""
        _, size = box.uid("FETCH", str(uid), "(RFC822.SIZE)")
        found = re.search(rb"RFC822\.SIZE (\d+)", size[0] if size and isinstance(size[0], bytes) else b"")
        if found and int(found.group(1)) > LARGEST:
            outcomes = ["A message over 15 MB was not read. Look at it in your mailbox"]
        elif found:
            _, parts = box.uid("FETCH", str(uid), "(BODY.PEEK[])")  # PEEK leaves it unread
            raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), b"")
            try:
                mail = read_mail(raw)
                sender, subject = mail.sender, mail.subject
                if raw and sender != a["address"]:
                    outcomes = [o for o in (reader(tid, cid, mail, a["updated_by"]) for reader in self.mail_readers) if o]
            except Exception as exc:
                known = isinstance(exc, (ValueError, KeyError))
                if not known:
                    logger.exception("A message could not be taken in")
                outcomes = [f"Not taken in. {exc.args[0]}" if known and exc.args else "Not taken in. Something went wrong in the program"]
        with self.db.transaction(tid):  # type: ignore[attr-defined]
            self.db.execute("UPDATE dms_mail_accounts SET last_uid = ?, looked_at = looked_at + 1 WHERE tenant_id = ? AND id = ? AND last_uid < ?", (uid, tid, a["id"], uid))  # type: ignore[attr-defined]
            for o in outcomes:
                self._insert("dms_mail_taken", {"id": new_id("mtk"), "tenant_id": tid, "company_id": cid, "sender": sender[:200], "subject": subject, "outcome": o[:400], "created_at": utc_now_iso()})  # type: ignore[attr-defined]
        return len(outcomes)

    def read_all_mail(self) -> None:
        for a in self.db.fetchall("SELECT tenant_id, company_id FROM dms_mail_accounts WHERE read_on = 1"):  # type: ignore[attr-defined]
            self.read_new_mail(a["tenant_id"], a["company_id"])


def _leave(box: Any) -> None:
    try:
        box.logout()
    except Exception:  # the connection may already be gone
        pass
