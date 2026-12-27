"""A GSTR-2B file for the demo company, made from its own bills for last month, with a few things left to find."""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal
from typing import Any, Dict, List

from packages.core.utils import money_float, round_money


def write_gstr2b(app: Any, tenant_id: str, company_id: str, path: str, today: Any) -> Dict[str, Any]:
    end = today.replace(day=1) - dt.timedelta(days=1)
    bills = [b for b in app.services["gst_returns"].purchases(tenant_id, company_id, end.replace(day=1).isoformat(), end.isoformat()) if b["registered"] and b["sign"] > 0 and b["their_no"]]
    left_out = bills.pop(1) if len(bills) > 3 else None  # one supplier has not reported its invoice yet
    suppliers: Dict[str, Dict[str, Any]] = {}
    for n, b in enumerate(bills):
        extra = Decimal("5000") if n == 2 else Decimal("0")  # another reported more than it billed
        number = b["their_no"].replace("/", "-0") if n == 0 else b["their_no"]  # and one writes its numbers in another way
        half = round_money(extra * 9 / 100)
        tax = {"igst": b["igst"] + 2 * half, "cgst": Decimal("0"), "sgst": Decimal("0")} if b["igst"] else {"igst": Decimal("0"), "cgst": b["cgst"] + half, "sgst": b["sgst"] + half}
        row = suppliers.setdefault(b["gstin"], {"ctin": b["gstin"], "trdnm": b["supplier"], "supprd": f"{end:%m%Y}", "inv": []})
        row["inv"].append({
            "inum": number, "dt": dt.date.fromisoformat(b["date"]).strftime("%d-%m-%Y"), "typ": "R", "rev": "N", "itcavl": "Y", "rsn": "", "val": money_float(b["taxable"] + extra + sum(tax.values())),
            "items": [{"num": 1, "txval": money_float(b["taxable"] + extra), **{k: money_float(v) for k, v in tax.items()}, "cess": 0}],
        })
    if suppliers:  # and one invoice was never entered in the books
        lines: List[Dict[str, Any]] = next(iter(suppliers.values()))["inv"]
        tax = {"igst": 720, "cgst": 0, "sgst": 0} if lines[0]["items"][0]["igst"] else {"igst": 0, "cgst": 360, "sgst": 360}
        lines.append({"inum": "FREIGHT/88", "dt": f"{end:%d-%m-%Y}", "typ": "R", "rev": "N", "itcavl": "Y", "rsn": "", "val": 4720, "items": [{"num": 1, "txval": 4000, **tax, "cess": 0}]})
    own = app.services["documents"].get_profile(tenant_id, company_id).get("gstin") or ""
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"note": "DEMO DATA, NOT FROM THE GST PORTAL", "data": {"gstin": own, "rtnprd": f"{end:%m%Y}", "docdata": {"b2b": list(suppliers.values())}}}, f, indent=1)
    return {"path": path, "period": f"{end:%Y-%m}", "left_out": left_out["their_no"] if left_out else ""}
