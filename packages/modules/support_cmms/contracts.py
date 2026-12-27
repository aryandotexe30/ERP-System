from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional

from packages.modules.support_cmms.assets import AssetsMixin
from packages.modules.support_cmms.common import ACC_SERVICE, choice, iso_date, lines, new_id, number, present, required, round_money, text, to_decimal, whole, worktime

VISITS = (0, 1, 2, 3, 4, 6, 12)
BILL_MONTHS = (1, 3, 6, 12)


class ContractsMixin(AssetsMixin):
    """Annual maintenance contracts: what they cover, their visits, their bills and their renewal."""

    def _contract_state(self, contract: Dict[str, Any]) -> str:
        """draft, cancelled, upcoming, active or expired."""
        if contract["status"] != "active":
            return str(contract["status"])
        today = self.today()
        return "upcoming" if today < contract["start_on"] else "expired" if today > contract["end_on"] else "active"

    def _contracts_by_asset(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        running = {c["id"]: c for c in self._rows("cmms_contracts", tid, "end_on", company_id=cid, status="active") if self._contract_state(c) == "active"}
        return {link["asset_id"]: running[link["contract_id"]] for link in self._rows("cmms_contract_assets", tid) if link["contract_id"] in running}

    def _contract_view(self, tid: str, row: Dict[str, Any], notice: int, renewed: Any) -> Dict[str, Any]:
        state = self._contract_state(row)
        left = (dt.date.fromisoformat(row["end_on"]) - dt.date.fromisoformat(self.today())).days
        return {**present(row), "state": state, "days_left": left, "renewed": row["id"] in renewed,
                "needs_renewal": state in ("active", "expired") and -90 <= left <= notice and row["id"] not in renewed}

    def list_contracts(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._rows("cmms_contracts", tid, "end_on, contract_no", company_id=cid)
        notice = self.settings(tid, cid)["renewal_days"]
        renewed = {r["renewed_from"] for r in rows if r["status"] != "cancelled"}
        counts: Dict[str, int] = {}
        for link in self._rows("cmms_contract_assets", tid):
            counts[link["contract_id"]] = counts.get(link["contract_id"], 0) + 1
        return [{**self._contract_view(tid, r, notice, renewed), "units": counts.get(r["id"], 0)} for r in rows]

    def get_contract(self, tid: str, cid: str, contract_id: str) -> Dict[str, Any]:
        row = self._get("cmms_contracts", tid, contract_id, "Contract", cid)
        renewal = [c for c in self._rows("cmms_contracts", tid, renewed_from=row["id"]) if c["status"] != "cancelled"]
        jobs = [present(j) for j in self._rows("cmms_jobs", tid, "created_at DESC", contract_id=row["id"])]
        assets = [self._get("cmms_assets", tid, link["asset_id"], "Equipment") for link in self._rows("cmms_contract_assets", tid, contract_id=row["id"])]
        return {
            **self._contract_view(tid, row, self.settings(tid, cid)["renewal_days"], {row["id"]} if renewal else set()),
            "renewal": {"id": renewal[0]["id"], "contract_no": renewal[0]["contract_no"]} if renewal else None,
            "assets": assets, "bills": [present(b) for b in self._rows("cmms_contract_bills", tid, "seq", contract_id=row["id"])], "jobs": jobs,
            "plans": [present(p) for p in self._rows("cmms_plans", tid, "next_due_on", contract_id=row["id"])],
            "policy_name": self._get("cmms_sla_policies", tid, row["policy_id"], "Service promise")["name"] if row["policy_id"] else "",
            "service_cost": sum(j["parts_cost"] + j["labour_cost"] for j in jobs),
        }

    def _contract_values(self, tid: str, cid: str, data: Dict[str, Any]) -> Dict[str, Any]:
        required(data, customer_id="Customer", start_on="Starts on", value="Price for the whole contract")
        customer = self._customer(tid, cid, data["customer_id"])
        start = iso_date(data["start_on"], "Starts on")
        end = iso_date(data["end_on"], "Ends on") if text(data.get("end_on")) else worktime.add_days(worktime.add_months(start, 12), -1)
        if end <= start:
            raise ValueError("The contract must end after it starts")
        if end > worktime.add_months(start, 60):
            raise ValueError("A contract can run for at most 5 years")
        visits, months = (whole(data.get(k, fallback) or 0, label, 0, 12) for k, label, fallback in (("visits_per_year", "Visits a year", 0), ("bill_months", "Bill every", 12)))
        if visits not in VISITS:
            raise ValueError("Visits a year must be 0, 1, 2, 3, 4, 6 or 12")
        if months not in BILL_MONTHS:
            raise ValueError("Bill every 1, 3, 6 or 12 months")
        return {
            "customer_id": customer["id"], "customer_name": customer["name"], "coverage": choice(data.get("coverage"), "Coverage", ("comprehensive", "labour_only")),
            "start_on": start, "end_on": end, "value": round_money(number(data["value"], "Price")), "tax_rate": round_money(number(data.get("tax_rate", 18), "GST rate")),
            "bill_months": months, "visits_per_year": visits, "checklist": lines(data.get("checklist")),
            "policy_id": self._get("cmms_sla_policies", tid, data["policy_id"], "Service promise", cid)["id"] if text(data.get("policy_id")) else None, "notes": text(data.get("notes")),
        }

    def _contract_units(self, tid: str, cid: str, customer_id: str, asset_ids: Any) -> List[Dict[str, Any]]:
        assets = [self._get("cmms_assets", tid, a, "Equipment", cid) for a in dict.fromkeys(asset_ids or [])]
        if not assets:
            raise ValueError("Choose at least one unit for the contract to cover")
        for a in assets:
            if a["customer_id"] != customer_id:
                raise ValueError(f"{a['asset_no']} belongs to {a['customer_name'] or 'this company'}, not to this customer")
            if a["status"] == "retired":
                raise ValueError(f"{a['asset_no']} is retired")
        return assets

    def create_contract(self, tid: str, cid: str, data: Dict[str, Any], actor: str, renewed_from: Optional[str] = None) -> Dict[str, Any]:
        with self.db.transaction(tid):
            values = self._contract_values(tid, cid, data)
            assets = self._contract_units(tid, cid, values["customer_id"], data.get("asset_ids"))
            contract_id, number_ = new_id("amc"), self.numbering.next_number(tid, cid, "AMC")
            self._insert("cmms_contracts", {"id": contract_id, "tenant_id": tid, "company_id": cid, "contract_no": number_, **values, "renewed_from": renewed_from, "created_at": self.now()})
            self._link_units(tid, contract_id, assets)
            self._log(tid, actor, "contract_created", "cmms_contract", contract_id, {"contract_no": number_, "customer": values["customer_name"], "value": str(values["value"])})
        return self.get_contract(tid, cid, contract_id)

    def _link_units(self, tid: str, contract_id: str, assets: List[Dict[str, Any]]) -> None:
        self.db.execute("DELETE FROM cmms_contract_assets WHERE tenant_id = ? AND contract_id = ?", (tid, contract_id))
        for a in assets:
            self._insert("cmms_contract_assets", {"id": new_id("cca"), "tenant_id": tid, "contract_id": contract_id, "asset_id": a["id"]})

    def update_contract(self, tid: str, cid: str, contract_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("cmms_contracts", tid, contract_id, "Contract", cid, lock=True)
            if row["status"] != "draft":
                raise ValueError("Only a draft can be changed. Cancel this contract and make a new one")
            values = self._contract_values(tid, cid, data)
            self._link_units(tid, contract_id, self._contract_units(tid, cid, values["customer_id"], data.get("asset_ids")))
            self._update("cmms_contracts", tid, contract_id, values)
            self._log(tid, actor, "contract_changed", "cmms_contract", contract_id, {"value": str(values["value"])})
        return self.get_contract(tid, cid, contract_id)

    def activate_contract(self, tid: str, cid: str, contract_id: str, actor: str) -> Dict[str, Any]:
        """The customer accepted: lay out the bills, and plan the visits for each unit."""
        with self.db.transaction(tid):
            c = self._get("cmms_contracts", tid, contract_id, "Contract", cid, lock=True)
            if c["status"] != "draft":
                raise ValueError(f"{c['contract_no']} is already {self._contract_state(c)}")
            links = self._rows("cmms_contract_assets", tid, contract_id=contract_id)
            others = {x["id"]: x for x in self._rows("cmms_contracts", tid, company_id=cid, status="active") if x["start_on"] <= c["end_on"] and x["end_on"] >= c["start_on"]}
            for link in links:
                clash = next((others[x["contract_id"]] for x in self._rows("cmms_contract_assets", tid, asset_id=link["asset_id"]) if x["contract_id"] in others), None)
                if clash:
                    unit = self._get("cmms_assets", tid, link["asset_id"], "Equipment")
                    raise ValueError(f"{unit['asset_no']} is already covered by {clash['contract_no']} until {worktime.spoken(clash['end_on'])}")
            dates = []
            while not dates or dates[-1] <= c["end_on"]:
                dates.append(worktime.add_months(c["start_on"], len(dates) * c["bill_months"]))
            dates = [d for d in dates if d <= c["end_on"]]
            total = to_decimal(c["value"])
            share = round_money(total / len(dates))
            for n, due in enumerate(dates, 1):
                amount = share if n < len(dates) else total - share * (len(dates) - 1)
                if total:
                    self._insert("cmms_contract_bills", {"id": new_id("ccb"), "tenant_id": tid, "company_id": cid, "contract_id": contract_id, "seq": n, "due_on": due, "amount": amount})
            if c["visits_per_year"]:
                gap = 12 // c["visits_per_year"]
                for link in links:  # the first visit falls half a gap in, so that every visit paid for lands inside the contract
                    self._insert("cmms_plans", {
                        "id": new_id("cpl"), "tenant_id": tid, "company_id": cid, "name": "Contract service visit", "asset_id": link["asset_id"], "contract_id": contract_id,
                        "every_n": gap, "every_unit": "months", "basis": "fixed", "next_due_on": worktime.add_days(c["start_on"], gap * 15), "end_on": c["end_on"],
                        "lead_days": 7, "checklist": c["checklist"], "est_minutes": 90, "created_at": self.now(),
                    })
            self._update("cmms_contracts", tid, contract_id, {"status": "active"})
            self._log(tid, actor, "contract_activated", "cmms_contract", contract_id, {"bills": len(dates)})
        return self.get_contract(tid, cid, contract_id)

    def bill_contract(self, tid: str, cid: str, bill_id: str, actor: str) -> Dict[str, Any]:
        """Raise the invoice for one instalment."""
        with self.db.transaction(tid):
            bill = self._get("cmms_contract_bills", tid, bill_id, "Instalment", cid, lock=True)
            if bill["status"] != "pending":
                raise ValueError(f"This instalment is already {bill['status']}")
            c = self._get("cmms_contracts", tid, bill["contract_id"], "Contract", cid)
            until = min(c["end_on"], worktime.add_days(worktime.add_months(c["start_on"], bill["seq"] * c["bill_months"]), -1))
            invoice = self._invoice(tid, cid, c["customer_id"], [{
                "description": f"Maintenance contract {c['contract_no']}, {bill['due_on']} to {until}", "qty": 1, "unit_price": bill["amount"], "tax_rate": c["tax_rate"],
                "account_code": ACC_SERVICE, "hsn_sac": self.settings(tid, cid)["sac_code"],
            }], ("cmms_contract", c["id"]), actor)
            self._update("cmms_contract_bills", tid, bill_id, {"status": "billed", "invoice_id": invoice["id"], "invoice_no": invoice["invoice_no"]})
            self._log(tid, actor, "contract_billed", "cmms_contract", c["id"], {"invoice_no": invoice["invoice_no"]})
        return self.get_contract(tid, cid, c["id"])

    def renew_contract(self, tid: str, cid: str, contract_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Draft the next term, from the day after this one ends, for the units still in use."""
        with self.db.transaction(tid):
            c = self._get("cmms_contracts", tid, contract_id, "Contract", cid, lock=True)
            if c["status"] != "active":
                raise ValueError("Only a running or expired contract can be renewed")
            if any(r["status"] != "cancelled" for r in self._rows("cmms_contracts", tid, renewed_from=contract_id)):
                raise ValueError(f"{c['contract_no']} is already renewed")
            old = present(c)
            links = [self._get("cmms_assets", tid, link["asset_id"], "Equipment") for link in self._rows("cmms_contract_assets", tid, contract_id=contract_id)]
            start = iso_date(data["start_on"], "Starts on") if text(data.get("start_on")) else worktime.add_days(c["end_on"], 1)
            return self.create_contract(tid, cid, {
                **{k: old[k] for k in ("customer_id", "coverage", "tax_rate", "bill_months", "visits_per_year", "checklist", "policy_id", "notes")},
                "start_on": start, "value": data["value"] if text(data.get("value")) else old["value"], "asset_ids": [a["id"] for a in links if a["status"] != "retired"],
            }, actor, renewed_from=contract_id)

    def cancel_contract(self, tid: str, cid: str, contract_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Stop cover, visits and future bills. Invoices already raised stay as they are."""
        required(data, reason="Reason")
        with self.db.transaction(tid):
            c = self._get("cmms_contracts", tid, contract_id, "Contract", cid, lock=True)
            if c["status"] == "cancelled":
                raise ValueError(f"{c['contract_no']} is already cancelled")
            self._update("cmms_contracts", tid, contract_id, {"status": "cancelled", "cancel_reason": text(data["reason"])})
            for bill in self._rows("cmms_contract_bills", tid, contract_id=contract_id, status="pending"):
                self._update("cmms_contract_bills", tid, bill["id"], {"status": "cancelled"})
            for plan in self._rows("cmms_plans", tid, contract_id=contract_id):
                self._update("cmms_plans", tid, plan["id"], {"status": "ended"})
            for job in self._rows("cmms_jobs", tid, contract_id=contract_id):
                if job["status"] in ("open", "assigned") and job["plan_id"]:
                    self._update("cmms_jobs", tid, job["id"], {"status": "cancelled", "hold_reason": "Contract cancelled"})
            self._log(tid, actor, "contract_cancelled", "cmms_contract", contract_id, {"reason": text(data["reason"])})
        return self.get_contract(tid, cid, contract_id)
