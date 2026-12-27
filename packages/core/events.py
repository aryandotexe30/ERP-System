from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List

from packages.core.utils import new_id, utc_now_iso

logger = logging.getLogger(__name__)
EventHandler = Callable[[Dict[str, Any]], None]


class EventBus:
    """In-memory synchronous domain event bus with wildcard '*' support."""

    def __init__(self) -> None:
        self._subscribers: Dict[str, List[EventHandler]] = {}
        self.recent_events: List[Dict[str, Any]] = []

    def subscribe(self, event_name: str, handler: EventHandler) -> None:
        self._subscribers.setdefault(event_name, []).append(handler)

    def publish(self, event_name: str, payload: Dict[str, Any], tenant_id: str = "default") -> Dict[str, Any]:
        envelope = {
            "id": new_id("evt"),
            "event": event_name,
            "tenant_id": tenant_id,
            "payload": payload,
            "timestamp": utc_now_iso(),
        }
        self.recent_events.append(envelope)
        if len(self.recent_events) > 500:
            self.recent_events = self.recent_events[-500:]
        handlers = list(self._subscribers.get(event_name, [])) + list(self._subscribers.get("*", []))
        for handler in handlers:
            try:
                handler(envelope)
            except Exception:
                logger.exception("Event handler failed for %s", event_name)
        return envelope
