from __future__ import annotations

import base64
import secrets
from typing import Any, Dict

from packages.modules.dms_portals.common import Actor, dt
from packages.modules.dms_portals.portal_accounts import PortalAccount


def _file(name: str, content: str) -> Dict[str, str]:
    return {"filename": name, "content_base64": base64.b64encode(content.encode("utf-8")).decode("ascii")}


def load_sample_data(svc: Any, tid: str, cid: str, who: Actor) -> Dict[str, Any]:
    """Documents, a conversation, a price request and two portal invitations, on the customers and suppliers already there.

    Portal logins get a one-time link and never a known password, because this can run on a real system.
    """
    if svc._rows("dms_documents", tid, company_id=cid):
        raise ValueError("There are documents already, so the sample data was not added")
    today = dt.date.today()
    soon = lambda days: (today + dt.timedelta(days=days)).isoformat()  # noqa: E731
    invites = {}
    with svc.db.transaction(tid):
        folders = {f["name"]: f["id"] for f in svc.list_folders(tid, cid, who)}

        def add(folder: str, title: str, name: str, content: str, **more: Any) -> str:
            return svc.add_document(tid, cid, who, {**_file(name, content), "title": title, "folder_id": folders[folder], **more})["id"]

        add("Licences and certificates", "Factory licence", "factory-licence.txt", "Licence to run a factory under the Factories Act. Renew every year with the state inspectorate.", expiry_date=soon(21), tags="licence, renewal")
        add("Licences and certificates", "Pollution consent", "pollution-consent.txt", "Consent to operate from the State Pollution Control Board, orange category.", expiry_date=soon(200), tags="licence")
        add("Licences and certificates", "Fire insurance policy", "fire-insurance.txt", "Standard fire and special perils policy. Covers building, machinery and stock.", expiry_date=soon(-4), tags="insurance, renewal")
        drawing = add("Drawings and specifications", "Pump assembly drawing", "pump-assembly.txt", "2HP pump assembly. Impeller clearance 0.4 mm. Casing torque 25 Nm.", tags="drawing, pump")
        svc.add_version(tid, cid, who, drawing, {**_file("pump-assembly-r2.txt", "2HP pump assembly, revision 2. Impeller clearance 0.3 mm. Casing torque 28 Nm. New seal."), "note": "Tighter clearance and a new seal"})
        prices = add("Sales and customers", "Price list", "price-list.csv", "Item,Price\nIndustrial Water Pump 2HP,8200\nStainless Ball Valve 50mm,1150\n3-Phase Electric Motor 5HP,14500\n", tags="prices")
        terms = add("Purchases and suppliers", "Supplier quality terms", "quality-terms.txt", "Send a test certificate with each lot. Rejected goods are returned at the supplier's cost.", tags="quality, terms")

        customers, suppliers = (list(svc._parties(tid, cid, k).values()) for k in ("customer", "supplier"))
        svc.save_portal_settings(tid, cid, who, {"customer_on": True, "supplier_on": True, "welcome": "Call us on any working day between 9:30 and 6."})
        for kind, parties, doc, person in (("customer", customers, prices, "Accounts team"), ("supplier", suppliers, terms, "Dispatch desk")):
            party = next((p for p in parties if p["email"] and not svc._row("dms_portal_accounts", tid, email=p["email"].lower())), None)
            if party:
                svc.share_document(tid, cid, who, doc, {"party_kind": kind, "party_id": party["id"]})
                invites[kind] = {"party": party["name"], "email": party["email"], "invite": svc.invite(tid, cid, who, {"kind": kind, "party_id": party["id"], "full_name": person, "email": party["email"]})["invite"]}
        orders = svc._rows("sales_orders", tid, "created_at", company_id=cid) if svc.has_table("sales_orders") else []
        if orders:
            svc.link_document(tid, cid, who, drawing, {"entity_type": "sales_order", "entity_id": orders[0]["id"]})
            svc.add_comment(tid, cid, who, {"entity_type": "sales_order", "entity_id": orders[0]["id"], "body": "They asked for the revised seal. The new drawing is attached."})
        items = svc._rows("inv_items", tid, "created_at", company_id=cid)
        if suppliers and items:
            svc.create_price_request(tid, cid, who, {"title": "Stock for next month", "reply_by": soon(7), "vendor_ids": [s["id"] for s in suppliers[:3]], "items": [{"item_id": i["id"], "qty": 50} for i in items[:2]]})
    return {"status": "loaded", "invites": invites}


def load_portal_activity(svc: Any, tid: str, cid: str, who: Actor) -> None:
    """What customers and suppliers sent through their portals, for a made-up company only: it answers in their name.

    Run it after load_sample_data. The logins it makes get a random password that nobody knows.
    """
    soon = lambda days: (dt.date.today() + dt.timedelta(days=days)).isoformat()  # noqa: E731
    proc, sales = svc.services["procurement"], svc.services["sales"]

    def sign_in(kind: str, party: Dict[str, Any], name: str) -> PortalAccount:
        login = svc.invite(tid, cid, who, {"kind": kind, "party_id": party["id"], "full_name": name, "email": f"portal.{party['email']}"})
        svc.accept_invitation(tid, login["invite"], secrets.token_urlsafe(24))
        return PortalAccount(svc._row("dms_portal_accounts", tid, id=login["id"]), party)

    with svc.db.transaction(tid):
        customers, suppliers = (svc._parties(tid, cid, k) for k in ("customer", "supplier"))
        items = svc._rows("inv_items", tid, "created_at", company_id=cid)
        prices = svc.list_price_requests(tid, cid)["requests"]
        if prices:
            usual = sum(float(next(i for i in items if i["id"] == ln["item_id"])["standard_cost"]) * ln["qty"] for ln in prices[0]["lines"])
            answers = ((1.02, 1800, 6, "Ready stock. Price holds for 15 days."), (0.97, 3200, 12, "Made to order. Test certificate with the lot."))
            for asked, name, (rate, freight, days, notes) in zip(prices[0]["asked"], ("Demo Seller One", "Demo Seller Two"), answers):
                seller = sign_in("supplier", suppliers[asked["vendor_id"]], name)
                svc.reply_to_request(seller, prices[0]["id"], {"unit_price_total": round(usual * rate, -1), "freight_cost": freight, "lead_time_days": days, "notes": notes})

        buyer = next((c for c in reversed(list(customers.values())) if c["email"]), None)
        goods = next((i for i in items if float(i["selling_price"]) > 0), None)
        if buyer and goods:
            quote = sales.create_quotation(tid, cid, buyer["id"], [{"item_id": goods["id"], "description": goods["name"], "qty": 15, "unit_price": float(goods["selling_price"])}], actor_id=who.id, valid_until=soon(15))
            svc.reply_to_quote(sign_in("customer", buyer, "Demo Buyer One"), quote["id"], {"response": "accepted", "note": "Please send with the next lorry, before the weekend if you can."})

        coming = next((p for p in proc.list_pos(tid, cid) if p["status"] == "approved" and suppliers[p["vendor_id"]]["email"]), None)
        seller = next((v for v in suppliers.values() if v["email"]), None)
        if not coming and seller and items:
            lines = [{"item_id": i["id"], "description": i["name"], "qty": 20, "unit_cost": float(i["standard_cost"]), "tax_rate": float(i["tax_rate"])} for i in items[:2]]
            coming = proc.create_po(tid, cid, seller["id"], lines, expected_date=soon(2), actor_id=who.id)
        if coming:
            vendor = suppliers[coming["vendor_id"]]
            login = svc._row("dms_portal_accounts", tid, email=f"portal.{vendor['email']}".lower())
            sender = PortalAccount(login, vendor) if login else sign_in("supplier", vendor, "Demo Dispatcher One")
            svc.reply_to_order(sender, coming["id"], {"response": "accepted", "promised_date": soon(2)})
            svc.send_shipment(sender, coming["id"], {"ship_date": soon(0), "arrival_date": soon(2), "carrier": "Sample Roadlines", "tracking_no": "LR-DEMO-4471",
                                                     "lines": [{"line_id": ln["id"], "qty": ln["to_send"]} for ln in svc.supplier_order(sender, coming["id"])["lines"]]})
