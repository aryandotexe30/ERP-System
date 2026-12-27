"""The connection to Anthropic's API, with Python's own library because the ERP runs without extra packages."""
from __future__ import annotations

import http.client
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from decimal import Decimal
from typing import Any, Dict, NamedTuple, Optional

API = "https://api.anthropic.com"
VERSION = "2026-10-21"


class Model(NamedTuple):
    label: str
    price_in: Decimal      # US dollars for a million tokens
    price_out: Decimal
    price_cached: Decimal


# Prices from Anthropic's price list, December 2026.
MODELS: Dict[str, Model] = {
    "claude-opus-5-6": Model("Claude Opus 5.6 (most careful)", Decimal("4"), Decimal("20"), Decimal("0.20")),
    "claude-sonnet-5-6": Model("Claude Sonnet 5.6 (about half the cost)", Decimal("2"), Decimal("10"), Decimal("0.10")),
}
DEFAULT_MODEL = "claude-opus-5-6"
PRICE_PER_SEARCH = Decimal("0.01")


def cost_of(model: str, usage: Dict[str, Any]) -> Decimal:
    price = MODELS[model]
    count = lambda name: Decimal(int(usage.get(name) or 0))  # noqa: E731
    tokens = ((count("input_tokens") + count("cache_creation_input_tokens") * Decimal("1.25")) * price.price_in
              + count("cache_read_input_tokens") * price.price_cached + count("output_tokens") * price.price_out)
    return tokens / 1_000_000 + searches_in(usage) * PRICE_PER_SEARCH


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


def _explain(status: int, kind: str) -> str:
    if status == 401:
        return "The AI provider did not accept the key. Ask your administrator to enter it again."
    if status == 402 or kind == "billing_error":
        return "The AI account has no credit left. Add credit with the provider, then try again."
    if status == 403:
        return "The AI account is not allowed to do this. Check its settings with the provider."
    if status == 404:
        return "This AI account can't use the chosen model. Choose the other one under Settings."
    if status == 429:
        return "The AI provider is limiting this account for now, or its own spending cap is reached. Try again later."
    if status >= 500:
        return "The AI provider is busy or has a fault. Try again in a few minutes."
    return "The AI provider refused the request. For research, check that web search is switched on in the provider's console. For a file, check that it opens and has no password."


class Anthropic:
    def __init__(self, base: str = API) -> None:
        self.base = base

    def check(self, key: str, model: str) -> None:
        """Asks only for the model's details, which costs nothing."""
        self._send(key, f"/v1/models/{model}", None, timeout=20)

    def create(self, key: str, body: Dict[str, Any], timeout: int = 300) -> Dict[str, Any]:
        return self._send(key, "/v1/messages", body, timeout)

    def _send(self, key: str, path: str, body: Optional[Dict[str, Any]], timeout: int) -> Dict[str, Any]:
        opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_certificates()))
        data = None if body is None else json.dumps(body).encode()
        for attempt in (1, 2):
            request = urllib.request.Request(self.base + path, data=data, headers={"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"})
            try:
                with opener.open(request, timeout=timeout) as answer:
                    return json.load(answer)
            except urllib.error.HTTPError as exc:
                if attempt == 1 and exc.code in (429, 500, 529):
                    time.sleep(5)
                    continue
                raise ProviderError(_explain(exc.code, self._kind(exc))) from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, ssl.SSLCertVerificationError):
                    raise ProviderError("This computer can't check the AI provider's security certificate, so nothing was sent.") from None
                raise ProviderError("Can't reach the AI provider. Check the internet connection of the computer that runs the ERP.", charged=isinstance(exc.reason, TimeoutError)) from None
            except (OSError, http.client.HTTPException, ValueError):  # it stopped answering half-way
                raise ProviderError("The AI provider took too long or stopped half-way. Try again.", charged=True) from None
        raise AssertionError("not reached")

    @staticmethod
    def _kind(exc: urllib.error.HTTPError) -> str:
        try:
            return str(json.load(exc)["error"]["type"])
        except (ValueError, KeyError, TypeError, OSError):
            return ""
