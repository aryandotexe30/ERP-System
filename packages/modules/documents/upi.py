"""The UPI payment code on an invoice. A customer's UPI app reads it and fills in who to pay, how much and what for."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional
from urllib.parse import quote

from packages.core.utils import round_money
from packages.modules.documents import qr

LONGEST = qr.capacity(max(qr.BLOCKS))


def valid_id(upi_id: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9._-]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}", upi_id))


def payment_link(upi_id: str, name: str, amount: Any, invoice_no: str) -> str:
    """The standard UPI link. A long name is cut short, never the amount or the invoice number."""
    def link(payee: str) -> str:
        return f"upi://pay?pa={quote(upi_id, safe='@')}&pn={quote(payee)}&am={round_money(amount)}&cu=INR&tn={quote(f'Invoice {invoice_no}')}"

    while name and len(link(name.strip())) > LONGEST:
        name = name[:-1]
    return link(name.strip())


def payment_qr(upi_id: str, name: str, amount: Any, invoice_no: str) -> Optional[Dict[str, Any]]:
    """The QR as rows of 0 and 1 with its link, or None when there is no usable UPI ID to pay to."""
    if not valid_id(upi_id):
        return None
    link = payment_link(upi_id, name, amount, invoice_no)
    if len(link) > LONGEST:
        return None
    return {"link": link, "rows": ["".join(map(str, row)) for row in qr.encode(link)]}
