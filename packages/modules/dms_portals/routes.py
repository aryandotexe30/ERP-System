from __future__ import annotations

import logging
from typing import Any, Callable, Dict

from packages.core.http_router import HTTPError, Request, Router
from packages.modules.dms_portals.common import Actor
from packages.modules.dms_portals.demo import load_sample_data
from packages.modules.dms_portals.portal_accounts import PortalAccount, PortalSignInError
from packages.modules.dms_portals.service import DocumentsPortalsService

logger = logging.getLogger(__name__)
BASE, PORTAL = "/api/v1/dms", "/api/v1/portal"
READ, WRITE, PORTALS, ADMIN = "dms.read", "dms.write", "dms.portal", "dms.admin"
ANYONE = ""  # any signed-in member of staff; the service then checks the record itself


def register_routes(router: Router, services: Dict[str, Any]) -> None:
    svc: DocumentsPortalsService = services["dms"]
    _staff_routes(router, services, svc)
    _portal_routes(router, svc)


def _staff_routes(router: Router, services: Dict[str, Any], svc: DocumentsPortalsService) -> None:
    tenancy = services["tenancy"]

    def company(req: Request) -> str:
        if not req.company_id:
            return tenancy.ensure_default_company(req.tenant_id)["id"]
        found = tenancy.get_company(req.tenant_id, req.company_id)
        if not found:
            raise HTTPError(404, "Company not found")
        return found["id"]

    def get(path: str, permission: str, fn: Callable[[str, str, Actor, Request], Any]) -> None:
        router.add("GET", BASE + path, lambda req: fn(req.tenant_id, company(req), svc.actor(req.require_user()), req), permission=permission, tags=["Documents"])

    def post(path: str, permission: str, fn: Callable[[str, str, Actor, Any, Dict[str, Any]], Any], method: str = "POST") -> None:
        router.add(method, BASE + path, lambda req: fn(req.tenant_id, company(req), svc.actor(req.require_user()), req.path_params.get("id"), req.json_dict()), permission=permission, tags=["Documents"])

    # Documents. Opening and attaching are checked per document and record, because staff without the library still work with files on their records.
    get("/folders", READ, lambda t, c, w, r: {"folders": svc.list_folders(t, c, w), "roles": [x["name"] for x in svc.auth.list_roles(t)] if w.can(ADMIN) else []})
    post("/folders", WRITE, lambda t, c, w, i, d: svc.create_folder(t, c, w, d))
    post("/folders/{id}", ADMIN, svc.update_folder, method="PUT")
    post("/folders/{id}/delete", ADMIN, lambda t, c, w, i, d: svc.delete_folder(t, c, w, i))
    get("/documents", READ, lambda t, c, w, r: {"documents": svc.list_documents(t, c, w, r.query.get("folder", ""), r.query.get("q", ""), r.query.get("tag", ""), r.query.get("status", "active"), r.query.get("expiring") == "1")})
    post("/documents", ANYONE, lambda t, c, w, i, d: svc.add_document(t, c, w, d))
    get("/documents/{id}", ANYONE, lambda t, c, w, r: svc.get_document(t, c, w, r.path_params["id"]))
    post("/documents/{id}", ANYONE, svc.update_document, method="PUT")
    get("/documents/{id}/file", ANYONE, lambda t, c, w, r: svc.read_file(t, c, w, r.path_params["id"], r.query.get("version")))
    post("/documents/{id}/versions", ANYONE, svc.add_version)
    post("/documents/{id}/status", ANYONE, svc.set_document_status)
    post("/documents/{id}/links", ANYONE, svc.link_document)
    post("/documents/{id}/unlink", ANYONE, svc.unlink_document)
    post("/documents/{id}/share", PORTALS, svc.share_document)
    post("/documents/{id}/unshare", PORTALS, lambda t, c, w, i, d: svc.share_document(t, c, w, i, d, on=False))

    # Records, comments and people
    get("/record-types", ANYONE, lambda t, c, w, r: {"types": svc.record_types(w)})
    get("/records", ANYONE, lambda t, c, w, r: {"records": svc.find_records(t, c, w, r.query.get("type"), r.query.get("q", ""))})
    get("/record", ANYONE, lambda t, c, w, r: svc.record_panel(t, c, w, r.query.get("type", ""), r.query.get("id", "")))
    get("/people", ANYONE, lambda t, c, w, r: {"people": svc.people(t)})
    get("/conversations", ANYONE, lambda t, c, w, r: {"conversations": svc.recent_conversations(t, c, w)})
    post("/comments", ANYONE, lambda t, c, w, i, d: svc.add_comment(t, c, w, d))
    post("/comments/{id}", ANYONE, svc.edit_comment, method="PUT")
    post("/comments/{id}/delete", ANYONE, lambda t, c, w, i, d: svc.delete_comment(t, c, w, i))

    # Each person's own inbox
    get("/inbox", ANYONE, lambda t, c, w, r: svc.inbox(t, c, w))
    get("/inbox/count", ANYONE, lambda t, c, w, r: {"unread": svc.unread_count(t, c, w)})
    post("/inbox/read", ANYONE, lambda t, c, w, i, d: svc.mark_read(t, w))
    post("/inbox/{id}/read", ANYONE, lambda t, c, w, i, d: svc.mark_read(t, w, i))
    get("/preferences", ANYONE, lambda t, c, w, r: svc.my_preferences(t, c, w))
    post("/preferences", ANYONE, lambda t, c, w, i, d: svc.save_preferences(t, c, w, d), method="PUT")
    get("/notice-settings", ADMIN, lambda t, c, w, r: svc.notice_settings(t, c))
    post("/notice-settings/{id}", ADMIN, svc.save_notice_setting, method="PUT")
    get("/mail-account", ADMIN, lambda t, c, w, r: svc.mail_account(t, c))
    post("/mail-account", ADMIN, lambda t, c, w, i, d: svc.save_mail_account(t, c, w, d), method="PUT")
    post("/mail-account/remove", ADMIN, lambda t, c, w, i, d: svc.remove_mail_account(t, c, w))
    post("/mail-account/test", ADMIN, lambda t, c, w, i, d: svc.try_mail(t, c, w))
    post("/mail-account/read", ADMIN, lambda t, c, w, i, d: (svc.read_new_mail(t, c), svc.mail_account(t, c))[1])

    # Portals, from the company's side
    get("/portals/settings", PORTALS, lambda t, c, w, r: svc.portal_settings(t, c))
    post("/portals/settings", ADMIN, lambda t, c, w, i, d: svc.save_portal_settings(t, c, w, d), method="PUT")
    get("/portals/accounts", PORTALS, lambda t, c, w, r: {"accounts": svc.list_accounts(t, c), "settings": svc.portal_settings(t, c), **svc.portal_parties(t, c)})
    post("/portals/accounts", PORTALS, lambda t, c, w, i, d: svc.invite(t, c, w, d))
    post("/portals/accounts/{id}/link", PORTALS, lambda t, c, w, i, d: svc.new_link(t, c, w, i))
    post("/portals/accounts/{id}/disable", PORTALS, lambda t, c, w, i, d: svc.disable_account(t, c, w, i))
    get("/portals/waiting", PORTALS, lambda t, c, w, r: svc.portal_waiting(t, c))
    get("/portals/requests/{id}", PORTALS, lambda t, c, w, r: svc.portal_request(t, c, r.path_params["id"]))
    post("/portals/requests/{id}/reply", PORTALS, svc.answer_request)
    post("/portals/shipments/{id}/arrived", PORTALS, lambda t, c, w, i, d: svc.shipment_arrived(t, c, w, i))
    post("/portals/invoices/{id}/accept", PORTALS, svc.accept_supplier_invoice)
    post("/portals/invoices/{id}/reject", PORTALS, svc.reject_supplier_invoice)
    get("/portals/prices", PORTALS, lambda t, c, w, r: svc.list_price_requests(t, c))
    post("/portals/prices", PORTALS, lambda t, c, w, i, d: svc.create_price_request(t, c, w, d))
    post("/portals/prices/{id}/decide", PORTALS, svc.decide_price_request)

    post("/sample-data", ADMIN, lambda t, c, w, i, d: load_sample_data(svc, t, c, w))


def _portal_routes(router: Router, svc: DocumentsPortalsService) -> None:
    """For outsiders. The core's own sign-in is not used here: a staff login opens nothing under /portal, and a portal login opens nothing else."""

    def safely(fn: Callable[[Request], Any]) -> Callable[[Request], Any]:
        def run(req: Request) -> Any:
            try:
                return fn(req)
            except HTTPError:
                raise
            except PortalSignInError as exc:
                raise HTTPError(401, str(exc)) from None
            except PermissionError as exc:
                raise HTTPError(403, str(exc)) from None
            except KeyError as exc:
                raise HTTPError(404, str(exc.args[0]) if exc.args and str(exc.args[0]).startswith("This link") else "Not found") from None
            except ValueError as exc:
                raise HTTPError(400, str(exc)) from None
            except Exception:  # never show an outsider what went wrong inside
                logger.exception("Portal request failed: %s %s", req.method, req.path)
                raise HTTPError(500, "Something went wrong. Please try again, or call us") from None
        return run

    def token(req: Request) -> str:
        scheme, _, value = req.headers.get("authorization", "").partition(" ")
        return value.strip() if scheme.lower() == "portal" else ""

    def visitor(req: Request) -> PortalAccount:
        return svc.portal_account(req.tenant_id, token(req))

    def add(method: str, path: str, fn: Callable[[Request], Any]) -> None:
        router.add(method, PORTAL + path, safely(fn), require_auth=False, tags=["Portal"])

    def get(path: str, fn: Callable[[PortalAccount, Request], Any]) -> None:
        add("GET", path, lambda req: fn(visitor(req), req))

    def post(path: str, fn: Callable[[PortalAccount, Any, Dict[str, Any]], Any]) -> None:
        add("POST", path, lambda req: fn(visitor(req), req.path_params.get("id"), req.json_dict()))

    # The only four that work without a portal session
    add("POST", "/sign-in", lambda req: svc.portal_sign_in(req.tenant_id, req.json_dict().get("email"), req.json_dict().get("password"), req.ip_address))
    add("POST", "/invitation", lambda req: svc.invitation(req.tenant_id, req.json_dict().get("token")))
    add("POST", "/invitation/accept", lambda req: svc.accept_invitation(req.tenant_id, req.json_dict().get("token"), req.json_dict().get("password")))
    add("POST", "/sign-out", lambda req: svc.portal_sign_out(visitor(req), token(req)) if token(req) else {"signed_out": True})

    add("POST", "/password", lambda req: svc.change_portal_password(visitor(req), req.json_dict(), req.ip_address))
    get("/home", lambda me, r: svc.portal_home(me))
    get("/documents", lambda me, r: {"documents": svc.portal_documents(me)})
    get("/documents/{id}", lambda me, r: svc.portal_file(me, r.path_params["id"]))

    get("/quotes", lambda me, r: {"quotes": svc.customer_quotes(me)})
    post("/quotes/{id}/reply", svc.reply_to_quote)
    get("/orders", lambda me, r: {"orders": svc.customer_orders(me)})
    get("/invoices", lambda me, r: {"invoices": svc.customer_invoices(me)})
    get("/invoices/{id}", lambda me, r: svc.customer_invoice(me, r.path_params["id"]))
    get("/print/{type}/{id}", lambda me, r: svc.portal_print(me, r.path_params["type"], r.path_params["id"]))
    get("/statement", lambda me, r: svc.customer_statement(me, r.query.get("from", ""), r.query.get("to", "")))
    get("/tickets", lambda me, r: {"tickets": svc.customer_tickets(me)})
    post("/tickets", lambda me, i, d: svc.raise_ticket(me, d))
    get("/tickets/{id}", lambda me, r: svc.customer_ticket(me, r.path_params["id"]))
    post("/tickets/{id}/reply", svc.reply_to_ticket)

    get("/price-requests", lambda me, r: {"requests": svc.supplier_requests(me)})
    post("/price-requests/{id}/reply", svc.reply_to_request)
    get("/purchase-orders", lambda me, r: {"orders": svc.supplier_orders(me)})
    post("/purchase-orders/{id}/reply", svc.reply_to_order)
    post("/purchase-orders/{id}/shipments", svc.send_shipment)
    get("/supplier-invoices", lambda me, r: {"invoices": svc.supplier_invoices(me)})
    post("/supplier-invoices", lambda me, i, d: svc.send_invoice(me, d))
    get("/payments", lambda me, r: svc.supplier_payments(me))
