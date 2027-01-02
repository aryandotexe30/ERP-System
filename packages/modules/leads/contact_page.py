"""The phone and email a business gives on its own website. Read when a person asks for it, shown to them, and saved only by them."""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import urllib.request
import urllib.robotparser
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urljoin, urlsplit

from packages.modules.ai_assistant.provider import _certificates

AGENT = "TarasAI-ERP"
MOST = 400_000
GENERAL = {"info", "sales", "sale", "contact", "contactus", "enquiry", "enquiries", "inquiry", "office", "admin", "purchase", "purchases", "procurement", "buying", "hello", "support", "mail", "email", "marketing", "care", "customercare", "export", "exports",
           "business", "works", "factory", "stores", "help", "query", "service", "services", "orders", "order", "connect", "reach", "ho", "corporate"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\d.])(?:\+91[\s-]?|0)?(?:[6-9]\d{4}[\s-]?\d{5}|\d{2,4}[\s-]\d{6,8})(?!\d)")
CAN_T = "Their website can't be opened from here. Open it yourself and copy the phone number."


def _public(address: Tuple[str, int], *args: Any, **more: Any) -> socket.socket:
    """Connects only to an address on the public internet, and to the one that was checked. A website must not lead the server into its own network."""
    host, port = address
    if port not in (80, 443):
        raise OSError("port not allowed")
    found = [info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    if not found or not all(ipaddress.ip_address(ip).is_global for ip in found):
        raise OSError("not a public address")
    return socket.create_connection((found[0], port), *args, **more)


class _Plain(http.client.HTTPConnection):
    def __init__(self, *args: Any, **more: Any) -> None:
        super().__init__(*args, **more)
        self._create_connection = _public


class _Safe(http.client.HTTPSConnection):
    def __init__(self, *args: Any, **more: Any) -> None:
        super().__init__(*args, **more)
        self._create_connection = _public


class _PlainHandler(urllib.request.HTTPHandler):
    def http_open(self, req: Any) -> Any:
        return self.do_open(_Plain, req)


class _SafeHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: Any) -> Any:
        return self.do_open(_Safe, req, context=_certificates())


def get(url: str) -> Tuple[str, str]:
    """The address it ended at and its text."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise OSError("not a web address")
    opener = urllib.request.OpenerDirector()
    for handler in (_PlainHandler(), _SafeHandler(), urllib.request.HTTPRedirectHandler(), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    opener.addheaders = [("User-Agent", AGENT)]
    with opener.open(url, timeout=8) as answer:
        if "text/" not in answer.headers.get("content-type", "text/html"):
            raise OSError("not a page")
        return answer.geturl(), answer.read(MOST).decode(answer.headers.get_content_charset() or "utf-8", "replace")


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.words: List[str] = []
        self.links: List[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.skip += tag in ("script", "style")
        self.links += [v for k, v in attrs if tag == "a" and k == "href" and v]

    def handle_endtag(self, tag: str) -> None:
        self.skip -= tag in ("script", "style") and self.skip > 0

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.words.append(data)


def contacts(html: str, business: str, site: str) -> Dict[str, Any]:
    """Only what belongs to the business: info@ and the like, or an address with its name in it. An address of one person is left out."""
    page = _Page()
    page.feed(html)
    said = " ".join(page.words)
    names = {w for w in re.findall(r"[a-z]{4,}", business.lower())} | {w for w in re.findall(r"[a-z]{4,}", (urlsplit(site).hostname or "").lower())} - {"www"}
    emails = [unquote(h[7:].split("?")[0]) for h in page.links if h.lower().startswith("mailto:")] + EMAIL.findall(said)
    ours = [e.strip(".") for e in emails if EMAIL.fullmatch(e.strip(".")) and (re.sub(r"[\d._+-]", "", e.split("@")[0].lower()) in GENERAL or any(n in e.split("@")[0].lower() for n in names))]
    phones = [unquote(h[4:]).strip() for h in page.links if h.lower().startswith("tel:")] + PHONE.findall(said)
    good = [p for p in phones if 10 <= len(re.sub(r"\D", "", p)) <= 13]
    more = next((h for h in page.links if "contact" in h.lower() and not h.lower().startswith(("mailto:", "tel:", "javascript:"))), "")
    return {"email": ours[0][:200] if ours else "", "phone": good[0][:40] if good else "", "more": urljoin(site, more) if more else ""}


def _allowed(site: str) -> Any:
    """What the site's robots.txt says. Without one, everything public may be read."""
    rules = urllib.robotparser.RobotFileParser()
    try:
        rules.parse(get(urljoin(site, "/robots.txt"))[1].splitlines())
    except (OSError, ValueError, http.client.HTTPException):
        rules.parse([])
    return lambda url: rules.can_fetch(AGENT, url)


def read_contacts(website: str, business: str) -> Dict[str, str]:
    """Their first page, and their contact page when something is still missing."""
    may = _allowed(website)
    if not may(website):
        raise ValueError("Their website asks programs not to read it. Open it yourself and copy the phone number.")
    try:
        at, html = get(website)
    except (OSError, ValueError, http.client.HTTPException):
        raise ValueError(CAN_T) from None
    found = contacts(html, business, at)
    used = at
    if found["more"] and not (found["phone"] and found["email"]) and urlsplit(found["more"]).hostname == urlsplit(at).hostname and may(found["more"]):
        try:
            second = contacts(get(found["more"])[1], business, at)
            if (second["phone"] and not found["phone"]) or (second["email"] and not found["email"]):
                used = found["more"]
            found = {k: found[k] or second[k] for k in found}
        except (OSError, ValueError, http.client.HTTPException):
            pass
    if not found["phone"] and not found["email"]:
        raise ValueError("No general phone number or email was found on their first or contact page.")
    return {"phone": found["phone"], "email": found["email"], "page": used}
