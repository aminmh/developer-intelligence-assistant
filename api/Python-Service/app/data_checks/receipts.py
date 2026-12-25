"""Verify what the Runtime helper signed. A result counts only for the user, application and operation it names.

The helper signs with a key derived from the shared secret under its own label, so a receipt of another feature is
never valid here.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any

KEY_LABEL = b"devassistant-data-check-result-v1"
LIFETIME = 120
# A developer reads a preview and fills in the package form before they use it.
_LIFETIMES = {"preview": 30 * 60}
_FIELDS = {"operation", "summary", "provenance", "sub", "origin", "expires_at", "receipt"}


class InvalidReceipt(ValueError):
    """The result is not a valid, current result of this user. Nothing in it may be stored."""


def lifetime(operation: str) -> int:
    return _LIFETIMES.get(operation, LIFETIME)


def sign(envelope: dict[str, Any], secret: str) -> str:
    key = hmac.new(secret.encode(), KEY_LABEL, hashlib.sha256).digest()
    text = json.dumps(envelope, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()


def verify(payload: dict[str, Any], *, operation: str, user: str, origin: str) -> str:
    """The receipt, once the signature and everything it is bound to are right."""
    secret = os.environ.get("RAG_CALLBACK_SECRET", "")
    if len(secret) < 32:
        raise InvalidReceipt("Data check signing is not configured.")
    if set(payload) != _FIELDS or not isinstance(payload["receipt"], str):
        raise InvalidReceipt("Send the complete signed result.")
    try:
        expected = sign({key: value for key, value in payload.items() if key != "receipt"}, secret)
    except (ValueError, TypeError, RecursionError):
        raise InvalidReceipt("The signature of this result is not valid.") from None
    if not hmac.compare_digest(payload["receipt"].encode("utf-8", "replace"), expected.encode()):
        raise InvalidReceipt("The signature of this result is not valid.")
    expires, now = payload["expires_at"], time.time()
    if type(expires) is not int or not now < expires <= now + lifetime(operation) + 5:
        raise InvalidReceipt("This result has expired. Run the check again.")
    if not origin or payload["origin"] != origin or payload["sub"] != user or payload["operation"] != operation:
        raise InvalidReceipt("This result belongs to another user, application or operation.")
    return expected
