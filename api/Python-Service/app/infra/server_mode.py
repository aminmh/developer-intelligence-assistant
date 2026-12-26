"""Server mode: DIA on a public server (@.archcore/installation/public-server-mode.spec.md).

``APP_DEPLOYMENT_MODE=production`` turns it on. The API then refuses to start with a secret that is missing, a known
default or too short (clause 6, F1). An unknown mode counts as server mode, and also stops the start.
"""
from __future__ import annotations

import os

# Values the repository ships in its examples and Compose defaults; everybody can read them.
KNOWN_DEFAULTS = frozenset({"password", "admin", "telemetry-local-dev-only"})
KNOWN_PLACEHOLDERS = ("change-me", "replace-with", "generate-")
SIGNING_KEY = 32
PASSWORD = 16
REQUIRED = {
    "APP_SECRETS_KEY": SIGNING_KEY,
    "UPLOAD_TOKEN_SECRET": SIGNING_KEY,
    "DOWNLOAD_TOKEN_SECRET": SIGNING_KEY,
    "RAG_CALLBACK_SECRET": SIGNING_KEY,
    "NEO4J_PASSWORD": PASSWORD,
    "AWS_SECRET_ACCESS_KEY": PASSWORD,
    "TELEMETRY_CLICKHOUSE_PASSWORD": PASSWORD,
}
# The name to correct in api/.env, where Compose gives the container another one.
_ENV_FILE_NAME = {"AWS_SECRET_ACCESS_KEY": "MINIO_ROOT_PASSWORD"}


class UnsafeServerConfiguration(RuntimeError):
    """The API must not serve a public address with these settings; the message names them, never their values."""


def deployment_mode() -> str:
    """Return the explicit application deployment mode, failing closed on unknown values."""
    value = os.environ.get("APP_DEPLOYMENT_MODE", "developer").strip().lower()
    return value if value in {"developer", "production"} else "invalid"


def server_mode() -> bool:
    return deployment_mode() != "developer"


def refuse_unsafe_start() -> None:
    """Raise before the API serves anything, when server mode is on and a secret is unsafe."""
    if deployment_mode() == "invalid":
        raise UnsafeServerConfiguration("APP_DEPLOYMENT_MODE must be developer or production.")
    if not server_mode():
        return
    problems = [f"{_ENV_FILE_NAME.get(name, name)} {problem}" for name, minimum in REQUIRED.items()
                if (problem := secret_problem(os.environ.get(name, ""), minimum))]
    if problems:
        raise UnsafeServerConfiguration("DIA does not start in server mode. Correct these settings in api/.env: "
                                        + "; ".join(problems) + ".")


def secret_problem(value: str, minimum: int) -> str | None:
    """Why this secret is unsafe on a public server; None when it is not. The installer asks the same question."""
    value = value.strip()
    if not value:
        return "is missing"
    if value.lower() in KNOWN_DEFAULTS or value.lower().startswith(KNOWN_PLACEHOLDERS):
        return "is a published default"
    return f"is shorter than {minimum} characters" if len(value) < minimum else None
