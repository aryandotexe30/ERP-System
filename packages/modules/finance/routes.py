from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.finance.service import FinanceService


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: FinanceService = services["finance"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    @router.get("/api/v1/finance/accounts", permission="finance.read", tags=["Finance"])
    def list_accounts(req: Request) -> Any:
        return {"accounts": svc.list_accounts(req.tenant_id, _cid(req))}

    @router.post("/api/v1/finance/accounts", permission="finance.write", tags=["Finance"])
    def create_account(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_account(req.tenant_id, _cid(req), d["code"], d["name"], d["account_type"], d.get("parent_code"))

    @router.get("/api/v1/finance/journals", permission="finance.read", tags=["Finance"])
    def list_journals(req: Request) -> Any:
        return {"journals": svc.list_journals(req.tenant_id, _cid(req))}

    @router.post("/api/v1/finance/journals", permission="finance.write", tags=["Finance"])
    def post_journal(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.post_journal_entry(
                req.tenant_id, _cid(req), d["lines"], d.get("description", "Manual Journal"),
                ref_type=d.get("ref_type"), ref_id=d.get("ref_id"), entry_date=d.get("entry_date"),
                actor_id=user["id"], auto_reverse_date=d.get("auto_reverse_date"),
                currency=d.get("currency", "INR"), fx_rate=float(d.get("fx_rate", 1.0)),
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.get("/api/v1/finance/ar/invoices", permission="finance.read", tags=["Finance"])
    def list_ar(req: Request) -> Any:
        return {"invoices": svc.list_ar_invoices(req.tenant_id, _cid(req), req.query.get("status"))}

    @router.post("/api/v1/finance/ar/invoices", permission="finance.write", tags=["Finance"])
    def create_ar(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.create_ar_invoice(
            req.tenant_id, _cid(req), d["customer_id"], d["customer_name"], d["lines"],
            issue_date=d.get("issue_date"), due_date=d.get("due_date"), actor_id=user["id"],
            invoice_type=d.get("invoice_type", "tax_invoice"),
            place_of_supply=d.get("place_of_supply"), company_state=d.get("company_state"),
            customer_gstin=d.get("customer_gstin"),
        )

    @router.get("/api/v1/finance/ar/invoices/{invoice_id}/einvoice-payload", permission="finance.read", tags=["Finance"])
    def einvoice_payload(req: Request) -> Any:
        return svc.build_einvoice_irp_payload(req.tenant_id, _cid(req), req.path_params["invoice_id"])

    @router.post("/api/v1/finance/ar/invoices/{invoice_id}/irp-ack", permission="finance.write", tags=["Finance"])
    def irp_ack(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.record_irp_acknowledgement(
                req.tenant_id, req.path_params["invoice_id"],
                d.get("irn", ""), d.get("ack_no", ""), d.get("ack_date", ""),
                d.get("signed_qr", ""), actor_id=user["id"],
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.post("/api/v1/finance/ar/invoices/{invoice_id}/irp-cancel", permission="finance.write", tags=["Finance"])
    def irp_cancel(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.cancel_irn(req.tenant_id, req.path_params["invoice_id"], d.get("reason", ""), actor_id=user["id"])
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.get("/api/v1/finance/ap/bills", permission="finance.read", tags=["Finance"])
    def list_ap(req: Request) -> Any:
        return {"bills": svc.list_ap_bills(req.tenant_id, _cid(req))}

    @router.post("/api/v1/finance/ap/bills", permission="finance.write", tags=["Finance"])
    def create_ap(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.create_ap_bill(
            req.tenant_id, _cid(req), d["vendor_id"], d["vendor_name"], d["lines"],
            bill_date=d.get("bill_date"), due_date=d.get("due_date"),
            po_id=d.get("po_id"), grn_id=d.get("grn_id"),
            vendor_invoice_no=d.get("vendor_invoice_no"),
            tds_rate=float(d.get("tds_rate", 0.0)), actor_id=user["id"],
        )

    @router.post("/api/v1/finance/payments", permission="finance.write", tags=["Finance"])
    def record_payment(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.record_payment(
            req.tenant_id, _cid(req), d["direction"], d["party_type"], d["party_id"], float(d["amount"]),
            invoice_id=d.get("invoice_id"), bill_id=d.get("bill_id"),
            payment_mode=d.get("payment_mode", "bank_transfer"),
            payment_date=d.get("payment_date"), reference=d.get("reference", ""),
            bank_account_code=svc.money_account(req.tenant_id, _cid(req), d.get("payment_mode", ""), d.get("account_code")),
            actor_id=user["id"],
        )

    @router.post("/api/v1/finance/credits/use", permission="finance.write", tags=["Finance"])
    def use_credit(req: Request) -> Any:
        d = req.json_dict()
        amount = float(d["amount"]) if d.get("amount") not in (None, "") else None
        return svc.use_credit(req.tenant_id, _cid(req), d["note_id"], d["target_id"], amount, req.require_user()["id"])

    @router.get("/api/v1/finance/payments", permission="finance.read", tags=["Finance"])
    def list_payments(req: Request) -> Any:
        rows = svc.db.fetchall("SELECT * FROM fin_payments WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC LIMIT 100", (req.tenant_id, _cid(req)))
        return {"payments": rows}

    @router.post("/api/v1/finance/bank-accounts", permission="finance.write", tags=["Finance"])
    def create_bank(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_bank_account(req.tenant_id, _cid(req), d["name"], d["account_no"], d.get("bank_name", ""), d.get("ifsc_swift", ""))

    @router.post("/api/v1/finance/bank-reconcile", permission="finance.write", tags=["Finance"])
    def reconcile(req: Request) -> Any:
        d = req.json_dict()
        return svc.import_and_reconcile_statements(req.tenant_id, _cid(req), d["bank_account_id"], d["lines"])

    @router.post("/api/v1/finance/cost-centers", permission="finance.write", tags=["Finance"])
    def create_cc(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_cost_center(req.tenant_id, _cid(req), d["code"], d["name"], d.get("department", ""))

    @router.get("/api/v1/finance/cost-centers", permission="finance.read", tags=["Finance"])
    def cc_summary(req: Request) -> Any:
        return {"cost_centers": svc.get_cost_center_summary(req.tenant_id, _cid(req))}

    @router.post("/api/v1/finance/budgets", permission="finance.write", tags=["Finance"])
    def set_budget(req: Request) -> Any:
        d = req.json_dict()
        return svc.set_budget(req.tenant_id, _cid(req), d["cost_center_id"], d["account_code"], d["period_name"], float(d["allocated_amount"]))

    @router.post("/api/v1/finance/assets", permission="finance.write", tags=["Finance"])
    def create_asset(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_fixed_asset(
            req.tenant_id, _cid(req), d["asset_code"], d["name"], d.get("category", "General"),
            d["purchase_date"], float(d["purchase_cost"]), float(d.get("salvage_value", 0)),
            int(d.get("useful_life_years", 5)), d.get("depreciation_method", "SLM"),
            float(d.get("wdv_rate_pct", 15.0)), post_capitalization=bool(d.get("post_capitalization", False)),
        )

    @router.get("/api/v1/finance/assets", permission="finance.read", tags=["Finance"])
    def list_assets(req: Request) -> Any:
        return {"assets": svc.db.fetchall("SELECT * FROM fin_fixed_assets WHERE tenant_id = ? AND company_id = ?", (req.tenant_id, _cid(req)))}

    @router.post("/api/v1/finance/assets/{asset_id}/depreciate", permission="finance.write", tags=["Finance"])
    def depreciate(req: Request) -> Any:
        user = req.require_user()
        return svc.run_depreciation(req.tenant_id, _cid(req), req.path_params["asset_id"], actor_id=user["id"])

    @router.post("/api/v1/finance/period-locks", permission="finance.write", tags=["Finance"])
    def lock_period(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.lock_period(req.tenant_id, _cid(req), d["lock_until_date"], d.get("reason", ""), actor_id=user["id"])

    @router.get("/api/v1/finance/reports/trial-balance", permission="finance.read", tags=["Finance"])
    def trial_balance(req: Request) -> Any:
        return svc.trial_balance(req.tenant_id, _cid(req))

    @router.get("/api/v1/finance/reports/statements", permission="finance.read", tags=["Finance"])
    def statements(req: Request) -> Any:
        return svc.financial_statements(req.tenant_id, _cid(req))

    @router.get("/api/v1/finance/reports/aging", permission="finance.read", tags=["Finance"])
    def aging(req: Request) -> Any:
        return svc.get_aging_report(req.tenant_id, _cid(req), req.query.get("side", "ar"))

    @router.get("/api/v1/finance/reports/gst", permission="finance.read", tags=["Finance"])
    def gst(req: Request) -> Any:
        return svc.get_gst_summary(req.tenant_id, _cid(req))
