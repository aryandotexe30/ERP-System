"""Finds customers' purchase orders among the messages in the company's mailbox.

Only what reads like an order is taken. An email proves nothing about who sent it, so such an order never goes ahead without a person.
"""
from __future__ import annotations

import base64
import re
from typing import Any, Dict, List

from packages.modules.po_automation import reading
from packages.modules.po_automation.advice import AdviceMixin
from packages.modules.po_automation.matching import plain
from packages.modules.po_automation.orders import MAX_FILE, file_type

_ORDER = re.compile(r"purchase\s*[-_]?\s*order|\bp\.?\s?o\.?\s*(?:no|number|num|ref|#|:|-?\s*\d)|\b(?:po|p\.o\.)\b|work\s*order|supply\s*order|\border\s*(?:form|sheet|no|number)\b|\b(?:our|new|please find|attached|placing(?: an)?)\s+(?:\w+\s+)?order\b", re.I)
_OTHER = re.compile(r"\b(?:tax\s*invoice|proforma|pro-forma|invoice|quotation|quote|statement\s+of\s+account|delivery\s+challan|credit\s+note|debit\s+note|payment\s+advice|receipt|newsletter|unsubscribe)\b", re.I)
_QUOTED = re.compile(r"^(?:>.*|On .{5,120} wrote:\s*|-+\s*Original Message\s*-+)$", re.I | re.M)


class MailboxMixin(AdviceMixin):
    def from_mail(self, tid: str, cid: str, mail: Any, user_id: str) -> str:
        """Take in the orders of one message. Returns what was made of it, or nothing when it holds no order."""
        sender = mail.sender.lower()
        if self._is_supplier(tid, cid, sender):
            return ""  # their papers carry our own order numbers
        user = self.auth.get_user(tid, user_id) or {"id": user_id, "permissions": [], "roles": []}
        about, said, numbers = f"{mail.subject}\n{mail.body[:2000]}", [], set()  # type: ignore[var-annotated]

        def take(data: Dict[str, Any], number: str) -> None:
            if number and plain(number) in numbers:
                return  # the same order as a PDF and as a sheet
            numbers.add(plain(number))
            order = self.take_in(tid, cid, data, user, "email", sender)
            said.append(f"Already here as {order['ref_no']}" if order.get("already_here") else f"Taken in as {order['ref_no']}")
        # Files that can be read here come before pictures, and the words of the message only count when no file was an order.
        files: List[Any] = []
        for name, _, raw in mail.files:
            try:
                kind = file_type(raw, name)
            except ValueError:
                if _ORDER.search(f"{mail.subject}\n{name}"):
                    said.append(f"{name or 'A file'} can't be read here. Add it by hand")
                continue
            if len(raw) > MAX_FILE:
                if _ORDER.search(f"{mail.subject}\n{name}"):
                    said.append(f"{name or 'A file'} is over 5 MB. Add it by hand")
                continue
            try:
                doc, words = self._read_here(raw, "", name, kind)
            except ValueError:
                doc, words = None, ""
            files.append((doc is None, name, raw, doc, words))
        for blind, name, raw, doc, words in sorted(files, key=lambda f: f[0]):
            if blind:
                wanted = not numbers and bool(_ORDER.search(f"{about}\n{name}")) and not _OTHER.search(f"{mail.subject}\n{name}")
            else:
                wanted = self._is_order(tid, cid, doc, f"{name}\n{words}", mail.subject)
            if wanted:
                take({"filename": name or "order", "content_base64": base64.b64encode(raw).decode()}, doc["po_number"] if doc else "")
        if not numbers:
            text = mail.body
            first = _QUOTED.search(text)
            if first and "forwarded" not in text[:first.start() + 200].lower():
                text = text[:first.start()]
            doc = reading.read_text(text) if text.strip() else None
            if doc and doc["po_number"] and self._is_order(tid, cid, doc, text, mail.subject):
                take({"text": text}, doc["po_number"])
        return ". ".join(dict.fromkeys(said))

    def _is_order(self, tid: str, cid: str, doc: Dict[str, Any], words: str, subject: str) -> bool:
        if not doc["lines"] or not (doc["po_number"] or _ORDER.search(f"{subject}\n{words}")):
            return False
        ours = doc["po_number"] and self._rows("proc_purchase_orders", tid, company_id=cid, po_no=doc["po_number"])
        heading = "\n".join([subject, *[ln for ln in words.splitlines() if ln.strip()][:12]])
        other = _OTHER.search(heading) and not re.search(r"purchase\s*[-_]?\s*order|\bp\.?\s?o\.?\b", heading, re.I)
        return not ours and not other

    def _is_supplier(self, tid: str, cid: str, sender: str) -> bool:
        def known(table: str) -> bool:
            return any(str(r["email"] or "").strip().lower() == sender for r in self._rows(table, tid, company_id=cid))
        return bool(sender) and known("proc_vendors") and not known("sales_customers")
