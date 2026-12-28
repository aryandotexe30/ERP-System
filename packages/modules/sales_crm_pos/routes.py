from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.sales_crm_pos.service import SalesCRMPOSService


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: SalesCRMPOSService = services["sales"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    # CRM & Customers
    @router.get("/api/v1/sales/customers", permission="sales.read", tags=["Sales"])
    def list_customers(req: Request) -> Any:
        return {"customers": svc.list_customers(req.tenant_id, _cid(req))}

    @router.post("/api/v1/sales/customers", permission="sales.write", tags=["Sales"])
    def create_customer(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_customer(
            req.tenant_id, _cid(req), d["code"], d["name"], d.get("email", ""), d.get("phone", ""),
            d.get("gstin", ""), d.get("state_code", "27"), d.get("territory", "West"),
            d.get("price_tier", "standard"), float(d.get("credit_limit", 0)),
            d.get("billing_address", ""), d.get("shipping_address", ""), int(d.get("payment_terms_days", 30)),
        )

    @router.patch("/api/v1/sales/customers/{customer_id}", permission="sales.write", tags=["Sales"])
    def update_customer(req: Request) -> Any:
        return svc.update_customer(req.tenant_id, _cid(req), req.path_params["customer_id"], req.json_dict(), req.require_user()["id"])

    @router.post("/api/v1/crm/leads", permission="sales.write", tags=["CRM"])
    def create_lead(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_lead(
            req.tenant_id, _cid(req), d["name"], d.get("company_name", ""), d.get("email", ""),
            d.get("phone", ""), d.get("source", "manual"), float(d.get("estimated_value", 0)), d.get("territory", "West"),
        )

    @router.get("/api/v1/crm/leads", permission="sales.read", tags=["CRM"])
    def list_leads(req: Request) -> Any:
        return {"leads": svc.db.fetchall("SELECT * FROM sales_leads WHERE tenant_id = ? AND company_id = ? ORDER BY score DESC", (req.tenant_id, _cid(req)))}

    @router.post("/api/v1/crm/leads/{lead_id}/convert", permission="sales.write", tags=["CRM"])
    def convert_lead(req: Request) -> Any:
        d = req.json_dict()
        return svc.convert_lead_to_opportunity(req.tenant_id, _cid(req), req.path_params["lead_id"], d.get("title"))

    @router.get("/api/v1/crm/pipeline", permission="sales.read", tags=["CRM"])
    def pipeline(req: Request) -> Any:
        return {"pipeline": svc.pipeline_kanban(req.tenant_id, _cid(req)), "summary": svc.deal_summary(req.tenant_id, _cid(req))}

    @router.post("/api/v1/crm/opportunities", permission="sales.write", tags=["CRM"])
    def create_deal(req: Request) -> Any:
        return svc.create_deal(req.tenant_id, _cid(req), req.json_dict(), req.require_user()["id"])

    @router.get("/api/v1/crm/opportunities/{opportunity_id}", permission="sales.read", tags=["CRM"])
    def get_deal(req: Request) -> Any:
        return {**svc.get_deal(req.tenant_id, _cid(req), req.path_params["opportunity_id"]), "promise": svc.deal_promise(req.tenant_id, _cid(req), req.path_params["opportunity_id"])}

    @router.post("/api/v1/crm/opportunities/{opportunity_id}/trials", permission="sales.write", tags=["CRM"])
    def add_trial(req: Request) -> Any:
        return svc.save_trial(req.tenant_id, _cid(req), req.path_params["opportunity_id"], req.json_dict(), req.require_user()["id"])

    @router.post("/api/v1/crm/opportunities/{opportunity_id}/trials/{trial_id}", permission="sales.write", tags=["CRM"])
    def trial_result(req: Request) -> Any:
        return svc.save_trial(req.tenant_id, _cid(req), req.path_params["opportunity_id"], req.json_dict(), req.require_user()["id"], req.path_params["trial_id"])

    @router.post("/api/v1/crm/opportunities/{opportunity_id}/quote", permission="sales.write", tags=["CRM"])
    def quote_deal(req: Request) -> Any:
        return svc.quote_deal(req.tenant_id, _cid(req), req.path_params["opportunity_id"], req.json_dict(), req.require_user()["id"])

    @router.post("/api/v1/crm/opportunities/{opportunity_id}/po", permission="sales.write", tags=["CRM"])
    def deal_po(req: Request) -> Any:
        return svc.receive_deal_po(req.tenant_id, _cid(req), req.path_params["opportunity_id"], req.json_dict(), req.require_user()["id"])

    @router.patch("/api/v1/crm/opportunities/{opportunity_id}", permission="sales.write", tags=["CRM"])
    def update_opportunity(req: Request) -> Any:
        return svc.update_opportunity(req.tenant_id, _cid(req), req.path_params["opportunity_id"], req.json_dict(), req.require_user()["id"])

    @router.get("/api/v1/sales/prices", permission="sales.read", tags=["Sales"])
    def list_prices(req: Request) -> Any:
        return {"prices": svc.list_prices(req.tenant_id, _cid(req))}

    # Quotations & Sales Orders
    @router.get("/api/v1/sales/quotations", permission="sales.read", tags=["Sales"])
    def list_quotes(req: Request) -> Any:
        return {"quotations": svc.list_quotations(req.tenant_id, _cid(req))}

    @router.get("/api/v1/sales/quotations/{quotation_id}", permission="sales.read", tags=["Sales"])
    def get_quote(req: Request) -> Any:
        return svc.get_quotation(req.tenant_id, _cid(req), req.path_params["quotation_id"])

    @router.post("/api/v1/sales/quotations/{quotation_id}/convert", permission="sales.write", tags=["Sales"])
    def convert_quote(req: Request) -> Any:
        d = req.json_dict()
        return svc.convert_quotation(req.tenant_id, _cid(req), req.path_params["quotation_id"], d.get("warehouse_id"), bool(d.get("reserve_stock", True)), req.require_user()["id"],
                                     d.get("customer_po_no", ""), d.get("customer_po_date", ""), d.get("deliver_by") or "", bool(d.get("non_cancellable")))

    @router.post("/api/v1/sales/quotations", permission="sales.write", tags=["Sales"])
    def create_quote(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.create_quotation(req.tenant_id, _cid(req), d["customer_id"], d["lines"], float(d.get("discount_pct", 0)), user["id"], d.get("valid_until"))

    @router.get("/api/v1/sales/orders", permission="sales.read", tags=["Sales"])
    def list_orders(req: Request) -> Any:
        return {"orders": svc.list_sales_orders(req.tenant_id, _cid(req))}

    @router.post("/api/v1/sales/orders", permission="sales.write", tags=["Sales"])
    def create_order(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.create_sales_order(
                req.tenant_id, _cid(req), d["customer_id"], d["lines"],
                warehouse_id=d.get("warehouse_id"), reserve_stock=bool(d.get("reserve_stock", True)),
                # Only someone who may approve orders can go over a customer's limit
                enforce_credit_limit=bool(d.get("enforce_credit_limit", True)) or not services["auth"].has_permission(req.tenant_id, user["id"], "approvals.write"),
                actor_id=user["id"], customer_po_no=d.get("customer_po_no", ""), customer_po_date=d.get("customer_po_date", ""),
                deliver_by=d.get("deliver_by") or "", non_cancellable=bool(d.get("non_cancellable")),
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.post("/api/v1/sales/orders/{order_id}/deliver", permission="sales.write", tags=["Sales"])
    def deliver_order(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.deliver_and_invoice(req.tenant_id, _cid(req), req.path_params["order_id"], d["warehouse_id"], d.get("carrier", ""), d.get("tracking_no", ""), user["id"], quantities=d.get("quantities"))
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.post("/api/v1/sales/orders/{order_id}/terms", permission="sales.write", tags=["Sales"])
    def order_terms(req: Request) -> Any:
        return svc.set_order_terms(req.tenant_id, _cid(req), req.path_params["order_id"], req.json_dict(), req.require_user()["id"])

    @router.post("/api/v1/sales/orders/{order_id}/cancel", permission="sales.write", tags=["Sales"])
    def cancel_order(req: Request) -> Any:
        return svc.cancel_sales_order(req.tenant_id, _cid(req), req.path_params["order_id"], req.json_dict().get("reason", ""), req.require_user()["id"])

    @router.get("/api/v1/sales/deliveries", permission="sales.read", tags=["Sales"])
    def list_deliveries(req: Request) -> Any:
        return {"deliveries": svc.list_deliveries(req.tenant_id, _cid(req))}

    @router.get("/api/v1/sales/rmas", permission="sales.read", tags=["Sales"])
    def list_returns(req: Request) -> Any:
        return {"returns": svc.list_returns(req.tenant_id, _cid(req))}

    @router.post("/api/v1/sales/rmas", permission="sales.write", tags=["Sales"])
    def create_rma(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.process_rma(req.tenant_id, _cid(req), d["customer_id"], d["item_id"], d["warehouse_id"], float(d["qty"]), d.get("refund_unit_price"), d.get("reason", ""), d.get("order_id"), user["id"], d.get("invoice_id"), d.get("batch_no"))

    # Offline-First POS
    @router.post("/api/v1/pos/shifts/open", permission="sales.write", tags=["POS"])
    def open_shift(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.open_pos_shift(req.tenant_id, _cid(req), d["terminal_id"], user["id"], float(d.get("opening_cash", 0)))

    @router.post("/api/v1/pos/shifts/{shift_id}/close", permission="sales.write", tags=["POS"])
    def close_shift(req: Request) -> Any:
        d = req.json_dict()
        return svc.close_pos_shift(req.tenant_id, req.path_params["shift_id"], float(d["counted_cash"]), float(d.get("paid_out") or 0), d.get("note", ""))

    @router.get("/api/v1/pos/shifts", permission="sales.read", tags=["POS"])
    def list_shifts(req: Request) -> Any:
        return {"shifts": svc.list_pos_shifts(req.tenant_id, _cid(req))}

    @router.post("/api/v1/pos/sync-batch", permission="sales.write", tags=["POS"])
    def sync_batch(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        result = svc.sync_pos_batch(req.tenant_id, _cid(req), d["warehouse_id"], d["orders"], user["id"])
        if result["failed"] and len(result["failed"]) == len(d["orders"]):
            raise HTTPError(400, result["failed"][0]["error"])
        return result

    @router.get("/api/v1/pos/orders", permission="sales.read", tags=["POS"])
    def list_pos_orders(req: Request) -> Any:
        rows = svc.db.fetchall("SELECT * FROM sales_pos_orders WHERE tenant_id = ? AND company_id = ? ORDER BY synced_at DESC LIMIT 100", (req.tenant_id, _cid(req)))
        return {"orders": rows}

    @router.get("/api/v1/pos/orders/{order_id}/receipt", permission="sales.read", tags=["POS"])
    def pos_receipt(req: Request) -> Any:
        return {"html": svc.render_thermal_receipt_html(req.tenant_id, req.path_params["order_id"])}
