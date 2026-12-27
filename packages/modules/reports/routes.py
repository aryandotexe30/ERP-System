from __future__ import annotations

from typing import Any, Dict

from packages.core.http_router import Request, Router


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc = services["reports"]
    importer = services["importer"]

    def _key(req: Request) -> Any:
        return req.tenant_id, req.company_id or services["tenancy"].ensure_default_company(req.tenant_id)["id"]

    def _period(req: Request) -> Any:
        return req.query.get("start", ""), req.query.get("end", "")

    @router.get("/api/v1/reports/gst", permission="finance.read", tags=["Reports"])
    def gst(req: Request) -> Any:
        return svc.gst(*_key(req), *_period(req))

    @router.get("/api/v1/reports/registers", permission="finance.read", tags=["Reports"])
    def registers(req: Request) -> Any:
        return {"sales": svc.sales_register(*_key(req), *_period(req)), "purchases": svc.purchase_register(*_key(req), *_period(req))}

    @router.get("/api/v1/reports/profit", permission="finance.read", tags=["Reports"])
    def profit(req: Request) -> Any:
        return svc.profit(*_key(req), *_period(req))

    @router.get("/api/v1/reports/balances/{side}", permission="finance.read", tags=["Reports"])
    def balances(req: Request) -> Any:
        return {"accounts": svc.balances(*_key(req), req.path_params["side"])}

    @router.get("/api/v1/reports/statement/{side}/{party_id}", permission="finance.read", tags=["Reports"])
    def statement(req: Request) -> Any:
        return svc.statement(*_key(req), req.path_params["side"], req.path_params["party_id"], *_period(req))

    # Bringing in data writes to every area, so it is for administrators.
    @router.get("/api/v1/import/guide", permission="core.admin", tags=["Import"])
    def guide(req: Request) -> Any:
        return {"kinds": importer.guide()}

    @router.post("/api/v1/import/{kind}/check", permission="core.admin", tags=["Import"])
    def check(req: Request) -> Any:
        d = req.json_dict()
        out = importer.check(*_key(req), req.path_params["kind"], str(d.get("name", "")), str(d.get("content", "")))
        return {**out, "ready": out["ready"][:5], "ready_count": len(out["ready"])}

    @router.post("/api/v1/import/{kind}", permission="core.admin", tags=["Import"])
    def save(req: Request) -> Any:
        d = req.json_dict()
        return importer.save(*_key(req), req.path_params["kind"], str(d.get("name", "")), str(d.get("content", "")), str(d.get("warehouse_id") or ""), req.require_user()["id"])
