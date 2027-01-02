from __future__ import annotations

import hashlib
import hmac
import math
import secrets
import threading
import time
from typing import Callable, Dict, List, Tuple

FORGET_AFTER = 15 * 60  # seconds without a wrong try
LONGEST_WAIT = 60
FREE_TRIES = 5  # for one email from one place
FREE_TRIES_ANYWHERE = 50  # for one email from all places together
MOST_KEYS = 10_000


class SignInPace:
    """Makes repeated wrong sign-ins wait: 5 seconds, then twice as long each time, up to a minute.

    Nobody is locked out. Tries made during a wait are refused without counting, so they don't make it longer. A browser
    that has signed in before is counted on its own, so other people's wrong tries never make its owner wait.
    Counts are kept in memory, per server process.
    """

    def __init__(self, secret: str, now: Callable[[], float] = time.monotonic) -> None:
        self._secret, self._now = secret.encode("utf-8"), now
        self._lock = threading.Lock()
        self._wrong: Dict[str, Tuple[int, float]] = {}  # key -> how many wrong tries, and when the last one was

    def _sign(self, tenant_id: str, email: str, device: str) -> str:
        return hmac.new(self._secret, "\n".join(("sign-in device", tenant_id, email, device)).encode("utf-8"), hashlib.sha256).hexdigest()

    def new_device(self, tenant_id: str, email: str) -> str:
        """A mark for a browser that has just signed in. It proves nothing else and gives no access."""
        device = secrets.token_urlsafe(12)
        return f"{device}.{self._sign(tenant_id, email.lower().strip(), device)}"

    def _keys(self, tenant_id: str, email: str, place: str, mark: str) -> List[Tuple[str, int]]:
        device, _, signature = mark.partition(".")
        if device and hmac.compare_digest(signature.encode("utf-8"), self._sign(tenant_id, email, device).encode("utf-8")):
            keys = [("\n".join(("device", tenant_id, email, device)), FREE_TRIES)]
        else:
            keys = [("\n".join(("place", tenant_id, email, place)), FREE_TRIES), ("\n".join(("anywhere", tenant_id, email)), FREE_TRIES_ANYWHERE)]
        return [(hashlib.sha256(key.encode("utf-8")).hexdigest(), free) for key, free in keys]

    def begin(self, tenant_id: str, email: str, place: str, mark: str = "") -> int:
        """Seconds to wait, or 0 to go on. A try counts as wrong from the start, so many at once can't slip through."""
        now = self._now()
        with self._lock:
            keys = self._keys(tenant_id, email.lower().strip(), place, mark)
            wait = 0.0
            for key, free in keys:
                count, last = self._wrong.get(key, (0, now))
                if now - last > FORGET_AFTER:
                    del self._wrong[key]
                elif count >= free:
                    wait = max(wait, last + min(LONGEST_WAIT, 5 * 2 ** min(count - free, 10)) - now)
            if wait > 0:
                return math.ceil(wait)
            for key, _ in keys:
                self._wrong[key] = (self._wrong.get(key, (0, now))[0] + 1, now)
            if len(self._wrong) > MOST_KEYS:
                self._tidy(now)
        return 0

    def _tidy(self, now: float) -> None:
        """Drop what is old, then the lowest counts, so a flood of made-up emails can't wipe a high count."""
        kept = sorted((x for x in self._wrong.items() if now - x[1][1] <= FORGET_AFTER), key=lambda x: x[1], reverse=True)
        self._wrong = dict(kept[: MOST_KEYS * 9 // 10])

    def succeeded(self, tenant_id: str, email: str, place: str, mark: str = "") -> None:
        """The try that begin() counted was right after all."""
        with self._lock:
            for key, free in self._keys(tenant_id, email.lower().strip(), place, mark):
                if free == FREE_TRIES:
                    self._wrong.pop(key, None)
                elif key in self._wrong:
                    count, last = self._wrong[key]
                    self._wrong[key] = (count - 1, last)
