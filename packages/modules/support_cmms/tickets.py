from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional

from packages.contracts import events_schema
from packages.modules.support_cmms.assets import OPEN_TICKETS
from packages.modules.support_cmms.common import PRIORITIES, choice, iso_date, iso_time, lines, new_id, number, present, required, text, whole, worktime
from packages.modules.support_cmms.plans import PlansMixin

CHANNELS = ("phone", "walk_in", "portal", "email", "chat", "internal")
CATEGORIES = ("breakdown", "installation", "service", "question", "billing", "other")
ACTIONS = ("notify", "raise_priority", "reassign")
DEFAULT_TARGETS = {"urgent": [1, 8], "high": [4, 16], "normal": [8, 27], "low": [18, 54]}  # working hours, 9 to a day
DEFAULT_ESCALATIONS = [{"clock": "respond", "at_pct": 100, "action": "notify", "user_id": ""}, {"clock": "resolve", "at_pct": 75, "action": "notify", "user_id": ""},
                       {"clock": "resolve", "at_pct": 100, "action": "raise_priority", "user_id": ""}]


class TicketsMixin(PlansMixin):
    """The helpdesk: requests from every channel, the time promised for each, and what happens when it runs out."""

    # ── Service promises (SLA) ─────────────────────────────────────────────
    def list_policies(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        if not self._rows("cmms_sla_policies", tid, company_id=cid):
            with self.db.transaction(tid):
                self.db.lock_row("core_tenants", tid, tid)
                if not self._rows("cmms_sla_policies", tid, company_id=cid):
                    self._insert("cmms_sla_policies", {
                        "id": new_id("sla"), "tenant_id": tid, "company_id": cid, "name": "Standard", "is_default": 1, "targets": DEFAULT_TARGETS, "escalations": DEFAULT_ESCALATIONS, "created_at": self.now()})
        return [present(p) for p in self._rows("cmms_sla_policies", tid, "is_default DESC, name", company_id=cid)]

    def save_policy(self, tid: str, cid: str, policy_id: Optional[str], data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, name="Name")
        name, targets = text(data["name"]), {}
        for p in PRIORITIES:
            pair = (data.get("targets") or {}).get(p) or []
            if len(pair) != 2:
                raise ValueError(f"Set both times for {p} tickets")
            respond, resolve = (float(number(v, f"Hours for {p} tickets", exclusive=True)) for v in pair)
            if respond > resolve or resolve > 2000:
                raise ValueError(f"For {p} tickets, the answer must come before the fix, and the fix within 2000 hours")
            targets[p] = [respond, resolve]
        days = sorted({whole(d, "Working day", 1, 7) for d in data.get("working_days") or []}) if isinstance(data.get("working_days"), list) else [1, 2, 3, 4, 5, 6]
        opens, closes = iso_time(data.get("day_start") or "09:30", "Opening time"), iso_time(data.get("day_end") or "18:30", "Closing time")
        if not days or closes <= opens:
            raise ValueError("Set at least one working day, and a closing time after the opening time")
        rules = []
        for r in data.get("escalations") or []:
            action = choice(r.get("action"), "What happens", ACTIONS)
            person = self._staff(tid, r.get("user_id"), "cmms.read") or ""
            if action == "reassign" and not person:
                raise ValueError("Choose who the ticket goes to")
            rules.append({"clock": choice(r.get("clock"), "Which time", ("respond", "resolve")), "at_pct": whole(r.get("at_pct"), "Percent of the time", 10, 500), "action": action, "user_id": person})
        values = {
            "name": name, "round_the_clock": bool(data.get("round_the_clock")), "day_start": opens, "day_end": closes, "working_days": ",".join(map(str, days)),
            "holidays": sorted({iso_date(h, "Holiday") for h in lines(data.get("holidays"))}), "targets": targets, "escalations": rules,
        }
        with self.db.transaction(tid):
            self.list_policies(tid, cid)
            if any(p["id"] != policy_id for p in self._rows("cmms_sla_policies", tid, company_id=cid, name=name)):
                raise ValueError(f"{name} already exists")
            if policy_id:
                self._get("cmms_sla_policies", tid, policy_id, "Service promise", cid)
                self._update("cmms_sla_policies", tid, policy_id, values)
            else:
                policy_id = new_id("sla")
                self._insert("cmms_sla_policies", {"id": policy_id, "tenant_id": tid, "company_id": cid, **values, "created_at": self.now()})
            if data.get("is_default"):
                for p in self._rows("cmms_sla_policies", tid, company_id=cid):
                    self._update("cmms_sla_policies", tid, p["id"], {"is_default": p["id"] == policy_id})
            self._log(tid, actor, "sla_saved", "cmms_sla_policy", policy_id, {"name": name})
        return present(self._get("cmms_sla_policies", tid, policy_id, "Service promise"))

    def _policy(self, tid: str, policy_id: str) -> Dict[str, Any]:
        return present(self._get("cmms_sla_policies", tid, policy_id, "Service promise"))

    # ── Reading ────────────────────────────────────────────────────────────
    def _clocks(self, ticket: Dict[str, Any], now: str) -> Dict[str, str]:
        """For each promise: met, missed, late, due_soon, running or paused."""
        def state(due: str, done: Optional[str], waiting: Optional[str] = None) -> str:
            if done:
                return "met" if done <= due else "missed"
            if waiting:
                return "paused" if waiting <= due else "late"
            left = worktime.parse(due) - worktime.parse(now)
            return "late" if left < dt.timedelta() else "due_soon" if left <= dt.timedelta(hours=2) else "running"
        return {"respond": state(ticket["respond_due"], ticket["first_response_at"]), "resolve": state(ticket["resolve_due"], ticket["resolved_at"], ticket["waiting_since"])}

    def _ticket_rows(self, tid: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        names, now = self._names(tid, (r["assigned_to"] for r in rows)), self.now()
        assets = {a: self._get("cmms_assets", tid, a, "Equipment") for a in {r["asset_id"] for r in rows if r["asset_id"]}}
        return [{**r, "assigned_name": names[r["assigned_to"]], "clocks": self._clocks(r, now), "asset_no": (assets.get(r["asset_id"]) or {}).get("asset_no", ""), "asset_name": (assets.get(r["asset_id"]) or {}).get("name", "")} for r in rows]

    def list_tickets(self, tid: str, cid: str, scope: str = "open") -> List[Dict[str, Any]]:
        rows = self._rows("cmms_tickets", tid, "created_at DESC, ticket_no DESC", company_id=cid)
        if scope != "all":
            rows = [r for r in rows if (r["status"] in OPEN_TICKETS) == (scope == "open")]
        if scope == "open":
            rows.sort(key=lambda r: (r["status"] == "waiting", r["resolve_due"]))
        return self._ticket_rows(tid, rows)

    def get_ticket(self, tid: str, cid: str, ticket_id: str) -> Dict[str, Any]:
        row = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid)
        messages = self._rows("cmms_ticket_messages", tid, "seq", ticket_id=ticket_id)
        names = self._names(tid, [m["author"] for m in messages if m["kind"] in ("reply", "note", "event")])
        asset = self._get("cmms_assets", tid, row["asset_id"], "Equipment") if row["asset_id"] else None
        policy = self._policy(tid, row["policy_id"])
        return {
            **self._ticket_rows(tid, [row])[0], "messages": [{**m, "author_name": names.get(m["author"], m["author"])} for m in messages], "policy_name": policy["name"],
            "asset": {**asset, "cover": self._cover(asset, self._contracts_by_asset(tid, cid).get(asset["id"]))} if asset else None,
            "jobs": self._job_rows(tid, self._rows("cmms_jobs", tid, "created_at", ticket_id=ticket_id)),
            "escalations": self._rows("cmms_escalations", tid, "created_at", ticket_id=ticket_id),
            "articles": self.search_articles(tid, cid, f"{row['subject']} {(asset or {}).get('name', '')}", (asset or {}).get("item_id"))[:3],
        }

    # ── Writing ────────────────────────────────────────────────────────────
    def create_ticket(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            ticket_id = self._add_ticket(tid, cid, data, actor)
        return self._announce(tid, cid, ticket_id)

    def _announce(self, tid: str, cid: str, ticket_id: str) -> Dict[str, Any]:
        ticket = self.get_ticket(tid, cid, ticket_id)
        self.events.publish(events_schema.CMMS_TICKET_CREATED, {
            k: ticket[k] for k in ("id", "ticket_no", "company_id", "customer_id", "customer_name", "subject", "priority", "channel", "assigned_to")}, tenant_id=tid)
        return ticket

    def _add_ticket(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> str:
        required(data, subject="What is the problem")
        policies = self.list_policies(tid, cid)
        asset = self._get("cmms_assets", tid, data["asset_id"], "Equipment", cid) if text(data.get("asset_id")) else None
        customer_id = text(data.get("customer_id")) or (asset or {}).get("customer_id")
        if asset and asset["customer_id"] and customer_id != asset["customer_id"]:
            raise ValueError(f"{asset['asset_no']} belongs to {asset['customer_name']}")
        customer = self._customer(tid, cid, customer_id) if customer_id else None
        contract = self._contracts_by_asset(tid, cid).get(asset["id"]) if asset else None
        channel = choice(data.get("channel") or "phone", "Channel", CHANNELS)
        name = customer["name"] if customer else text(data.get("customer_name")) or (asset or {}).get("customer_name", "") or text(data.get("contact_name"))
        if not name and channel != "internal" and not (asset and asset["kind"] == "plant"):
            raise ValueError("Choose the customer, or type a name")
        priority = choice(data.get("priority") or "normal", "Priority", PRIORITIES)
        policy_id = (contract or {}).get("policy_id") or policies[0]["id"]
        policy, now = self._policy(tid, policy_id), self.now()
        respond, resolve = policy["targets"][priority]
        ticket_id, number_ = new_id("tkt"), self.numbering.next_number(tid, cid, "TKT")
        self._insert("cmms_tickets", {
            "id": ticket_id, "tenant_id": tid, "company_id": cid, "ticket_no": number_, "channel": channel, "external_id": text(data.get("external_id")),
            "customer_id": customer["id"] if customer else None, "customer_name": name, "contact_name": text(data.get("contact_name")) or (asset or {}).get("contact_name", ""),
            "contact_phone": text(data.get("contact_phone")) or (asset or {}).get("contact_phone", "") or (customer["phone"] if customer else ""),
            "contact_email": text(data.get("contact_email")) or (customer["email"] if customer else ""), "asset_id": asset["id"] if asset else None, "contract_id": (contract or {}).get("id"),
            "subject": text(data["subject"])[:200], "description": text(data.get("description")), "category": choice(data.get("category") or "breakdown", "Type", CATEGORIES), "priority": priority,
            "assigned_to": self._staff(tid, data.get("assigned_to"), "cmms.ticket"), "policy_id": policy_id,
            "respond_due": worktime.due_after(policy, now, respond * 60), "resolve_due": worktime.due_after(policy, now, resolve * 60), "created_by": actor, "created_at": now,
        })
        self._log(tid, actor, "ticket_created", "cmms_ticket", ticket_id, {"ticket_no": number_, "channel": channel, "subject": text(data["subject"])})
        return ticket_id

    def _message(self, tid: str, ticket_id: str, kind: str, author: str, body: str, external_id: str = "") -> None:
        seq = len(self._rows("cmms_ticket_messages", tid, ticket_id=ticket_id)) + 1
        self._insert("cmms_ticket_messages", {
            "id": new_id("cms"), "tenant_id": tid, "ticket_id": ticket_id, "seq": seq, "kind": kind, "author": author, "body": body, "external_id": external_id, "created_at": self.now()})

    def _ticket_event(self, tid: str, ticket_id: str, actor: str, body: str) -> None:
        self._message(tid, ticket_id, "event", actor, body)

    def update_ticket(self, tid: str, cid: str, ticket_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Change who handles it, how urgent it is, or what it is about."""
        with self.db.transaction(tid):
            t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid, lock=True)
            if t["status"] == "closed":
                raise ValueError(f"{t['ticket_no']} is closed. Reopen it first")
            values: Dict[str, Any] = {}
            if "assigned_to" in data:
                values["assigned_to"] = self._staff(tid, data["assigned_to"], "cmms.ticket")
                if values["assigned_to"] != t["assigned_to"]:
                    self._ticket_event(tid, ticket_id, actor, f"Given to {self._user_name(tid, values['assigned_to']) or 'nobody'}")
            if text(data.get("category")):
                values["category"] = choice(data["category"], "Type", CATEGORIES)
            if text(data.get("asset_id")):
                asset = self._get("cmms_assets", tid, data["asset_id"], "Equipment", cid)
                if t["customer_id"] and asset["customer_id"] != t["customer_id"]:
                    raise ValueError(f"{asset['asset_no']} belongs to {asset['customer_name'] or 'this company'}")
                values.update(asset_id=asset["id"], contract_id=(self._contracts_by_asset(tid, cid).get(asset["id"]) or {}).get("id"))
            if text(data.get("priority")) and data["priority"] != t["priority"]:
                self._set_priority(tid, t, choice(data["priority"], "Priority", PRIORITIES), actor)
            if values:
                self._update("cmms_tickets", tid, ticket_id, values)
            self._log(tid, actor, "ticket_changed", "cmms_ticket", ticket_id, {k: data[k] for k in ("assigned_to", "category", "asset_id", "priority") if k in data})
        return self.get_ticket(tid, cid, ticket_id)

    def _set_priority(self, tid: str, ticket: Dict[str, Any], priority: str, actor: str) -> None:
        """The promises are counted again from when the ticket came in."""
        policy = self._policy(tid, ticket["policy_id"])
        respond, resolve = policy["targets"][priority]
        self._update("cmms_tickets", tid, ticket["id"], {
            "priority": priority, "respond_due": worktime.due_after(policy, ticket["created_at"], respond * 60),
            "resolve_due": worktime.due_after(policy, ticket["created_at"], resolve * 60 + ticket["paused_minutes"]),
        })
        self._ticket_event(tid, ticket["id"], actor, f"Priority changed from {ticket['priority']} to {priority}")

    def reply(self, tid: str, cid: str, ticket_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Write to the customer, or a note only staff can see. `wait` stops the clock until the customer answers."""
        required(data, body="Message")
        note = bool(data.get("internal"))
        with self.db.transaction(tid):
            t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid, lock=True)
            if t["status"] == "closed":
                raise ValueError(f"{t['ticket_no']} is closed. Reopen it first")
            self._message(tid, ticket_id, "note" if note else "reply", actor, text(data["body"]))
            if not note:
                if not t["first_response_at"]:
                    self._update("cmms_tickets", tid, ticket_id, {"first_response_at": self.now()})
                if data.get("wait") and t["status"] in ("open", "in_progress"):
                    self._set_ticket_status(tid, cid, ticket_id, "waiting")
                elif t["status"] == "open":
                    self._set_ticket_status(tid, cid, ticket_id, "in_progress")
            self._log(tid, actor, "ticket_note" if note else "ticket_reply", "cmms_ticket", ticket_id)
        return self.get_ticket(tid, cid, ticket_id)

    def _set_ticket_status(self, tid: str, cid: str, ticket_id: str, status: str) -> None:
        """Change status, and stop or restart the resolve clock with it."""
        t, now = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid), self.now()
        values: Dict[str, Any] = {"status": status}
        stopped = t["waiting_since"] or t["resolved_at"]
        if status in ("open", "in_progress") and stopped:
            policy = self._policy(tid, t["policy_id"])
            paused = t["paused_minutes"] + worktime.minutes_between(policy, stopped, now)
            due = worktime.due_after(policy, t["created_at"], policy["targets"][t["priority"]][1] * 60 + paused)
            values.update(waiting_since=None, resolved_at=None, closed_at=None, paused_minutes=paused, resolve_due=due)
        elif status == "waiting":
            values["waiting_since"] = now
        self._update("cmms_tickets", tid, ticket_id, values)

    def set_ticket_status(self, tid: str, cid: str, ticket_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Start work, wait for the customer, or reopen."""
        status = choice(data.get("status"), "Status", ("in_progress", "waiting"))
        with self.db.transaction(tid):
            t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid, lock=True)
            if t["status"] == status:
                raise ValueError(f"{t['ticket_no']} is already {status.replace('_', ' ')}")
            again = t["status"] in ("resolved", "closed")
            if again and status == "waiting":
                raise ValueError("Reopen the ticket first")
            self._set_ticket_status(tid, cid, ticket_id, status)
            if again:
                self._update("cmms_tickets", tid, ticket_id, {"reopened": t["reopened"] + 1, "rating": None})
            words = "Reopened" if again else "Waiting for the customer" if status == "waiting" else "Work started"
            self._ticket_event(tid, ticket_id, actor, f"{words}: {text(data['reason'])}" if text(data.get("reason")) else words)
            self._log(tid, actor, f"ticket_{'reopened' if again else status}", "cmms_ticket", ticket_id)
        return self.get_ticket(tid, cid, ticket_id)

    def resolve_ticket(self, tid: str, cid: str, ticket_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, resolution="How it was solved")
        with self.db.transaction(tid):
            t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid, lock=True)
            if t["status"] not in OPEN_TICKETS:
                raise ValueError(f"{t['ticket_no']} is already {t['status']}")
            waiting = [j["job_no"] for j in self._rows("cmms_jobs", tid, ticket_id=ticket_id) if j["status"] not in ("completed", "closed", "cancelled")]
            if waiting:
                raise ValueError(f"Finish or cancel {', '.join(waiting)} first")
            self._resolve(tid, cid, ticket_id, text(data["resolution"]), actor)
            self._log(tid, actor, "ticket_resolved", "cmms_ticket", ticket_id)
        return self.get_ticket(tid, cid, ticket_id)

    def _resolve(self, tid: str, cid: str, ticket_id: str, resolution: str, actor: str) -> None:
        t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid)
        if t["status"] not in OPEN_TICKETS:
            return
        if t["waiting_since"]:  # bring the due time up to date before the clock stops for good
            self._set_ticket_status(tid, cid, ticket_id, "in_progress")
        now = self.now()
        self._update("cmms_tickets", tid, ticket_id, {"status": "resolved", "resolved_at": now, "resolution": resolution, "first_response_at": t["first_response_at"] or now})
        self._ticket_event(tid, ticket_id, actor, f"Resolved: {resolution}")

    def close_ticket(self, tid: str, cid: str, ticket_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """The customer agrees it is solved. Their rating, 1 to 5, is optional."""
        rating = whole(data["rating"], "Rating", 1, 5) if text(data.get("rating")) else None
        with self.db.transaction(tid):
            t = self._get("cmms_tickets", tid, ticket_id, "Ticket", cid, lock=True)
            if t["status"] != "resolved":
                raise ValueError("Resolve the ticket before closing it")
            self._update("cmms_tickets", tid, ticket_id, {"status": "closed", "closed_at": self.now(), "rating": rating})
            self._ticket_event(tid, ticket_id, actor, f"Closed{f', rated {rating} out of 5' if rating else ''}")
            self._log(tid, actor, "ticket_closed", "cmms_ticket", ticket_id, {"rating": rating})
        return self.get_ticket(tid, cid, ticket_id)

    # ── Intake from other systems ──────────────────────────────────────────
    def intake(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """One message from the portal, a mailbox or a chat. A repeat is ignored, and an answer joins its ticket."""
        required(data, body="Message")
        channel = choice(data.get("channel"), "Channel", ("portal", "email", "chat"))
        external, body = text(data.get("external_id")), text(data["body"])
        email, phone = text(data.get("from_email")).lower(), re.sub(r"\D", "", text(data.get("from_phone")))[-10:]
        if not email and not phone and not text(data.get("from_name")):
            raise ValueError("Say who the message is from")
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            if external:
                seen = self._rows("cmms_tickets", tid, company_id=cid, external_id=external)
                old = seen[0]["id"] if seen else next((m["ticket_id"] for m in self._rows("cmms_ticket_messages", tid, external_id=external)), None)
                if old:
                    return {"ticket": self.get_ticket(tid, cid, old), "result": "repeat"}
            named = re.search(r"TKT-\d{2}(?:\d{2}|-\d{2})-\d+", f"{text(data.get('subject'))} {text(data.get('ticket_no'))}")
            ticket = next(iter(self._rows("cmms_tickets", tid, company_id=cid, ticket_no=named.group(0))), None) if named else None
            # A ticket number is easy to guess, so the sender must also be the ticket's own contact.
            if ticket and ((email and email == ticket["contact_email"].lower()) or (phone and phone == re.sub(r"\D", "", ticket["contact_phone"])[-10:])):
                self._customer_wrote(tid, cid, ticket, text(data.get("from_name")) or email or phone, body, external)
                return {"ticket": self.get_ticket(tid, cid, ticket["id"]), "result": "added"}
            customer = next((c for c in self._customers(tid, cid) if (email and c["email"].lower() == email) or (phone and re.sub(r"\D", "", c["phone"])[-10:] == phone)), None)
            subject = text(data.get("subject")) or body.splitlines()[0]
            ticket_id = self._add_ticket(tid, cid, {
                "channel": channel, "external_id": external, "customer_id": customer["id"] if customer else "", "customer_name": text(data.get("from_name")) or email or phone,
                "contact_name": text(data.get("from_name")), "contact_email": email, "contact_phone": text(data.get("from_phone")), "subject": subject, "description": body,
                "category": "other", "priority": data.get("priority"),
            }, actor)
        return {"ticket": self._announce(tid, cid, ticket_id), "result": "created"}

    def _customer_wrote(self, tid: str, cid: str, ticket: Dict[str, Any], author: str, body: str, external_id: str = "") -> None:
        """A new message from the customer restarts a waiting ticket and reopens a finished one."""
        self._message(tid, ticket["id"], "incoming", author, body, external_id)
        if ticket["status"] in ("waiting", "resolved", "closed"):
            self._set_ticket_status(tid, cid, ticket["id"], "in_progress")
            if ticket["status"] != "waiting":
                self._update("cmms_tickets", tid, ticket["id"], {"reopened": ticket["reopened"] + 1, "rating": None})

    # ── For the customer portal: only what an outsider may see ─────────────
    def _portal_ticket(self, tid: str, row: Dict[str, Any], messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        latest = max([row["created_at"], row["resolved_at"] or "", row["closed_at"] or ""] + [m["created_at"] for m in messages])
        return {"number": row["ticket_no"], "updated_at": latest, **{k: row[k] for k in ("id", "subject", "description", "status", "priority", "created_at")}}

    def _portal_row(self, tid: str, cid: str, customer_id: str, ticket_id: str) -> Dict[str, Any]:
        rows = self._rows("cmms_tickets", tid, id=ticket_id, company_id=cid, customer_id=customer_id) if customer_id else []
        if not rows:
            raise KeyError(f"Ticket not found: {ticket_id}")
        return rows[0]

    def _shared_messages(self, tid: str, ticket_id: str) -> List[Dict[str, Any]]:
        return [m for m in self._rows("cmms_ticket_messages", tid, "seq", ticket_id=ticket_id) if m["kind"] in ("incoming", "reply")]

    def portal_create_ticket(self, tenant_id: str, company_id: str, customer_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        if not customer_id:
            raise KeyError("Customer not found")
        given = {k: data.get(k) for k in ("subject", "description", "priority", "contact_name", "contact_email")}
        ticket = self.create_ticket(tenant_id, company_id, {**given, "customer_id": customer_id, "channel": "portal", "category": "other"}, "portal")
        return self.portal_get_ticket(tenant_id, company_id, customer_id, ticket["id"])

    def portal_list_tickets(self, tenant_id: str, company_id: str, customer_id: str) -> List[Dict[str, Any]]:
        rows = self._rows("cmms_tickets", tenant_id, "created_at DESC, ticket_no DESC", company_id=company_id, customer_id=customer_id) if customer_id else []
        return [self._portal_ticket(tenant_id, r, self._shared_messages(tenant_id, r["id"])) for r in rows]

    def portal_get_ticket(self, tenant_id: str, company_id: str, customer_id: str, ticket_id: str) -> Dict[str, Any]:
        row = self._portal_row(tenant_id, company_id, customer_id, ticket_id)
        messages = self._shared_messages(tenant_id, ticket_id)
        shown = [{"author": m["author"] if m["kind"] == "incoming" else "Support team", "text": m["body"], "created_at": m["created_at"], "from_customer": m["kind"] == "incoming"} for m in messages]
        return {**self._portal_ticket(tenant_id, row, messages), "messages": shown}

    def portal_reply(self, tenant_id: str, company_id: str, customer_id: str, ticket_id: str, text: str, author_name: str) -> Dict[str, Any]:
        if not str(text or "").strip():
            raise ValueError("Write a message")
        with self.db.transaction(tenant_id):
            self._portal_row(tenant_id, company_id, customer_id, ticket_id)
            row = self._get("cmms_tickets", tenant_id, ticket_id, "Ticket", company_id, lock=True)
            self._customer_wrote(tenant_id, company_id, row, str(author_name or "").strip() or row["customer_name"], str(text).strip())
        return self.portal_get_ticket(tenant_id, company_id, customer_id, ticket_id)

    # ── What happens by itself ─────────────────────────────────────────────
    def _escalate(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Apply each promise's rules to the open tickets. Every rule fires once per ticket."""
        fired, now = [], self.now()
        policies = {p["id"]: p for p in self.list_policies(tid, cid)}
        for status in ("open", "in_progress"):
            for row in self._rows("cmms_tickets", tid, "created_at", company_id=cid, status=status):
                policy = policies[row["policy_id"]]
                for rule in policy["escalations"]:
                    if rule["clock"] == "respond" and row["first_response_at"]:
                        continue
                    hours = policy["targets"][row["priority"]][0 if rule["clock"] == "respond" else 1]
                    spent = worktime.minutes_between(policy, row["created_at"], now) - (row["paused_minutes"] if rule["clock"] == "resolve" else 0)
                    if spent * 100 < hours * 60 * rule["at_pct"]:
                        continue
                    key = f"{rule['clock']}:{rule['at_pct']}:{rule['action']}"
                    t = self._get("cmms_tickets", tid, row["id"], "Ticket", lock=True)
                    if self._rows("cmms_escalations", tid, ticket_id=t["id"], rule_key=key):
                        continue
                    late = "past" if rule["at_pct"] >= 100 else f"at {rule['at_pct']}% of"
                    message = f"{t['ticket_no']} is {late} the time promised for {'a first answer' if rule['clock'] == 'respond' else 'a fix'}"
                    if rule["action"] == "raise_priority":
                        higher = PRIORITIES[min(PRIORITIES.index(t["priority"]) + 1, len(PRIORITIES) - 1)]
                        if higher != t["priority"]:
                            self._set_priority(tid, t, higher, "system")
                    elif rule["action"] == "reassign" and self.auth.get_user(tid, rule["user_id"]):
                        self._update("cmms_tickets", tid, t["id"], {"assigned_to": rule["user_id"]})
                    self._insert("cmms_escalations", {"id": new_id("ces"), "tenant_id": tid, "company_id": cid, "ticket_id": t["id"], "rule_key": key, "message": message, "user_id": rule["user_id"] or None, "created_at": now})
                    self._ticket_event(tid, t["id"], "system", message)
                    fired.append({"ticket_id": t["id"], "subject": t["subject"], "message": message, "user_id": rule["user_id"] or t["assigned_to"]})
        return fired

    def _autoclose(self, tid: str, cid: str) -> None:
        limit = worktime.stamp(worktime.parse(self.now()) - dt.timedelta(days=self.settings(tid, cid)["autoclose_days"]))
        for t in self._rows("cmms_tickets", tid, company_id=cid, status="resolved"):
            if t["resolved_at"] <= limit:
                self._update("cmms_tickets", tid, t["id"], {"status": "closed", "closed_at": self.now()})
                self._ticket_event(tid, t["id"], "system", "Closed by itself, because the customer did not object")
