"""What AI adds: finding businesses on the public web, reading up on one, and words for the conversation. Each runs in the background and ends as a proposal.

Web pages and company records never meet in one request. A search gets only the words the person sees on the form. The advice gets the lead, what was found about it,
and the names of your products, which you would tell any buyer: no prices, customers or costs.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from typing import Any, Callable, Dict, List

from packages.core import background
from packages.modules.ai_assistant.research import without_personal
from packages.modules.dms_portals.common import new_id, text, utc_now_iso
from packages.modules.documents.india import GST_STATES
from packages.modules.insights.explain import unknown_figures
from packages.modules.leads.nearby import KINDS

logger = logging.getLogger("erp.leads")
STUCK_AFTER = dt.timedelta(minutes=20)

FIND = """Find businesses in India that use this up in their own daily work and could become customers of the company that sells it. First think of which kinds of businesses use it, then search for businesses of those kinds in that place. Do not search for the product itself: that finds its sellers, who are competitors. Leave out every business that makes, sells, supplies or trades in it or in similar goods, even if it may also use some. Leave out marketplaces, lists that ask for payment, and private people.
Write each business as one finding, on one line, in exactly this form:
- Name of the business (town): what they do, from the page. Probable need: what they would use it for in their work
Each finding is one business with its own name, never a kind or a group of businesses. The name, the town and what they do must be on a page you found in the search. The need is your own judgement. At most 12 businesses; a few that fit are better than many that don't. Give no phone numbers, email addresses or names of people."""
LINE = re.compile(r"(.{2,150}?) ?\(([^()]{2,100})\): (.+?)\.? *Probable need: (.+)")

READ_UP = """Report what is published about this business, for a salesperson who will call it: what it makes or sells, where, how large it is, how long it has existed, what it seems to buy, recent news, and any notice about insolvency or unpaid debts. Several businesses can share a name: say which one each finding is about, and say so when that is unclear. At most 12 findings, the most useful for a first sales call. Leave out share prices. Never name a person, not even a founder, director or member of staff."""

ADVICE = """You help a salesperson at a small Indian manufacturer or trader prepare to talk to one possible customer. The material holds the lead, sometimes findings from public web pages, and the names of products the company sells.

Write short, plain sentences a busy person can use on the phone. Base them on the material. Where you assume something, start with "Probably". Do not state prices, discounts, delivery dates, certificates, sizes or abilities of the company: the salesperson adds them. Do not claim the two businesses have met before. The messages are at most 60 words, polite, honest about who is writing, and ask one question. Write [NAME] exactly like that where the salesperson's name belongs. Do not ask for what the lead already says. In Hindi, choose wording that does not show whether the writer or the reader is a man or a woman."""

IDEAS = """You help a small Indian manufacturer or trader think of who could buy its products. The material holds the names of its products and where it sells.

Name at most 8 kinds of businesses whose own work probably needs one of these products. Be specific: "exporters of grapes with a cold store" and not "food companies". For each, give the product it would buy, copied exactly from the list, why it needs it, and two or three words that find such businesses on a map. In `nearby`, copy from the allowed list at most 3 kinds that such businesses belong to, and leave it empty when none fits well. Name no actual business or person: you cannot look them up here."""

READ = """Read one enquiry or a description of one business, and fill in the form. Copy what is there and leave a field empty when the text does not say it. Never guess a name, a quantity or a date. `need` says in one or two sentences what they want it for. Dates are written like 2027-01-31; today is given. `product` is one of the listed products, copied exactly, only if the text clearly means it; otherwise leave it empty and put their own words in `their_words`."""

_list = lambda what, most: {"type": "array", "items": {"type": "string"}, "description": f"{what}. At most {most}"}  # noqa: E731
ADVICE_SHAPE: Dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["why", "offer", "questions", "objections", "message_en", "message_hi"],
    "properties": {
        "why": _list("Why they may buy", 3), "offer": {"type": "string", "description": "What to offer first, and why"}, "questions": _list("Questions to ask in the first call", 5),
        "objections": {"type": "array", "description": "What they may say against it. At most 4", "items": {"type": "object", "additionalProperties": False, "required": ["they_say", "you_say"], "properties": {"they_say": {"type": "string"}, "you_say": {"type": "string"}}}},
        "message_en": {"type": "string"}, "message_hi": {"type": "string", "description": "The same message in simple Hindi, in Devanagari"},
    },
}

IDEAS_SHAPE: Dict[str, Any] = {"type": "object", "additionalProperties": False, "required": ["kinds"], "properties": {"kinds": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["kind", "product", "why", "search", "nearby"], "properties": {
        **{k: {"type": "string"} for k in ("kind", "product", "why", "search")}, "nearby": {"type": "array", "items": {"type": "string", "enum": [label for label, _ in KINDS.values()]}}}}}}}
READ_FIELDS = ("business", "contact", "town", "state", "website", "product", "their_words", "quantity", "needed_by", "need")
READ_SHAPE: Dict[str, Any] = {"type": "object", "additionalProperties": False, "required": list(READ_FIELDS), "properties": {k: {"type": "string"} for k in READ_FIELDS}}
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?([6-9]\d{4}[\s-]?\d{5})(?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")

SENDER = "[NAME]"  # stands for the salesperson, whose name is put in here and not sent


def one_quantity(words: str) -> str:
    """1500 from "approx 1,500 rolls of 48mm". Empty when it could be two quantities, or is written in a way that needs a person to read it."""
    if re.search(r"lakh|lac\b|thousand|hazaa?r|crore|dozen|\dk\b", words, re.IGNORECASE):
        return ""
    without_sizes = re.sub(r"\d[\d,.]*\s*(?:mm|microns?|inch(?:es)?|\")", " ", words, flags=re.IGNORECASE)
    numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", without_sizes)}
    return numbers.pop() if len(numbers) == 1 else ""


def businesses(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The lines that name a business and have a page behind them. Anything else is not a lead."""
    out = []
    for f in result.get("findings", []):
        line = LINE.fullmatch(str(f["text"]))
        if f["kind"] != "finding" or not line or not f["sources"]:
            continue
        parts = [p.strip(" *") for p in line.groups()]
        page = result["sources"][f["sources"][0]]
        out.append({"name": parts[0], "city": parts[1][:100], "what": parts[2][:500], "reason": parts[3][:500], "unsure": bool(f["unsure"]), "source_url": page["url"], "source_title": page["title"][:200], "source_dated": page["dated"] or ""})
    return out


class WebMixin:
    db: Any
    services: Dict[str, Any]
    create: Any
    _one: Any
    _rows: Any
    _get: Any
    _insert: Any
    _update: Any
    _log: Any
    _load: Any
    _names: Any

    def ai_state(self, tid: str, user: Dict[str, Any]) -> Dict[str, str]:
        """Why web search and advice can't be used now, in words, or "" when they can."""
        ai = self.services.get("ai")
        if not ai:
            return {"web": "AI is not installed.", "advice": "AI is not installed."}
        who = ai.actor(user)
        web = ai.why_not_web(tid, who) if hasattr(ai, "look_up") and hasattr(ai, "why_not_web") else "This version of the AI module can't search for leads yet."
        return {"web": web, "advice": ai.why_not(tid, who)}

    # ── Jobs ──────────────────────────────────────────────────────────────
    def _show_job(self, row: Dict[str, Any]) -> Dict[str, Any]:
        stuck = row["status"] == "running" and dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(row["created_at"]) > STUCK_AFTER
        return {"id": row["id"], "kind": row["kind"], "question": row["question"], "status": "failed" if stuck else row["status"], "error": "The ERP was restarted before this finished. Start it again." if stuck else row["error"],
                "created_at": row["created_at"], "result": json.loads(row["result_json"])}

    def _job_of(self, tid: str, cid: str, lead_id: str, kind: str, user_id: str) -> Any:
        """The latest this person may see, a running one first. What Google found is only for the one who asked."""
        for row in self._rows("lead_jobs", tid, "created_at DESC, status DESC, id", company_id=cid, lead_id=lead_id, kind=kind):
            job = self._show_job(row)
            if row["created_by"] == user_id or not job["result"].get("private"):
                return job
        return None

    def _start(self, tid: str, cid: str, user: Dict[str, Any], kind: str, question: str, lead_id: str, work: Callable[[str], Dict[str, Any]]) -> Dict[str, Any]:
        job = new_id("ljb")
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            if any(self._show_job(r)["status"] == "running" for r in self._rows("lead_jobs", tid, company_id=cid, lead_id=lead_id, kind=kind)):
                raise ValueError("This is running already. Wait for it to finish.")
            self._insert("lead_jobs", {"id": job, "tenant_id": tid, "company_id": cid, "lead_id": lead_id, "kind": kind, "question": question, "status": "running", "created_by": user["id"], "created_at": utc_now_iso()})
            self._log(tid, user["id"], f"{kind}_started", "lead_jobs", job, {"question": question})

        def run() -> None:
            try:
                result = work(job)
                done = {"status": "done", "result_json": json.dumps(result, ensure_ascii=False)}
                if result.get("private"):  # only the latest is kept, for the person who asked
                    self.db.execute("DELETE FROM lead_jobs WHERE tenant_id = ? AND company_id = ? AND lead_id = ? AND kind = ? AND created_by = ? AND status <> 'running'", (tid, cid, lead_id, kind, user["id"]))
                if kind == "nearby":  # its list is shared by the company and replaces the one before
                    self.db.execute("DELETE FROM lead_jobs WHERE tenant_id = ? AND company_id = ? AND kind = ? AND status <> 'running'", (tid, cid, kind))
            except (ValueError, PermissionError) as exc:
                done = {"status": "failed", "error": str(exc)}
            except Exception:
                logger.exception("A lead job failed")
                done = {"status": "failed", "error": "Something went wrong while reading the answer. Try again."}
            self._update("lead_jobs", tid, job, done)

        background.start(run, name=f"leads-{kind}")
        return {"id": job}

    # ── Finding businesses ────────────────────────────────────────────────
    def find(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        what, where, who_buys = text(data.get("what"), 200), text(data.get("where"), 100), text(data.get("who_buys"), 200)
        if len(what) < 3 or len(where) < 2:
            raise ValueError("Write what you sell, and where you want customers")
        if len(who_buys) < 3:
            raise ValueError("Write what kind of business buys it. Without that, the search mostly finds others who sell the same")
        ai = self._web(tid, user)
        question = f"Which businesses in {where} use {what} in their own work? Look at: {who_buys}."

        def work(job: str) -> Dict[str, Any]:
            result = ai.look_up(tid, ai.actor(user), "find_leads", FIND, question)
            if result.get("private"):  # Google's: shown as it came. A person adds single ones, nothing is collected or compared here
                return {"private": True, "what": what, "findings": result["findings"], "sources": result["sources"], "suggestions": result["suggestions"]}
            found = businesses(result)
            have = {self._same(r["title"]) for r in self._load(tid, cid)} | {self._same(c["name"]) for c in self._rows("sales_customers", tid, company_id=cid)} | {self._same(r["name"]) for r in self._rows("lead_found", tid, company_id=cid)}
            new = []
            for b in found:
                if self._same(b["name"]) not in have:
                    have.add(self._same(b["name"]))
                    new.append(b)
            with self.db.transaction(tid):
                for b in new:
                    self._insert("lead_found", {"id": new_id("lfd"), "tenant_id": tid, "company_id": cid, "job_id": job, "origin": "web", **b, "created_at": utc_now_iso()})
            return {"found": len(new), "known": len(found) - len(new), "left_out": sum(1 for f in result["findings"] if f["kind"] == "finding") - len(found), "gaps": [f["text"] for f in result["findings"] if f["kind"] == "gap"]}

        return self._start(tid, cid, user, "find", question, "", work)

    @staticmethod
    def _same(name: str) -> str:
        from packages.modules.leads.service import same_name
        return same_name(name)

    def _web(self, tid: str, user: Dict[str, Any]) -> Any:
        reason = self.ai_state(tid, user)["web"]
        if reason:
            raise ValueError(reason)
        return self.services["ai"]

    def found(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        rows = self._rows("lead_found", tid, "created_at DESC, id", company_id=cid, origin="web", status="new")
        latest = self._job_of(tid, cid, "", "find", user_id)
        keep = ("id", "name", "city", "what", "reason", "source_url", "source_title", "source_dated", "created_at")
        return {"found": [{**{k: r[k] for k in keep}, "unsure": bool(r["unsure"])} for r in rows], "search": latest, "ideas": self._job_of(tid, cid, "", "ideas", user_id)}

    def copy_found(self, tid: str, cid: str, user_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """One business the person picked from what Google showed them, as they filled in and saved the form. Of Google's result only the names of the sites are kept with it."""
        data = dict(data)
        job = self.job(tid, cid, user_id, text(data.pop("job_id", "")))
        line = data.pop("line", None)
        findings = job["result"].get("findings") or []
        if not job["result"].get("private") or not isinstance(line, int) or not 0 <= line < len(findings) or not findings[line]["sources"]:
            raise ValueError("Choose a business from your last search")
        sites = dict.fromkeys(job["result"]["sources"][i]["site"] for i in findings[line]["sources"])
        return self.create(tid, cid, data, user_id, {"origin": "web", "by_ai": 1, "found_on": job["created_at"][:10], "source_title": ", ".join(sites)[:200]})  # type: ignore[no-any-return]

    def decide(self, tid: str, cid: str, found_id: str, add: bool, actor: str, anyway: bool = False) -> Dict[str, Any]:
        """A business from the web becomes a lead only when a person says so."""
        with self.db.transaction(tid):
            self.db.lock_row("lead_found", tid, found_id)
            row = self._get("lead_found", tid, cid, found_id, "Business")
            if row["status"] != "new":
                raise ValueError("This was decided already")
            lead = {"id": ""}
            if add:
                lead = self.create(tid, cid, {"company_name": row["name"], "city": row["city"], "need": "", "source": "found", "anyway": anyway}, actor,
                                   {"origin": "web", "reason": row["reason"], "source_url": row["source_url"], "source_title": row["source_title"], "source_dated": row["source_dated"], "found_on": row["created_at"][:10], "by_ai": 1})
            self._update("lead_found", tid, found_id, {"status": "added" if add else "dismissed", "lead_id": lead["id"] or None, "decided_at": utc_now_iso()})
            self._log(tid, actor, "found_added" if add else "found_dismissed", "lead_found", found_id)
        return lead

    # ── Without a web search ──────────────────────────────────────────────
    def _products(self, tid: str, cid: str) -> Dict[str, str]:
        return {r["name"]: r["id"] for r in self.db.fetchall("SELECT id, name FROM inv_items WHERE tenant_id = ? AND company_id = ? AND can_be_sold = 1 AND is_active = 1 ORDER BY name LIMIT 100", (tid, cid))}

    def ideas(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """Kinds of businesses that may buy, with words to search a map for. The person looks them up and adds the real ones."""
        ai, where = self._advice(tid, user), text(data.get("where"), 100)
        products = self._products(tid, cid)
        if len(where) < 2 or not products:
            raise ValueError("Write where you want customers" if products else "Add the products you sell first")
        material = json.dumps({"products": list(products), "where": where}, ensure_ascii=False)

        def work(_: str) -> Dict[str, Any]:
            said = ai.ask(tid, ai.actor(user), "lead_ideas", IDEAS, material, schema=IDEAS_SHAPE)
            rows = [{k: re.sub(r"\s+", " ", str(r[k])).strip()[:300] for k in ("kind", "product", "why", "search")} for r in said["kinds"][:8]]
            for r, s in zip(rows, said["kinds"]):
                r["nearby"] = [k for k, (label, _) in KINDS.items() if label in (s.get("nearby") or [])][:3]
            return {"where": where, "kinds": [{**r, "item_id": products[r["product"]]} for r in rows if r["product"] in products and r["search"]]}

        return self._start(tid, cid, user, "ideas", where, "", work)

    def read(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        """Turn a pasted email, chat or web page into a filled-in form. Phone and email are picked out here and not sent to the AI."""
        ai, words = self._advice(tid, user), text(data.get("text"), 8000)
        if len(words) < 15:
            raise ValueError("Paste the enquiry, or what their website says")
        phone, email = PHONE.search(words), EMAIL.search(words)
        products = self._products(tid, cid)
        material = json.dumps({"today": dt.date.today().isoformat(), "products": list(products), "text": without_personal(words)}, ensure_ascii=False)

        def work(_: str) -> Dict[str, Any]:
            said = {k: re.sub(r"\s+", " ", str(v)).strip() for k, v in ai.ask(tid, ai.actor(user), "read_lead", READ, material, schema=READ_SHAPE).items()}
            out = {"company_name": said["business"][:200], "name": said["contact"][:200], "city": said["town"][:100], "website": said["website"][:300], "product_name": said["their_words"][:200], "need": said["need"][:1000],
                   "item_id": products.get(said["product"], ""), "phone": re.sub(r"\D", "", phone[1]) if phone else "", "email": email[0] if email else ""}
            out["qty"] = one_quantity(said["quantity"])
            out["state_code"] = next((c for c, n in GST_STATES.items() if n.lower() == said["state"].lower()), "")
            try:
                out["needed_by"] = dt.date.fromisoformat(said["needed_by"]).isoformat()
            except ValueError:
                out["needed_by"] = ""
            return out

        return self._start(tid, cid, user, "read", "", "", work)

    def job(self, tid: str, cid: str, user_id: str, job_id: str) -> Dict[str, Any]:
        row = self._get("lead_jobs", tid, cid, job_id, "Job")
        if row["created_by"] != user_id:
            raise KeyError("Job not found")
        return self._show_job(row)

    def _advice(self, tid: str, user: Dict[str, Any]) -> Any:
        reason = self.ai_state(tid, user)["advice"]
        if reason:
            raise ValueError(reason)
        return self.services["ai"]

    # ── One lead ──────────────────────────────────────────────────────────
    def research(self, tid: str, cid: str, user: Dict[str, Any], lead_id: str) -> Dict[str, Any]:
        """Only the name of the business, its town and its website are sent."""
        lead, _ = self._one(tid, cid, lead_id)
        if not lead["company_name"]:
            raise ValueError("Add the name of the business first. People are not looked up")
        ai = self._web(tid, user)
        question = ", ".join(p for p in (lead["company_name"], lead["city"], lead["website"]) if p)

        def work(_: str) -> Dict[str, Any]:
            result = ai.look_up(tid, ai.actor(user), "research_lead", READ_UP, question)
            return {"findings": result["findings"], "sources": result["sources"], "cut_short": bool(result.get("cut_short")), "private": bool(result.get("private")), "suggestions": result.get("suggestions") or []}

        return self._start(tid, cid, user, "research", question, lead_id, work)

    def advise(self, tid: str, cid: str, user: Dict[str, Any], lead_id: str) -> Dict[str, Any]:
        ai = self._advice(tid, user)
        lead, _ = self._one(tid, cid, lead_id)
        if lead["no_contact"]:
            raise ValueError("They asked you not to contact them")
        known = self._job_of(tid, cid, lead_id, "research", user["id"])
        findings = [f["text"] for f in known["result"].get("findings", []) if f["kind"] == "finding"] if known and known["status"] == "done" and not known["result"].get("private") else []
        material = {
            "company": self._company(tid, cid), "salesperson": SENDER,  # type: ignore[attr-defined]
            "products": list(self._products(tid, cid)),
            "lead": {"business": lead["company_name"] or "not given", "town": lead["city"], "came_from": lead["source"], "already_a_customer": bool(lead["customer_id"]), "needs": without_personal(lead["need"]), "product": lead["item_name"] or lead["product_name"], "quantity": lead["qty"] if float(lead["qty"] or 0) > 0 else "", "needed_by": lead["needed_by"], "why_it_is_a_lead": lead["reason"]},
            "public_findings": findings,
        }

        def work(_: str) -> Dict[str, Any]:
            said = ai.ask(tid, ai.actor(user), "lead_advice", ADVICE, json.dumps(material, ensure_ascii=False), schema=ADVICE_SHAPE)
            name = str(user.get("full_name") or "")
            line = lambda v: re.sub(r"\s+", " ", re.sub(r"\[NAME\]", lambda _: name, str(v), flags=re.IGNORECASE)).strip()[:600]  # noqa: E731
            out = {"why": [line(v) for v in said["why"][:3]], "offer": line(said["offer"]), "questions": [line(v) for v in said["questions"][:5]],
                   "objections": [{"they_say": line(o["they_say"]), "you_say": line(o["you_say"])} for o in said["objections"][:4]], "message_en": line(said["message_en"]), "message_hi": line(said["message_hi"]), "with_research": bool(findings)}
            return {**out, "unknown": unknown_figures(json.dumps(out, ensure_ascii=False), material)}

        return self._start(tid, cid, user, "advice", lead["title"], lead_id, work)


__all__ = ["WebMixin", "businesses"]
