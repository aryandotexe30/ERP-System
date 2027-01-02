from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from packages.core.utils import new_id, utc_now_iso
from packages.modules.po_automation.messages import TEAMS, compose, handed_over, supplier_message, taken_back
from packages.modules.po_automation.orders import OrdersMixin, rupees
from packages.modules.po_automation.planner import buy_groups

ADDRESS = re.compile(r"[^@\s<>,;\"']+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
IN_INBOX = 1900  # a notice holds 2,000 characters
RIGHTS = {"supplier": "procurement.write"}  # to send, apart from sales.write


class TeamsMixin(OrdersMixin):
    """Who is told what once an order is approved.

    Staff get theirs at once, in the Inbox and by email. What goes to a supplier or the customer is prepared and waits for a
    person to press Send, unless an administrator chose otherwise.
    """

    # ── Who is in which team ──────────────────────────────────────────────
    def _mail(self, tid: str, cid: str) -> Dict[str, Any]:
        dms = self.services.get("dms")
        return dms.mail_account(tid, cid) if dms else {"connected": False, "account": None}

    def _team_rows(self, tid: str, cid: str) -> Dict[str, Dict[str, Any]]:
        saved = {r["team"]: r for r in self._rows("poa_teams", tid, company_id=cid)}
        return {t: {"is_on": bool(int(saved[t]["is_on"])), "by_itself": bool(int(saved[t]["by_itself"])), "user_ids": json.loads(saved[t]["user_ids_json"]), "emails": json.loads(saved[t]["emails_json"])} if t in saved
                else {"is_on": True, "by_itself": not TEAMS[t].outside, "user_ids": [], "emails": []} for t in TEAMS}

    def _members(self, team: str, chosen: Sequence[str], users: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], str]:
        """The people of a team, and how they were found."""
        picked = [u for u in users if u["id"] in chosen]
        if picked:
            return picked, "chosen"
        about = TEAMS[team]
        in_it = [u for u in users if str(u.get("department") or "").strip().lower() in about.departments]
        if in_it:
            return in_it, "department"
        for right in about.permissions:
            held = [u for u in users if "*" not in u["permissions"] and self.auth.scopes_allow(u["permissions"], right)]
            if held:
                return held, "role"
        return [u for u in users if "*" in u["permissions"]], "admin"

    def _active_users(self, tid: str) -> List[Dict[str, Any]]:
        return [u for u in self.auth.list_users(tid) if u["is_active"]]

    def teams(self, tid: str, cid: str) -> Dict[str, Any]:
        users, rows, mail = self._active_users(tid), self._team_rows(tid, cid), self._mail(tid, cid)
        out = []
        for team, about in TEAMS.items():
            members, how = ([], "") if about.outside or team == "worker" else self._members(team, rows[team]["user_ids"], users)
            out.append({"id": team, "label": about.label, "about": about.about, "outside": about.outside, **rows[team], "members": [{"id": u["id"], "name": u["full_name"]} for u in members], "how": how})
        return {"teams": out, "users": [{"id": u["id"], "name": u["full_name"], "department": u.get("department") or ""} for u in users], "mail": self._mail_state(mail)}

    @staticmethod
    def _mail_state(mail: Dict[str, Any]) -> Dict[str, Any]:
        account = mail["account"] or {}
        return {"connected": mail["connected"], "address": account.get("address", ""), "reads": bool(account.get("read_on")), "checked_at": account.get("checked_at", ""), "problem": account.get("read_error", "")}

    def save_team(self, tid: str, cid: str, team: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        if team not in TEAMS:
            raise KeyError("Team not found")
        about, users = TEAMS[team], {u["id"] for u in self._active_users(tid)}
        picked, emails = data.get("user_ids") or [], _addresses(data.get("emails"))
        if not isinstance(picked, list) or any(p not in users for p in picked):
            raise ValueError("Choose people who can sign in")
        if about.outside or team == "worker":
            picked, emails = [], []  # found on the order itself
        values = {"is_on": bool(data.get("is_on")), "by_itself": bool(data.get("by_itself")) if about.outside else True, "user_ids_json": list(dict.fromkeys(picked)), "emails_json": emails}
        with self.db.transaction(tid):
            self.db.execute("DELETE FROM poa_teams WHERE tenant_id = ? AND company_id = ? AND team = ?", (tid, cid, team))
            self._insert("poa_teams", {"id": new_id("pat"), "tenant_id": tid, "company_id": cid, "team": team, **values, "updated_by": actor, "updated_at": utc_now_iso()})
            self._log(tid, actor, "team_changed", "poa_team", team, {"is_on": values["is_on"], "by_itself": values["by_itself"], "people": len(picked), "addresses": len(emails)})
        return self.teams(tid, cid)

    # ── Writing the messages ──────────────────────────────────────────────
    def _drafts(self, tid: str, cid: str, order: Dict[str, Any], plan: Dict[str, Any], value: Any, numbers: Optional[Dict[str, List[str]]] = None, held: Sequence[str] = ()) -> List[Dict[str, Any]]:
        lines = [{"qty": ln["qty"], "uom": item["uom"], "name": item["name"]} for ln in plan["lines"] for item in [self._item(tid, cid, ln["item_id"])]]
        about = {"po_number": order["po_number"], "po_date": order["po_date"], "customer": self._customer(tid, cid, order["customer_id"])["name"], "value": value, "lines": lines}
        return self._addressed(tid, cid, compose(about, plan, self._company_name(tid, cid), numbers or {}, rupees, held), order["customer_id"])

    def _company_name(self, tid: str, cid: str) -> str:
        return str((self.services["tenancy"].get_company(tid, cid) or {}).get("name") or "")

    def _addressed(self, tid: str, cid: str, drafts: List[Dict[str, Any]], customer_id: str = "") -> List[Dict[str, Any]]:
        """Each message with the people it is for. Teams that are switched off are left out."""
        rows, users = self._team_rows(tid, cid), self._active_users(tid)
        out = []
        for d in drafts:
            team = d["team"]
            if not rows[team]["is_on"]:
                continue
            to: Dict[str, Any] = {"users": [], "emails": [], "phone": "", "how": ""}
            if team == "worker":
                person = self.services["hrms"].get_employee(tid, cid, d["employee_id"])
                to.update(users=[u for u in users if u["id"] == person.get("user_id")], phone=person.get("work_phone", ""), emails=[person["work_email"]] if person.get("work_email") else [])
            elif TEAMS[team].outside:
                party = next(iter(self._rows("proc_vendors", tid, id=d["vendor_id"])), {}) if team == "supplier" else self._customer(tid, cid, customer_id)
                to.update(emails=[party["email"]] if party.get("email") else [], phone=party.get("phone") or "")
            else:
                to["users"], to["how"] = self._members(team, rows[team]["user_ids"], users)
                to["emails"] = list(rows[team]["emails"])
            if not TEAMS[team].outside:
                known = {e.lower() for e in to["emails"]}
                to["emails"] += [u["email"] for u in to["users"] if u["email"].lower() not in known and (team != "worker" or not known)]
            names = d.get("to") or ", ".join(u["full_name"] for u in to["users"])
            out.append({"team": team, "label": TEAMS[team].label, "outside": TEAMS[team].outside, "to_name": names, "subject": d["subject"], "body": d["body"], "po_no": d.get("po_no", ""), "held": d.get("held", False), "user_ids": [u["id"] for u in to["users"]],
                        "emails": to["emails"], "phone": to["phone"], "how": to["how"], "by_itself": rows[team]["by_itself"]})
        return out

    def _send_out(self, tid: str, cid: str, order_id: str, drafts: List[Dict[str, Any]], actor: str, batch: str = "plan") -> None:
        """Save the messages and give the staff theirs. Runs in the caller's transaction, so nobody hears of an order that was not set up."""
        seq = len(self._rows("poa_messages", tid, order_id=order_id))
        connected = self._mail(tid, cid)["connected"]
        for n, d in enumerate(drafts, seq + 1):
            row = {"id": new_id("pam"), "tenant_id": tid, "company_id": cid, "order_id": order_id, "seq": n, "batch": batch, "team": d["team"], "to_name": d["to_name"], "subject": d["subject"], "body": d["body"], "user_ids_json": d["user_ids"],
                   "emails_json": d["emails"], "phone": d["phone"], "po_no": d["po_no"], "state": "held" if d["held"] else "ready", "outbox_json": [], "told": 0, "decided_by": "", "decided_at": "", "created_at": utc_now_iso()}
            if not d["outside"]:
                # Whoever approved it has just read it, unless they were picked for the team by name.
                row["told"] = self._tell_staff(tid, cid, order_id, row["id"], d, [u for u in d["user_ids"] if u != actor or d["how"] == "chosen" or d["team"] == "worker"])
            self._insert("poa_messages", row)
            if connected and d["by_itself"] and row["state"] == "ready":
                self._post(tid, cid, {**row, "emails_json": json.dumps(d["emails"])}, actor)

    def _tell_staff(self, tid: str, cid: str, order_id: str, message_id: str, d: Dict[str, Any], user_ids: List[str]) -> int:
        dms = self.services.get("dms")
        if not dms:
            return 0
        body = d["body"] if len(d["body"]) <= IN_INBOX else d["body"][:IN_INBOX].rsplit("\n", 1)[0] + "\nThe rest is on the order."
        told = 0
        for uid in user_ids:
            link = f"#/module/po_automation/incoming?id={order_id}" if self.auth.has_permission(tid, uid, "sales.read") else ""
            told += dms.notify(tid, cid, "team_message", d["subject"], body, link, user_ids=[uid], ref_id=message_id)
        return told

    def _post(self, tid: str, cid: str, row: Dict[str, Any], actor: str) -> int:
        """Put a message in the outgoing mail. It leaves within a minute, once everything around it is saved."""
        ids = [i for i in (self.services["dms"].send_email(tid, cid, e, row["subject"], row["body"], "team_message") for e in json.loads(row["emails_json"])) if i]
        if ids:
            self._update("poa_messages", tid, row["id"], {"state": "out", "outbox_json": ids, "decided_by": actor, "decided_at": utc_now_iso()})
        return len(ids)

    # ── What became of them ───────────────────────────────────────────────
    def messages(self, tid: str, cid: str, order_id: str) -> List[Dict[str, Any]]:
        rows = self._rows("poa_messages", tid, "seq", order_id=order_id)
        posted = {r["id"]: r for r in self.db.fetchall("SELECT o.id, o.status, o.recipient, o.last_error, o.sent_at FROM dms_outbox o WHERE o.tenant_id = ? AND o.company_id = ? AND o.event = 'team_message'", (tid, cid))} if any(r["state"] == "out" for r in rows) else {}
        out = []
        for r in rows:
            mails = [posted[i] for i in json.loads(r["outbox_json"]) if i in posted]
            state = r["state"]
            if state in ("held", "ready") and r["batch"] != "undo" and self._dropped(tid, r["po_no"], cid):
                state = "withdrawn"
            if state == "out":
                found = {m["status"] for m in mails}
                state = "failed" if "failed" in found else "going" if "waiting" in found else "sent"
            out.append({**{k: r[k] for k in ("id", "batch", "team", "to_name", "subject", "body", "phone", "po_no", "created_at")}, "label": TEAMS[r["team"]].label, "outside": TEAMS[r["team"]].outside, "emails": json.loads(r["emails_json"]), "told": int(r["told"]),
                        "state": state, "problem": next((m["last_error"] for m in mails if m["status"] == "failed"), ""), "sent_at": max((m["sent_at"] or "" for m in mails), default="") or (r["decided_at"] if state == "by_hand" else "")})
        return out

    def _dropped(self, tid: str, po_no: str, cid: str) -> bool:
        return bool(po_no) and any(p["status"] in ("cancelled", "rejected") for p in self._rows("proc_purchase_orders", tid, company_id=cid, po_no=po_no))

    def _message(self, tid: str, cid: str, order_id: str, message_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        row = next(iter(self._rows("poa_messages", tid, id=message_id, company_id=cid, order_id=order_id)), None)
        if not row:
            raise KeyError("Message not found")
        right = RIGHTS.get(row["team"])
        if right and not self.auth.has_permission(tid, user["id"], right):
            raise PermissionError("Your role can't send orders to suppliers")
        if row["state"] == "held":
            raise ValueError(f"{row['po_no']} is not approved yet, so the supplier can't be told")
        if row["batch"] != "undo" and self._dropped(tid, row["po_no"], cid):
            raise ValueError(f"{row['po_no']} was cancelled, so there is nothing to tell the supplier")
        return row

    def send_message(self, tid: str, cid: str, order_id: str, message_id: str, data: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, Any]:
        """A person sends one message, with any changes they made to it."""
        with self.db.transaction(tid):
            self.db.lock_row("poa_messages", tid, message_id)
            row = self._message(tid, cid, order_id, message_id, user)
            now = next(m for m in self.messages(tid, cid, order_id) if m["id"] == message_id)
            if now["state"] not in ("ready", "failed"):
                raise ValueError("This message has already gone out" if now["state"] != "withdrawn" else "This message was withdrawn")
            if not self._mail(tid, cid)["connected"]:
                raise ValueError("No email account is connected yet. An administrator can connect one under Inbox, Email account")
            changes: Dict[str, Any] = {}
            if "emails" in data:
                changes["emails_json"] = _addresses(data["emails"])
            for field, most in (("subject", 300), ("body", 20000)):
                if field in data:
                    changes[field] = str(data[field] or "").strip()[:most]
                    if not changes[field]:
                        raise ValueError("Write a subject and a message")
            if changes:
                self._update("poa_messages", tid, message_id, changes)
                row = self._message(tid, cid, order_id, message_id, user)
            if now["state"] == "failed" and "emails" not in data:  # only to those it did not reach
                missed = self.db.fetchall("SELECT recipient FROM dms_outbox WHERE tenant_id = ? AND status = 'failed' AND id IN (" + ", ".join("?" for _ in json.loads(row["outbox_json"])) + ")", [tid, *json.loads(row["outbox_json"])])
                row = {**row, "emails_json": json.dumps([m["recipient"] for m in missed])}
            if not self._post(tid, cid, row, user["id"]):
                raise ValueError("Enter a real email address to send this to")
            self._event(tid, order_id, user["id"], f"Sent \"{row['subject']}\" to {row['to_name'] or TEAMS[row['team']].label}")
        return self.get_order(tid, cid, order_id)

    def sent_by_hand(self, tid: str, cid: str, order_id: str, message_id: str, user: Dict[str, Any]) -> Dict[str, Any]:
        """Someone told them another way, such as by phone or WhatsApp."""
        with self.db.transaction(tid):
            row = self._message(tid, cid, order_id, message_id, user)
            if row["state"] != "ready":
                raise ValueError("This message has already been dealt with")
            self._update("poa_messages", tid, message_id, {"state": "by_hand", "decided_by": user["id"], "decided_at": utc_now_iso()})
            self._event(tid, order_id, user["id"], f"Told {row['to_name'] or TEAMS[row['team']].label} another way")
        return self.get_order(tid, cid, order_id)

    # ── When something changes ────────────────────────────────────────────
    def on_po_approved(self, envelope: Dict[str, Any]) -> None:
        """A supplier's message was waiting for this purchase order to be approved."""
        tid, po = envelope["tenant_id"], envelope["payload"]
        for row in self._rows("poa_messages", tid, state="held", po_no=po["po_no"], company_id=po["company_id"]):
            self._update("poa_messages", tid, row["id"], {"state": "ready"})
            if self._team_rows(tid, po["company_id"])["supplier"]["by_itself"] and self._mail(tid, po["company_id"])["connected"]:
                self._post(tid, po["company_id"], row, "")

    def _tell_supplier(self, tid: str, cid: str, order_id: str, po: Dict[str, Any], needs: List[Dict[str, Any]], actor: str) -> None:
        """For a purchase order made later on, once somebody found a supplier."""
        group = {"vendor_id": po["vendor_id"], "vendor": po["vendor_name"], "arrives": po["expected_date"], "needs": needs}
        draft = supplier_message(group, self._company_name(tid, cid), po["po_no"], po["status"] == "pending_approval", rupees)
        self._send_out(tid, cid, order_id, self._addressed(tid, cid, [draft]), actor, "supplier")

    def _tell_handed_over(self, tid: str, cid: str, order: Dict[str, Any], old: str, new: str, card_id: str, actor: str) -> None:
        staff = self._staff(tid, cid)
        mine = [w for w in self.who_works(tid, cid, order["id"]) if w["job_card_id"] == card_id and w["employee_id"] == new]
        if mine and new in staff:
            names = {e: staff[e]["full_name"] if e in staff else "Someone else" for e in (old, new)}
            self._send_out(tid, cid, order["id"], self._addressed(tid, cid, [m for m in handed_over(mine[0], old, new, names) if m["employee_id"] in staff]), actor, "hand_over")

    def _take_back(self, tid: str, cid: str, order: Dict[str, Any], actor: str) -> None:
        """An order is undone. What has not left is withdrawn, and everyone who was told hears that it is off."""
        again = []
        for m in self.messages(tid, cid, order["id"]):
            if m["batch"] == "undo" or m["state"] == "withdrawn":
                continue
            row = next(iter(self._rows("poa_messages", tid, id=m["id"])))
            ids = json.loads(row["outbox_json"])
            gone = m["state"] == "by_hand"
            for mail_id in ids:
                stopped = self.db.execute("UPDATE dms_outbox SET status = 'withdrawn' WHERE tenant_id = ? AND id = ? AND status IN ('waiting', 'failed') AND attempts = 0", (tid, mail_id)).rowcount
                gone = gone or not stopped
            if gone or int(row["told"]):
                subject, body = taken_back(m["subject"], order["po_number"], m["outside"], m["to_name"], self._company_name(tid, cid))
                again.append({"team": m["team"], "outside": m["outside"], "to_name": m["to_name"], "subject": subject, "body": body, "po_no": m["po_no"], "held": False, "user_ids": json.loads(row["user_ids_json"]), "emails": m["emails"] if gone else [], "phone": m["phone"],
                              "how": "chosen", "by_itself": not m["outside"]})
            if not gone:
                self._update("poa_messages", tid, m["id"], {"state": "withdrawn"})
        # One notice for each person is enough, however many parts of the order they had.
        seen: Set[str] = set()
        keep = []
        for a in again:
            if not a["outside"]:
                fresh = [u for u in a["user_ids"] if u not in seen and u != actor]
                mails = [e for e in a["emails"] if e not in seen]
                if not fresh and not mails:
                    continue
                seen.update([*fresh, *mails])
                a = {**a, "user_ids": fresh, "emails": mails}
            keep.append(a)
        self._send_out(tid, cid, order["id"], keep, actor, "undo")


def _addresses(value: Any) -> List[str]:
    parts = value if isinstance(value, list) else re.split(r"[,;\s]+", str(value or ""))
    found = list(dict.fromkeys(str(p).strip() for p in parts if str(p).strip()))
    bad = next((f for f in found if not ADDRESS.fullmatch(f)), None)
    if bad:
        raise ValueError(f"{bad[:80]} is not an email address")
    if len(found) > 20:
        raise ValueError("Enter at most 20 addresses")
    return found
