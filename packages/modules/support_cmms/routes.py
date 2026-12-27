from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.support_cmms.demo import load_sample_data
from packages.modules.support_cmms.service import SupportService

BASE = "/api/v1/support"
READ, TICKET, WORK, WRITE, APPROVE, INTAKE = (f"cmms.{p}" for p in ("read", "ticket", "work", "write", "approve", "intake"))

# What the work costs the company, and what contracts are worth, is for those who manage the service.
PRIVATE = {"unit_cost", "cost", "parts_cost", "labour_cost", "labour_cost_rate", "service_cost", "amount", "value", "billed", "margin", "account_code"}


def without_costs(data: Any) -> Any:
    if isinstance(data, list):
        return [without_costs(d) for d in data]
    if isinstance(data, dict):
        # A meter reading and a chart row also have a `value`, which is not money.
        money = "contract_no" in data or "value" not in data
        return {k: without_costs(v) for k, v in data.items() if k not in PRIVATE or (k == "value" and not money)}
    return data


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: SupportService = services["cmms"]
    tenancy, auth = services["tenancy"], services["auth"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def answer(req: Request, data: Any) -> Any:
        return data if auth.has_permission(req.tenant_id, req.require_user()["id"], WRITE) else without_costs(data)

    def get(path: str, fn: Callable[[str, str, Request], Any]) -> None:
        def handler(req: Request) -> Any:
            cid = company(req)
            svc.tick(req.tenant_id, cid)
            return answer(req, fn(req.tenant_id, cid, req))
        router.add("GET", BASE + path, handler, permission=READ, tags=["Support & Maintenance"])

    def post(path: str, permission: str, fn: Callable[[str, str, Any, Dict[str, Any], str], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return answer(req, fn(req.tenant_id, company(req), req.path_params.get("id"), req.json_dict(), req.require_user()["id"]))
        router.add(method, BASE + path, handler, permission=permission, tags=["Support & Maintenance"])

    # Setup and overview
    post("/setup", WRITE, lambda t, c, i, d, a: svc.setup(t, c))
    post("/sample-data", WRITE, lambda t, c, i, d, a: load_sample_data(svc, t, c, a))
    post("/run-checks", WRITE, lambda t, c, i, d, a: svc.run_checks(t, c))
    get("/options", lambda t, c, r: svc.options(t, c))
    get("/summary", lambda t, c, r: svc.summary(t, c))
    get("/reports", lambda t, c, r: svc.reports(t, c, r.query.get("from")))
    get("/settings", lambda t, c, r: {"settings": svc.settings(t, c), "policies": svc.list_policies(t, c), "warranty_terms": svc.list_warranty_terms(t, c)})
    post("/settings", WRITE, lambda t, c, i, d, a: svc.save_settings(t, c, d, a), method="PUT")
    post("/policies", WRITE, lambda t, c, i, d, a: svc.save_policy(t, c, None, d, a))
    post("/policies/{id}", WRITE, svc.save_policy, method="PUT")
    post("/warranty-terms", WRITE, lambda t, c, i, d, a: svc.set_warranty_term(t, c, d, a))

    # Tickets
    get("/tickets", lambda t, c, r: {"tickets": svc.list_tickets(t, c, r.query.get("scope", "open"))})
    post("/tickets", TICKET, lambda t, c, i, d, a: svc.create_ticket(t, c, d, a))
    get("/tickets/{id}", lambda t, c, r: svc.get_ticket(t, c, r.path_params["id"]))
    post("/tickets/{id}", TICKET, svc.update_ticket, method="PUT")
    post("/tickets/{id}/messages", TICKET, svc.reply)
    post("/tickets/{id}/status", TICKET, svc.set_ticket_status)
    post("/tickets/{id}/resolve", TICKET, svc.resolve_ticket)
    post("/tickets/{id}/close", TICKET, svc.close_ticket)
    post("/intake", INTAKE, lambda t, c, i, d, a: svc.intake(t, c, d, a))
    post("/tickets/from-message", TICKET, lambda t, c, i, d, a: svc.intake(t, c, d, a))

    # Knowledge
    get("/articles", lambda t, c, r: {"articles": svc.list_articles(t, c, r.query.get("q", ""))})
    post("/articles", TICKET, lambda t, c, i, d, a: svc.save_article(t, c, None, d, a))
    get("/articles/{id}", lambda t, c, r: svc.get_article(t, c, r.path_params["id"]))
    post("/articles/{id}", TICKET, svc.save_article, method="PUT")
    post("/articles/{id}/helped", READ, lambda t, c, i, d, a: svc.article_helped(t, c, i, a))

    # Equipment, warranty and readings
    get("/assets", lambda t, c, r: {"assets": svc.list_assets(t, c, r.query.get("kind"))})
    post("/assets", WRITE, lambda t, c, i, d, a: svc.create_assets(t, c, d, a))
    post("/assets/import-machines", WRITE, lambda t, c, i, d, a: svc.import_machines(t, c, d, a))
    get("/lookup", lambda t, c, r: svc.lookup(t, c, r.query.get("q", "")))
    get("/assets/{id}", lambda t, c, r: svc.get_asset(t, c, r.path_params["id"]))
    post("/assets/{id}", WRITE, svc.update_asset, method="PUT")
    post("/assets/{id}/retire", WRITE, svc.retire_asset)
    post("/assets/{id}/points", WRITE, svc.create_point)
    post("/points/{id}/readings", WORK, svc.add_reading)

    # Contracts
    get("/contracts", lambda t, c, r: {"contracts": svc.list_contracts(t, c)})
    post("/contracts", WRITE, lambda t, c, i, d, a: svc.create_contract(t, c, d, a))
    get("/contracts/{id}", lambda t, c, r: svc.get_contract(t, c, r.path_params["id"]))
    post("/contracts/{id}", WRITE, svc.update_contract, method="PUT")
    post("/contracts/{id}/activate", APPROVE, lambda t, c, i, d, a: svc.activate_contract(t, c, i, a))
    post("/contracts/{id}/renew", WRITE, svc.renew_contract)
    post("/contracts/{id}/cancel", APPROVE, svc.cancel_contract)
    post("/contract-bills/{id}/invoice", APPROVE, lambda t, c, i, d, a: svc.bill_contract(t, c, i, a))

    # Maintenance schedules
    get("/plans", lambda t, c, r: {"plans": svc.list_plans(t, c)})
    post("/plans", WRITE, lambda t, c, i, d, a: svc.create_plan(t, c, d, a))
    post("/plans/{id}/status", WRITE, svc.set_plan_status)
    post("/plans/{id}/start", WRITE, lambda t, c, i, d, a: svc.start_plan_now(t, c, i, a))

    # Jobs
    get("/jobs", lambda t, c, r: {"jobs": svc.list_jobs(t, c, r.query.get("scope", "open"))})
    get("/my-jobs", lambda t, c, r: {"jobs": svc.list_jobs(t, c, "open", r.require_user()["id"]), "free": [j for j in svc.list_jobs(t, c) if not j["assigned_to"]]})
    get("/board", lambda t, c, r: svc.dispatch_board(t, c, r.query.get("day")))
    post("/jobs", TICKET, lambda t, c, i, d, a: svc.create_job(t, c, d, a))
    get("/jobs/{id}", lambda t, c, r: svc.get_job(t, c, r.path_params["id"]))
    post("/jobs/{id}/assign", WRITE, svc.assign_job)
    post("/jobs/{id}/cancel", WRITE, svc.cancel_job)
    post("/jobs/{id}/travel", WORK, svc.start_travel)
    post("/jobs/{id}/check-in", WORK, svc.check_in)
    post("/jobs/{id}/hold", WORK, svc.hold_job)
    post("/jobs/{id}/checklist", WORK, svc.save_checklist)
    post("/jobs/{id}/readings", WORK, svc.add_job_reading)
    post("/jobs/{id}/parts", WORK, svc.issue_part)
    post("/job-parts/{id}/return", WORK, svc.return_part)
    post("/jobs/{id}/photos", WORK, svc.add_photo)
    get("/photos/{id}", lambda t, c, r: svc.get_photo(t, c, r.path_params["id"]))
    get("/jobs/{id}/signature", lambda t, c, r: svc.get_signature(t, c, r.path_params["id"]))
    post("/jobs/{id}/complete", WORK, svc.complete_job)
    post("/jobs/{id}/send-back", APPROVE, svc.reopen_job)
    post("/jobs/{id}/close", APPROVE, svc.close_job)
