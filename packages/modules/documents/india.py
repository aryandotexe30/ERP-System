from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from packages.core.utils import round_money

GST_STATES = {
    "01": "Jammu and Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand",
    "06": "Haryana", "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim",
    "12": "Arunachal Pradesh", "13": "Nagaland", "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya",
    "18": "Assam", "19": "West Bengal", "20": "Jharkhand", "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh",
    "24": "Gujarat", "26": "Dadra and Nagar Haveli and Daman and Diu", "27": "Maharashtra", "29": "Karnataka",
    "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman and Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory",
}

_ONES = (
    "Zero One Two Three Four Five Six Seven Eight Nine Ten Eleven Twelve Thirteen Fourteen Fifteen Sixteen "
    "Seventeen Eighteen Nineteen"
).split()
_TENS = "_ _ Twenty Thirty Forty Fifty Sixty Seventy Eighty Ninety".split()
_GSTIN = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]")
_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def state_label(code: Any) -> str:
    key = str(code or "").strip().zfill(2)
    return f"{GST_STATES[key]} ({key})" if key in GST_STATES else ""


def gstin_check_digit(first_14: str) -> str:
    total = 0
    for i, ch in enumerate(first_14):
        product = _GSTIN_CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return _GSTIN_CHARS[(36 - total % 36) % 36]


def validate_gstin(value: Any) -> str:
    """Return the cleaned GSTIN, or raise ValueError. An empty value is allowed (unregistered party)."""
    gstin = re.sub(r"\s", "", str(value or "")).upper()
    if not gstin:
        return ""
    if not _GSTIN.fullmatch(gstin) or gstin[:2] not in GST_STATES:
        raise ValueError(f"'{gstin}' is not a valid GSTIN. It should have 15 characters, like 27ABCDE1234F1Z5")
    if gstin_check_digit(gstin[:14]) != gstin[14]:
        raise ValueError(f"GSTIN '{gstin}' has a typing mistake: its last character does not match the rest")
    return gstin


def _below_hundred(n: int) -> str:
    if n < 20:
        return _ONES[n]
    return _TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else "")


def _whole_in_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    if n >= 10_000_000:
        parts.append(f"{_whole_in_words(n // 10_000_000)} Crore")
        n %= 10_000_000
    for size, word in ((100_000, "Lakh"), (1_000, "Thousand"), (100, "Hundred")):
        if n >= size:
            parts.append(f"{_below_hundred(n // size)} {word}")
            n %= size
    if n:
        parts.append(_below_hundred(n))
    return " ".join(parts)


def rupees_in_words(amount: Any) -> str:
    value = abs(round_money(amount))
    rupees = int(value)
    paise = int((value - rupees) * Decimal("100"))
    words = f"Rupees {_whole_in_words(rupees)}"
    if paise:
        words += f" and {_below_hundred(paise)} Paise"
    return f"{words} Only"
