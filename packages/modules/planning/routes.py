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
    router.add("GET", BASE + "/production", lambda req: svc.production(req.tenant_id, company(req)), permission="manufacturing.read", tags=["Planning"])

    def see(path: str, fn: Callable[..., Any]) -> None:
        """Cash and what customers owe are for people who may see the accounts."""
        router.add("GET", BASE + path, fn, permission="finance.read", tags=["Planning"])

    see("/outlook", lambda req: {**svc.outlook(req.tenant_id, company(req)), "ai": svc.ai_state(req.tenant_id, req.require_user())})
    see("/what-if", lambda req: svc.what_if(req.tenant_id, company(req), req.query))
    see("/simulated", lambda req: svc.was_simulated(req.tenant_id, company(req)))
    see("/simulation", lambda req: svc.simulation(req.tenant_id, company(req)))
    see("/situations", lambda req: svc.situations(req.tenant_id, company(req)))
    see("/record", lambda req: svc.record(req.tenant_id, company(req)))
    see("/answers/{answer_id}", lambda req: svc.answer(req.tenant_id, company(req), req.require_user()["id"], req.path_params["answer_id"]))
    router.add("POST", BASE + "/ask", lambda req: svc.ask(req.tenant_id, company(req), req.require_user(), req.json_dict()), permission="finance.read", tags=["Planning"])
    save("/settings", svc.save_settings)
    save("/rules", svc.set_rule)
    save("/customer-forecasts", svc.save_customer_forecast)
    save("/apply", svc.apply)
