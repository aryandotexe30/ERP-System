from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.projects.demo import load_sample_data
from packages.modules.projects.service import ProjectsService

BASE = "/api/v1/projects"
READ, WRITE, TIME, APPROVE, BILL = (f"projects.{p}" for p in ("read", "write", "time", "approve", "bill"))

# Left out of every answer to people who may not see money. Pay can be worked out from an hourly cost.
MONEY_KEYS = {
    "money", "contract_value", "cost_rate", "bill_rate", "bill_amount", "unit_cost", "amount", "tax_amount", "markup_pct", "budgets", "subtotal",
}


def without_money(data: Any) -> Any:
    if isinstance(data, list):
        return [without_money(d) for d in data if not (isinstance(d, dict) and d.get("kind") == "money")]
    if isinstance(data, dict):
        return {k: without_money(v) for k, v in data.items() if k not in MONEY_KEYS}
    return data


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: ProjectsService = services["projects"]
    tenancy, auth = services["tenancy"], services["auth"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def allowed(req: Request, permission: str) -> bool:
        user = req.require_user()
        scopes = user.get("api_key_scopes")
        return auth.has_permission(req.tenant_id, user["id"], permission) and (scopes is None or auth.scopes_allow(scopes, permission))

    def add(method: str, path: str, permission: str, fn: Callable[[str, str, Request], Any]) -> None:
        def handler(req: Request) -> Any:
            result = fn(req.tenant_id, company(req), req)
            return result if allowed(req, APPROVE) or allowed(req, BILL) else without_money(result)
        router.add(method, BASE + path, handler, permission=permission, tags=["Projects"])

    def get(path: str, fn: Callable[[str, str, Request], Any], permission: str = READ) -> None:
        add("GET", path, permission, fn)

    def post(path: str, permission: str, fn: Callable[..., Any], method: str = "POST") -> None:
        """fn(tenant, company, id, body, actor)"""
        add(method, path, permission, lambda t, c, r: fn(t, c, r.path_params.get("id"), r.json_dict(), r.require_user()["id"]))

    me = lambda r: r.require_user()["id"]  # noqa: E731
    manage = lambda r: allowed(r, APPROVE)  # noqa: E731

    def selling(req: Request) -> bool:
        """An order or quote stops being one when a project takes it, so that needs the right to change sales too."""
        if not allowed(req, "sales.write"):
            raise HTTPError(403, "You need the right to change sales orders for this")
        return True

    # Setup and choices
    post("/setup", WRITE, lambda t, c, i, d, a: svc.setup(t, c, a))
    post("/sample-data", WRITE, lambda t, c, i, d, a: load_sample_data(svc, t, c, a))
    get("/options", lambda t, c, r: svc.options(t, c), WRITE)
    get("/stock-choices", lambda t, c, r: svc.stock_choices(t, c), WRITE)
    get("/time-options", lambda t, c, r: {"projects": svc.time_options(t, c)}, TIME)

    # Projects
    get("/summary", lambda t, c, r: svc.summary(t, c))
    get("/projects", lambda t, c, r: {"projects": svc.list_projects(t, c)})
    get("/sales-source", lambda t, c, r: selling(r) and svc.sales_source(t, c, r.query.get("kind"), r.query.get("id")), WRITE)
    add("POST", "/projects", WRITE, lambda t, c, r: (not r.json_dict().get("source_id") or selling(r)) and svc.create_project(t, c, r.json_dict(), me(r)))
    get("/projects/{id}", lambda t, c, r: svc.get_project(t, c, r.path_params["id"]))
    post("/projects/{id}", WRITE, svc.update_project, method="PUT")
    post("/projects/{id}/status", WRITE, svc.set_project_status)
    post("/projects/{id}/tasks", WRITE, svc.create_task)
    post("/projects/{id}/template", WRITE, svc.template_from_project)

    # Tasks. A team member may move the progress of tasks given to them.
    post("/tasks/{id}", WRITE, svc.update_task, method="PUT")
    post("/tasks/{id}/move", WRITE, svc.move_task)
    post("/tasks/{id}/delete", WRITE, lambda t, c, i, d, a: svc.delete_task(t, c, i, a))
    post("/tasks/{id}/progress", TIME, svc.update_own_progress)

    # Templates
    get("/templates", lambda t, c, r: {"templates": svc.list_templates(t, c)})
    post("/templates", WRITE, lambda t, c, i, d, a: svc.save_template(t, c, None, d, a))
    post("/templates/{id}", WRITE, svc.save_template, method="PUT")
    post("/templates/{id}/delete", WRITE, lambda t, c, i, d, a: svc.delete_template(t, c, i, a))

    # Team
    get("/people", lambda t, c, r: {"people": svc.list_people(t, c)})
    post("/people", APPROVE, lambda t, c, i, d, a: svc.save_person(t, c, None, d, a))
    post("/people/{id}", APPROVE, svc.save_person, method="PUT")
    get("/capacity", lambda t, c, r: svc.capacity(t, c, r.query.get("from"), int(r.query.get("weeks") or 8)))
    get("/utilisation", lambda t, c, r: svc.utilisation(t, c, r.query.get("from"), r.query.get("to")))
    post("/projects/{id}/bookings", WRITE, svc.save_allocation)
    post("/bookings/{id}", WRITE, lambda t, c, i, d, a: svc.save_allocation(t, c, "", d, a, i), method="PUT")
    post("/bookings/{id}/delete", WRITE, lambda t, c, i, d, a: svc.delete_allocation(t, c, i, a))

    # Hours
    get("/week", lambda t, c, r: svc.get_week(t, c, r.query.get("person_id"), r.query.get("week"), me(r), manage(r)), TIME)
    add("POST", "/week", TIME, lambda t, c, r: svc.save_week(t, c, r.json_dict(), me(r), manage(r)))
    get("/time", lambda t, c, r: {"entries": svc.list_time(t, c, me(r), manage(r), r.query.get("project_id"), r.query.get("status"))})
    add("POST", "/time", TIME, lambda t, c, r: svc.log_time(t, c, r.json_dict(), me(r), manage(r)))
    post("/time/decide", APPROVE, lambda t, c, i, d, a: svc.decide_time(t, c, d, a))
    add("POST", "/time/{id}/delete", TIME, lambda t, c, r: svc.delete_time(t, c, r.path_params["id"], me(r), manage(r)))

    # Materials and expenses
    get("/projects/{id}/costs", lambda t, c, r: {"costs": svc.list_costs(t, c, r.path_params["id"])})
    post("/projects/{id}/materials", WRITE, svc.issue_material)
    post("/projects/{id}/expenses", WRITE, svc.add_expense)
    post("/costs/{id}/return", WRITE, svc.return_material)
    post("/costs/{id}/reverse", WRITE, lambda t, c, i, d, a: svc.reverse_expense(t, c, i, a))

    # Invoices
    get("/projects/{id}/billing", lambda t, c, r: svc.billing_options(t, c, r.path_params["id"]), BILL)
    post("/projects/{id}/invoice-preview", BILL, lambda t, c, i, d, a: svc.preview_invoice(t, c, i, d))
    post("/projects/{id}/invoices", BILL, svc.create_invoice)
    get("/invoices/{id}", lambda t, c, r: svc.get_invoice(t, c, r.path_params["id"]), BILL)
    post("/invoices/{id}/cancel", BILL, svc.credit_invoice)
    post("/wip", BILL, lambda t, c, i, d, a: svc.post_wip(t, c, d.get("project_id") or None, a))
