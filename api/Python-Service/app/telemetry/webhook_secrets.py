"""Per-source Git webhook secrets (@.archcore/code-quality/git-source-handshake.spec.md, clauses 1-4, F5).

Each Git source may have its own webhook secret, generated here and returned once. GitLab sends its
secret verbatim in ``X-Gitlab-Token``, so only the SHA-256 is kept and the web server compares hashes.
GitHub signs the body with HMAC-SHA256, so verifying needs the secret itself: it is kept encrypted with
AES-GCM under the app key (infra/app_secrets.py). Decision:
@.archcore/code-quality/git-webhook-secrets-are-per-source-and-set-up-by-a-handshake.adr.md.
"""
from __future__ import annotations

import re
import hashlib
import secrets
from pathlib import Path
from urllib.parse import urlsplit
from typing import Any

from infra.app_secrets import app_key, decrypt, encrypt

_PURPOSE = "git-webhook"


class WebhookSecretUnavailable(RuntimeError):
    """No app key exists to encrypt or read a GitHub webhook secret."""


def provider_for(source: dict[str, Any]) -> str:
    """``github`` for a github.com ``owner/name`` identity, ``gitlab`` for a ``host/path`` identity."""
    owner = str(source.get("repository") or "").split("/", 1)[0]
    return "gitlab" if "." in owner else "github"


SECRET = re.compile(r"[A-Za-z0-9_-]{32,200}")


def generate_secret(registry: Any, user_id: str, project_id: str) -> str:
    """A new secret for one source, replacing the previous one; the caller shows it once (clauses 1-4)."""
    secret = secrets.token_urlsafe(32)
    store_secret(registry, user_id, project_id, secret)
    return secret


def store_secret(registry: Any, user_id: str, project_id: str, secret: str, hook_id: str | None = None) -> None:
    """Keep ``secret`` for the source the way its provider needs (clauses 1-2), with the provider's hook id when the
    handshake registered it (clause 12)."""
    if not isinstance(secret, str) or not SECRET.fullmatch(secret):
        raise ValueError("A webhook secret is 32-200 URL-safe characters.")
    source = registry.get_git_source(user_id, project_id)
    if source is None:
        raise LookupError("No Git source is configured for this project.")
    if provider_for(source) == "gitlab":
        stored = {"secret_sha256": hashlib.sha256(secret.encode()).hexdigest(), "secret_enc": None}
    else:
        key = app_key(registry.root)
        if key is None:
            raise WebhookSecretUnavailable("No app key is available to encrypt a GitHub webhook secret. "
                                           "Set APP_SECRETS_KEY or make the API data directory writable.")
        stored = {"secret_sha256": None, "secret_enc": encrypt(key, secret, _PURPOSE)}
    if not registry.set_webhook_secret(user_id, project_id, **stored, hook_id=hook_id):
        raise LookupError("No Git source is configured for this project.")


def verification_material(source: dict[str, Any] | None, root: Path | None = None) -> dict[str, str] | None:
    """What the web server needs to verify a webhook for ``source``, or None to fall back (clause 7)."""
    if not source:
        return None
    if source.get("webhook_secret_sha256"):
        return {"provider": "gitlab", "secret_sha256": source["webhook_secret_sha256"]}
    if source.get("webhook_secret_enc"):
        if root is None:
            from telemetry.registry import default_registry

            root = default_registry().root
        key = app_key(root)
        secret = decrypt(key, source["webhook_secret_enc"], _PURPOSE) if key else None
        return {"provider": "github", "secret": secret} if secret else None
    return None


ADDRESS_SETTING = "git_webhook_address"


def validate_address(value: object) -> str:
    """The address GitLab or GitHub calls (clause 16): an absolute HTTP(S) URL with no credentials,
    query or fragment, returned without a trailing slash."""
    invalid = ValueError("Enter the webhook address as an absolute URL such as https://dia.example.com.")
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise invalid
    text = value.strip()
    parts = urlsplit(text)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password \
            or parts.query or parts.fragment or any(c.isspace() for c in text):
        raise invalid
    return text.rstrip("/")


def webhook_address(registry: Any) -> dict[str, Any]:
    """The saved address, or ``url: None`` when the web server should use its configured default."""
    stored = registry.get_runtime_setting(ADDRESS_SETTING)
    value = stored.get("value") if stored else None
    url = value.get("url") if isinstance(value, dict) else None
    return {"url": url if isinstance(url, str) else None, "updated_at": stored.get("updated_at") if stored else None}


def save_webhook_address(registry: Any, value: object, updated_by: str) -> dict[str, Any]:
    url = None if value is None else validate_address(value)
    registry.set_runtime_setting(ADDRESS_SETTING, {"url": url, "updated_by": updated_by[:512]})
    return webhook_address(registry)
