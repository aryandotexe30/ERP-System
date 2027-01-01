from __future__ import annotations

from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.po_automation.common import SEND
from packages.modules.po_automation.orders import READS_PDF
from packages.modules.po_automation.service import PoAutomationService

BASE = "/api/v1/po-automation"
READ, WRITE, LIMITS, ITEMS = "sales.read", "sales.write", "po_automation.limits", "inventory.write"


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: PoAutomationService = services["po_automation"]
    tenancy = services["tenancy"]

    def company(req: Request) -> str:
        if not req.company_id:
            return str(tenancy.ensure_default_company(req.tenant_id)["id"])
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return str(found["id"])

    def get(path: str, permission: str, fn: Callable[[str, str, Request], Any]) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), req), permission=permission, tags=["Customer orders"])

    def post(path: str, permission: str, fn: Callable[[str, str, str, Dict[str, Any], Dict[str, Any]], Any], method: str = "POST") -> None:
        def handler(req: Request) -> Any:
            return fn(req.tenant_id, company(req), req.path_params.get("id", ""), req.json_dict(), req.require_user())
        router.add(method, BASE + path, handler, permission=permission, tags=["Customer orders"])

    get("/orders", READ, lambda t, c, r: svc.list_orders(t, c))
    post("/orders", WRITE, lambda t, c, i, d, u: svc.take_in(t, c, d, u))
    # For another program, such as a mail forwarder, with an API key that can do nothing but this.
    post("/incoming", SEND, lambda t, c, i, d, u: _receipt(svc.take_in(t, c, d, u, "api")))
    get("/sample", WRITE, lambda t, c, r: svc.sample(t, c))
    get("/orders/{id}", READ, lambda t, c, r: svc.get_order(t, c, r.path_params["id"]))
    get("/orders/{id}/original", READ, lambda t, c, r: svc.original(t, c, r.path_params["id"]))
    post("/orders/{id}", WRITE, lambda t, c, i, d, u: svc.change(t, c, i, d, u["id"]), "PATCH")
    post("/orders/{id}/refresh", WRITE, lambda t, c, i, d, u: svc.refresh(t, c, i))
    post("/orders/{id}/lines", WRITE, lambda t, c, i, d, u: svc.add_line(t, c, i, d, u["id"]))
    router.add("PATCH", BASE + "/orders/{id}/lines/{line}", lambda r: svc.change_line(r.tenant_id, company(r), r.path_params["id"], r.path_params["line"], r.json_dict(), r.require_user()["id"]), permission=WRITE, tags=["Customer orders"])
    router.add("DELETE", BASE + "/orders/{id}/lines/{line}", lambda r: svc.remove_line(r.tenant_id, company(r), r.path_params["id"], r.path_params["line"], r.require_user()["id"]), permission=WRITE, tags=["Customer orders"])
    post("/orders/{id}/read", WRITE, lambda t, c, i, d, u: (svc.start_ai(t, c, i, u), svc.get_order(t, c, i))[1])
    post("/orders/{id}/advice", WRITE, lambda t, c, i, d, u: svc.start_advice(t, c, i, u))
    post("/orders/{id}/go-ahead", WRITE, lambda t, c, i, d, u: svc.go_ahead(t, c, i, str(d.get("plan_key") or ""), u))
    post("/orders/{id}/reject", WRITE, lambda t, c, i, d, u: svc.reject(t, c, i, str(d.get("reason") or ""), u["id"]))
    post("/orders/{id}/reopen", WRITE, lambda t, c, i, d, u: svc.reopen(t, c, i, u["id"]))
    post("/orders/{id}/undo", WRITE, lambda t, c, i, d, u: svc.undo(t, c, i, str(d.get("reason") or ""), u))

    post("/orders/{id}/buy", "procurement.write", lambda t, c, i, d, u: svc.order_requested(t, c, i, d, u["id"]))

    get("/people", READ, lambda t, c, r: svc.people_board(t, c))
    post("/people/{id}", "manufacturing.write", lambda t, c, i, d, u: svc.set_crew(t, c, i, d, u["id"]), "PUT")
    get("/orders/{id}/stand-ins", "manufacturing.write", lambda t, c, r: {"people": svc.stand_ins(t, c, r.path_params["id"], str(r.query.get("card") or ""), str(r.query.get("person") or ""))})
    post("/orders/{id}/hand-over", "manufacturing.write", lambda t, c, i, d, u: svc.hand_over(t, c, i, d, u))

    post("/orders/{id}/messages/send", WRITE, lambda t, c, i, d, u: svc.send_message(t, c, i, str(d.pop("message_id", "")), d, u))
    post("/orders/{id}/messages/told", WRITE, lambda t, c, i, d, u: svc.sent_by_hand(t, c, i, str(d.get("message_id") or ""), u))
    get("/teams", READ, lambda t, c, r: svc.teams(t, c))
    post("/teams/{id}", LIMITS, lambda t, c, i, d, u: svc.save_team(t, c, i, d, u["id"]), "PUT")

    get("/catalogue", READ, lambda t, c, r: {"items": svc.catalogue(t, c)})
    get("/catalogue/{id}", READ, lambda t, c, r: svc.catalogue_item(t, c, r.path_params["id"]))
    post("/catalogue/{id}/names", WRITE, lambda t, c, i, d, u: svc.add_name(t, c, i, d, u["id"]))
    router.add("DELETE", BASE + "/catalogue/{id}/names/{name}", lambda r: svc.remove_name(r.tenant_id, company(r), r.path_params["id"], r.path_params["name"], r.require_user()["id"]), permission=WRITE, tags=["Customer orders"])
    post("/catalogue/{id}/packs", ITEMS, lambda t, c, i, d, u: svc.set_pack(t, c, i, d, u["id"]))
    post("/catalogue/{id}/prices", ITEMS, lambda t, c, i, d, u: svc.set_price(t, c, i, d, u["id"]))
    post("/catalogue/{id}/card", ITEMS, lambda t, c, i, d, u: svc.set_card(t, c, i, d, u["id"]))

    router.add("GET", BASE + "/settings", lambda r: {"settings": svc.settings(r.tenant_id, company(r)), "ai": svc.ai_state(r.tenant_id, r.require_user()), "reads_pdf": READS_PDF, "mail": svc._mail_state(svc._mail(r.tenant_id, company(r)))}, permission=READ, tags=["Customer orders"])
    get("/keys", LIMITS, lambda t, c, r: {"keys": svc.keys(t)})
    post("/keys", LIMITS, lambda t, c, i, d, u: svc.add_key(t, d, u))
    post("/keys/{id}", LIMITS, lambda t, c, i, d, u: svc.remove_key(t, i, u["id"]), "DELETE")
    post("/settings", LIMITS, lambda t, c, i, d, u: svc.save_settings(t, c, d, u["id"]), "PUT")


def _receipt(order: Dict[str, Any]) -> Dict[str, Any]:
    """What an outside program needs to know, and nothing about prices, stock or plans."""
    return {"ref_no": order["ref_no"], "status": order["status"], "already_here": bool(order.get("already_here"))}
