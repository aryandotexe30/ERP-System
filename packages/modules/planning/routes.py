from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router

BASE = "/api/v1/planning"


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc, tenancy = services["planning"], services["tenancy"]

    def company(req: Request) -> str:
        if not req.company_id:
            return str(tenancy.ensure_default_company(req.tenant_id)["id"])
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return str(found["id"])

    def save(path: str, fn: Callable[..., Any]) -> None:
        router.add("POST", BASE + path, lambda req: fn(req.tenant_id, company(req), req.json_dict(), req.require_user()["id"]), permission="manufacturing.write", tags=["Planning"])

    router.add("GET", BASE + "/plan", lambda req: svc.plan(req.tenant_id, company(req)), permission="manufacturing.read", tags=["Planning"])
    save("/settings", svc.save_settings)
    save("/rules", svc.set_rule)
    save("/customer-forecasts", svc.save_customer_forecast)
    save("/apply", svc.apply)
