"""Reads a purchase order from rows or plain text. The same input always gives the same answer, and nothing here uses AI.

Everything returned is only what the document says. It is checked against the company's own records elsewhere.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

MAX_LINES = 300
MAX_TEXT = 200_000
MAX_AMOUNT = Decimal("1000000000")

UNITS = {
    "PCS": "pcs pc piece pieces no nos number numbers ea each unit units", "SET": "set sets", "KG": "kg kgs kilo kilos kilogram kilograms",
    "GM": "gm gms gram grams", "LTR": "ltr ltrs litre litres liter liters", "MTR": "mtr mtrs metre metres meter meters", "BOX": "box boxes bx",
    "DZ": "dz dzn dozen dozens doz", "PKT": "pkt pkts packet packets pack packs", "TON": "ton tons tonne tonnes mt", "PAIR": "pair pairs", "ROLL": "roll rolls",
}
UNIT_OF = {word: unit for unit, words in UNITS.items() for word in words.split()}
_UNIT = "|".join(sorted(UNIT_OF, key=len, reverse=True))

COLUMNS = {
    "code": "code itemcode itemno itemnumber partno partnumber partcode part materialcode materialno productcode productno sku yourcode yourpartno yourpartnumber youritemcode "
            "supplierpartno supplierpartnumber suppliercode vendorpartno vendorpartnumber ourcode ourpartno ourpartnumber ouritemcode customerpartno customerpartnumber catno catalogueno articleno article modelno model",
    "description": "description itemdescription itemname item items particulars product productname productdescription material materialdescription goods descriptionofgoods details name itemdetails",
    "qty": "qty quantity orderqty orderedqty qtyordered orderquantity orderedquantity reqqty requiredqty",
    "unit": "uom unit units per unitofmeasure",
    "price": "rate price unitprice unitrate basicrate basicprice rateperunit priceperunit netrate rateunit priceunit",
    "tax": "gst gstrate tax taxrate igst gstpercent",
    "amount": "amount value total linetotal netamount lineamount linevalue taxablevalue taxableamount totalamount totalvalue basicamount",
    "date": "deliverydate requiredby requireddate requiredon needby neededby duedate deliveryby schedule scheduledate delivery deliverby",
    "skip": "sno slno srno sl sr no hsn hsncode hsnsac discount disc remarks",
}
COLUMN_OF = {name: field for field, names in COLUMNS.items() for name in names.split()}

_DAY = r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?[\s\-]*[A-Za-z]{3,9}[,\s\-]+\d{2,4})"
_NUM = r"\d[\d,]*(?:\.\d+)?"
_MONEY = rf"(?:rs\.?|inr|₹)?\s*({_NUM})"
_ID = r"([A-Za-z0-9][A-Za-z0-9/\-_.]*)"
_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b")
_PO_NUMBER = [
    re.compile(rf"\b(?:p\.?\s?o\.?|purchase\s+order|order)\s*(?:no|number|num|ref)\b\.?\s*[:#\-]*\s*{_ID}", re.I),
    re.compile(rf"\b(?:p\.?\s?o\.?|purchase\s+order)\s*[:#]\s*{_ID}", re.I),
    re.compile(rf"\b(?:purchase\s+order|p\.?o\.?)[\s\-]+{_ID}", re.I),
]
_NEEDED = re.compile(rf"(?:deliver(?:y|ed)?(?:\s+\w+)?\s*(?:date|by|before|on)|require[ds]?\s+(?:by|on|date|before)|need(?:ed)?\s+(?:by|on|before)|due\s+date|on\s+or\s+before|latest\s+by|\bby)\s*[:\-]*\s*{_DAY}", re.I)
_PO_DATE = re.compile(rf"(?:(?:p\.?\s?o\.?|purchase\s+order|order)\s*)?\b(?:date|dated|dt)\b\.?\s*[:\-]*\s*{_DAY}", re.I)
_WITHIN = re.compile(r"(?:within|in)\s+(\d{1,3})\s+(?:working\s+)?days", re.I)
_TOTAL = re.compile(rf"\b(grand\s+total|total\s+order\s+value|order\s+value|total\s+value|total\s+amount|net\s+total|total)\b[^\d₹]*{_MONEY}\s*(?:/-)?\s*$", re.I)
_CUSTOMER = re.compile(r"^\W*(?:buyer|customer|from|company|bill\s*to|firm|party|ordered\s+by)(?:\s+name)?\s*[:\-]\s*(.+)$", re.I)
_SHIP = re.compile(r"^\W*(?:ship\s*to|deliver\s*to|delivery\s+(?:address|at|to)|consignee)\s*[:\-]\s*(.+)$", re.I)
_TABLE_END = re.compile(r"^\W*(?:sub\s*-?\s*total|grand\s+total|total|cgst|sgst|igst|gst|round|freight|amount\s+in\s+words|rupees|terms|note|payment|delivery|authori[sz]ed)\b", re.I)
_PRICE = re.compile(rf"(?:@|\bat\b|\brate\b|\bprice\b)\s*[:\-]?\s*{_MONEY}\s*(?:/-)?(?:\s*(?:each|(?:per|/)\s*[a-z]+))?", re.I)
_QTY_UNIT = re.compile(rf"(?<![\w.])({_NUM})\s*({_UNIT})\b\.?(?:\s+of\b)?", re.I)


# ── Cells ─────────────────────────────────────────────────────────────────
def amount(value: Any) -> Optional[Decimal]:
    """A number of zero or more from a cell such as '₹ 5,250.00/-' or '18%'. None when it isn't one."""
    text = re.sub(r"(?i)\brs\.?|\binr\b|₹|/-|%|,|\s", "", str(value if value is not None else ""))
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return None
    try:
        found = Decimal(text)
    except InvalidOperation:
        return None
    return found if found <= MAX_AMOUNT else None


def quantity(value: Any) -> Tuple[Optional[Decimal], str]:
    """'20 Nos' gives 20 and PCS."""
    text = str(value or "").strip()
    hit = re.fullmatch(rf"({_NUM})\s*([A-Za-z]+)?\.?", text)
    if not hit:
        return None, ""
    return amount(hit[1]), unit(hit[2]) if hit[2] else ""


def unit(value: Any) -> str:
    word = re.sub(r"[^a-z]", "", str(value or "").lower())
    return UNIT_OF.get(word, word.upper()[:12])


def day(value: Any) -> str:
    """A date as 2026-12-31, or nothing. Day comes before month, as written in India."""
    text = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", str(value or "").strip(), flags=re.I)
    if re.fullmatch(r"\d{5}(\.0+)?", text):  # how Excel stores a date
        found = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(text)))
        return found.isoformat() if 2000 <= found.year <= 2100 else ""
    text = re.sub(r"[\s,./\-]+", "-", text).strip("-")
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d-%m-%y", "%d-%b-%Y", "%d-%B-%Y", "%d-%b-%y", "%d-%B-%y"):
        try:
            found = dt.datetime.strptime(text, pattern).date()
        except ValueError:
            continue
        return found.isoformat() if 2000 <= found.year <= 2100 else ""
    return ""


def _column(cell: str) -> str:
    plain = re.sub(r"\([^)]*\)|\b(inr|rs)\b\.?", "", cell.lower())
    return COLUMN_OF.get(re.sub(r"[^a-z]", "", plain), "")


# ── Text to rows ──────────────────────────────────────────────────────────
def _split(text: str, how: str) -> List[List[str]]:
    lines = text.splitlines()
    if how in ",;":
        return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=how)]
    pattern = {"tab": r"\t", "pipe": r"\|", "spaces": r"\s{2,}|\t"}[how]
    if how == "pipe":
        lines = [re.sub(r"^\s*\||\|\s*$", "", line) for line in lines]
    elif how == "spaces":
        lines = [line.strip() for line in lines]
    return [[c.strip() for c in re.split(pattern, line)] for line in lines]


def text_rows(text: str) -> List[List[str]]:
    """Split text the way that shows the widest table heading. Without a table, each line is one cell."""
    best: List[List[str]] = [[line.strip()] for line in text.splitlines()]
    width = 0
    for how in ("tab", "pipe", "spaces", ",", ";"):
        rows = _split(text, how)
        _, places = _heading(rows)
        if len(places) > width:
            best, width = rows, len(places)
    return best


def _heading(rows: List[List[str]]) -> Tuple[int, List[Tuple[str, int]]]:
    """The row with the most known column names that has a quantity and something to name the item by."""
    best: Tuple[int, List[Tuple[str, int]]] = (-1, [])
    for i, row in enumerate(rows[:120]):
        places: List[Tuple[str, int]] = []
        for at, cell in enumerate(row):
            field = _column(cell)
            if field and (field in ("code", "skip") or field not in {f for f, _ in places}):
                places.append((field, at))
        fields = {f for f, _ in places}
        if "qty" in fields and fields & {"code", "description"} and len(places) > len(best[1]):
            best = (i, places)
    return best


# ── The document ──────────────────────────────────────────────────────────
def read_text(text: str) -> Dict[str, Any]:
    return read_rows(text_rows(text[:MAX_TEXT]))


def read_rows(rows: List[List[str]]) -> Dict[str, Any]:
    rows = [[re.sub(r"\s+", " ", str(c)).strip() for c in row] for row in rows]
    flat = [" ".join(c for c in row if c) for row in rows]
    start, places = _heading(rows)
    lines, skipped, end = _table(rows, flat, start, places) if start >= 0 else ([], [], -1)
    around = [line for i, line in enumerate(flat) if line and not (start <= i < end)]
    found = _fields(around)
    if not lines:
        lines = _loose_lines(around)
    return {**found, "lines": lines[:MAX_LINES], "skipped": skipped + [ln["raw"] for ln in lines[MAX_LINES:]]}


def _table(rows: List[List[str]], flat: List[str], start: int, places: List[Tuple[str, int]]) -> Tuple[List[Dict[str, Any]], List[str], int]:
    lines: List[Dict[str, Any]] = []
    skipped: List[str] = []
    fields = {f: at for f, at in reversed(places) if f not in ("code", "skip")}
    code_columns = [at for f, at in places if f == "code"]
    i = start + 1
    for i in range(start + 1, len(rows)):
        row = rows[i]
        if not flat[i] or re.fullmatch(r"[\s\-=_+|.*]+", flat[i]):
            continue
        if _TABLE_END.match(flat[i]):
            return lines, skipped, i

        def cell(field: str) -> str:
            at = fields.get(field, -1)
            return row[at] if 0 <= at < len(row) else ""

        qty, own_unit = quantity(cell("qty"))
        codes = [row[at] for at in code_columns if at < len(row) and row[at]]
        name = cell("description")
        if qty is None or not (codes or name):
            filled = [c for c in row if c]
            if lines and filled == [name]:  # a description that runs on to the next row
                lines[-1]["description"] = f"{lines[-1]['description']} {name}"[:400]
                lines[-1]["raw"] = f"{lines[-1]['raw']} {name}"[:500]
            else:
                skipped.append(flat[i][:300])
            continue
        lines.append({
            "raw": flat[i][:500], "codes": [c[:80] for c in codes], "description": name[:400], "qty": qty, "unit": own_unit or unit(cell("unit")),
            "price": amount(cell("price")), "tax_rate": amount(cell("tax")), "amount": amount(cell("amount")), "needed_by": day(cell("date")),
        })
    else:
        i += 1
    return lines, skipped, i


def _loose_lines(flat: List[str]) -> List[Dict[str, Any]]:
    """Orders written as sentences, such as '20 nos Monoblock Pump 1HP @ 5250'."""
    out = []
    for text in flat:
        parts = re.split(r";|,(?=\s*\d+\s*[A-Za-z])|\band\b(?=\s*\d)", text)
        parts = parts if all(_QTY_UNIT.search(p) for p in parts) else [text]
        for part in parts:
            price = _PRICE.search(part)
            rest = part[:price.start()] + " " + part[price.end():] if price else part
            due = _NEEDED.search(rest)
            rest = rest[:due.start()] + " " + rest[due.end():] if due else rest
            rest = re.sub(r"^\s*(?:\d{1,3}[.)]\s+|[-*•]\s*)", "", rest)
            hits = list(_QTY_UNIT.finditer(rest))
            if len(hits) != 1:
                continue
            before, after = rest[:hits[0].start()], rest[hits[0].end():]
            before = re.sub(r"(?i)\b(qty|quantity)\b\s*[:\-]?\s*$", "", before)
            name = after if len(after.strip(" -:,.")) > 2 else before
            name = re.sub(r"\s+", " ", name).strip(" -:–,.")
            if len(name) < 3 or not re.search(r"[A-Za-z]{2}", name):
                continue
            out.append({"raw": part.strip()[:500], "codes": [name[:80]], "description": name[:400], "qty": amount(hits[0][1]), "unit": unit(hits[0][2]),
                        "price": amount(price[1]) if price else None, "tax_rate": None, "amount": None, "needed_by": day(due[1]) if due else ""})
    return out


def _fields(flat: List[str]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"po_number": "", "po_date": "", "needed_by": "", "customer_name": "", "ship_to": "", "total": None, "currency": "INR"}
    whole = "\n".join(flat)
    out["gstins"] = list(dict.fromkeys(_GSTIN.findall(whole.upper())))
    for pattern in _PO_NUMBER:
        hit = next((h for h in pattern.finditer(whole) if re.search(r"\d", h[1])), None)
        if hit:
            out["po_number"] = hit[1].rstrip(".-/")[:60]
            break
    rank = 0
    for line in flat:
        due = _NEEDED.search(line)
        if due and not out["needed_by"] and not re.search(r"payment|valid", line, re.I):
            out["needed_by"] = day(due[1])
        dated = _PO_DATE.search(line[:due.start()] + line[due.end():] if due else line)
        if dated and not out["po_date"] and not re.search(r"delivery\s*date|due\s*date|valid", line[:dated.end()], re.I):
            out["po_date"] = day(dated[1])
        name, ship, total = _CUSTOMER.match(line), _SHIP.match(line), _TOTAL.search(line)
        if name and not out["customer_name"]:
            out["customer_name"] = name[1][:200]
        if ship and not out["ship_to"]:
            out["ship_to"] = ship[1][:400]
        if total:
            weight = 1 if total[1].lower() == "total" else 3 if "grand" in total[1].lower() else 2
            if weight >= rank:
                rank, out["total"] = weight, amount(total[2])
    within = next((w for line in flat if re.search(r"deliver|dispatch|supply|need|require", line, re.I) and not re.search(r"payment", line, re.I) for w in [_WITHIN.search(line)] if w), None)
    if within and not out["needed_by"]:
        since = dt.date.fromisoformat(out["po_date"]) if out["po_date"] else dt.date.today()
        out["needed_by"] = (since + dt.timedelta(days=int(within[1]))).isoformat()
    foreign = re.search(r"\b(USD|EUR|GBP|AED|SGD)\b|([$€£])", whole)
    if foreign:
        out["currency"] = foreign[1] or {"$": "USD", "€": "EUR", "£": "GBP"}[foreign[2]]
    return out
