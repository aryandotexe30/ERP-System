from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from packages.core.record_updates import flag, required_text, update_record
from packages.modules.documents.india import GST_STATES
from packages.modules.dms_portals.common import Actor, DmsBase, choice, iso_date, new_id, number, text, utc_now_iso
from packages.modules.leads import engines
from packages.modules.leads.finding import FindingMixin
from packages.modules.leads.contact_page import read_contacts
from packages.modules.leads.messages import draft
from packages.modules.leads.nearby import NearbyMixin
from packages.modules.leads.web import WebMixin

KINDS = ("call", "message", "email", "meeting", "note")
OUTCOMES = ("interested", "reached", "no_answer", "not_now")
STEPS = ("check", "contact", "need", "deal", "sample", "result", "quote", "follow", "order")
NO_PROFILE = {"customer_id": None, "need": "", "item_id": None, "product_name": "", "qty": "0", "needed_by": "", "city": "", "state_code": "", "website": "", "reason": "", "origin": "", "source_url": "", "source_title": "",
              "source_dated": "", "found_on": "", "by_ai": 0, "no_contact": 0, "is_sample": 0, "received_on": "", "lost_reason": "", "closed_on": "", "km": "", "km_from": "", "deal_only": False}


def same_name(name: str) -> str:
    """Asha Plastics Pvt. Ltd. and ASHA PLASTICS are the same business."""
    words = re.sub(r"[^\w\s]", " ", name.lower()).split()
    return " ".join(w for w in words if w not in ("pvt", "private", "ltd", "limited", "llp", "co", "company", "the", "m", "s"))


def digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


class LeadsService(WebMixin, NearbyMixin, FindingMixin, DmsBase):
    """Possible customers, from the first sight of them to won or lost. A lead is kept once, in sales_leads; its deal is kept by Sales."""

    def _log(self, tid: str, actor: str, action: str, entity: str, entity_id: str, values: Optional[Dict[str, Any]] = None) -> None:
        self.audit.log(tid, actor, f"leads.{action}", entity, entity_id, new_values=values)

    # ── Reading ───────────────────────────────────────────────────────────
    def _load(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        """Every lead with what happened to it. A deal that was entered without a lead counts as one too."""
        def by(rows: List[Dict[str, Any]], key: str) -> Dict[Any, List[Dict[str, Any]]]:
            out: Dict[Any, List[Dict[str, Any]]] = {}
            for r in rows:
                out.setdefault(r[key], []).append(r)
            return out

        items = {r["id"]: r["name"] for r in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ?", (tid, cid))}
        customers, names = self._parties(tid, cid, "customer"), self._names(tid)
        profiles = {r["id"]: r for r in self._rows("lead_profiles", tid, company_id=cid)}
        contacts, steps = by(self._rows("lead_contacts", tid, "happened_on, created_at", company_id=cid), "lead_id"), by(self._rows("lead_steps", tid, company_id=cid), "lead_id")
        trials, quotes = by(self._rows("sales_deal_trials", tid, company_id=cid), "opportunity_id"), by(self._rows("sales_quotations", tid, company_id=cid), "opportunity_id")
        deals = self._rows("sales_opportunities", tid, "created_at, id", company_id=cid)
        for d in deals:
            d.update(trials=trials.get(d["id"], []), quotes=quotes.get(d["id"], []))
        with_lead = by([d for d in deals if d["lead_id"]], "lead_id")
        bought = {(r["customer_id"], r["item_id"]) for r in self.db.fetchall(
            "SELECT DISTINCT o.customer_id, l.item_id FROM sales_orders o JOIN sales_order_lines l ON l.tenant_id = o.tenant_id AND l.order_id = o.id WHERE o.tenant_id = ? AND o.company_id = ? AND o.status <> 'cancelled'", (tid, cid))}

        out = []
        for row in self._rows("sales_leads", tid, "created_at DESC, id", company_id=cid):
            mine = with_lead.get(row["id"], [])
            # Two deals from one lead are still one lead: won if one was won, open while one is open.
            deal = next((d for d in mine if d["stage"] == "won"), None) or next((d for d in mine if d["stage"] != "lost"), None) or (mine[-1] if mine else None)
            out.append({**row, **NO_PROFILE, **{k: v for k, v in profiles.get(row["id"], {}).items() if k != "created_at"}, "deal": deal})
        for d in deals:
            if not d["lead_id"]:
                name = d["title"]
                out.append({**NO_PROFILE, "id": d["id"], "name": name, "company_name": name, "email": "", "phone": "", "source": "customer" if d["customer_id"] else "manual", "estimated_value": d["value"], "status": "converted", "assigned_to": d["owner_id"],
                            "created_at": d["created_at"], "deal": d, "deal_only": True})
        for r in out:
            deal = r["deal"]
            r["customer_id"] = (deal and deal["customer_id"]) or r["customer_id"]
            customer = customers.get(r["customer_id"]) or {}
            if deal:
                r.update(item_id=deal["item_id"] or r["item_id"], product_name=deal["product_name"] or r["product_name"], need=deal["application"] or r["need"], needed_by=deal["needed_by"] or r["needed_by"],
                         qty=deal["qty"] if float(deal["qty"] or 0) else r["qty"])
            stage = deal["stage"] if deal else ""
            lost_words = (deal["lost_reason"] if deal else "") or r["lost_reason"]
            closed = ((deal["closed_at"] or deal["created_at"])[:10] if deal else r["closed_on"] or r["created_at"][:10]) if stage in ("won", "lost") or r["status"] == "lost" else ""
            r.update(
                received_on=r["received_on"] or r["created_at"][:10], contacts=contacts.get(r["id"], []), steps={s["step"]: s for s in steps.get(r["id"], [])}, item_name=items.get(r["item_id"], ""), customer=customer.get("name", ""),
                phone=r["phone"] or customer.get("phone", ""), email=r["email"] or customer.get("email", ""), state_code=r["state_code"] or customer.get("state_code", ""), value=float((deal["value"] if deal else r["estimated_value"]) or 0),
                person=names.get(r["assigned_to"] or (deal or {}).get("owner_id"), ""), title=r["company_name"] or r["name"], bought_before=(r["customer_id"], r["item_id"]) in bought,
                outcome="won" if stage == "won" else "lost" if stage == "lost" or (not deal and r["status"] == "lost") else "open", closed_on=closed, reason_text=lost_words, lost_reason=lost_words)
        return out

    @staticmethod
    def _losses(rows: Sequence[Dict[str, Any]]) -> Tuple[Dict[str, int], int]:
        counts: Dict[str, int] = {}
        for r in rows:
            if r["outcome"] == "lost":
                key = engines.reason_key(r["reason_text"])
                counts[key] = counts.get(key, 0) + 1
        return counts, sum(counts.values())

    def _brief(self, r: Dict[str, Any], losses: Tuple[Dict[str, int], int]) -> Dict[str, Any]:
        today = dt.date.today().isoformat()
        steps = engines.plan(r, today, *losses) if r["outcome"] == "open" else []
        step = next((s for s in steps if s["state"] == "next"), None)
        keep = ("id", "title", "name", "company_name", "email", "phone", "source", "city", "state_code", "need", "item_id", "item_name", "product_name", "qty", "needed_by", "value", "outcome", "closed_on", "lost_reason", "received_on", "person", "assigned_to",
                "customer_id", "customer", "reason", "website", "source_url", "source_title", "source_dated", "found_on", "km", "km_from")
        return {**{k: r[k] for k in keep}, "source_name": engines.SOURCES.get(r["source"], r["source"]), "is_sample": bool(r["is_sample"]), "no_contact": bool(r["no_contact"]), "by_ai": bool(r["by_ai"]), "deal_id": r["deal"]["id"] if r["deal"] else "",
                "deal_only": r["deal_only"], "tries": len(engines.talks(r["contacts"])), **{k: v for k, v in engines.score(r, today).items() if k != "parts"}, "next": step and {k: step.get(k) for k in ("key", "title", "due_on", "late")}}

    def list_leads(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._load(tid, cid)
        losses = self._losses(rows)
        return [self._brief(r, losses) for r in rows]

    def _one(self, tid: str, cid: str, lead_id: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
        rows = self._load(tid, cid)
        row = next((r for r in rows if r["id"] == lead_id), None)
        if not row:
            raise KeyError("Lead not found")
        return row, rows

    def get_lead(self, tid: str, cid: str, lead_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        r, rows = self._one(tid, cid, lead_id)
        today, losses, names = dt.date.today().isoformat(), self._losses(rows), self._names(tid)
        brief = self._brief(r, losses)
        same = engines.tally([x for x in rows if x["source"] == r["source"] and x["outcome"] != "open"])
        step = (brief["next"] or {}).get("key", "")
        return {**brief, "score_parts": engines.score(r, today)["parts"], "plan": engines.plan(r, today, *losses) if r["outcome"] == "open" else [],
                "contacts": [{**{k: c[k] for k in ("id", "kind", "outcome", "note", "happened_on", "ask_again_on")}, "by": names.get(c["created_by"], "Someone who left")} for c in reversed(r["contacts"])],
                "same_source": same, "messages": None if r["no_contact"] else draft(r, step, self._company(tid, cid), str(user.get("full_name") or "")),
                "research": self._job_of(tid, cid, lead_id, "research", user["id"]), "advice": self._job_of(tid, cid, lead_id, "advice", user["id"]), "ai": self.ai_state(tid, user)}

    def contact_page(self, tid: str, cid: str, lead_id: str) -> Dict[str, str]:
        """What their own website gives as phone and email, for the person to check. Nothing is saved."""
        lead, _ = self._one(tid, cid, lead_id)
        if not lead["website"] or lead["no_contact"]:
            raise ValueError("Add their website first")
        return read_contacts(lead["website"], lead["title"])

    def _company(self, tid: str, cid: str) -> str:
        row = self.db.fetchone("SELECT name FROM core_companies WHERE tenant_id = ? AND id = ?", (tid, cid))
        return str(row["name"]) if row else ""

    def promise(self, tid: str, cid: str, lead_id: str) -> Dict[str, Any]:
        """Can it be made in time? Nothing is set aside for it. Cost and margin are shown on the deal."""
        r, _ = self._one(tid, cid, lead_id)
        planner = self.services.get("planning")
        if not planner:
            return {"ok": False, "why": "The date needs the Stock planner module"}
        if not r["item_id"] or float(r["qty"] or 0) <= 0:
            return {"ok": False, "why": "Choose one of your products and a quantity first"}
        found = planner.promise(tid, cid, r["item_id"], float(r["qty"]), r["needed_by"] or "")
        return {"ok": True, "ready": found["ready"], "in_time": found["in_time"]} if found["ok"] else found

    def setup(self, tid: str, cid: str, user: Dict[str, Any]) -> Dict[str, Any]:
        return {"sources": list(engines.SOURCES.items()), "people": [[u["id"], u["full_name"]] for u in self.auth.list_users(tid) if u.get("is_active", True)], "ai": self.ai_state(tid, user),
                "items": [[i["id"], i["name"]] for i in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ? AND can_be_sold = 1 AND is_active = 1 ORDER BY name", (tid, cid))]}

    # ── Writing ───────────────────────────────────────────────────────────
    def _fields(self, tid: str, cid: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        def one_of(table: str, label: str) -> Any:
            def convert(value: Any) -> Optional[str]:
                return str(self._get(table, tid, cid, value, label)["id"]) if value else None
            return convert

        def person(value: Any) -> Optional[str]:
            if value and not self._row("core_users", tid, id=value):
                raise ValueError("Choose a person from the list")
            return value or None

        def state(value: Any) -> str:
            if value and value not in GST_STATES:
                raise ValueError("Choose a state from the list")
            return value or ""

        def website(value: Any) -> str:
            link = text(value, 300)
            link = link if not link or re.match(r"https?://", link, re.IGNORECASE) else f"https://{link}"
            if link and not re.fullmatch(r"https?://[^\s@\"'<>]+\.[^\s@\"'<>]+", link, re.IGNORECASE):
                raise ValueError("That doesn't look like a website address")
            return link

        words = lambda limit: lambda v: text(v, limit)  # noqa: E731
        day = lambda label: lambda v: iso_date(v, label) if v else ""  # noqa: E731
        lead = {"name": required_text("A name"), "company_name": words(200), "email": words(200), "phone": words(40), "source": lambda v: choice(v, "Came from", list(engines.SOURCES)),
                "estimated_value": lambda v: f"{number(v or 0, 'The value'):.2f}", "assigned_to": person}
        profile = {"customer_id": one_of("sales_customers", "Customer"), "need": words(1000), "item_id": one_of("inv_items", "Product"), "product_name": words(200), "qty": lambda v: f"{number(v or 0, 'The quantity'):f}", "needed_by": day("Needed by"),
                   "city": words(100), "state_code": state, "website": website, "received_on": day("Received on"), "no_contact": flag}
        return lead, profile

    def _twin(self, tid: str, cid: str, name: str, phone: str, email: str, rows: Optional[Sequence[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
        """An open lead that is probably the same one."""
        wanted = (same_name(name), digits(phone), email.lower())
        for r in self._load(tid, cid) if rows is None else rows:
            if r["outcome"] == "open" and ((wanted[0] and wanted[0] == same_name(r["title"])) or (len(wanted[1]) == 10 and wanted[1] == digits(r["phone"])) or (wanted[2] and wanted[2] == r["email"].lower())):
                return r
        return None

    def create(self, tid: str, cid: str, data: Dict[str, Any], actor: str, extra: Optional[Dict[str, Any]] = None, rows: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """`extra` holds where it was found. It comes from our own code and never from the request."""
        on_lead, on_profile = self._fields(tid, cid)
        data = {k: v for k, v in data.items() if v not in (None, "")}
        unknown = sorted(set(data) - set(on_lead) - set(on_profile) - {"anyway"})
        if unknown:
            raise ValueError(f"These can't be set here: {', '.join(unknown)}")
        with self.db.transaction(tid):
            if data.get("customer_id"):
                customer = self._get("sales_customers", tid, cid, data["customer_id"], "Customer")
                data = {"company_name": customer["name"], "phone": customer["phone"], "email": customer["email"], "state_code": customer["state_code"], **data}
            data.setdefault("name", data.get("company_name", ""))
            clean = {k: on_lead[k](data.get(k)) for k in on_lead if k in data or k == "name"}
            about = {k: fn(data[k]) for k, fn in on_profile.items() if k in data}
            title = clean.get("company_name") or clean["name"]
            twin = None if data.get("anyway") else self._twin(tid, cid, title, clean.get("phone", ""), clean.get("email", ""), rows)
            if twin:
                raise ValueError(f"There is an open lead for {twin['title']} with the same name, phone or email. Add to that one, or tick “Add it anyway”")
            if not about.get("customer_id"):
                known = next((c for c in self._rows("sales_customers", tid, company_id=cid) if same_name(c["name"]) == same_name(title)), None)
                about["customer_id"] = known["id"] if known else None
            if not float(clean.get("estimated_value") or 0) and about.get("item_id") and float(about.get("qty") or 0) > 0:
                price = self._get("inv_items", tid, cid, about["item_id"], "Product")["selling_price"]
                clean["estimated_value"] = f"{float(price or 0) * float(about['qty']):.2f}"
            lead = self.services["sales"].create_lead(tid, cid, clean["name"], clean.get("company_name", ""), clean.get("email", ""), clean.get("phone", ""), clean.get("source", "manual"), float(clean.get("estimated_value") or 0))
            self.db.execute("UPDATE sales_leads SET assigned_to = ? WHERE tenant_id = ? AND id = ?", (clean.get("assigned_to") or actor, tid, lead["id"]))
            self._insert("lead_profiles", {"id": lead["id"], "tenant_id": tid, "company_id": cid, "received_on": dt.date.today().isoformat(), **about, **(extra or {}), "created_at": utc_now_iso()})
            self._log(tid, actor, "created", "sales_leads", lead["id"], {"name": title, "source": clean.get("source", "manual")})
        return {"id": lead["id"]}

    def _own_lead(self, tid: str, cid: str, lead_id: str, open_only: bool = True) -> Dict[str, Any]:
        """The lead and its profile, made now for one that was entered elsewhere. Locked until the transaction ends."""
        self.db.lock_row("sales_leads", tid, lead_id)
        lead = self._get("sales_leads", tid, cid, lead_id, "Lead")
        if open_only and lead["status"] == "converted":
            raise ValueError("This lead is a deal now. Change it there")
        if open_only and lead["status"] == "lost":
            raise ValueError("This lead is closed. Open it again first")
        if not self._row("lead_profiles", tid, id=lead_id):
            self._insert("lead_profiles", {"id": lead_id, "tenant_id": tid, "company_id": cid, "received_on": lead["created_at"][:10], "created_at": utc_now_iso()})
        return lead

    def update(self, tid: str, cid: str, lead_id: str, changes: Dict[str, Any], actor: str) -> None:
        on_lead, on_profile = self._fields(tid, cid)
        on_profile.pop("received_on")
        with self.db.transaction(tid):
            self._own_lead(tid, cid, lead_id)
            mine, rest = {k: v for k, v in changes.items() if k in on_lead}, {k: v for k, v in changes.items() if k not in on_lead}
            update_record(self.db, self.audit, "sales_leads", "Lead", tid, cid, lead_id, mine, on_lead, actor)
            update_record(self.db, self.audit, "lead_profiles", "Lead", tid, cid, lead_id, rest, on_profile, actor)

    def add_contact(self, tid: str, cid: str, lead_id: str, data: Dict[str, Any], actor: str) -> None:
        """Write down a call, message or meeting. Works on a lead and on the deal it became."""
        kind = choice(data.get("kind"), "What you did", KINDS)
        outcome = "" if kind == "note" else choice(data.get("outcome"), "How it went", OUTCOMES)
        day, today = iso_date(data.get("happened_on") or dt.date.today(), "The date"), dt.date.today().isoformat()
        if day > today:
            raise ValueError("The date is still to come. Use “Ask again on” for the next call")
        note, again = text(data.get("note"), 2000), iso_date(data["ask_again_on"], "Ask again on") if data.get("ask_again_on") else ""
        if kind == "note" and not note:
            raise ValueError("Write the note")
        row, _ = self._one(tid, cid, lead_id)
        if row["outcome"] != "open" and kind != "note":
            raise ValueError("This lead is closed. Open it again first")
        with self.db.transaction(tid):
            self._insert("lead_contacts", {"id": new_id("lct"), "tenant_id": tid, "company_id": cid, "lead_id": lead_id, "kind": kind, "outcome": outcome, "note": note, "happened_on": day, "ask_again_on": again, "created_by": actor, "created_at": utc_now_iso()})
            self._log(tid, actor, "contact", "sales_leads", lead_id, {"kind": kind, "outcome": outcome})

    def set_step(self, tid: str, cid: str, lead_id: str, step: str, data: Dict[str, Any], actor: str) -> None:
        """Tick a step, leave it out, or give it another date."""
        choice(step, "Step", STEPS)
        self._one(tid, cid, lead_id)
        values: Dict[str, Any] = {}
        if "done" in data:
            if data["done"] and step in ("deal", "quote", "order"):
                raise ValueError("This step is done when the record is there")
            values["done_on"] = dt.date.today().isoformat() if data["done"] else ""
        if "skipped" in data:
            values["skipped"] = flag(data["skipped"])
        if "due_on" in data:
            values["due_on"] = iso_date(data["due_on"], "The date") if data["due_on"] else ""
        if not values:
            raise ValueError("Nothing to change")
        values.update(updated_by=actor, updated_at=utc_now_iso())
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            old = self._row("lead_steps", tid, lead_id=lead_id, step=step)
            if old:
                self._update("lead_steps", tid, old["id"], values)
            else:
                self._insert("lead_steps", {"id": new_id("lst"), "tenant_id": tid, "company_id": cid, "lead_id": lead_id, "step": step, **values})

    def convert(self, tid: str, cid: str, lead_id: str, actor: str) -> Dict[str, Any]:
        """The lead becomes a deal in Sales, with everything known so far. It stays the same lead."""
        with self.db.transaction(tid):
            lead = self._own_lead(tid, cid, lead_id)
            p = self._row("lead_profiles", tid, id=lead_id) or {}
            deal: Dict[str, Any] = self.services["sales"].create_deal(tid, cid, {
                "lead_id": lead_id, "customer_id": p["customer_id"], "company_name": lead["company_name"] or lead["name"], "application": p["need"], "item_id": p["item_id"], "product_name": p["product_name"], "qty": p["qty"], "needed_by": p["needed_by"],
                "value": lead["estimated_value"]}, actor)
        return {"deal_id": deal["id"]}

    def close(self, tid: str, cid: str, lead_id: str, reason: str, actor: str, no_contact: bool = False) -> None:
        words = text(reason, 300)
        if not words:
            raise ValueError("Say why, so that you can see what costs you orders")
        with self.db.transaction(tid):
            self._own_lead(tid, cid, lead_id)
            self.db.execute("UPDATE sales_leads SET status = 'lost' WHERE tenant_id = ? AND id = ?", (tid, lead_id))
            self._update("lead_profiles", tid, lead_id, {"lost_reason": words, "closed_on": dt.date.today().isoformat(), **({"no_contact": 1} if no_contact else {})})
            self._log(tid, actor, "lost", "sales_leads", lead_id, {"reason": words})

    def reopen(self, tid: str, cid: str, lead_id: str, actor: str) -> None:
        with self.db.transaction(tid):
            lead = self._own_lead(tid, cid, lead_id, open_only=False)
            if lead["status"] != "lost":
                raise ValueError("This lead is not closed")
            if (self._row("lead_profiles", tid, id=lead_id) or {}).get("no_contact"):
                raise ValueError("They asked you not to contact them, so this lead stays closed")
            self.db.execute("UPDATE sales_leads SET status = 'new' WHERE tenant_id = ? AND id = ?", (tid, lead_id))
            self._update("lead_profiles", tid, lead_id, {"lost_reason": "", "closed_on": ""})
            self._log(tid, actor, "reopened", "sales_leads", lead_id)

    # ── Won and lost ──────────────────────────────────────────────────────
    def results(self, tid: str, cid: str, start: str = "", end: str = "") -> Dict[str, Any]:
        """Won and lost are counted in the period they were decided in. Everything is a count or a share of records."""
        today = dt.date.today()
        last = iso_date(end, "The last day") if end else today.isoformat()
        first = iso_date(start, "The first day") if start else (today.replace(day=1) - dt.timedelta(days=335)).replace(day=1).isoformat()
        if first > last:
            raise ValueError("The first day is after the last day")
        rows = self._load(tid, cid)
        losses = self._losses(rows)
        for r in rows:
            talk, deal = engines.talks(r["contacts"]), r["deal"]
            reached = [c for c in talk if c["outcome"] != "no_answer"]
            brief = self._brief(r, losses)
            r.update(
                tries=len(talk), has_deal=bool(deal), sampled=bool(deal and deal["trials"]), quoted=bool(deal and deal["quotes"]), late=bool(brief["next"] and brief["next"]["late"]), reason=engines.reason_key(r["reason_text"]),
                reply_days=max(0, engines.days_between(r["received_on"], reached[0]["happened_on"])) if reached else None, talked=bool(reached or deal), source_key=r["source"], source=engines.SOURCES.get(r["source"], r["source"]),
                product=r["item_name"] or r["product_name"] or "Not known", state=GST_STATES.get(r["state_code"], "Not known"), person=r["person"] or "Not known")
        closed = [r for r in rows if r["outcome"] != "open" and first <= r["closed_on"] <= last]
        half = engines.median([r["value"] for r in closed if r["value"] > 0] or [0])
        for r in rows:
            r["size"] = "Not known" if r["value"] <= 0 else f"Larger leads, over ₹{engines._indian(half)}" if r["value"] > half else f"Smaller leads, up to ₹{engines._indian(half)}"
        came = [r for r in rows if first <= r["received_on"] <= last]
        open_rows = [r for r in rows if r["outcome"] == "open"]
        total = engines.tally(closed)
        improve, unknown = engines.lessons(closed, open_rows)
        took = [engines.days_between(r["received_on"], r["closed_on"]) for r in closed if r["outcome"] == "won"]
        before_first, before_last = engines.after(first, -engines.days_between(first, last) - 1), engines.after(first, -1)
        open_value = sum(r["value"] for r in open_rows)
        row = lambda r: {**{k: r[k] for k in ("id", "title", "source", "product", "value", "closed_on", "outcome", "reason_text", "person", "deal_only")}, "deal_id": r["deal"]["id"] if r["deal"] else ""}  # noqa: E731
        return {
            "start": first, "end": last, "min_closed": engines.MIN_CLOSED, "samples": sum(1 for r in rows if r["is_sample"]), "total": total,
            "before": {"start": before_first, "end": before_last, **engines.tally([r for r in rows if r["outcome"] != "open" and before_first <= r["closed_on"] <= before_last])},
            "came": len(came), "open": len(open_rows), "open_value": round(open_value, 2), "likely_value": round(open_value * total["rate"], 2) if total["enough"] else None, "days_to_win": engines.median(took) if took else None,
            "path": [["Came in", len(came)], ["You spoke to them", sum(1 for r in came if r["talked"])], ["Became a deal", sum(1 for r in came if r["has_deal"])], ["Got a sample or quote", sum(1 for r in came if r["sampled"] or r["quoted"] or r["outcome"] == "won")], ["Won", sum(1 for r in came if r["outcome"] == "won")]],
            "came_open": sum(1 for r in came if r["outcome"] == "open"), "months": engines.months(closed, first, last), "reasons": engines.loss_reasons(closed), "improve": improve, "unknown": unknown,
            "groups": [{"key": key, "label": label, "rows": engines.groups(closed, key)} for key, label in engines.GROUPS], "closed": [row(r) for r in sorted(closed, key=lambda r: r["closed_on"], reverse=True)],
        }


__all__ = ["Actor", "LeadsService"]
