from __future__ import annotations

from typing import Any, Callable, Dict, Tuple

from packages.core.http_router import HTTPError, Request, Router

BASE = "/api/v1/leads"


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc, tenancy = services["leads"], services["tenancy"]

    def key(req: Request) -> Tuple[str, str]:
        if not req.company_id:
            return req.tenant_id, str(tenancy.ensure_default_company(req.tenant_id)["id"])
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return req.tenant_id, str(found["id"])

    def see(path: str, fn: Callable[[Request], Any]) -> None:
        router.add("GET", BASE + path, fn, permission="sales.read", tags=["Leads"])

    def change(path: str, fn: Callable[[Request, str], Any]) -> None:
        router.add("POST", BASE + path, lambda req: fn(req, req.require_user()["id"]) or {"ok": True}, permission="sales.write", tags=["Leads"])

    def lead(req: Request) -> Tuple[str, str, str]:
        return (*key(req), req.path_params["lead_id"])

    def check_file(req: Request, _: str) -> Any:
        d = req.json_dict()
        found = svc.check_file(*key(req), str(d.get("name") or ""), str(d.get("content") or ""))
        return {**found, "ready": found["ready"][:5], "ready_count": len(found["ready"])}

    see("/setup", lambda req: svc.setup(*key(req), req.require_user()))
    see("/list", lambda req: {"leads": svc.list_leads(*key(req))})
    see("/one/{lead_id}", lambda req: svc.get_lead(*lead(req), req.require_user()))
    see("/one/{lead_id}/promise", lambda req: svc.promise(*lead(req)))
    see("/results", lambda req: svc.results(*key(req), req.query.get("start", ""), req.query.get("end", "")))
    see("/records", lambda req: {"records": svc.from_records(*key(req))})
    see("/found", lambda req: svc.found(*key(req), req.require_user()["id"]))
    see("/nearby", lambda req: svc.nearby(*key(req), req.require_user()["id"]))
    see("/jobs/{job_id}", lambda req: svc.job(*key(req), req.require_user()["id"], req.path_params["job_id"]))
    see("/file", lambda req: {"columns": svc.file_guide()})

    change("/list", lambda req, who: svc.create(*key(req), req.json_dict(), who))
    change("/one/{lead_id}", lambda req, who: svc.update(*lead(req), req.json_dict(), who))
    change("/one/{lead_id}/contacts", lambda req, who: svc.add_contact(*lead(req), req.json_dict(), who))
    change("/one/{lead_id}/steps/{step}", lambda req, who: svc.set_step(*lead(req), req.path_params["step"], req.json_dict(), who))
    change("/one/{lead_id}/deal", lambda req, who: svc.convert(*lead(req), who))
    change("/one/{lead_id}/close", lambda req, who: svc.close(*lead(req), req.json_dict().get("reason", ""), who, bool(req.json_dict().get("no_contact"))))
    change("/one/{lead_id}/reopen", lambda req, who: svc.reopen(*lead(req), who))
    change("/one/{lead_id}/research", lambda req, who: svc.research(*key(req), req.require_user(), req.path_params["lead_id"]))
    change("/one/{lead_id}/site", lambda req, who: svc.contact_page(*lead(req)))
    change("/one/{lead_id}/advice", lambda req, who: svc.advise(*key(req), req.require_user(), req.path_params["lead_id"]))
    change("/records", lambda req, who: svc.take_record(*key(req), str(req.json_dict().get("origin") or ""), bool(req.json_dict().get("add")), who))
    change("/found", lambda req, who: svc.find(*key(req), req.require_user(), req.json_dict()))
    change("/nearby", lambda req, who: svc.look_nearby(*key(req), req.require_user(), req.json_dict()))
    change("/nearby/decide", lambda req, who: svc.decide_nearby(*key(req), req.json_dict(), who))
    change("/picked", lambda req, who: svc.copy_found(*key(req), who, req.json_dict()))
    change("/found/{found_id}", lambda req, who: svc.decide(*key(req), req.path_params["found_id"], bool(req.json_dict().get("add")), who, bool(req.json_dict().get("anyway"))))
    change("/ideas", lambda req, who: svc.ideas(*key(req), req.require_user(), req.json_dict()))
    change("/read", lambda req, who: svc.read(*key(req), req.require_user(), req.json_dict()))
    change("/file/check", check_file)
    change("/file", lambda req, who: svc.save_file(*key(req), str(req.json_dict().get("name") or ""), str(req.json_dict().get("content") or ""), req.json_dict().get("source"), req.json_dict().get("assigned_to"), who))
