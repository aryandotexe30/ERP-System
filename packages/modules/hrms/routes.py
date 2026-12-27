from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.hrms.demo import load_sample_data
from packages.modules.hrms.service import HRService

BASE = "/api/v1/hrms"
# "hrms.read" is also held by everyone with "*.read", so it covers the directory only. Never put personal or pay details behind it.
READ, WRITE, APPROVE = "hrms.read", "hrms.write", "hrms.approve"
PAY_VIEW, PAY_RUN, PAY_APPROVE = "hrms.payroll.view", "hrms.payroll.run", "hrms.payroll.approve"
SELF = "hrms.self"


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: HRService = services["hrms"]
    tenancy, auth = services["tenancy"], services["auth"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def get(path: str, permission: str, fn: Callable[[str, str, Request], Any]) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), req), permission=permission, tags=["HR & Payroll"])

    def post(path: str, permission: str, fn: Callable[[str, str, Any, Dict[str, Any], str], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return fn(req.tenant_id, company(req), req.path_params.get("id"), req.json_dict(), req.require_user()["id"])
        router.add(method, BASE + path, handler, permission=permission, tags=["HR & Payroll"])

    def own(method: str, path: str, fn: Callable[[str, str, str, Dict[str, str], Dict[str, Any]], Any]) -> None:
        """Self-service: any signed-in person, for their own record only. A limited API key needs the hrms.self scope."""
        def handler(req: Request) -> Any:
            user = req.require_user()
            scopes = user.get("api_key_scopes")
            if scopes is not None and not auth.scopes_allow(scopes, SELF):
                raise HTTPError(403, "Forbidden: this API key cannot use self-service")
            return fn(req.tenant_id, company(req), user["id"], {**req.query, **req.path_params}, req.json_dict())
        router.add(method, BASE + path, handler, tags=["My HR"])

    # Overview and setup
    get("/overview", WRITE, lambda t, c, r: svc.overview(t, c))
    get("/options", WRITE, lambda t, c, r: svc.options(t, c))
    post("/setup", WRITE, lambda t, c, i, d, a: svc.setup(t, c, a))
    post("/sample-data", PAY_RUN, lambda t, c, i, d, a: load_sample_data(svc, t, c, a))
    get("/settings", WRITE, lambda t, c, r: svc.get_settings(t, c))
    post("/settings", PAY_RUN, lambda t, c, i, d, a: svc.save_settings(t, c, d, a), method="PUT")
    get("/rules", WRITE, lambda t, c, r: {"rules": svc.list_rules(t, c)})
    post("/rules", PAY_RUN, lambda t, c, i, d, a: svc.add_rule(t, c, d, a))

    # People
    get("/directory", READ, lambda t, c, r: {"people": svc.list_employees(t, c, include_exited=False)})
    get("/employees", WRITE, lambda t, c, r: {"employees": svc.list_employees(t, c)})
    post("/employees", WRITE, lambda t, c, i, d, a: svc.create_employee(t, c, d, a))
    get("/employees/{id}", WRITE, lambda t, c, r: svc.get_employee(t, c, r.path_params["id"]))
    post("/employees/{id}", WRITE, svc.update_employee, method="PUT")
    post("/employees/{id}/exit", WRITE, svc.start_exit)
    post("/employees/{id}/cancel-exit", WRITE, lambda t, c, i, d, a: svc.cancel_exit(t, c, i, a))
    get("/logins", WRITE, lambda t, c, r: svc.logins(t, c))
    post("/employees/{id}/login", WRITE, svc.link_login)
    post("/employees/{id}/remove-login", WRITE, lambda t, c, i, d, a: svc.unlink_login(t, c, i, a))
    get("/departments", READ, lambda t, c, r: {"departments": svc.list_departments(t, c)})
    post("/departments", WRITE, lambda t, c, i, d, a: svc.save_department(t, c, d, a))
    post("/departments/{id}", WRITE, lambda t, c, i, d, a: svc.save_department(t, c, d, a, i), method="PUT")
    get("/cost-centers", WRITE, lambda t, c, r: {"cost_centers": [{"id": x["cost_center_id"], "name": x["name"]} for x in svc._cost_centers(t, c)]})

    # Time
    get("/shifts", READ, lambda t, c, r: {"shifts": svc.list_shifts(t, c)})
    post("/shifts", WRITE, lambda t, c, i, d, a: svc.save_shift(t, c, d, a))
    post("/shifts/{id}", WRITE, lambda t, c, i, d, a: svc.save_shift(t, c, d, a, i), method="PUT")
    get("/sites", WRITE, lambda t, c, r: {"sites": svc.list_sites(t, c)})
    post("/sites", WRITE, lambda t, c, i, d, a: svc.create_site(t, c, d, a))
    get("/holidays", READ, lambda t, c, r: {"holidays": svc.list_holidays(t, c)})
    post("/holidays", WRITE, lambda t, c, i, d, a: svc.add_holiday(t, c, d, a))
    post("/holidays/{id}/remove", WRITE, lambda t, c, i, d, a: svc.remove_holiday(t, c, i, a))
    get("/roster", WRITE, lambda t, c, r: svc.roster(t, c, r.query.get("from", "")))
    post("/roster", WRITE, lambda t, c, i, d, a: svc.set_roster(t, c, d, a))
    get("/attendance", WRITE, lambda t, c, r: svc.attendance_register(t, c, r.query.get("period", "")))
    get("/attendance/day", WRITE, lambda t, c, r: svc.attendance_day(t, c, r.query.get("date", "")))
    post("/attendance", WRITE, lambda t, c, i, d, a: svc.mark_attendance(t, c, d, a))
    post("/attendance/punches", WRITE, lambda t, c, i, d, a: svc.import_punches(t, c, d, a))
    post("/attendance/overtime", APPROVE, lambda t, c, i, d, a: svc.approve_overtime(t, c, d, a))
    get("/approvals", APPROVE, lambda t, c, r: svc.waiting_approvals(t, c))
    post("/corrections/{id}/decide", APPROVE, svc.decide_correction)

    # Leave
    get("/leave-types", WRITE, lambda t, c, r: {"leave_types": svc.list_leave_types(t, c)})
    post("/leave-types", WRITE, lambda t, c, i, d, a: svc.save_leave_type(t, c, d, a))
    post("/leave-types/{id}", WRITE, lambda t, c, i, d, a: svc.save_leave_type(t, c, d, a, i), method="PUT")
    get("/leave", WRITE, lambda t, c, r: {"requests": svc.list_leave_requests(t, c)})
    get("/leave/balances", WRITE, lambda t, c, r: {"people": svc.leave_balance_sheet(t, c)})
    post("/employees/{id}/leave", WRITE, svc.request_leave)
    post("/employees/{id}/leave-balance", APPROVE, lambda t, c, i, d, a: {"balances": svc.adjust_leave(t, c, i, d, a)})
    post("/leave/{id}/decide", APPROVE, svc.decide_leave)
    post("/leave/{id}/cancel", APPROVE, lambda t, c, i, d, a: svc.cancel_leave(t, c, i, a))

    # Pay
    get("/structures", PAY_VIEW, lambda t, c, r: {"structures": svc.list_structures(t, c)})
    post("/structures", PAY_RUN, lambda t, c, i, d, a: svc.save_structure(t, c, d, a))
    post("/structures/{id}", PAY_RUN, lambda t, c, i, d, a: svc.save_structure(t, c, d, a, i), method="PUT")
    get("/employees/{id}/pay", PAY_VIEW, lambda t, c, r: {**svc.salary_history(t, c, r.path_params["id"]), "profile": svc.get_profile(t, c, r.path_params["id"])})
    post("/employees/{id}/pay", PAY_RUN, svc.set_salary)
    post("/employees/{id}/pay-preview", PAY_VIEW, lambda t, c, i, d, a: svc.preview_salary(t, c, i, d))
    post("/employees/{id}/pay-profile", PAY_RUN, svc.save_profile, method="PUT")
    get("/employees/{id}/tax", PAY_VIEW, lambda t, c, r: svc.get_declaration(t, r.path_params["id"], int(r.query.get("year", "0"))))
    post("/employees/{id}/tax", PAY_RUN, lambda t, c, i, d, a: svc.save_declaration(t, c, i, d, a, verify=True), method="PUT")
    get("/employees/{id}/year", PAY_VIEW, lambda t, c, r: svc.year_statement(t, c, r.path_params["id"], int(r.query.get("year", "0"))))
    get("/loans", PAY_VIEW, lambda t, c, r: {"loans": svc.list_loans(t, c)})
    post("/employees/{id}/loans", PAY_RUN, svc.request_loan)
    post("/loans/{id}/decide", PAY_APPROVE, svc.decide_loan)
    get("/claims", APPROVE, lambda t, c, r: {"claims": svc.list_claims(t, c)})
    get("/claims/{id}/receipt", APPROVE, lambda t, c, r: svc.claim_receipt(t, c, r.path_params["id"]))
    post("/claims/{id}/decide", APPROVE, svc.decide_claim)
    get("/pay-inputs", PAY_VIEW, lambda t, c, r: {"inputs": svc.list_inputs(t, c)})
    post("/pay-inputs", PAY_RUN, lambda t, c, i, d, a: svc.add_input(t, c, d, a))
    post("/pay-inputs/{id}/remove", PAY_RUN, lambda t, c, i, d, a: svc.remove_input(t, c, i, a))
    get("/pay-runs", PAY_VIEW, lambda t, c, r: {"runs": svc.list_runs(t, c)})
    post("/pay-runs", PAY_RUN, lambda t, c, i, d, a: svc.create_run(t, c, d, a))
    get("/pay-runs/{id}", PAY_VIEW, lambda t, c, r: svc.get_run(t, c, r.path_params["id"]))
    post("/pay-runs/{id}/recalculate", PAY_RUN, svc.recalculate_run)
    post("/pay-runs/{id}/approve", PAY_APPROVE, svc.approve_run)
    post("/pay-runs/{id}/reopen", PAY_APPROVE, svc.reopen_run)
    post("/pay-runs/{id}/pay", PAY_RUN, svc.pay_run)
    post("/pay-runs/{id}/delete", PAY_RUN, lambda t, c, i, d, a: svc.delete_run(t, c, i, a))
    post("/pay-runs/{id}/file", PAY_RUN, lambda t, c, i, d, a: svc.run_file(t, c, i, str(d.get("kind", "")), a))
    get("/payslips/{id}", PAY_VIEW, lambda t, c, r: svc.get_slip(t, c, r.path_params["id"]))

    # Documents, checklists and company things
    get("/employees/{id}/file", WRITE, lambda t, c, r: svc.employee_file(t, c, r.path_params["id"]))
    post("/employees/{id}/documents", WRITE, svc.add_document)
    get("/documents/{id}/file", WRITE, lambda t, c, r: svc.document_file(t, c, r.path_params["id"]))
    post("/documents/{id}/remove", WRITE, lambda t, c, i, d, a: svc.remove_document(t, c, i, a))
    get("/checklists", WRITE, lambda t, c, r: svc.get_checklists(t, c))
    post("/checklists", WRITE, lambda t, c, i, d, a: svc.save_checklist(t, c, d, a))
    post("/employees/{id}/checklist", WRITE, svc.start_checklist)
    post("/tasks/{id}", WRITE, svc.set_task)
    get("/assets", WRITE, lambda t, c, r: {"assets": svc.list_assets(t, c)})
    post("/assets", WRITE, lambda t, c, i, d, a: svc.save_asset(t, c, d, a))
    post("/assets/{id}", WRITE, lambda t, c, i, d, a: svc.save_asset(t, c, d, a, i), method="PUT")
    post("/assets/{id}/move", WRITE, svc.move_asset)
    get("/assets/{id}/history", WRITE, lambda t, c, r: svc.asset_history(t, c, r.path_params["id"]))

    # Hiring
    def sees_pay(req: Request) -> bool:
        user = req.require_user()
        scopes = user.get("api_key_scopes")
        return auth.has_permission(req.tenant_id, user["id"], PAY_VIEW) and (scopes is None or auth.scopes_allow(scopes, PAY_VIEW))

    get("/jobs", WRITE, lambda t, c, r: {"jobs": svc.list_jobs(t, c)})
    post("/jobs", WRITE, lambda t, c, i, d, a: svc.save_job(t, c, d, a))
    post("/jobs/{id}", WRITE, lambda t, c, i, d, a: svc.save_job(t, c, d, a, i), method="PUT")
    post("/jobs/{id}/decide", APPROVE, svc.decide_job)
    get("/candidates", WRITE, lambda t, c, r: {"candidates": svc.list_candidates(t, c)})
    post("/candidates", WRITE, lambda t, c, i, d, a: svc.save_candidate(t, c, d, a))
    get("/candidates/{id}", WRITE, lambda t, c, r: svc.get_candidate(t, c, r.path_params["id"], sees_pay(r)))
    post("/candidates/{id}", WRITE, lambda t, c, i, d, a: svc.save_candidate(t, c, d, a, i), method="PUT")
    get("/candidates/{id}/file", WRITE, lambda t, c, r: svc.candidate_file(t, c, r.path_params["id"]))
    post("/candidates/{id}/move", WRITE, svc.move_candidate)
    post("/candidates/{id}/interviews", WRITE, svc.plan_interview)
    post("/interviews/{id}/finish", WRITE, svc.finish_interview)
    post("/candidates/{id}/offers", PAY_RUN, svc.make_offer)
    post("/offers/{id}/answer", WRITE, svc.answer_offer)
    post("/candidates/{id}/hire", PAY_RUN, svc.hire)

    # Reviews and training
    get("/review-rounds", WRITE, lambda t, c, r: {"rounds": svc.list_cycles(t, c)})
    post("/review-rounds", WRITE, lambda t, c, i, d, a: svc.start_cycle(t, c, d, a))
    post("/review-rounds/{id}/close", WRITE, lambda t, c, i, d, a: svc.close_cycle(t, c, i, a))
    get("/reviews/{id}", WRITE, lambda t, c, r: svc.get_review(t, c, r.path_params["id"]))
    post("/reviews/{id}/goals", WRITE, svc.set_goals)
    post("/reviews/{id}/progress", WRITE, svc.update_progress)
    post("/reviews/{id}/finish", WRITE, svc.finish_review)
    post("/reviews/{id}/reopen", WRITE, lambda t, c, i, d, a: svc.reopen_review(t, c, i, a))
    get("/trainings", WRITE, lambda t, c, r: {"trainings": svc.list_courses(t, c)})
    post("/trainings", WRITE, lambda t, c, i, d, a: svc.save_course(t, c, d, a))
    post("/trainings/{id}", WRITE, lambda t, c, i, d, a: svc.save_course(t, c, d, a, i), method="PUT")
    post("/trainings/{id}/record", WRITE, svc.record_course)

    # My HR
    def mine(fn: Callable[..., Any]) -> Callable[[str, str, str, Dict[str, str], Dict[str, Any]], Any]:
        return lambda t, c, u, p, d: fn(t, c, svc._me(t, c, u)["id"], d, u)

    own("GET", "/me", lambda t, c, u, p, d: svc.me(t, c, u))
    own("PUT", "/me", lambda t, c, u, p, d: svc.update_me(t, c, u, d))
    own("POST", "/me/check", lambda t, c, u, p, d: svc.check_in_out(t, c, svc._me(t, c, u), d))
    own("POST", "/me/leave", mine(svc.request_leave))
    own("POST", "/me/leave/{id}/cancel", lambda t, c, u, p, d: svc.cancel_own_leave(t, c, u, p["id"]))
    own("POST", "/me/corrections", mine(svc.request_correction))
    own("POST", "/me/claims", mine(svc.submit_claim))
    own("POST", "/me/loans", mine(svc.request_loan))
    own("PUT", "/me/tax", mine(svc.save_declaration))
    own("GET", "/me/payslips/{id}", lambda t, c, u, p, d: svc.get_slip(t, c, p["id"], svc._me(t, c, u)["id"]))
    own("GET", "/me/year", lambda t, c, u, p, d: svc.year_statement(t, c, svc._me(t, c, u)["id"], int(p.get("year", "0"))))
    own("GET", "/me/projects", lambda t, c, u, p, d: {"projects": svc._me(t, c, u) and svc.options(t, c)["projects"]})
    own("POST", "/me/team/{kind}/{id}/decide", lambda t, c, u, p, d: svc.team_decide(t, c, u, p["kind"], p["id"], d))
    own("GET", "/me/file", lambda t, c, u, p, d: svc.employee_file(t, c, svc._me(t, c, u)["id"], own=True))
    own("POST", "/me/documents", lambda t, c, u, p, d: svc.add_document(t, c, svc._me(t, c, u)["id"], d, u, own=True))
    own("GET", "/me/documents/{id}/file", lambda t, c, u, p, d: svc.document_file(t, c, p["id"], svc._me(t, c, u)["id"]))
    own("GET", "/me/reviews", lambda t, c, u, p, d: svc.list_own_reviews(t, svc._me(t, c, u)["id"]))
    own("GET", "/me/reviews/{id}", lambda t, c, u, p, d: svc.get_review(t, c, p["id"], svc._me(t, c, u)["id"]))
    for action, fn in (("goals", svc.set_goals), ("progress", svc.update_progress), ("submit", svc.submit_own_review), ("finish", svc.finish_review)):
        own("POST", f"/me/reviews/{{id}}/{action}", lambda t, c, u, p, d, fn=fn: fn(t, c, p["id"], d, u, svc._me(t, c, u)["id"]))
    own("GET", "/me/interviews", lambda t, c, u, p, d: {"interviews": svc._interviews(t, interviewer_id=svc._me(t, c, u)["id"])})
    own("GET", "/me/candidates/{id}/file", lambda t, c, u, p, d: svc.candidate_file(t, c, p["id"], svc._me(t, c, u)["id"]))
    own("POST", "/me/interviews/{id}/finish", lambda t, c, u, p, d: svc.finish_interview(t, c, p["id"], d, u, svc._me(t, c, u)["id"]))
