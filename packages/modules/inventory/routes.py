from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.inventory.service import InventoryService


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: InventoryService = services["inventory"]

    def _cid(req: Request) -> str:
        return req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    @router.get("/api/v1/inventory/items", permission="inventory.read", tags=["Inventory"])
    def list_items(req: Request) -> Any:
        return {"items": svc.list_items(req.tenant_id, _cid(req), req.query.get("warehouse_id") or None)}

    @router.post("/api/v1/inventory/items", permission="inventory.write", tags=["Inventory"])
    def create_item(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_item(
            req.tenant_id, _cid(req), d["sku"], d["name"],
            category=d.get("category", "General"), uom=d.get("uom", "PCS"),
            standard_cost=float(d.get("standard_cost", 0)), selling_price=float(d.get("selling_price", 0)),
            tax_rate=float(d.get("tax_rate", 18)), hsn_sac=d.get("hsn_sac", ""), barcode=d.get("barcode", ""),
            valuation_method=d.get("valuation_method", "weighted_avg"),
            reorder_level=float(d.get("reorder_level", 0)), safety_stock=float(d.get("safety_stock", 0)),
            track_batch=bool(d.get("track_batch", False)), track_serial=bool(d.get("track_serial", False)),
            can_be_sold=bool(d.get("can_be_sold", True)), lead_time_days=int(d.get("lead_time_days", 7)),
        )

    @router.patch("/api/v1/inventory/items/{item_id}", permission="inventory.write", tags=["Inventory"])
    def update_item(req: Request) -> Any:
        return svc.update_item(req.tenant_id, _cid(req), req.path_params["item_id"], req.json_dict(), req.require_user()["id"])

    @router.get("/api/v1/inventory/warehouses", permission="inventory.read", tags=["Inventory"])
    def list_warehouses(req: Request) -> Any:
        return {"warehouses": svc.list_warehouses(req.tenant_id, _cid(req))}

    @router.post("/api/v1/inventory/warehouses", permission="inventory.write", tags=["Inventory"])
    def create_warehouse(req: Request) -> Any:
        d = req.json_dict()
        return svc.create_warehouse(req.tenant_id, _cid(req), d["code"], d["name"], d.get("warehouse_type", "standard"), d.get("city", ""))

    @router.post("/api/v1/inventory/movements", permission="inventory.write", tags=["Inventory"])
    def stock_move(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        try:
            return svc.record_manual_movement(
                req.tenant_id, _cid(req), d["item_id"], d["warehouse_id"], float(d["qty_delta"]),
                unit_cost=float(d["unit_cost"]) if d.get("unit_cost") is not None else None,
                movement_type=d.get("movement_type", "adjustment"),
                batch_no=d.get("batch_no"), serial_no=d.get("serial_no"),
                expiry_date=d.get("expiry_date"), offset_account_code=d.get("offset_account_code"),
                actor_id=user["id"],
            )
        except ValueError as exc:
            raise HTTPError(400, str(exc))

    @router.get("/api/v1/inventory/batches", permission="inventory.read", tags=["Inventory"])
    def batch_balances(req: Request) -> Any:
        item_id = req.query.get("item_id", "")
        if not item_id:
            raise HTTPError(400, "item_id query parameter is required")
        return {"batches": svc.get_batch_balances(req.tenant_id, _cid(req), item_id, req.query.get("warehouse_id"))}

    @router.get("/api/v1/inventory/ledger", permission="inventory.read", tags=["Inventory"])
    def ledger(req: Request) -> Any:
        return {"entries": svc.list_ledger(req.tenant_id, _cid(req), req.query.get("item_id"))}

    @router.post("/api/v1/inventory/transfers", permission="inventory.write", tags=["Inventory"])
    def transfer(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.transfer_stock(req.tenant_id, _cid(req), d["item_id"], d["from_warehouse_id"], d["to_warehouse_id"], float(d["qty"]), d.get("batch_no"), user["id"])

    @router.post("/api/v1/inventory/cycle-counts", permission="inventory.write", tags=["Inventory"])
    def cycle_count(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.post_cycle_count(req.tenant_id, _cid(req), d["warehouse_id"], d["item_id"], float(d["counted_qty"]), user["id"])

    @router.post("/api/v1/inventory/batches/quarantine", permission="inventory.write", tags=["Inventory"])
    def quarantine(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.quarantine_batch(req.tenant_id, _cid(req), d["item_id"], d["batch_no"], d.get("reason", "QC Hold"), user["id"])

    @router.post("/api/v1/inventory/batches/release", permission="inventory.write", tags=["Inventory"])
    def release_batch(req: Request) -> Any:
        d = req.json_dict()
        user = req.require_user()
        return svc.release_batch(req.tenant_id, _cid(req), d["item_id"], d["batch_no"], d.get("reason", "QC Cleared"), user["id"])

    @router.get("/api/v1/inventory/low-stock", permission="inventory.read", tags=["Inventory"])
    def low_stock(req: Request) -> Any:
        return {"items": svc.get_low_stock_items(req.tenant_id, _cid(req))}

    @router.get("/api/v1/inventory/analytics/abc", permission="inventory.read", tags=["Inventory"])
    def abc(req: Request) -> Any:
        return {"classification": svc.abc_analysis(req.tenant_id, _cid(req))}
