"""Per-project tokens for uploading Excimer profiles, derived from the internal secret.

An instrumented app must not hold the API's internal secret: it unlocks the whole internal API. The app gets this
token instead, which is only valid for the profiles of its own project. Nothing is stored: the token is recomputed
from the internal secret, so rotating the secret revokes every token, and the secret cannot be recovered from one.
"""
from __future__ import annotations

import hashlib
import hmac
import os

_LABEL = b"developer-assistant:profile-upload:v1:"


def profile_token(project_id: str, secret: str | None = None) -> str | None:
    """The upload token for one project, or None when the internal secret is not configured."""
    secret = os.environ.get("RAG_CALLBACK_SECRET", "") if secret is None else secret
    if not secret or len(secret) < 32:
        return None
    return hmac.new(secret.encode(), _LABEL + project_id.encode(), hashlib.sha256).hexdigest()


def is_profile_token(provided: str, project_id: str) -> bool:
    expected = profile_token(project_id)
    return bool(expected and provided and hmac.compare_digest(provided.encode(), expected.encode()))


if __name__ == "__main__":  # used by the setup script inside the API container: python -m telemetry.profile_tokens PROJECT_ID
    import sys

    from telemetry.snapshot import validate_project_id

    if len(sys.argv) != 2:
        raise SystemExit("Usage: python -m telemetry.profile_tokens PROJECT_ID")
    validate_project_id(sys.argv[1])
    token = profile_token(sys.argv[1])
    if not token:
        raise SystemExit("The internal secret is not configured in the API container.")
    print(token)
