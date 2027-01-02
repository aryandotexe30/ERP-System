"""Businesses around your factory, from OpenStreetMap. Its open licence lets you keep what you find, as long as it is named, so several can be added at once.

The map server is Private.coffee's, which allows commercial use; the best known one, overpass-api.de, does not. Only a place, a distance and kinds of businesses are sent.
An administrator can choose other servers, or switch the search off with an empty address: LEADS_MAP_URL and LEADS_PLACES_URL.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from packages.modules.ai_assistant.provider import _certificates
from packages.modules.dms_portals.common import new_id, text, utc_now_iso

MAP_URL = "https://overpass.private.coffee/api/interpreter"
PLACES_URL = "https://nominatim.openstreetmap.org/search"
AGENT = {"User-Agent": "TarasAI-ERP/1.0 (business search for a company's own sales)"}
DISTANCES = (5, 10, 25, 50)
WAITS = (2, 4, 8, 12, 16)  # seconds; the server turns requests away for a moment when it is busy
LOADED, KEPT, ADDED_AT_ONCE = 2500, 200, 50

# key: (what people call it, what it is on the map)
KINDS: Dict[str, Tuple[str, str]] = {
    "factories": ("Factories and works", '["man_made"="works"]|["industrial"]|["landuse"="industrial"]|["building"~"^(industrial|factory)$"]'),
    "warehouses": ("Warehouses and transport firms", '["building"="warehouse"]|["office"="logistics"]|["shop"="storage_rental"]'),
    "offices": ("Company offices", '["office"="company"]'),
    "workshops": ("Small workshops and trades", '["craft"]'),
    "printers": ("Printers", '["craft"="printer"]|["shop"="copyshop"]'),
    "builders": ("Builders and contractors", '["office"~"^(construction_company|construction|architect)$"]|["craft"="builder"]'),
    "wholesalers": ("Wholesalers", '["shop"~"^(wholesale|trade)$"]'),
    "hardware": ("Hardware and building material shops", '["shop"~"^(hardware|doityourself|paint|electrical|building_materials|tiles)$"]'),
    "furniture": ("Furniture makers and shops", '["shop"="furniture"]|["craft"~"^(carpenter|cabinet_maker)$"]'),
    "vehicles": ("Vehicle dealers and garages", '["shop"~"^(car|car_repair|car_parts|motorcycle|motorcycle_repair|tyres)$"]'),
    "electronics": ("Electronics, computer and phone shops", '["shop"~"^(electronics|computer|mobile_phone|appliance)$"]'),
    "clothes": ("Clothes, shoe and textile shops", '["shop"~"^(clothes|shoes|fabric|tailor)$"]'),
    "groceries": ("Supermarkets and grocery shops", '["shop"~"^(supermarket|convenience|general|greengrocer)$"]'),
    "stationery": ("Stationery, book and gift shops", '["shop"~"^(stationery|books|gift|toys)$"]'),
    "bakeries": ("Bakeries, sweet shops and caterers", '["shop"~"^(bakery|confectionery|pastry|dairy)$"]|["craft"="caterer"]'),
    "restaurants": ("Restaurants and cafes", '["amenity"~"^(restaurant|cafe|fast_food)$"]'),
    "hotels": ("Hotels", '["tourism"~"^(hotel|guest_house|resort)$"]'),
    "hospitals": ("Hospitals and clinics", '["amenity"~"^(hospital|clinic)$"]'),
    "chemists": ("Chemists", '["amenity"="pharmacy"]|["shop"="chemist"]'),
    "schools": ("Schools and colleges", '["amenity"~"^(school|college|university)$"]'),
}
TYPE_KEYS = ("man_made", "industrial", "office", "craft", "shop", "amenity", "tourism", "building", "landuse")
VAGUE = re.compile(r"yes|company|(the )?(godown|factory|warehouse|office|company|industry|industries|industrial (area|estate)|works|shop|school|hospital|hotel|medical( store)?|)|.*\bMIDC( \w+)?|.*\b(industrial (area|estate|park)|bus (depot|parking)( .*)?|gas station|petrol pump)", re.IGNORECASE)

_last, _turn = [0.0], threading.Lock()


def km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """In a straight line. The road is longer."""
    a, b = math.radians(lat1), math.radians(lat2)
    h = math.sin((b - a) / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 2 * 6371.0088 * math.asin(math.sqrt(min(1.0, h)))


def map_query(lat: float, lon: float, km: float, kinds: List[str]) -> str:
    up = km / 111.0
    side = up / max(0.1, math.cos(math.radians(lat)))
    parts = "".join(f"nwr{p}[name];" for k in kinds for p in KINDS[k][1].split("|"))
    return f"[out:json][timeout:60][bbox:{lat - up:.4f},{lon - side:.4f},{lat + up:.4f},{lon + side:.4f}];({parts});out center tags {LOADED};"


def _first(tags: Dict[str, str], *keys: str) -> str:
    return next((re.split(r"[;,]", tags[k])[0].strip() for k in keys if tags.get(k, "").strip()), "")


def on_the_map(elements: List[Dict[str, Any]], lat: float, lon: float, km: float) -> List[Dict[str, Any]]:
    """Named businesses inside the circle, nearest first."""
    out = []
    for e in elements:
        tags, at = e.get("tags") or {}, e if "lat" in e else e.get("center") or {}
        name = re.sub(r"\s+", " ", tags.get("name:en") or tags.get("name") or "").strip()[:200]
        if len(name) < 3 or VAGUE.fullmatch(name) or "lat" not in at or any(k.startswith(("disused", "abandoned", "was:")) for k in tags):
            continue
        away = km_between(lat, lon, float(at["lat"]), float(at["lon"]))
        if away > km:
            continue
        kind = next((tags[k] for k in TYPE_KEYS if tags.get(k) and tags[k] != "yes"), "business")
        made = tags.get("product") or tags.get("description") or ""
        site, mail = _first(tags, "website", "contact:website", "url"), _first(tags, "email", "contact:email")
        out.append({
            "name": name, "city": _first(tags, "addr:city", "addr:town", "addr:suburb", "addr:village")[:100], "what": (kind.replace("_", " ").replace(";", ", ").capitalize() + (f": {made}" if made else ""))[:300],
            "phone": _first(tags, "phone", "contact:phone", "contact:mobile", "mobile")[:40], "email": mail[:200] if re.fullmatch(r"[^@\s]+@[^@\s]+\.\w+", mail) else "", "website": site[:300],
            "lat": round(float(at["lat"]), 5), "lon": round(float(at["lon"]), 5), "km": round(away, 1), "source_url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}"})
    return sorted(out, key=lambda b: b["km"])


def _fetch(url: str, data: Optional[bytes] = None, timeout: int = 20) -> Any:
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_certificates()))
    with opener.open(urllib.request.Request(url, data=data, headers=AGENT), timeout=timeout) as answer:
        return json.load(answer)


def read_map(query: str) -> List[Dict[str, Any]]:
    url, began = os.environ.get("LEADS_MAP_URL", MAP_URL), time.monotonic()
    for wait in (*WAITS, 0):
        try:
            got = _fetch(url, urllib.parse.urlencode({"data": query}).encode(), 75)
            if got.get("remark") and not got.get("elements"):
                raise ValueError("The map server could not finish this search. Choose a shorter distance or fewer kinds.")
            return list(got["elements"])
        except urllib.error.HTTPError as exc:
            if exc.code not in (429, 502, 503, 504) or not wait or time.monotonic() - began > 120:  # a hosted server stops work after five minutes
                break
            time.sleep(wait)
        except (OSError, KeyError, json.JSONDecodeError):
            break
    raise ValueError("The map server is busy or can't be reached. Try again in a few minutes, with a shorter distance or fewer kinds.")


def read_place(where: str) -> Optional[Dict[str, Any]]:
    """The public place search allows one question a second."""
    url = os.environ.get("LEADS_PLACES_URL", PLACES_URL)
    with _turn:
        time.sleep(max(0.0, _last[0] + 1.1 - time.monotonic()))
        ask = f"{url}?{urllib.parse.urlencode({'q': where, 'format': 'jsonv2', 'limit': 1, 'countrycodes': 'in'})}"
        try:
            try:
                rows = _fetch(ask)
            except (OSError, json.JSONDecodeError):  # it has short faults
                time.sleep(4)
                rows = _fetch(ask)
        except (OSError, json.JSONDecodeError):
            raise ValueError("The place search can't be reached. Try again in a few minutes.") from None
        finally:
            _last[0] = time.monotonic()
    return {"name": str(rows[0]["display_name"])[:300], "lat": float(rows[0]["lat"]), "lon": float(rows[0]["lon"])} if rows else None


class NearbyMixin:
    db: Any
    create: Any
    _rows: Any
    _row: Any
    _get: Any
    _insert: Any
    _update: Any
    _log: Any
    _load: Any
    _start: Any
    _same: Any
    _job_of: Any

    @staticmethod
    def nearby_on() -> bool:
        return bool(os.environ.get("LEADS_MAP_URL", MAP_URL) and os.environ.get("LEADS_PLACES_URL", PLACES_URL))

    def _place(self, tid: str, where: str) -> Dict[str, Any]:
        key = re.sub(r"\s+", " ", where).strip().lower()
        known = self._row("lead_places", tid, words=key)
        if known:
            return {"name": known["name"], "lat": float(known["lat"]), "lon": float(known["lon"])}
        place = read_place(where)
        if not place:
            raise ValueError(f"“{where}” was not found on the map. Write the area and the town, for example: Chakan, Pune")
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            if not self._row("lead_places", tid, words=key):
                self._insert("lead_places", {"id": new_id("lpl"), "tenant_id": tid, "words": key, "name": place["name"], "lat": str(place["lat"]), "lon": str(place["lon"]), "created_at": utc_now_iso()})
        return place

    def look_nearby(self, tid: str, cid: str, user: Dict[str, Any], data: Dict[str, Any]) -> Dict[str, Any]:
        where, km, kinds, item = text(data.get("where"), 150), data.get("km"), [k for k in KINDS if k in (data.get("kinds") or [])], data.get("item_id") or ""
        if not self.nearby_on():
            raise ValueError("The map search is switched off.")
        if len(where) < 3:
            raise ValueError("Write where your factory is, for example: Chakan, Pune")
        if str(km) not in [str(d) for d in DISTANCES]:
            raise ValueError("Choose a distance from the list")
        if not 1 <= len(kinds) <= 6:
            raise ValueError("Choose one to six kinds of businesses")
        if item:
            self._get("inv_items", tid, cid, item, "Product")

        def work(job: str) -> Dict[str, Any]:
            place = self._place(tid, where)
            loaded = read_map(map_query(place["lat"], place["lon"], float(str(km)), kinds))
            have = {self._same(r["title"]) for r in self._load(tid, cid)} | {self._same(c["name"]) for c in self._rows("sales_customers", tid, company_id=cid)}
            have |= {self._same(str(r["name"])) for r in self._rows("lead_found", tid, company_id=cid, origin="map") if r["status"] != "new"}
            names, new, known = set(), [], 0
            for b in on_the_map(loaded, place["lat"], place["lon"], float(str(km))):
                name = self._same(b["name"])
                if name in have:
                    known += name not in names
                elif name and name not in names:
                    new.append(b)
                names.add(name)
            with self.db.transaction(tid):
                self.db.execute("DELETE FROM lead_found WHERE tenant_id = ? AND company_id = ? AND origin = 'map' AND status = 'new'", (tid, cid))
                for b in new[:KEPT]:
                    self._insert("lead_found", {"id": new_id("lfd"), "tenant_id": tid, "company_id": cid, "job_id": job, "origin": "map", **{k: v for k, v in b.items() if k not in ("lat", "lon", "km")},
                                                "lat": str(b["lat"]), "lon": str(b["lon"]), "km": str(b["km"]), "source_title": "OpenStreetMap", "created_at": utc_now_iso()})
            return {"where": where, "place": place["name"], "lat": place["lat"], "lon": place["lon"], "km": int(str(km)), "kinds": kinds, "item_id": item, "found": len(new), "known": known, "kept": min(len(new), KEPT), "cut": len(loaded) >= LOADED}

        return self._start(tid, cid, user, "nearby", f"{', '.join(KINDS[k][0] for k in kinds)} within {km} km of {where}", "", work)  # type: ignore[no-any-return]

    def nearby(self, tid: str, cid: str, user_id: str) -> Dict[str, Any]:
        rows = self._rows("lead_found", tid, company_id=cid, origin="map", status="new")
        keep = ("id", "name", "city", "what", "phone", "email", "website", "source_url")
        company = self._row("core_companies", tid, id=cid) or {}
        try:
            address = json.loads(company.get("address_json") or "{}")
        except ValueError:
            address = {}
        return {"on": self.nearby_on(), "kinds": [[k, label] for k, (label, _) in KINDS.items()], "distances": list(DISTANCES), "home": ", ".join(str(address[k]) for k in ("city", "state") if address.get(k)),
                "search": self._job_of(tid, cid, "", "nearby", user_id), "found": sorted(({**{k: r[k] for k in keep}, **{k: float(r[k] or 0) for k in ("lat", "lon", "km")}} for r in rows), key=lambda r: r["km"])}

    def decide_nearby(self, tid: str, cid: str, data: Dict[str, Any], actor: str) -> Dict[str, Any]:
        """The ones a person ticked become leads, or are not shown again."""
        ids, add = list(dict.fromkeys(data.get("ids") or [])), bool(data.get("add"))
        if not ids or len(ids) > ADDED_AT_ONCE:
            raise ValueError(f"Tick one to {ADDED_AT_ONCE} businesses")
        added = had = 0
        with self.db.transaction(tid):
            self.db.lock_row("core_tenants", tid, tid)
            leads = self._load(tid, cid)
            for found_id in ids:
                row = self._get("lead_found", tid, cid, found_id, "Business")
                if row["status"] != "new" or row["origin"] != "map":
                    continue
                lead = None
                if add:
                    job = self._row("lead_jobs", tid, id=row["job_id"]) or {}
                    search = json.loads(job.get("result_json") or "{}")
                    site = row["website"] if re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/[^\s@\"'<>]*)?", row["website"]) else ""
                    if any(r["outcome"] == "open" and self._same(r["title"]) == self._same(row["name"]) for r in leads):
                        had += 1
                    else:
                        lead = self.create(tid, cid, {"company_name": row["name"], "city": row["city"], "phone": row["phone"], "email": row["email"], "website": site, "item_id": search.get("item_id", ""), "source": "found", "anyway": True}, actor,
                                           {"origin": "map", "km": row["km"], "km_from": search.get("where", ""), "source_url": row["source_url"], "source_title": "OpenStreetMap", "found_on": row["created_at"][:10],
                                            "reason": f"{row['what']}, {row['km']} km from {search.get('where', 'you')} in a straight line."})["id"]
                        added += 1
                self._update("lead_found", tid, found_id, {"status": "added" if add else "dismissed", "lead_id": lead, "decided_at": utc_now_iso()})
            self._log(tid, actor, "nearby_added" if add else "nearby_dismissed", "lead_found", "", {"count": len(ids)})
        return {"added": added, "had": had}


__all__ = ["KINDS", "NearbyMixin", "km_between", "map_query", "on_the_map"]
