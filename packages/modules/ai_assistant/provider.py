"""The connection to the AI providers, with Python's own library because the ERP runs without extra packages.

The rest of the module speaks one format, Anthropic's. google.py translates it for Gemini.
"""
from __future__ import annotations

import http.client
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any, Callable, Dict, NamedTuple, Optional, Tuple

API = "https://api.anthropic.com"
VERSION = "2026-10-21"


class Model(NamedTuple):
    label: str
    price_in: Decimal      # US dollars for a million tokens
    price_out: Decimal
    price_cached: Decimal
    provider: str = "anthropic"
    price_search: Decimal = Decimal("0.01")


PROVIDERS = {"anthropic": "Anthropic", "google": "Google"}
GOOGLE_SEARCH = Decimal("0.014")
# From the price lists of Anthropic (December 2026) and Google (January 2027). Google's free use costs nothing but is counted here as if it did.
MODELS: Dict[str, Model] = {
    "claude-opus-5-6": Model("Claude Opus 5.6 (most careful)", Decimal("4"), Decimal("20"), Decimal("0.20")),
    "claude-sonnet-5-6": Model("Claude Sonnet 5.6 (about half the cost)", Decimal("2"), Decimal("10"), Decimal("0.10")),
    "gemini-helium": Model("Gemini Helium (good for most work)", Decimal("1.5"), Decimal("7.5"), Decimal("0.075"), "google", GOOGLE_SEARCH),
    "gemini-4-carbon": Model("Gemini 4 Carbon (most careful, needs billing switched on at Google)", Decimal("4"), Decimal("20"), Decimal("0.20"), "google", GOOGLE_SEARCH),
    "gemini-3.5-flash-lite": Model("Gemini 3.5 Flash-Lite (cheapest, for simple work)", Decimal("0.3"), Decimal("2.5"), Decimal("0.03"), "google", GOOGLE_SEARCH),
}
# Google's free use includes web search only with this model, so every search with a Google key uses it. It bills a search for the whole request, not for each query.
SEARCH_MODELS = {"google": "gemini-2.5-flash-lite"}
SEARCH_ONLY = {"gemini-2.5-flash-lite": Model("Gemini 2.5 Flash-Lite (web search)", Decimal("0.1"), Decimal("0.4"), Decimal("0.01"), "google", Decimal("0.035"))}
DEFAULT_MODELS = {"anthropic": "claude-opus-5-6", "google": "gemini-helium"}


def known(model: str) -> Model:
    return MODELS.get(model) or SEARCH_ONLY[model]


def cost_of(model: str, usage: Dict[str, Any]) -> Decimal:
    price = known(model)
    count = lambda name: Decimal(int(usage.get(name) or 0))  # noqa: E731
    tokens = ((count("input_tokens") + count("cache_creation_input_tokens") * Decimal("1.25")) * price.price_in
              + count("cache_read_input_tokens") * price.price_cached + count("output_tokens") * price.price_out)
    return tokens / 1_000_000 + searches_in(usage) * price.price_search


def searches_in(usage: Dict[str, Any]) -> int:
    return int((usage.get("server_tool_use") or {}).get("web_search_requests") or 0)


class ProviderError(Exception):
    """A message for the person. `charged` is True when the provider may have done the work, and so may bill it."""

    def __init__(self, message: str, charged: bool = False) -> None:
        super().__init__(message)
        self.charged = charged


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The key travels in a header, so it is never carried on to another address."""

    def redirect_request(self, *_: Any) -> None:
        return None


def _certificates() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if not context.get_ca_certs() and os.path.isfile("/etc/ssl/cert.pem"):  # Python from python.org on a Mac has none of its own
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


def explain(status: int, error: Dict[str, Any]) -> str:
    if status == 401:
        return "The AI provider did not accept the key. Ask your administrator to enter it again."
    if status == 402 or error.get("type") == "billing_error":
        return "The AI account has no credit left. Add credit with the provider, then try again."
    if status == 403:
        return "The AI account is not allowed to do this. Check its settings with the provider."
    if status == 404:
        return "This AI account can't use the chosen model. Choose another one under Settings."
    if status == 429:
        return "The AI provider is limiting this account for now, or its own spending cap is reached. Try again later."
    if status >= 500:
        return "The AI provider is busy or has a fault. Try again in a few minutes."
    return "The AI provider refused the request. For research, check that web search is switched on in the provider's console. For a file, check that it opens and has no password."


class Connection:
    """Sends one request to one provider and turns every failure into words for the person."""

    def __init__(self, base: str, key_header: str, headers: Dict[str, str], try_again: Tuple[int, ...], explain_error: Callable[[int, Dict[str, Any]], str] = explain) -> None:
        self.base, self.key_header, self.headers, self.try_again, self.explain = base, key_header, headers, try_again, explain_error

    def send(self, key: str, path: str, body: Optional[Dict[str, Any]], timeout: int) -> Dict[str, Any]:
        opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_certificates()))
        data = None if body is None else json.dumps(body).encode()
        for attempt in (1, 2):
            request = urllib.request.Request(self.base + path, data=data, headers={**self.headers, self.key_header: key, "content-type": "application/json"})
            try:
                with opener.open(request, timeout=timeout) as answer:
                    return json.load(answer)
            except urllib.error.HTTPError as exc:
                if attempt == 1 and exc.code in self.try_again:
                    time.sleep(5)
                    continue
                raise ProviderError(self.explain(exc.code, self._error(exc))) from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, ssl.SSLCertVerificationError):
                    raise ProviderError("This computer can't check the AI provider's security certificate, so nothing was sent.") from None
                raise ProviderError("Can't reach the AI provider. Check the internet connection of the computer that runs the ERP.", charged=isinstance(exc.reason, TimeoutError)) from None
            except (OSError, http.client.HTTPException, ValueError):  # it stopped answering half-way
                raise ProviderError("The AI provider took too long or stopped half-way. Try again.", charged=True) from None
        raise AssertionError("not reached")

    @staticmethod
    def _error(exc: urllib.error.HTTPError) -> Dict[str, Any]:
        try:
            error = json.load(exc)["error"]
            return error if isinstance(error, dict) else {}
        except (ValueError, KeyError, TypeError, OSError):
            return {}


class Anthropic:
    def __init__(self, base: str = API) -> None:
        self.http = Connection(base, "x-api-key", {"anthropic-version": VERSION}, (429, 500, 529))

    def check(self, key: str, model: str) -> None:
        """Asks only for the model's details, which costs nothing."""
        self.http.send(key, f"/v1/models/{model}", None, timeout=20)

    def create(self, key: str, body: Dict[str, Any], timeout: int = 300) -> Dict[str, Any]:
        return self.http.send(key, "/v1/messages", body, timeout)
