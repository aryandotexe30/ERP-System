"""Budgets, a regular entry, a freight bill with reverse charge and the kind of one small supplier, for the demo company."""
from __future__ import annotations

import datetime as dt
from typing import Any

from packages.modules.books.ledger import year_start


def add_samples(app: Any, tenant_id: str, company_id: str, user_id: str, today: Any) -> None:
    key, services = (tenant_id, company_id), app.services
    year = year_start(today.isoformat())[:4]
    for code, amount in (("4000", 25_000_000), ("6000", 3_800_000), ("6100", 1_250_000), ("6300", 160_000), ("6400", 120_000)):
        services["budgets"].save(*key, {"year": year, "account_code": code, "amount": amount}, user_id)
    services["regular"].add(*key, {"name": "Factory insurance instalment", "debit_code": "6400", "credit_code": "1010", "amount": 4500, "every": 1, "first_on": today.replace(day=1).isoformat()}, user_id)
    carrier = services["procurement"].create_vendor(*key, "S-TRANS", "Sahyadri Road Carriers (Sample)")
    last_month = today.replace(day=1) - dt.timedelta(days=6)
    services["tds"].save_bill(*key, {
        "vendor_id": carrier["id"], "vendor_invoice_no": "LR-4471", "bill_date": last_month.isoformat(), "reverse_rate": 5,
        "lines": [{"description": "Freight, pumps to Kolhapur", "qty": 1, "unit_cost": 18500, "tax_rate": 0, "account_code": "6300"}]}, user_id)
    known = app.db.fetchone("SELECT id FROM proc_vendors WHERE tenant_id = ? AND company_id = ? AND msme_reg_no <> '' ORDER BY code LIMIT 1", key)
    if known:
        services["small_suppliers"].save(*key, known["id"], {"kind": "small", "agreed_days": 30}, user_id)
