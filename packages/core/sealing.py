"""Encrypts a secret, such as a provider key, before it is stored.

The program runs without extra packages and Python's own library has no cipher, so this uses HMAC-SHA256 in counter
mode and then a second HMAC over the result (encrypt, then authenticate). The secret it derives its keys from is kept
outside the database, so a copy or backup of the database alone does not reveal the secret.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets

_VERSION = "v1."


def _derive(secret: str, purpose: str, tenant_id: str) -> bytes:
    return hmac.new(secret.encode(), f"ai_assistant|{purpose}|{tenant_id}".encode(), hashlib.sha256).digest()


def _mask(key: bytes, nonce: bytes, data: bytes) -> bytes:
    stream = b"".join(hmac.new(key, nonce + n.to_bytes(8, "big"), hashlib.sha256).digest() for n in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, stream))


def seal(secret: str, tenant_id: str, text: str) -> str:
    nonce = secrets.token_bytes(16)
    hidden = nonce + _mask(_derive(secret, "encrypt", tenant_id), nonce, text.encode())
    tag = hmac.new(_derive(secret, "check", tenant_id), hidden, hashlib.sha256).digest()
    return _VERSION + base64.b64encode(tag + hidden).decode()


def unseal(secret: str, tenant_id: str, sealed: str) -> str:
    """The text, or ValueError when it was changed or sealed with another secret."""
    try:
        raw = base64.b64decode(sealed[len(_VERSION):], validate=True)
    except binascii.Error:
        raise ValueError("Not readable") from None
    tag, hidden = raw[:32], raw[32:]
    good = hmac.new(_derive(secret, "check", tenant_id), hidden, hashlib.sha256).digest()
    if not sealed.startswith(_VERSION) or not hmac.compare_digest(tag, good):
        raise ValueError("Not readable")
    return _mask(_derive(secret, "encrypt", tenant_id), hidden[:16], hidden[16:]).decode()
