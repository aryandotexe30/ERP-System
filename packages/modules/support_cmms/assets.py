from __future__ import annotations

from typing import Any, Dict, List, Optional

from packages.modules.support_cmms.common import ServiceBase, choice, iso_date, lines, new_id, number, present, required, text, to_decimal, whole, worktime

OPEN_JOBS = ("open", "assigned", "travelling", "working", "on_hold")
OPEN_TICKETS = ("open", "in_progress", "waiting")
MAX_UNITS = 200


class AssetsMixin(ServiceBase):
    """Equipment at customers' sites and the company's own machines, with warranty and readings."""

    # ── Equipment ──────────────────────────────────────────────────────────
    def list_assets(self, tid: str, cid: str, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        rows = self._rows("cmms_assets", tid, "asset_no DESC", company_id=cid, **({"kind": kind} if kind else {}))
        covers = self._contracts_by_asset(tid, cid)
        busy = {j["asset_id"] for s in OPEN_JOBS for j in self._rows("cmms_jobs", tid, company_id=cid, status=s)}
        return [{**r, "cover": self._cover(r, covers.get(r["id"])), "open_job": r["id"] in busy} for r in rows]

    def get_asset(self, tid: str, cid: str, asset_id: str) -> Dict[str, Any]:
        row = self._get("cmms_assets", tid, asset_id, "Equipment", cid)
        jobs = [present(j) for j in self._rows("cmms_jobs", tid, "created_at DESC, job_no DESC", asset_id=row["id"])]
        item = self.inventory.get_item(tid, row["item_id"]) if row["item_id"] else None
        contracts = [present(self._get("cmms_contracts", tid, link["contract_id"], "Contract")) for link in self._rows("cmms_contract_assets", tid, asset_id=row["id"])]
        done = [j for j in jobs if j["status"] in ("completed", "closed")]
        return {
            **row, "sku": item["sku"] if item else "", "item_name": item["name"] if item else "",
            "cover": self._cover(row, self._contracts_by_asset(tid, cid).get(row["id"])),
            "contracts": [{**c, "state": self._contract_state(c)} for c in contracts],
            "jobs": [{**j, "assigned_name": self._user_name(tid, j["assigned_to"])} for j in jobs],
            "tickets": self._rows("cmms_tickets", tid, "created_at DESC", asset_id=row["id"]),
            "plans": [present(p) for p in self._rows("cmms_plans", tid, "next_due_on", asset_id=row["id"])],
            "points": [self._point_view(tid, p) for p in self._rows("cmms_points", tid, "name", asset_id=row["id"])],
            "totals": {
                "breakdowns": sum(1 for j in done if j["kind"] == "breakdown"), "downtime_minutes": sum(j["downtime_minutes"] for j in jobs),
                "parts_cost": sum(j["parts_cost"] for j in jobs), "labour_cost": sum(j["labour_cost"] for j in jobs),
            },
        }

    def _asset_values(self, tid: str, cid: str, data: Dict[str, Any], old: Dict[str, Any]) -> Dict[str, Any]:
        """The editable columns, from the form where it has them and from the stored row where it does not."""
        take = lambda key: text(data[key]) if key in data else text(old.get(key))  # noqa: E731
        kind = choice(take("kind") or "customer", "Kind", ("customer", "plant"))
        values: Dict[str, Any] = {"kind": kind, **{k: take(k) for k in ("name", "serial_no", "contact_name", "contact_phone", "site_address", "notes")}}
        values["item_id"] = self._item(tid, cid, take("item_id"))["id"] if take("item_id") else None
        values["is_critical"] = bool(data.get("is_critical", old.get("is_critical")))
        for key, label in (("installed_on", "Installed on"), ("warranty_start", "Warranty from"), ("warranty_end", "Warranty until")):
            values[key] = iso_date(take(key), label) if take(key) else None
        values["customer_id"], values["customer_name"], values["mfg_machine_id"] = None, "", None
        if kind == "customer":
            if take("customer_id"):
                customer = self._customer(tid, cid, take("customer_id"))
                values.update(customer_id=customer["id"], customer_name=customer["name"], contact_phone=values["contact_phone"] or customer["phone"])
            elif take("customer_name"):
                values["customer_name"] = take("customer_name")
            else:
                raise ValueError("Choose the customer who has this equipment, or type a name")
            start = values["warranty_start"] or values["installed_on"]
            if start and not values["warranty_end"] and values["item_id"]:
                months = self._warranty_months(tid, cid, values["item_id"])
                if months:
                    values.update(warranty_start=start, warranty_end=worktime.add_days(worktime.add_months(start, months), -1))
        else:
            values["mfg_machine_id"] = take("mfg_machine_id") or None
        if values["warranty_start"] and values["warranty_end"] and values["warranty_end"] < values["warranty_start"]:
            raise ValueError("The warranty ends before it starts")
        if not values["name"]:
            values["name"] = self._item(tid, cid, values["item_id"])["name"] if values["item_id"] else ""
        if not values["name"]:
            raise ValueError("Give the equipment a name")
        return values

    def _refuse_same_serial(self, tid: str, cid: str, serial: str, item_id: Optional[str], own_id: str = "") -> None:
        if serial and any(a["id"] != own_id and a["item_id"] == item_id for a in self._rows("cmms_assets", tid, company_id=cid, serial_no=serial)):
            raise ValueError(f"Serial number {serial} is already registered")

    def create_assets(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Register one unit, or one unit for each serial number given in `serial_nos`."""
        serials = lines(text(data.get("serial_nos")).replace(",", "\n")) or [text(data.get("serial_no"))]
        if len(serials) > MAX_UNITS:
            raise ValueError(f"Add at most {MAX_UNITS} units at a time")
        with self.db.transaction(tid):
            values = self._asset_values(tid, cid, data, {})
            ids = [self._add_asset(tid, cid, {**values, "serial_no": serial}, actor) for serial in serials]
        return {**self.get_asset(tid, cid, ids[0]), "added": len(ids)}

    def _add_asset(self, tid: str, cid: str, values: Dict[str, Any], actor: str, source: str = "") -> str:
        self._refuse_same_serial(tid, cid, values["serial_no"], values["item_id"])
        asset_id = new_id("eqp")
        number_ = self.numbering.next_number(tid, cid, "EQP")
        self._insert("cmms_assets", {"id": asset_id, "tenant_id": tid, "company_id": cid, "asset_no": number_, **values, "source_ref": source, "created_at": self.now()})
        self._log(tid, actor, "equipment_added", "cmms_asset", asset_id, {"asset_no": number_, "name": values["name"], "serial_no": values["serial_no"]})
        return asset_id

    def update_asset(self, tid: str, cid: str, asset_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            row = self._get("cmms_assets", tid, asset_id, "Equipment", cid, lock=True)
            values = self._asset_values(tid, cid, {**data, "kind": row["kind"]}, row)
            self._refuse_same_serial(tid, cid, values["serial_no"], values["item_id"], row["id"])
            self._update("cmms_assets", tid, asset_id, values)
            self._log(tid, actor, "equipment_changed", "cmms_asset", asset_id, {k: v for k, v in values.items() if v != row[k]})
        return self.get_asset(tid, cid, asset_id)

    def retire_asset(self, tid: str, cid: str, asset_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        with self.db.transaction(tid):
            self._get("cmms_assets", tid, asset_id, "Equipment", cid, lock=True)
            if any(j["status"] in OPEN_JOBS for j in self._rows("cmms_jobs", tid, asset_id=asset_id)):
                raise ValueError("Finish or cancel its open jobs first")
            self._update("cmms_assets", tid, asset_id, {"status": "retired"})
            for plan in self._rows("cmms_plans", tid, asset_id=asset_id):
                self._update("cmms_plans", tid, plan["id"], {"status": "ended"})
            self._log(tid, actor, "equipment_retired", "cmms_asset", asset_id, {"reason": text(data.get("reason"))})
        return self.get_asset(tid, cid, asset_id)

    # ── The company's own machines, when Manufacturing is installed ─────────
    def _machines(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        manufacturing = self.services.get("manufacturing")
        return [m for m in manufacturing.kiosk_options(tid, cid)["machines"] if m["status"] != "retired"] if manufacturing else []

    def import_machines(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Add every machine of the shop floor that is not on the equipment list yet."""
        with self.db.transaction(tid):
            known = {a["mfg_machine_id"] for a in self._rows("cmms_assets", tid, company_id=cid)}
            new = [m for m in self._machines(tid, cid) if m["id"] not in known]
            for m in new:
                values = self._asset_values(tid, cid, {"kind": "plant", "name": m["name"], "mfg_machine_id": m["id"], "notes": f"Shop floor code {m['code']}"}, {})
                self._add_asset(tid, cid, values, actor)
        return {"added": len(new)}

    # ── Warranty ───────────────────────────────────────────────────────────
    def list_warranty_terms(self, tid: str, cid: str) -> List[Dict[str, Any]]:
        rows = self._rows("cmms_warranty_terms", tid, company_id=cid)
        items = {r["item_id"]: self.inventory.get_item(tid, r["item_id"]) or {} for r in rows}
        return sorted(({**r, "sku": items[r["item_id"]].get("sku", ""), "item_name": items[r["item_id"]].get("name", "")} for r in rows), key=lambda r: r["sku"])

    def set_warranty_term(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, item_id="Item", months="Months")
        months = whole(data["months"], "Months", 0, 240)
        with self.db.transaction(tid):
            item = self._item(tid, cid, data["item_id"])
            self.db.lock_row("inv_items", tid, item["id"])
            old = self._rows("cmms_warranty_terms", tid, company_id=cid, item_id=item["id"])
            if old and months:
                self._update("cmms_warranty_terms", tid, old[0]["id"], {"months": months})
            elif old:
                self.db.execute("DELETE FROM cmms_warranty_terms WHERE tenant_id = ? AND id = ?", (tid, old[0]["id"]))
            elif months:
                self._insert("cmms_warranty_terms", {"id": new_id("cwt"), "tenant_id": tid, "company_id": cid, "item_id": item["id"], "months": months})
            self._log(tid, actor, "warranty_term_set", "inv_item", item["id"], {"months": months})
        return {"terms": self.list_warranty_terms(tid, cid)}

    def _warranty_months(self, tid: str, cid: str, item_id: str) -> int:
        rows = self._rows("cmms_warranty_terms", tid, company_id=cid, item_id=item_id)
        return int(rows[0]["months"]) if rows else 0

    def on_delivered(self, event: Dict[str, Any]) -> None:
        """Put delivered units of items with a warranty on the customer's equipment list. Serials are filled in later."""
        tid, delivery, invoice = event["tenant_id"], event["payload"]["delivery"], event["payload"]["invoice"]
        cid = delivery["company_id"]
        with self.db.transaction(tid):
            if self._rows("cmms_assets", tid, source_ref=delivery["id"]):
                return
            for line in invoice.get("lines") or self.finance.get_ar_invoice(tid, invoice["id"])["lines"]:
                units = to_decimal(line["qty"])
                if not line["item_id"] or not self._warranty_months(tid, cid, line["item_id"]) or units != int(units) or units > MAX_UNITS:
                    continue
                values = self._asset_values(tid, cid, {"kind": "customer", "item_id": line["item_id"], "customer_id": invoice["customer_id"], "installed_on": delivery["dispatch_date"]}, {})
                for _ in range(int(units)):
                    self._add_asset(tid, cid, values, "system", delivery["id"])

    def lookup(self, tid: str, cid: str, query: str) -> Dict[str, Any]:
        """Find equipment by serial, equipment number, name, customer or phone, and say whether it is covered today."""
        wanted = text(query).lower()
        if len(wanted) < 2:
            raise ValueError("Type at least 2 characters")
        hits = [a for a in self.list_assets(tid, cid) if any(wanted in str(a[k]).lower() for k in ("serial_no", "asset_no", "name", "customer_name", "contact_phone"))]
        hits.sort(key=lambda a: a["serial_no"].lower() != wanted)
        return {"assets": hits[:50], "found": len(hits)}

    def _cover(self, asset: Dict[str, Any], contract: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """Who pays if it fails today. Warranty comes before a contract."""
        if asset["kind"] == "plant":
            return {"kind": "internal", "until": None, "contract_id": None, "contract_no": ""}
        if asset["warranty_end"] and (asset["warranty_start"] or "") <= self.today() <= asset["warranty_end"]:
            return {"kind": "warranty", "until": asset["warranty_end"], "contract_id": None, "contract_no": ""}
        if contract:
            return {"kind": contract["coverage"], "until": contract["end_on"], "contract_id": contract["id"], "contract_no": contract["contract_no"]}
        return {"kind": "none", "until": None, "contract_id": None, "contract_no": ""}

    # ── Meters and condition readings ──────────────────────────────────────
    def create_point(self, tid: str, cid: str, asset_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        required(data, name="What is measured")
        kind = choice(data.get("kind"), "Kind", ("meter", "condition"))
        low, high = (number(data[k], label, None) if text(data.get(k)) else None for k, label in (("min_value", "Lowest allowed"), ("max_value", "Highest allowed")))
        if kind == "condition" and low is None and high is None:
            raise ValueError("Set the lowest or the highest value allowed")
        if low is not None and high is not None and low >= high:
            raise ValueError("The highest value must be above the lowest")
        with self.db.transaction(tid):
            self._get("cmms_assets", tid, asset_id, "Equipment", cid)
            point_id = new_id("cpt")
            self._insert("cmms_points", {
                "id": point_id, "tenant_id": tid, "company_id": cid, "asset_id": asset_id, "name": text(data["name"]), "unit": text(data.get("unit")), "kind": kind,
                "min_value": low if kind == "condition" else None, "max_value": high if kind == "condition" else None,
                "horizon_days": whole(data.get("horizon_days") or 14, "Days of warning", 1, 180), "created_at": self.now(),
            })
            self._log(tid, actor, "reading_point_added", "cmms_asset", asset_id, {"name": text(data["name"])})
        return self.get_asset(tid, cid, asset_id)

    def add_reading(self, tid: str, cid: str, point_id: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """Save a reading and act on it: a bad value or a bad trend opens a job, and hours run can make a service due."""
        with self.db.transaction(tid):
            point = self._get("cmms_points", tid, point_id, "Reading", cid, lock=True)
            self._save_reading(tid, point, data, actor)
            jobs = self._act_on_point(tid, cid, point_id)
        return {"point": self._point_view(tid, self._get("cmms_points", tid, point_id, "Reading")), "jobs": jobs}

    def _save_reading(self, tid: str, point: Dict[str, Any], data: Dict[str, Any], actor: str, job_id: Optional[str] = None) -> None:
        value = number(data.get("value") if text(data.get("value")) else "missing", point["name"], None)
        read_at = worktime.stamp(worktime.parse(str(data["read_at"]))) if text(data.get("read_at")) else self.now()
        if read_at > self.now():
            raise ValueError("The reading is in the future")
        if point["last_read_at"] and read_at < point["last_read_at"]:
            raise ValueError("There is already a later reading. Readings must be entered in order")
        if point["kind"] == "meter" and point["last_value"] is not None and value < to_decimal(point["last_value"]):
            raise ValueError(f"{point['name']} was already at {point['last_value']}. A meter cannot go down")
        self._insert("cmms_readings", {"id": new_id("crd"), "tenant_id": tid, "point_id": point["id"], "value": value, "read_at": read_at, "job_id": job_id, "actor_id": actor})
        self._update("cmms_points", tid, point["id"], {"last_value": value, "last_read_at": read_at})

    def _point_view(self, tid: str, point: Dict[str, Any]) -> Dict[str, Any]:
        readings = [present(r) for r in self._rows("cmms_readings", tid, "read_at DESC", point_id=point["id"])][:30]
        view = present(point)
        return {**view, "readings": [{**r, "value": float(r["value"])} for r in reversed(readings)], "outlook": self._outlook(tid, point)}

    def _daily_rate(self, tid: str, point: Dict[str, Any]) -> Optional[float]:
        """How fast a meter runs per day, from its last ten readings."""
        rows = self._rows("cmms_readings", tid, "read_at DESC", point_id=point["id"])[:10]
        if len(rows) < 2:
            return None
        days = worktime.clock_minutes(rows[-1]["read_at"], rows[0]["read_at"]) / 1440
        return (float(rows[0]["value"]) - float(rows[-1]["value"])) / days if days >= 1 else None

    def _outlook(self, tid: str, point: Dict[str, Any]) -> Dict[str, Any]:
        """state: no_reading, ok, limit (outside it now) or trend (will cross it in `days`)."""
        if point["last_value"] is None:
            return {"state": "no_reading"}
        if point["kind"] == "meter":
            return {"state": "ok", "per_day": self._daily_rate(tid, point)}
        low, high = (float(point[k]) if point[k] is not None else None for k in ("min_value", "max_value"))
        last = float(point["last_value"])
        if (low is not None and last < low) or (high is not None and last > high):
            return {"state": "limit"}
        rows = [r for r in self._rows("cmms_readings", tid, "read_at DESC", point_id=point["id"]) if r["read_at"] > point["trend_from"]][:12]
        if len(rows) < 4:
            return {"state": "ok"}
        latest = worktime.parse(rows[0]["read_at"])
        xs = [(worktime.parse(r["read_at"]) - latest).total_seconds() / 86400 for r in rows]
        ys = [float(r["value"]) for r in rows]
        mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
        spread_x, spread_y = sum((x - mean_x) ** 2 for x in xs), sum((y - mean_y) ** 2 for y in ys)
        if not spread_x or not spread_y:
            return {"state": "ok"}
        shared = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
        slope = shared / spread_x
        steady = shared ** 2 / (spread_x * spread_y)  # 1 is a straight line, 0 is noise
        limit = high if slope > 0 else low
        if limit is None or steady < 0.6:
            return {"state": "ok"}
        days = max(0, int((limit - last) / slope))
        return {"state": "trend" if days <= point["horizon_days"] else "ok", "days": days}
