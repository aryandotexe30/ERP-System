from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import smtplib
import ssl
import threading
import time
import urllib.request
from email.message import EmailMessage
from typing import Any, Callable, Dict

logger = logging.getLogger(__name__)

# Outside channels are switched on with environment variables, so no password is ever kept in the database or shown on screen.
SETUP = {
    "email": ("Email", "Needs a mail account: set ERP_SMTP_HOST, ERP_SMTP_FROM and, if it asks for a sign-in, ERP_SMTP_USER and ERP_SMTP_PASSWORD, then restart."),
    "webhook": ("Webhook", "Sends each notice to another program: set ERP_WEBHOOK_URL (https) and ERP_WEBHOOK_SECRET, then restart."),
    "push": ("Phone push", "Needs a phone app, which does not exist yet. The Inbox works in a phone's browser."),
}


def connected(channel: str) -> bool:
    env = os.environ.get
    if channel == "email":
        return bool(env("ERP_SMTP_HOST") and env("ERP_SMTP_FROM"))
    if channel == "webhook":
        return env("ERP_WEBHOOK_URL", "").startswith("https://") and bool(env("ERP_WEBHOOK_SECRET"))
    return False


def send(channel: str, message: Dict[str, Any]) -> None:
    """Deliver one message, or raise."""
    if channel == "email":
        _send_email(message)
    elif channel == "webhook":
        _send_webhook(message)
    else:
        raise RuntimeError(f"No way to send by {channel}")


def _send_email(message: Dict[str, Any]) -> None:
    env = os.environ.get
    mail = EmailMessage()
    mail["From"], mail["To"], mail["Subject"] = env("ERP_SMTP_FROM"), message["recipient"], " ".join(message["subject"].split())
    mail.set_content(message["body"] or message["subject"])
    port, context = int(env("ERP_SMTP_PORT", "587")), ssl.create_default_context()
    if port == 465:
        server: smtplib.SMTP = smtplib.SMTP_SSL(env("ERP_SMTP_HOST", ""), port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(env("ERP_SMTP_HOST", ""), port, timeout=20)
    with server:
        if port != 465:
            server.starttls(context=context)
        if env("ERP_SMTP_USER"):
            server.login(env("ERP_SMTP_USER", ""), env("ERP_SMTP_PASSWORD", ""))
        server.send_message(mail)


def _send_webhook(message: Dict[str, Any]) -> None:
    payload = json.dumps({"id": message["id"], "event": message["event"], "subject": message["subject"], "body": message["body"], "created_at": message["created_at"]}).encode("utf-8")
    signature = hmac.new(os.environ["ERP_WEBHOOK_SECRET"].encode("utf-8"), payload, hashlib.sha256).hexdigest()
    request = urllib.request.Request(os.environ["ERP_WEBHOOK_URL"], data=payload, method="POST", headers={"Content-Type": "application/json", "X-ERP-Signature": f"sha256={signature}"})
    with urllib.request.urlopen(request, timeout=20):
        pass


def start_worker(tick: Callable[[], Any], every_seconds: int = 30) -> bool:
    """Send waiting messages in the background. Runs only when a channel is connected."""
    if not any(connected(c) for c in SETUP):
        return False

    def loop() -> None:
        while True:
            time.sleep(every_seconds)
            try:
                tick()
            except Exception:
                logger.exception("Sending notices failed")

    threading.Thread(target=loop, name="dms-sender", daemon=True).start()
    return True
