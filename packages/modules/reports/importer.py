from __future__ import annotations

import base64
import csv
import datetime as dt
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Optional, Tuple
from xml.etree import ElementTree

from packages.core.utils import to_decimal, today_iso
from packages.modules.documents.india import GST_STATES, validate_gstin

MAX_BYTES = 5_000_000
MAX_ROWS = 5000
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


# ── Reading a file ────────────────────────────────────────────────────────
def read_rows(name: str, content_base64: str) -> List[List[str]]:
    try:
        raw = base64.b64decode(content_base64, validate=True)
    except ValueError:
        raise ValueError("The file did not arrive whole. Choose it again")
    if not raw:
        raise ValueError("The file is empty")
    if len(raw) > MAX_BYTES:
        raise ValueError("The file is over 5 MB. Split it into smaller files")
    if raw[:2] == b"PK":
        return _read_xlsx(raw)
    if name.lower().endswith((".xls", ".xlsb")) or raw[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("This is an old Excel format. In Excel, choose Save As and pick Excel Workbook (.xlsx) or CSV")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    first = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    return [[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)]


def _read_xlsx(raw: bytes) -> List[List[str]]:
    """The first sheet of an Excel workbook, as text."""
    return next(iter(read_sheets(raw, only_first=True).values()))


def read_sheets(raw: bytes, only_first: bool = False) -> Dict[str, List[List[str]]]:
    """The sheets of an Excel workbook by name, as text."""
    try:
        book = zipfile.ZipFile(io.BytesIO(raw))
        if sum(i.file_size for i in book.infolist()) > 20 * MAX_BYTES:
            raise ValueError("The file is too large when opened. Split it into smaller files")
        shared: List[str] = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = ["".join(t.text or "" for t in si.iter(f"{_NS}t")) for si in _xml(book, "xl/sharedStrings.xml").findall(f"{_NS}si")]
        sheets = sorted((n for n in book.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)), key=lambda n: int(re.sub(r"\D", "", n.rsplit("/", 1)[1])))
        if only_first:
            return {"": _rows(book, sheets[0], shared)}
        names = {}
        if "xl/workbook.xml" in book.namelist() and "xl/_rels/workbook.xml.rels" in book.namelist():
            files = {r.get("Id"): (r.get("Target") or "").rsplit("/", 1)[-1] for r in _xml(book, "xl/_rels/workbook.xml.rels")}
            link = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            names = {files.get(s.get(link)): s.get("name") or "" for s in _xml(book, "xl/workbook.xml").iter(f"{_NS}sheet")}
        return {names.get(n.rsplit("/", 1)[1]) or n: _rows(book, n, shared) for n in sheets}
    except (zipfile.BadZipFile, ElementTree.ParseError, IndexError, KeyError):
        raise ValueError("This Excel file can't be read. Save it as CSV and try that")


def _rows(book: zipfile.ZipFile, sheet: str, shared: List[str]) -> List[List[str]]:
    rows = []
    for row in _xml(book, sheet).iter(f"{_NS}row"):
        cells: Dict[int, str] = {}
        for i, c in enumerate(row.findall(f"{_NS}c")):
            letters = re.match(r"[A-Z]+", c.get("r") or "")
            column = i
            if letters:
                column = 0
                for ch in letters[0]:
                    column = column * 26 + ord(ch) - 64
                column -= 1
            value = c.find(f"{_NS}v")
            if c.get("t") == "s" and value is not None:
                cells[column] = shared[int(value.text or 0)]
            elif c.get("t") == "inlineStr":
                cells[column] = "".join(t.text or "" for t in c.iter(f"{_NS}t"))
            elif value is not None:
                cells[column] = _tidy_number(value.text or "")
        rows.append([cells.get(i, "").strip() for i in range(max(cells, default=-1) + 1)])
    return rows


def _xml(book: zipfile.ZipFile, name: str) -> ElementTree.Element:
    data = book.read(name)
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise ValueError("This Excel file can't be read. Save it as CSV and try that")
    return ElementTree.fromstring(data)


def _tidy_number(text: str) -> str:
    """Excel stores 9820011223 as 9.820011223E9 and 0.1 as 0.10000000000000001."""
    try:
        value = Decimal(repr(float(text)))
    except (ValueError, InvalidOperation):
        return text
    return f"{value.normalize():f}"


# ── Reading a cell ────────────────────────────────────────────────────────
def number(value: str) -> float:
    try:
        amount = to_decimal(re.sub(r"[₹,%\s]|Rs\.?", "", value) or 0)
    except (InvalidOperation, ValueError):
        raise ValueError(f"'{value}' is not a number")
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"'{value}' should be zero or more")
    return float(amount)


def day(value: str) -> str:
    if re.fullmatch(r"\d{5}(\.\d+)?", value):  # how Excel stores a date
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(float(value)))).isoformat()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"'{value}' is not a date. Write it like 31/03/2026")


def state(value: str) -> str:
    code = value.strip().zfill(2) if value.strip().isdigit() else next((c for c, n in GST_STATES.items() if n.lower() == value.strip().lower()), "")
    if code not in GST_STATES:
        raise ValueError(f"'{value}' is not a state. Use its name or its GST code, such as Maharashtra or 27")
    return code


def yes(value: str) -> bool:
    return value.strip().lower() in ("yes", "y", "true", "1")


Column = Tuple[str, str, bool, Callable[[str], Any], Tuple[str, ...], str]  # field, heading, required, reader, other headings, example

KINDS: Dict[str, List[Column]] = {
    "items": [
        ("sku", "Item code", True, str, ("code", "sku", "part no", "part number"), "BOLT-M8"),
        ("name", "Name", True, str, ("item name", "item", "description", "particulars"), "Hex Bolt M8 x 40"),
        ("category", "Category", False, str, ("group", "stock group", "under"), "Fasteners"),
        ("uom", "Unit", False, str, ("uom", "units"), "PCS"),
        ("hsn_sac", "HSN code", False, str, ("hsn", "hsn/sac", "hsn sac"), "7318"),
        ("tax_rate", "GST %", False, number, ("gst", "gst rate", "tax", "tax rate"), "18"),
        ("selling_price", "Selling price", False, number, ("price", "rate", "sale price", "sales price"), "12.50"),
        ("standard_cost", "Cost", False, number, ("cost price", "purchase price", "purchase rate"), "7.80"),
        ("reorder_level", "Reorder level", False, number, ("minimum stock", "min stock", "reorder"), "500"),
        ("barcode", "Barcode", False, str, (), ""),
        ("opening_qty", "Stock in hand", False, number, ("opening stock", "opening qty", "quantity", "qty", "closing stock"), "2400"),
    ],
    "customers": [
        ("code", "Code", False, str, ("customer code",), "C-001"),
        ("name", "Name", True, str, ("customer", "customer name", "party", "party name", "ledger"), "Example Traders"),
        ("gstin", "GSTIN", False, validate_gstin, ("gst no", "gst number", "gstin/uin"), ""),
        ("state_code", "State", False, state, ("state code", "state name"), "Maharashtra"),
        ("phone", "Phone", False, str, ("mobile", "mobile no", "contact"), "9800000000"),
        ("email", "Email", False, str, ("e-mail", "mail"), ""),
        ("billing_address", "Address", False, str, ("billing address",), "Plot 4, Bhosari, Pune"),
        ("payment_terms_days", "Days to pay", False, number, ("credit days", "credit period", "payment terms"), "30"),
        ("credit_limit", "Credit limit", False, number, (), "200000"),
    ],
    "vendors": [
        ("code", "Code", False, str, ("supplier code", "vendor code"), "S-001"),
        ("name", "Name", True, str, ("supplier", "supplier name", "vendor", "vendor name", "party", "party name", "ledger"), "Example Steels"),
        ("gstin_tax_id", "GSTIN", False, validate_gstin, ("gst no", "gst number", "gstin/uin"), ""),
        ("state_code", "State", False, state, ("state code", "state name"), "Maharashtra"),
        ("phone", "Phone", False, str, ("mobile", "mobile no", "contact"), "9800000000"),
        ("email", "Email", False, str, ("e-mail", "mail"), ""),
        ("address", "Address", False, str, (), "MIDC, Nashik"),
        ("msme_reg_no", "Udyam number", False, str, ("msme no", "udyam no"), ""),
        ("payment_terms_days", "Days to pay", False, number, ("credit days", "credit period", "payment terms"), "45"),
    ],
    "receivables": [
        ("party", "Customer", True, str, ("customer name", "party", "party name", "name", "code"), "Example Traders"),
        ("doc_no", "Invoice number", True, str, ("invoice no", "bill no", "ref no", "ref. no."), "INV/0412"),
        ("doc_date", "Invoice date", True, day, ("date", "bill date"), "14/02/2026"),
        ("due_date", "Due date", False, day, ("due on", "due"), "16/03/2026"),
        ("amount", "Amount still due", True, number, ("amount", "pending amount", "balance", "outstanding"), "48500"),
    ],
    "payables": [
        ("party", "Supplier", True, str, ("supplier name", "vendor", "party", "party name", "name", "code"), "Example Steels"),
        ("doc_no", "Bill number", True, str, ("bill no", "invoice no", "invoice number", "ref no", "ref. no."), "ES-2219"),
        ("doc_date", "Bill date", True, day, ("date", "invoice date"), "02/03/2026"),
        ("due_date", "Due date", False, day, ("due on", "due"), "16/04/2026"),
        ("amount", "Amount still due", True, number, ("amount", "pending amount", "balance", "outstanding"), "31200"),
    ],
}


def _plain(heading: str) -> str:
    return re.sub(r"[^a-z0-9]", "", heading.lower())


class ImportService:
    """Bring in lists and opening balances. A file is checked first; nothing is saved while any row has a mistake."""

    def __init__(self, services: Dict[str, Any]) -> None:
        self.db = services["db"]
        self.audit = services["audit"]
        self.tenancy = services["tenancy"]
        self.inventory = services["inventory"]
        self.sales = services["sales"]
        self.procurement = services["procurement"]
        self.finance = services["finance"]

    @staticmethod
    def columns(kind: str) -> List[Column]:
        if kind not in KINDS:
            raise ValueError("Choose what the file contains")
        return KINDS[kind]

    def guide(self) -> Dict[str, Any]:
        return {kind: [{"heading": c[1], "required": c[2], "example": c[5]} for c in cols] for kind, cols in KINDS.items()}

    # ── Checking ──────────────────────────────────────────────────────────
    def check(self, tenant_id: str, company_id: str, kind: str, name: str, content_base64: str) -> Dict[str, Any]:
        columns = self.columns(kind)
        rows = read_rows(name, content_base64)
        start, places = self._headings(rows, columns)
        missing = [c[1] for c in columns if c[2] and c[0] not in places]
        if missing:
            raise ValueError(f"The file needs a column called {' and one called '.join(missing)}. The first row should hold the headings")
        body = [(i + 1, r) for i, r in enumerate(rows) if i > start and any(r)]
        if not body:
            raise ValueError("There are headings but no rows under them")
        if len(body) > MAX_ROWS:
            raise ValueError(f"The file has {len(body)} rows. Bring in up to {MAX_ROWS} at a time")
        find = self._lookup(tenant_id, company_id, kind)
        seen: Dict[str, int] = {}
        ready, problems = [], []
        for line, row in body:
            record: Dict[str, Any] = {}
            faults = []
            for field, heading, required, read, _, _ in columns:
                value = row[places[field]].strip() if field in places and places[field] < len(row) else ""
                if not value:
                    if required:
                        faults.append(f"{heading} is empty")
                    continue
                try:
                    record[field] = read(value)
                except ValueError as exc:
                    faults.append(f"{heading}: {exc}")
            if not faults:
                fault = find(record)
                key = "|".join(str(record.get(k, "")).upper() for k in self._key(kind, record))
                if not fault and key in seen:
                    fault = f"The same as row {seen[key]}"
                seen.setdefault(key, line)
                if fault:
                    faults.append(fault)
            if faults:
                problems.append({"row": line, "what": record.get("name") or record.get("doc_no") or "", "problem": ". ".join(faults)})
            else:
                ready.append(record)
        used = set(places.values())
        ignored = [h for i, h in enumerate(rows[start]) if h and i not in used]
        return {"kind": kind, "ready": ready, "problems": problems, "ignored": ignored, "columns": [c[1] for c in columns if c[0] in places]}

    @staticmethod
    def _key(kind: str, record: Dict[str, Any]) -> List[str]:
        return {"items": ["sku"], "receivables": ["party_id", "doc_no"], "payables": ["party_id", "doc_no"]}.get(kind, ["code"] if record.get("code") else ["name"])

    @staticmethod
    def _headings(rows: List[List[str]], columns: List[Column]) -> Tuple[int, Dict[str, int]]:
        """Find the heading row: the one of the first ten that matches most columns. Exports often have a title above it."""
        best: Tuple[int, Dict[str, int]] = (0, {})
        for i, row in enumerate(rows[:10]):
            cells = [_plain(c) for c in row]
            places: Dict[str, int] = {}
            for exact in (True, False):
                for field, heading, _, _, others, _ in columns:
                    names = [_plain(heading)] if exact else [_plain(o) for o in others]
                    hit = next((cells.index(n) for n in names if n in cells and cells.index(n) not in places.values()), None)
                    if hit is not None:
                        places.setdefault(field, hit)
            if len(places) > len(best[1]):
                best = (i, places)
        return best

    def _lookup(self, tenant_id: str, company_id: str, kind: str) -> Callable[[Dict[str, Any]], Optional[str]]:
        """A check of one record against what is already saved. It also turns a party's name into its id."""
        key = (tenant_id, company_id)
        if kind == "items":
            codes = {r["sku"] for r in self.db.fetchall("SELECT sku FROM inv_items WHERE tenant_id = ? AND company_id = ?", key)}

            def item(r: Dict[str, Any]) -> Optional[str]:
                if r["sku"].upper() in codes:
                    return f"The code {r['sku'].upper()} is already used"
                if r.get("opening_qty") and not r.get("standard_cost"):
                    return "Stock in hand needs a cost, so that its value is known"
                return None
            return item
        if kind in ("customers", "vendors"):
            table = "sales_customers" if kind == "customers" else "proc_vendors"
            saved = self.db.fetchall(f"SELECT code, name FROM {table} WHERE tenant_id = ? AND company_id = ?", key)
            codes, names = {r["code"] for r in saved}, {r["name"].lower() for r in saved}

            def party(r: Dict[str, Any]) -> Optional[str]:
                if r.get("code", "").upper() in codes:
                    return f"The code {r['code'].upper()} is already used"
                if r["name"].lower() in names:
                    return f"{r['name']} is already in your list"
                gstin = r.get("gstin") or r.get("gstin_tax_id")
                if gstin and r.setdefault("state_code", gstin[:2]) != gstin[:2]:
                    return "The state and the GSTIN don't agree"
                return None
            return party
        table = "sales_customers" if kind == "receivables" else "proc_vendors"
        people: Dict[str, Dict[str, Any]] = {}
        for r in self.db.fetchall(f"SELECT * FROM {table} WHERE tenant_id = ? AND company_id = ?", key):
            people.setdefault(r["name"].lower(), r)
            people[r["code"].lower()] = r
        if kind == "receivables":
            entered = {(r["customer_id"], r["invoice_no"].upper()) for r in self.db.fetchall("SELECT customer_id, invoice_no FROM fin_ar_invoices WHERE tenant_id = ? AND company_id = ?", key)}
        else:
            entered = {(r["vendor_id"], r["vendor_invoice_no"].upper()) for r in self.db.fetchall("SELECT vendor_id, vendor_invoice_no FROM fin_ap_bills WHERE tenant_id = ? AND company_id = ?", key)}

        def due(r: Dict[str, Any]) -> Optional[str]:
            who = people.get(r["party"].lower())
            if not who:
                return f"{r['party']} is not in your list yet. Bring in {'customers' if kind == 'receivables' else 'suppliers'} first"
            r["party_id"], r["party_name"] = who["id"], who["name"]
            r.setdefault("due_date", (dt.date.fromisoformat(r["doc_date"]) + dt.timedelta(days=int(who["payment_terms_days"]))).isoformat())
            if r["amount"] <= 0:
                return "Amount still due should be more than zero"
            if r["doc_date"] > today_iso():
                return "The date is in the future"
            if (who["id"], r["doc_no"].upper()) in entered:
                return f"{r['doc_no']} of {who['name']} is already entered"
            return None
        return due

    # ── Saving ────────────────────────────────────────────────────────────
    def save(self, tenant_id: str, company_id: str, kind: str, name: str, content_base64: str, warehouse_id: str = "", actor_id: str = "system") -> Dict[str, Any]:
        checked = self.check(tenant_id, company_id, kind, name, content_base64)
        if checked["problems"]:
            raise ValueError(f"{len(checked['problems'])} rows need correcting first")
        rows = checked["ready"]
        if kind == "items" and any(r.get("opening_qty") for r in rows):
            store = next((w for w in self.inventory.list_warehouses(tenant_id, company_id) if w["id"] == warehouse_id), None)
            if not store or store["warehouse_type"] != "standard":
                raise ValueError("Choose the warehouse where the stock is")
        add = {"items": self._item, "customers": self._customer, "vendors": self._vendor, "receivables": self._receivable, "payables": self._payable}[kind]
        with self.db.transaction(tenant_id):
            for r in rows:
                add(tenant_id, company_id, r, warehouse_id, actor_id)
            self.audit.log(tenant_id, actor_id, "data.imported", "import", kind, new_values={"file": name[:120], "rows": len(rows)})
        return {"saved": len(rows)}

    def _item(self, tenant_id: str, company_id: str, r: Dict[str, Any], warehouse_id: str, actor_id: str) -> None:
        stock = r.pop("opening_qty", 0)
        item = self.inventory.create_item(tenant_id, company_id, **r)
        if stock:
            self.inventory.record_manual_movement(tenant_id, company_id, item["id"], warehouse_id, stock, unit_cost=r["standard_cost"], movement_type="opening", actor_id=actor_id)

    def _next_code(self, table: str, prefix: str, tenant_id: str, company_id: str) -> str:
        codes = [r["code"] for r in self.db.fetchall(f"SELECT code FROM {table} WHERE tenant_id = ? AND company_id = ?", (tenant_id, company_id))]
        numbers = [int(c[len(prefix):]) for c in codes if c.startswith(prefix) and c[len(prefix):].isdigit()]
        return f"{prefix}{max(numbers, default=0) + 1:03d}"

    def _customer(self, tenant_id: str, company_id: str, r: Dict[str, Any], _: str, actor_id: str) -> None:
        code = r.pop("code", "") or self._next_code("sales_customers", "CUST-", tenant_id, company_id)
        r.setdefault("state_code", str(self.tenancy.get_company(tenant_id, company_id)["state_code"]))
        r["payment_terms_days"] = int(r.get("payment_terms_days", 30))
        self.sales.create_customer(tenant_id, company_id, code, **r)

    def _vendor(self, tenant_id: str, company_id: str, r: Dict[str, Any], _: str, actor_id: str) -> None:
        code = r.pop("code", "") or self._next_code("proc_vendors", "VND-", tenant_id, company_id)
        r["payment_terms_days"] = int(r.get("payment_terms_days", 30))
        self.procurement.create_vendor(tenant_id, company_id, code, **r)

    # An unpaid invoice from before keeps its own number and can be paid like any other. It is balanced against
    # the owner's money, so that old sales and their GST are not counted a second time.
    def _receivable(self, tenant_id: str, company_id: str, r: Dict[str, Any], _: str, actor_id: str) -> None:
        inv = self.finance.create_ar_invoice(
            tenant_id, company_id, r["party_id"], r["party_name"], [{"description": f"Balance of invoice {r['doc_no']}", "qty": 1, "unit_price": r["amount"], "account_code": "3000"}],
            issue_date=r["doc_date"], due_date=r["due_date"], ref_type="import", ref_id=r["doc_no"], invoice_type="opening_balance", actor_id=actor_id,
        )
        self.db.execute("UPDATE fin_ar_invoices SET invoice_no = ? WHERE tenant_id = ? AND id = ?", (r["doc_no"], tenant_id, inv["id"]))

    def _payable(self, tenant_id: str, company_id: str, r: Dict[str, Any], _: str, actor_id: str) -> None:
        self.finance.create_ap_bill(
            tenant_id, company_id, r["party_id"], r["party_name"], [{"description": f"Balance of bill {r['doc_no']}", "qty": 1, "unit_cost": r["amount"], "account_code": "3000"}],
            bill_date=r["doc_date"], due_date=r["due_date"], vendor_invoice_no=r["doc_no"], ref_type="import", ref_id=r["doc_no"], bill_type="opening_balance", actor_id=actor_id,
        )
