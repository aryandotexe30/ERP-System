"""Google's Gemini API, behind the same two calls as Anthropic's: requests and answers are translated here."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from packages.modules.ai_assistant.provider import Connection, explain

API = "https://generativelanguage.googleapis.com"
STOPS = {"STOP": "end_turn", "MAX_TOKENS": "max_tokens", **dict.fromkeys(("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "LANGUAGE"), "refusal")}


def explain_google(status: int, error: Dict[str, Any]) -> str:
    words = str(error.get("message") or "")
    if status == 400 and "API key" in words:
        return explain(401, error)
    if status == 429 and "free_tier" in words and "limit: 0," in words:
        return "Google's free use doesn't include this model. Choose another one under Settings, or switch on billing for this key in Google AI Studio."
    if status == 429:
        return "Google is limiting this key for now. Its free use has small daily limits. Try again later, or switch on billing for this key in Google AI Studio."
    if status == 400:
        return "Google refused the request. For a file, check that it opens and has no password."
    return explain(status, error)


class Google:
    def __init__(self, base: str = API) -> None:
        self.http = Connection(base, "x-goog-api-key", {}, (500, 503), explain_google)

    def check(self, key: str, model: str) -> None:
        """Asks only for the model's details, which costs nothing."""
        self.http.send(key, f"/v1beta/models/{model}", None, timeout=20)

    def create(self, key: str, body: Dict[str, Any], timeout: int = 300) -> Dict[str, Any]:
        answer = from_google(self.http.send(key, f"/v1beta/models/{body['model']}:generateContent", to_google(body), timeout))
        if body["model"].startswith("gemini-2.5"):  # one search is billed for the request, however many queries it made
            asked = answer["usage"]["server_tool_use"]
            asked["web_search_requests"] = min(1, asked["web_search_requests"])
        return answer


def to_google(body: Dict[str, Any]) -> Dict[str, Any]:
    config: Dict[str, Any] = {"maxOutputTokens": body["max_tokens"]}
    wishes = body.get("output_config") or {}
    if "effort" in wishes:
        config["thinkingConfig"] = {"thinkingBudget": 2048} if str(body.get("model")).startswith("gemini-2.5") else {"thinkingLevel": wishes["effort"]}
    if "format" in wishes:
        config.update(responseMimeType="application/json", responseJsonSchema=wishes["format"]["schema"])
    names: Dict[str, str] = {}  # which tool each call was for: Google wants the name with the result
    contents = []
    for message in body["messages"]:
        blocks = message["content"] if isinstance(message["content"], list) else [{"type": "text", "text": message["content"]}]
        names.update({b["id"]: b["name"] for b in blocks if b["type"] == "tool_use"})
        contents.append({"role": "model" if message["role"] == "assistant" else "user", "parts": _parts(blocks, names)})
    out: Dict[str, Any] = {"contents": contents, "generationConfig": config}
    if body.get("system"):
        out["systemInstruction"] = {"parts": [{"text": body["system"]}]}
    functions = [{"name": t["name"], "description": t["description"], "parametersJsonSchema": t["input_schema"]} for t in body.get("tools") or [] if "input_schema" in t]
    if functions:
        out["tools"] = [{"functionDeclarations": functions}]
    elif body.get("tools"):
        out["tools"] = [{"googleSearch": {}}]
    return out


def _parts(blocks: List[Dict[str, Any]], names: Dict[str, str]) -> List[Dict[str, Any]]:
    for b in blocks:
        if b["type"] == "google_parts":  # its own earlier answer goes back exactly as it came, with the signatures
            return b["parts"]
    parts: List[Dict[str, Any]] = []
    for b in blocks:
        if b["type"] == "text":
            parts.append({"text": b["text"]})
        elif b["type"] in ("image", "document"):
            parts.append({"inlineData": {"mimeType": b["source"]["media_type"], "data": b["source"]["data"]}})
        elif b["type"] == "tool_result":
            parts.append({"functionResponse": {"id": b["tool_use_id"], "name": names[b["tool_use_id"]], "response": {"error" if b.get("is_error") else "output": json.loads(b["content"])}}})
    return parts


def from_google(answer: Dict[str, Any]) -> Dict[str, Any]:
    used = answer.get("usageMetadata") or {}
    count = lambda name: int(used.get(name) or 0)  # noqa: E731
    candidate = (answer.get("candidates") or [{}])[0]
    found = candidate.get("groundingMetadata") or {}
    parts = (candidate.get("content") or {}).get("parts") or []
    content: List[Dict[str, Any]] = [{"type": "google_parts", "parts": parts}]
    words = "".join(p.get("text") or "" for p in parts if not p.get("thought"))
    if found:
        content += _with_pages(words, found)
    elif words:
        content.append({"type": "text", "text": words})
    calls = [p["functionCall"] for p in parts if "functionCall" in p]
    for n, call in enumerate(calls):
        call.setdefault("id", f"call_{n}_{answer.get('responseId', '')}")
        content.append({"type": "tool_use", "id": call["id"], "name": call.get("name"), "input": call.get("args") or {}})
    stop = STOPS.get(candidate.get("finishReason", ""), "refusal" if (answer.get("promptFeedback") or {}).get("blockReason") else "other")
    return {
        "content": content, "stop_reason": "tool_use" if calls and stop == "end_turn" else stop,
        "usage": {"input_tokens": max(0, count("promptTokenCount") - count("cachedContentTokenCount")) + count("toolUsePromptTokenCount"), "cache_read_input_tokens": count("cachedContentTokenCount"),
                  "output_tokens": count("candidatesTokenCount") + count("thoughtsTokenCount"), "server_tool_use": {"web_search_requests": len([q for q in found.get("webSearchQueries") or [] if q])}},
    }


def _with_pages(words: str, found: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The answer cut where Google says a page supports it. Its positions count bytes, not letters."""
    pages = [(c.get("web") or {}) for c in found.get("groundingChunks") or []]
    raw = words.encode()
    spans = []
    for support in found.get("groundingSupports") or []:
        part = support.get("segment") or {}
        links = [pages[i]["uri"] for i in support.get("groundingChunkIndices") or [] if 0 <= i < len(pages) and pages[i].get("uri")]
        spans.append((int(part.get("startIndex") or 0), min(int(part.get("endIndex") or 0), len(raw)), links))
    cuts = sorted({0, len(raw), *(s[0] for s in spans if s[0] < len(raw)), *(s[1] for s in spans)})
    blocks: List[Dict[str, Any]] = [{"type": "web_search_tool_result", "content": [{"type": "web_search_result", "url": p["uri"], "title": p.get("title"), "site": p.get("title"), "page_age": None} for p in pages if p.get("uri")]}]
    for start, end in zip(cuts, cuts[1:]):
        links = [u for first, last, urls in spans if first <= start and end <= last for u in urls]
        blocks.append({"type": "text", "text": raw[start:end].decode(errors="ignore"), "citations": [{"url": u} for u in dict.fromkeys(links)]})
    shown = (found.get("searchEntryPoint") or {}).get("renderedContent")
    return blocks + ([{"type": "search_suggestions", "html": shown}] if shown else [])
