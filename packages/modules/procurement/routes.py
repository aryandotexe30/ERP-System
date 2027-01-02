from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.procurement.service import ProcurementService


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: ProcurementService = services["procurement"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    @router.get("/api/v1/procurement/vendors", permission="procurement.read", tags=["Procurement"])
    def list_vendors(req: Request) -> Any:
        return {"vendors": svc.list_vendors(req.tenant_id, _cid(req))}

    @router.post("/api/v1/procurement/vendors", permission="procurement.write", tags=["Procurement"])
    def create_vendor(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_vendor(
            req.tenant_id, _cid(req), d["code"], d["name"],
            d.get("email", ""), d.get("phone", ""), d.get("gstin_tax_id", ""),
            d.get("msme_reg_no", ""), int(d.get("payment_terms_days", 30)),
            d.get("address", ""), d.get("state_code", ""), d.get("advance_pct") or 0,
        )

    @router.patch("/api/v1/procurement/vendors/{vendor_id}", permission="procurement.write", tags=["Procurement"])
    def update_vendor(req: Request) -> Any:
        return svc.update_vendor(req.tenant_id, _cid(req), req.path_params["vendor_id"], req.json_dict(), req.require_user()["id"])

    @router.get("/api/v1/procurement/requisitions", permission="procurement.read", tags=["Procurement"])
    def list_requisitions(req: Request) -> Any:
        return {"requisitions": svc.purchase_requests(req.tenant_id, _cid(req))}

    # The service checks who may ask: also the store, which can't place orders.
    @router.post("/api/v1/procurement/requisitions", permission="procurement.read", tags=["Procurement"])
    def create_pr(req: Request) -> Any:
        return svc.ask_for_items(req.tenant_id, _cid(req), req.require_user()["id"], req.json_dict())

    @router.post("/api/v1/procurement/requisitions/{req_id}/decide", permission="approvals.write", tags=["Procurement"])
    def decide_pr(req: Request) -> Any:
        d = req.json_dict()
        return svc.decide_requisition(req.tenant_id, _cid(req), req.path_params["req_id"], req.require_user()["id"], d.get("decision", ""), d.get("reason", ""))

    @router.post("/api/v1/procurement/requisitions/{req_id}/withdraw", permission="procurement.read", tags=["Procurement"])
    def withdraw_pr(req: Request) -> Any:
        return svc.withdraw_requisition(req.tenant_id, _cid(req), req.path_params["req_id"], req.require_user()["id"])

    @router.post("/api/v1/procurement/requisitions/{req_id}/finish", permission="procurement.write", tags=["Procurement"])
    def finish_pr(req: Request) -> Any:
        return svc.finish_requisition(req.tenant_id, _cid(req), req.path_params["req_id"], req.require_user()["id"])

    @router.post("/api/v1/procurement/requisitions/auto-reorder", permission="procurement.write", tags=["Procurement"])
    def auto_pr(req: Request) -> Any:
        user = req.require_user()
        pr = svc.auto_generate_reorder_requisition(req.tenant_id, _cid(req), user["id"])
        return {"requisition": pr}

    @router.post("/api/v1/procurement/rfqs", permission="procurement.write", tags=["Procurement"])
    def create_rfq(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_rfq(req.tenant_id, _cid(req), d["title"], d["items"])

    @router.post("/api/v1/procurement/rfqs/{rfq_id}/quotes", permission="procurement.write", tags=["Procurement"])
    def submit_quote(req: Request) -> Any:
        d = req.json_dict()
        return svc.submit_rfq_quote(req.tenant_id, req.path_params["rfq_id"], d["vendor_id"], float(d["unit_price_total"]), float(d.get("freight_cost", 0)), int(d.get("lead_time_days", 7)), d.get("notes", ""))

    @router.get("/api/v1/procurement/rfqs/{rfq_id}/compare", permission="procurement.read", tags=["Procurement"])
    def compare_rfq(req: Request) -> Any:
        return {"comparison": svc.compare_rfq_quotes(req.tenant_id, req.path_params["rfq_id"])}

    @router.get("/api/v1/procurement/purchase-orders", permission="procurement.read", tags=["Procurement"])
    def list_pos(req: Request) -> Any:
        return {"purchase_orders": svc.list_pos(req.tenant_id, _cid(req))}

    @router.post("/api/v1/procurement/purchase-orders", permission="procurement.write", tags=["Procurement"])
    def create_po(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        for req_id in {d.get("requisition_id"), *(ln.get("requisition_id") for ln in d["lines"])} - {None, ""}:
            svc.approved_requisition(req.tenant_id, _cid(req), req_id)
        if d.get("rfq_id"):
            svc.check_chosen_supplier(req.tenant_id, _cid(req), d["rfq_id"], d["vendor_id"])
        return svc.create_po(
            req.tenant_id, _cid(req), d["vendor_id"], d["lines"],
            expected_date=d.get("expected_date"), po_type=d.get("po_type", "standard"), actor_id=user["id"],
            requisition_id=d.get("requisition_id") or None, rfq_id=d.get("rfq_id") or None,
        )

    @router.post("/api/v1/procurement/purchase-orders/{po_id}/deliveries", permission="procurement.write", tags=["Procurement"])
    def plan_deliveries(req: Request) -> Any:
        return svc.plan_deliveries(req.tenant_id, _cid(req), req.path_params["po_id"], req.json_dict(), req.require_user()["id"])

    @router.post("/api/v1/procurement/purchase-orders/{po_id}/cancel", permission="procurement.write", tags=["Procurement"])
    def cancel_po(req: Request) -> Any:
        return svc.cancel_po(req.tenant_id, _cid(req), req.path_params["po_id"], req.json_dict().get("reason", ""), req.require_user()["id"])

    @router.post("/api/v1/procurement/grns", permission="procurement.write", tags=["Procurement"])
    def receive_grn(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.receive_grn(
                req.tenant_id, _cid(req), d["po_id"], d["warehouse_id"], d["lines"],
                qc_hold=bool(d.get("qc_hold", False)),
                actor_id=user["id"],
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.get("/api/v1/procurement/grns", permission="procurement.read", tags=["Procurement"])
    def list_grns(req: Request) -> Any:
        rows = svc.db.fetchall("SELECT * FROM proc_grns WHERE tenant_id = ? AND company_id = ? ORDER BY created_at DESC", (req.tenant_id, _cid(req)))
        return {"grns": rows}

    @router.post("/api/v1/procurement/grns/{grn_id}/match-bill", permission="procurement.write", tags=["Procurement"])
    def match_bill(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.create_3way_matched_bill(req.tenant_id, _cid(req), req.path_params["grn_id"], d.get("vendor_invoice_no", ""), float(d.get("tds_rate", 0)), user["id"])

    @router.post("/api/v1/procurement/grns/{grn_id}/landed-cost", permission="procurement.write", tags=["Procurement"])
    def landed_cost(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.apply_landed_cost(
            req.tenant_id, _cid(req), req.path_params["grn_id"],
            float(d.get("freight_cost", 0)), float(d.get("customs_duty", 0)),
            float(d.get("insurance_cost", 0)), float(d.get("other_charges", 0)),
            d.get("hs_code", ""), d.get("lc_reference", ""), user["id"], d.get("vendor_id"),
        )

    @router.get("/api/v1/procurement/returns", permission="procurement.read", tags=["Procurement"])
    def list_purchase_returns(req: Request) -> Any:
        return {"returns": svc.list_purchase_returns(req.tenant_id, _cid(req))}

    @router.post("/api/v1/procurement/returns", permission="procurement.write", tags=["Procurement"])
    def purchase_return(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.create_purchase_return(
            req.tenant_id, _cid(req), d["vendor_id"], d["item_id"], d["warehouse_id"],
            float(d["qty"]), float(d["unit_cost"]) if d.get("unit_cost") is not None else None, d.get("reason", ""), d.get("grn_id"), user["id"],
            batch_no=d.get("batch_no") or None,
        )
