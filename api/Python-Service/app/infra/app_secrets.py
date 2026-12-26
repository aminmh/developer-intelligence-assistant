"""Encryption of the secrets DIA keeps itself, such as webhook secrets and connector tokens.

AES-GCM under the app key. The key comes from ``APP_SECRETS_KEY``, else from a key file generated once in the given
data directory (mode 0600). In server mode only ``APP_SECRETS_KEY`` counts, so a copy of the data directory does not
hold the key (@.archcore/installation/public-server-mode.spec.md clause 8). ``purpose`` is authenticated with the
value: text encrypted for one purpose cannot be read as another.
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
from pathlib import Path

from infra.server_mode import server_mode

KEY_FILE = "app-secrets.key"
_NONCE_BYTES = 12


def app_key(root: Path) -> bytes | None:
    """32 bytes from ``APP_SECRETS_KEY`` (any length, hashed), else the key file, created when missing."""
    configured = os.environ.get("APP_SECRETS_KEY", "")
    if configured:
        return hashlib.sha256(configured.encode()).digest()
    if server_mode():
        return None
    path = Path(root) / KEY_FILE
    try:
        if not path.exists():
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(secrets.token_bytes(32))
        data = path.read_bytes()
    except FileExistsError:  # another process created it first
        data = path.read_bytes()
    except OSError:
        return None
    return data if len(data) == 32 else None


def encrypt(key: bytes, plaintext: str, purpose: str) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(_NONCE_BYTES)
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plaintext.encode(), purpose.encode())).decode()


def decrypt(key: bytes, token: str, purpose: str) -> str | None:
    """The plaintext, or None when the key, the purpose or the stored text is not the one it was encrypted with."""
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        raw = base64.b64decode(token)
        return AESGCM(key).decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], purpose.encode()).decode()
    except (InvalidTag, ValueError):
        return None
