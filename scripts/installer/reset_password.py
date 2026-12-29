#!/usr/bin/env python3
"""Set a new password for an app account through Keycloak. Passwords are asked for, never taken as arguments."""
from __future__ import annotations

import getpass
import json
import secrets
import sys
from urllib.parse import quote, urlencode
from urllib.request import ProxyHandler, build_opener

from config import KEYCLOAK_ADMIN, REALM, is_server, url, validate
from state import ROOT, STATE, env_read, env_update, load, quote_env
from verify import browser, report, request

FIRST_USER = "developer-admin"


def keycloak() -> tuple[str, object]:
    """Keycloak's administration address for this install, and an opener that trusts it."""
    if not (STATE / "choices.json").exists():  # a manual setup, without the installer
        return "http://localhost:8180", build_opener(ProxyHandler({}))
    c = validate(load(STATE / "choices.json"))
    if is_server(c):
        return KEYCLOAK_ADMIN, build_opener(ProxyHandler({}))
    return url(c, "keycloak"), browser()[0]


def app() -> tuple[str, object]:
    """The app's address for this install, and an opener that trusts it."""
    if not (STATE / "choices.json").exists():
        return "http://localhost:3000", build_opener(ProxyHandler({}))
    c = validate(load(STATE / "choices.json"))
    return url(c, "app"), browser(is_server(c))[0]


def set_password(opener, base: str, web: dict, username: str, password: str) -> tuple[str, bool]:
    """Returns the account's id, and whether Keycloak ended its sign-ins."""
    status, body, _ = request(opener, base + "/realms/master/protocol/openid-connect/token", data=urlencode({
        "grant_type": "password", "client_id": "admin-cli", "username": web.get("KEYCLOAK_ADMIN_USERNAME", "admin"),
        "password": web.get("KEYCLOAK_ADMIN_PASSWORD", "")}).encode())
    if status != 200:
        raise RuntimeError("The Keycloak administrator in web/.env cannot sign in. Nothing was changed.")
    headers = {"Authorization": "Bearer " + json.loads(body)["access_token"], "Content-Type": "application/json"}
    users = f"{base}/admin/realms/{REALM}/users"
    status, body, _ = request(opener, users + "?" + urlencode({"username": username, "exact": "true"}), headers=headers)
    found = json.loads(body) if status == 200 else []
    if not found:
        raise RuntimeError(f"No account named {username}. Nothing was changed.")
    status, body, _ = request(opener, f"{users}/{found[0]['id']}/reset-password", headers=headers, method="PUT",
                              data=json.dumps({"type": "password", "value": password, "temporary": False}).encode())
    if status != 204:
        raise RuntimeError("Keycloak refused the password; it may break the realm's password policy. Nothing was changed.")
    # Without this, "Sign in" would open the app again without asking for the new password.
    status, _, _ = request(opener, f"{users}/{found[0]['id']}/logout", headers=headers, method="POST", data=b"")
    return found[0]["id"], status == 204


def end_app_sessions(opener, base: str, secret: str, subject: str) -> str:
    """What to tell the person about the sign-ins the app itself keeps."""
    try:
        status, body, _ = request(opener, f"{base}/api/auth/internal/sessions/{quote(subject, safe='')}",
                                  headers={"x-internal-secret": secret}, method="DELETE")
        answer = json.loads(body) if status == 200 else None
    except (OSError, ValueError):
        answer = None
    if not isinstance(answer, dict):
        return "Warning: the app did not sign this account out. Start the app, then reset the password again."
    if not answer.get("sign_in_required", True):
        return "The development stack runs with sign-in off, so it stays open. `just up` asks for the new password."
    return "The account is signed out of the app."


def remember(password: str) -> None:
    """Keep web/.env and the report right for the account the installer verifies with."""
    env_update(ROOT / "web/.env", {"KEYCLOAK_BOOTSTRAP_PASSWORD": password})
    if (STATE / "verification.json").exists() and (STATE / "services.txt").exists():
        report(load(STATE / "verification.json").get("statuses", {}), "Password changed after installation")


def main() -> int:
    if not sys.stdin.isatty():
        raise RuntimeError("Resetting a password needs a terminal.")
    username = input(f"Account [{FIRST_USER}]: ").strip() or FIRST_USER
    password = getpass.getpass("New password (leave empty to generate one): ")
    generated = not password
    if generated:
        password = secrets.token_urlsafe(18)
    elif len(password) < 8:
        raise RuntimeError("Use at least 8 characters. Nothing was changed.")
    elif password != getpass.getpass("Repeat it: "):
        raise RuntimeError("The two passwords differ. Nothing was changed.")
    quote_env(password)  # refuse what web/.env cannot hold before Keycloak is changed
    base, opener = keycloak()
    web = env_read(ROOT / "web/.env")
    subject, keycloak_ended = set_password(opener, base, web, username, password)
    address, app_opener = app()
    signed_out = end_app_sessions(app_opener, address, web.get("RAG_CALLBACK_SECRET", ""), subject)
    if not keycloak_ended:
        signed_out += " Warning: Keycloak kept the sign-in; end it in the Keycloak console."
    if username == FIRST_USER:
        remember(password)
    print(f"Password changed for {username}. {signed_out}")
    if generated:
        print(f"New password: {password}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError, OSError, KeyboardInterrupt) as error:
        print(f"Reset password: {error or 'cancelled'}", file=sys.stderr)
        raise SystemExit(1)
