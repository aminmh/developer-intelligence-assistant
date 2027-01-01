#!/usr/bin/env python3
"""Interactive local Docker Runtime setup using Gum in a terminal."""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import base64
import hmac
import html
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "api"
CERT_DIR = API / "telemetry-dev" / "host" / "certs"
ENV_FILE = API / ".env"
LABEL_PREFIX = "com.devassistant.telemetry."
LABELS = {
    "enabled": LABEL_PREFIX + "enabled",
    "project": LABEL_PREFIX + "project",
    "environment": LABEL_PREFIX + "environment",
    "commit": LABEL_PREFIX + "commit",
    "service": LABEL_PREFIX + "service",
}
SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
COMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
REVISION = re.compile(r"^rev_[0-9a-f]{32}$")
_ENV_REVISION_LINE = re.compile(r"(?m)^(INDEXER_REVISION_ID=)(.*)$")
_ENV_RESOURCE_LINE = re.compile(r"(?m)^OTEL_RESOURCE_ATTRIBUTES=.*$")
_RESOURCE_REVISION = re.compile(r"(indexer\.revision_id=)(rev_[0-9a-f]{32})")
HELPER_HOST = os.environ.get("RUNTIME_HELPER_BIND", "127.0.0.1")
HELPER_PORT = 47831
HELPER_COMMAND_TIMEOUT_SECONDS = 600
TERMINAL_OPERATION_START_TIMEOUT_SECONDS = 30
TERMINAL_OPERATION_TIMEOUT_SECONDS = 3600
LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS = 120
import live_views_local
from runtime_stack import compose_env

LIVE_SITES = live_views_local.LiveSites(Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "devassistant" / "runtime" / "live-sites.json")
HELPER_STATE: dict = {"status": "idle", "message": "Ready", "updated": time.time()}
HELPER_LOCK = threading.Lock()
HELPER_USED_TOKENS: set[str] = set()
# Bumped whenever helper endpoints change; the root justfile restarts an older helper.
HELPER_API_VERSION = 50
APPROVAL_TIMEOUT_SECONDS = 300
SETUP_PLAN_TTL_SECONDS = 600
# Previews created by the browser wizard, keyed by a single-use plan ID (only the latest is kept).
SETUP_PLANS: dict[str, dict] = {}
LIVE_SETUP_PLANS: dict[str, dict] = {}   # Live screens setup previews: single-use, the latest only, ten minutes


class ApprovalCancelled(RuntimeError):
    """The operator explicitly cancelled a grouped approval dialog."""


class GumError(RuntimeError):
    """A Gum prompt or its terminal could not be run."""


class ApprovalUnavailable(RuntimeError):
    """No desktop dialog can be shown on this computer."""


class NotificationUnavailable(RuntimeError):
    """This computer cannot show a desktop notification."""


class SetupInputError(ValueError):
    """A setup choice from the browser or terminal is invalid."""


def state_path() -> Path:
    """The single recovery file older versions wrote; it is migrated into ``setups/`` on first use."""
    base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    return base / "devassistant" / "runtime" / "local-setup.json"


def setups_dir() -> Path:
    return state_path().parent / "setups"


def host_state_path() -> Path:
    return state_path().parent / "host.json"


def record_key(project_id: object, environment: object) -> str:
    """A setup's identity. ``@`` cannot appear in a project ID or environment, so two setups never collide."""
    return f"{project_id}@{environment}"


def state_key(state: dict) -> str:
    return record_key(state.get("project_id") or "unknown", state.get("environment") or "unknown")


def record_path(key: str) -> Path:
    return setups_dir() / f"{key}.json"


def _load_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot read setup state at {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RuntimeError(f"Cannot read setup state at {path}: not a JSON object")
    return value


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix="setup-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def migrate_legacy_state() -> None:
    """Move an old single ``local-setup.json`` into ``setups/`` unchanged, and keep its shared host facts."""
    legacy = state_path()
    if not legacy.exists():
        return
    state = _load_json(legacy)
    target = record_path(state_key(state))
    if target.exists():
        raise RuntimeError(f"Cannot migrate {legacy}: {target} already exists. Keep the one you need and delete the other.")
    _write_json_atomic(target, state)
    if not host_state_path().exists() and (state.get("fingerprint") or state.get("certificates_created")):
        _write_json_atomic(host_state_path(), {"certificates_created": bool(state.get("certificates_created")),
                                               "fingerprint": state.get("fingerprint")})
    legacy.unlink()


def list_states() -> list[dict]:
    """Every recorded setup, oldest name first."""
    migrate_legacy_state()
    folder = setups_dir()
    return [_load_json(path) for path in sorted(folder.glob("*.json"))] if folder.is_dir() else []


def read_state(project_id: str | None = None, environment: str | None = None) -> dict | None:
    """One setup by project and environment; with neither, the only setup (None when there are none or several)."""
    states = list_states()
    if project_id is None and environment is None:
        return states[0] if len(states) == 1 else None
    return next((item for item in states if state_key(item) == record_key(project_id, environment)), None)


def read_host_state() -> dict:
    path = host_state_path()
    return _load_json(path) if path.exists() else {}


def shared_secret() -> bytes:
    value = os.environ.get("RAG_CALLBACK_SECRET", "")
    if not value:
        env_path = API / ".env"
        if env_path.is_file():
            for line in env_path.read_text().splitlines():
                if line.startswith("RAG_CALLBACK_SECRET="):
                    value = line.split("=", 1)[1].strip().strip("\"'")
                    break
    if len(value) < 32:
        raise RuntimeError("Runtime helper authorization is unavailable: configure the shared RAG_CALLBACK_SECRET in api/.env and web/.env.")
    return value.encode()


def helper_secret() -> bytes:
    return hmac.new(shared_secret(), b"devassistant-runtime-helper-v1", hashlib.sha256).digest()


def helper_origin() -> str:
    value = os.environ.get("WEB_ORIGIN", "")
    if not value:
        env_path = ROOT / "web" / ".env"
        if env_path.is_file():
            for line in env_path.read_text().splitlines():
                if line.startswith("WEB_ORIGIN="):
                    value = line.split("=", 1)[1].strip().strip("\"'")
                    break
    return value or "http://localhost:3000"


def verify_helper_token(token: str, origin: str, *, operation: str | None = None,
                        project_id: str | None = None, target_id: str | None = None,
                        unscoped: bool = False) -> bool:
    try:
        head, body, signature = token.split(".")
        expected = base64.urlsafe_b64encode(hmac.new(helper_secret(), f"{head}.{body}".encode(), hashlib.sha256).digest()).decode().rstrip("=")
        if not hmac.compare_digest(expected, signature): return False
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return (claims.get("aud") == "runtime-helper" and claims.get("origin") == origin
                and isinstance(claims.get("exp"), (int, float)) and claims["exp"] >= time.time()
                and (operation is None or claims.get("operation") == operation)
                and (project_id is None or claims.get("project_id") == project_id)
                and (target_id is None or claims.get("target_id") == target_id)
                and (not unscoped or (claims.get("operation") is None and claims.get("project_id") is None)))
    except (ValueError, OSError, RuntimeError, json.JSONDecodeError):
        return False


def resolve_ssh_config_target(payload: dict) -> dict:
    host = payload.get("host")
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,252}", host):
        raise ValueError("Enter a valid SSH host or alias from ~/.ssh/config.")
    command = ["ssh", "-G"]
    try:
        port = int(payload.get("ssh_port", 22))
    except (TypeError, ValueError) as exc:
        raise ValueError("SSH port must be between 1 and 65535.") from exc
    if not 1 <= port <= 65535:
        raise ValueError("SSH port must be between 1 and 65535.")
    if port != 22:
        command.extend(["-p", str(port)])
    user = payload.get("ssh_user", "")
    if user:
        if not isinstance(user, str) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}\$?", user):
            raise ValueError("Enter a valid Linux SSH account name.")
        command.extend(["-l", user])
    command.append(host)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("OpenSSH configuration could not be read on this desktop.") from exc
    if result.returncode:
        raise RuntimeError("OpenSSH could not resolve this host alias. Check ~/.ssh/config.")
    options = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition(" ")
        options[key.lower()] = value.strip()
    if options.get("proxyjump", "none") != "none" or options.get("proxycommand", "none") != "none":
        raise ValueError("This Runtime tunnel requires a directly reachable SSH host; SSH ProxyJump and ProxyCommand aliases are not supported yet.")
    hostname = options.get("hostname")
    resolved_user = options.get("user")
    try:
        resolved_port = int(options.get("port", "22"))
    except ValueError as exc:
        raise RuntimeError("OpenSSH returned an invalid configured SSH port.") from exc
    if not hostname or not resolved_user or not 1 <= resolved_port <= 65535:
        raise RuntimeError("OpenSSH did not return a usable host, user, and port.")
    return {"alias": host, "host": hostname, "ssh_user": resolved_user, "ssh_port": resolved_port}


DESKTOP_VARIABLES = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS")


def adopt_desktop_session() -> None:
    """A helper started over SSH borrows the desktop session, for its approval dialog and keyring."""
    if not sys.platform.startswith("linux") or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return
    try:
        shown = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return
    for line in shown.stdout.splitlines() if shown.returncode == 0 else []:
        name, _, value = line.partition("=")
        if name in DESKTOP_VARIABLES and value:
            os.environ.setdefault(name, value)


def serve_helper() -> None:
    adopt_desktop_session()
    import runtime_ssh_credentials as ssh_credentials

    try:
        ssh_credentials.reload_credentials()
    except Exception:
        # Keep the helper available so the Settings UI can explain unlock/retry.
        pass

    class Handler(BaseHTTPRequestHandler):
        server_version = "RuntimeSetupHelper/1"

        def _json(self, status: int, data: dict) -> None:
            payload = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            origin = self.headers.get("Origin", "")
            allowed = helper_origin()
            if origin == allowed:
                self.send_header("Access-Control-Allow-Origin", allowed)
                self.send_header("Vary", "Origin")
            elif self.path in {"/health", "/live-views", "/live-views/lookup"} and live_views_local.extension_origin(origin):
                self.send_header("Access-Control-Allow-Origin", origin)      # the Live screens extension checks the helper is up
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(payload)

        def _authorized(self, *, operation: str | None = None,
                        project_id: str | None = None, target_id: str | None = None,
                        unscoped: bool = False) -> bool:
            origin = self.headers.get("Origin", "")
            allowed = helper_origin()
            host = self.headers.get("Host", "")
            if origin != allowed or host not in {
                    f"127.0.0.1:{HELPER_PORT}", f"localhost:{HELPER_PORT}",
                    f"host.docker.internal:{HELPER_PORT}"}:
                return False
            scheme, _, authority = origin.partition("://")
            if scheme not in {"http", "https"} or not authority or authority.startswith("["):
                return False
            token = self.headers.get("Authorization", "")
            return token.startswith("Bearer ") and verify_helper_token(
                token[7:], origin, operation=operation, project_id=project_id,
                target_id=target_id, unscoped=unscoped)

        def _consume_authorization(self) -> bool:
            token_id = hashlib.sha256(self.headers.get("Authorization", "").encode()).hexdigest()
            with HELPER_LOCK:
                if token_id in HELPER_USED_TOKENS:
                    return False
                HELPER_USED_TOKENS.add(token_id)
            return True

        def _read_json(self, limit: int) -> dict | None:
            length = self.headers.get("Content-Length", "0")
            if not length.isdigit() or int(length) > limit:
                return None
            try:
                body = json.loads(self.rfile.read(int(length)) or b"{}")
            except (ValueError, json.JSONDecodeError):
                return None
            return body if isinstance(body, dict) else None

        def _data_check(self, operation: str) -> None:
            """Describe a database or run one saved check in it. The answer can hold sample rows, so it is never logged."""
            import runtime_data_checks
            if not self._authorized(operation=runtime_data_checks.PREFIX + operation):
                return self._json(403, {"detail": "Data check authorization is invalid or expired."})
            body = self._read_json(runtime_data_checks.MAX_REQUEST)
            if body is None:
                return self._json(400, {"detail": "Invalid data check request."})
            try:
                result = runtime_data_checks.handle(operation, body, self.headers.get("Authorization", "")[7:],
                                                    self.headers.get("Origin", ""), sys.modules[__name__])
            except runtime_data_checks.SchemaError as exc:
                return self._json(exc.status, {"detail": str(exc)})
            except Exception:
                return self._json(422, {"detail": "The data check failed. Check Docker, SSH access, and the container database client configuration."})
            return self._json(200, result)

        def _setup_wizard_step(self) -> None:
            """Read-only steps of the browser setup wizard. Nothing here changes files or containers."""
            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(8192)
            if body is None:
                return self._json(400, {"detail": "Invalid Runtime setup request."})
            with HELPER_LOCK:
                if HELPER_STATE["status"] in {"starting", "running"}:
                    return self._json(409, {"detail": "A Runtime operation is already running. Wait for it to finish."})
            try:
                blocker, _ = setup_blocker()
                if blocker:
                    return self._json(409, {"detail": blocker})
                yaml_module()
                if self.path == "/compose-projects":
                    return self._json(200, {"projects": [
                        {key: item[key] for key in ("name", "status", "directory", "files")}
                        for item in discover_projects() if isinstance(item.get("name"), str) and SLUG.fullmatch(item["name"])]})
                project = find_compose_project(body.get("project_name"))
                details = compose_project_details(project)
                if self.path == "/compose-project":
                    return self._json(200, {"name": project["name"], "directory": project["directory"],
                                            "files": project["files"], **details})
                commit = body.get("commit") or details["commit"]
                plan = build_setup_plan(project, details["services"], body.get("services"),
                                        body.get("project_id"), body.get("environment"), commit, body.get("revision_id"))
            except SetupInputError as exc:
                return self._json(400, {"detail": str(exc)})
            except (RuntimeError, OSError) as exc:
                return self._json(422, {"detail": str(exc)})
            plan_id = secrets.token_urlsafe(24)
            with HELPER_LOCK:
                SETUP_PLANS.clear()
                SETUP_PLANS[plan_id] = {"plan": plan, "expires": time.time() + SETUP_PLAN_TTL_SECONDS}
            return self._json(200, {
                "plan_id": plan_id, "expires_in": SETUP_PLAN_TTL_SECONDS,
                "compose_project": plan["project"]["name"], "services": plan["services"],
                "project_id": plan["project_id"], "environment": plan["environment"], "commit": plan["commit"],
                "certificates": plan["certificates"], "changes": plan["changes"],
                "approval_items": plan["approval_items"], "instrumentation": plan["instrumentation"],
                "app_env_file": plan["app_env"]["path"] if plan.get("app_env") else None})

        def _live_setup_plan(self) -> None:
            """Preview a Live screens setup patch in a checkout folder the developer chooses. Changes nothing."""
            import live_setup_local

            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(live_setup_local.MAX_DIFF_BYTES + 4096)
            if body is None:
                return self._json(400, {"detail": "Invalid Live setup request."})
            try:
                plan = live_setup_local.plan_live_setup(body.get("project_id"), body.get("diff"),
                                                        choose=live_setup_local.choose_checkout)
            except live_setup_local.LiveSetupError as exc:
                return self._json(422, {"detail": str(exc)})
            plan_id = secrets.token_urlsafe(24)
            with HELPER_LOCK:
                LIVE_SETUP_PLANS.clear()
                LIVE_SETUP_PLANS[plan_id] = {"plan": plan, "expires": time.time() + SETUP_PLAN_TTL_SECONDS}
            return self._json(200, {"plan_id": plan_id, "expires_in": SETUP_PLAN_TTL_SECONDS,
                                    **{key: plan[key] for key in ("project_id", "folder", "files", "git")}})

        def _live_setup_probe(self) -> None:
            """Ask a back end's browser relay for its snippet and send it a test view, from this computer. Reads one
            address the page names; changes no file and needs no approval dialog."""
            import live_setup_probe

            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(4096)
            if body is None:
                return self._json(400, {"detail": "Invalid Live setup request."})
            try:
                return self._json(200, live_setup_probe.probe(body.get("backend"), body.get("session_cookie") or "jwt"))
            except live_setup_probe.ProbeError as exc:
                return self._json(422, {"detail": str(exc)})

        def _live_setup_apply(self) -> None:
            """Apply the previewed Live setup patch after the native approval (single-use token and preview)."""
            import live_setup_local

            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(4096)
            plan_id = body.get("plan_id") if body else None
            if not isinstance(plan_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", plan_id):
                return self._json(400, {"detail": "Invalid Live setup preview."})
            if not self._consume_authorization():
                return self._json(403, {"detail": "This authorization was already used."})
            with HELPER_LOCK:
                entry = LIVE_SETUP_PLANS.pop(plan_id, None)
            if entry is None or entry["expires"] < time.time():
                return self._json(410, {"detail": "This preview expired or was already used. Review the changes again."})
            try:
                return self._json(200, live_setup_local.apply_live_setup(entry["plan"], approve=helper_approval))
            except (ApprovalCancelled, ApprovalUnavailable) as exc:
                return self._json(409, {"detail": str(exc)})
            except live_setup_local.LiveSetupError as exc:
                return self._json(422, {"detail": str(exc)})

        def _notify(self) -> None:
            """Show one Runtime alert on this desktop (.archcore/runtime-telemetry/runtime-performance-alerts.spec.md)."""
            if not self._authorized(operation="runtime-notify"):
                return self._json(403, {"detail": "Notification authorization is invalid or expired."})
            body = self._read_json(4096)
            title, text = (body or {}).get("title"), (body or {}).get("text")
            if not isinstance(title, str) or not title.strip() or not isinstance(text, str):
                return self._json(400, {"detail": "Invalid notification."})
            if not self._consume_authorization():
                return self._json(403, {"detail": "This notification authorization was already used."})
            try:
                native_notification(title, text)
            except NotificationUnavailable as exc:
                return self._json(503, {"detail": str(exc)})
            return self._json(200, {"shown": True})

        def _working_tree_grant(self) -> None:
            """Choose, approve and start syncing a folder for a grant the web app created."""
            import working_tree_sync

            body = self._read_json(4096)
            if body is None:
                return self._json(400, {"detail": "Invalid working-tree grant request."})
            project_id, grant_id = body.get("project_id"), body.get("grant_id")
            if not isinstance(project_id, str) or not isinstance(grant_id, str) or not self._authorized(
                    operation="working-tree-grant", project_id=project_id, target_id=grant_id):
                return self._json(403, {"detail": "Working-tree sync authorization is invalid or expired."})
            if not self._consume_authorization():
                return self._json(403, {"detail": "This working-tree authorization was already used."})
            try:
                result = working_tree_sync.add_grant(project_id, grant_id, body.get("grant_token"),
                                                     helper_origin(), native_approval)
            except (ApprovalCancelled, ApprovalUnavailable) as exc:
                return self._json(409, {"detail": str(exc)})
            except (working_tree_sync.SyncError, RuntimeError, OSError) as exc:
                return self._json(422, {"detail": str(exc)})
            return self._json(200, result)

        def do_OPTIONS(self) -> None:
            origin = self.headers.get("Origin", "")
            if self.path in {"/live-views", "/live-views/lookup", "/health"} and live_views_local.extension_origin(origin):
                self.send_response(204)                                       # only an extension's worker is granted a preflight
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Max-Age", "600")
                return self.end_headers()
            if origin != helper_origin():
                return self._json(403, {"detail": "Invalid browser origin."})
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Max-Age", "60")
            self.end_headers()

        def _live_views(self) -> None:
            """Views from the Live screens extension. Always 204: a caller learns nothing about why a batch was dropped."""
            origin = self.headers.get("Origin", "")
            length = self.headers.get("Content-Length", "0")
            if not live_views_local.extension_origin(origin) or not self.headers.get("Content-Type", "").lower().startswith("application/json"):
                return self._json(403, {"detail": "Only the Live screens extension may send views."})
            body = self.rfile.read(int(length)) if length.isdigit() and int(length) <= live_views_local.MAX_BODY_BYTES else b""
            live_views_local.handle_views(body, origin, LIVE_SITES)
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.end_headers()

        def _live_view_lookup(self) -> None:
            """Which project a page belongs to, for the extension's component inspector. Answers an extension on this
            computer only: the helper may listen on all interfaces, and another machine can send any Origin."""
            if self.client_address[0] not in {"127.0.0.1", "::1", "::ffff:127.0.0.1"} or not live_views_local.extension_origin(self.headers.get("Origin", "")):
                return self._json(403, {"detail": "Only the Live screens extension on this computer may look up a site."})
            found = LIVE_SITES.lookup(live_views_local.site_key((self._read_json(4096) or {}).get("origin")))
            site = {"project_id": found[0]["project_id"], "revision_id": found[0]["revision_id"]} if found else {"project_id": None}
            return self._json(200, {**site, "app_address": helper_origin()})   # an extension that is not connected yet offers it

        def _live_view_site(self) -> None:
            """Register a site for the extension: its host, the front end's project and revision, and route templates."""
            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(400_000)
            try:
                return self._json(200, LIVE_SITES.register((body or {}).get("host"), (body or {}).get("project_id"),
                                                           (body or {}).get("revision_id"), (body or {}).get("templates")))
            except ValueError as exc:
                return self._json(422, {"detail": str(exc)})

        def _live_view_sites(self) -> None:
            """The registered sites, so the Live tab can show what is tracked after a page reload."""
            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            return self._json(200, {"sites": LIVE_SITES.listing()})

        def _live_view_site_remove(self) -> None:
            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            body = self._read_json(4096) or {}
            return self._json(200, {"removed": LIVE_SITES.remove(body.get("host"))})

        def do_POST(self) -> None:
            if self.path == "/live-views/site/remove":
                return self._live_view_site_remove()
            if self.path == "/live-views/sites":
                return self._live_view_sites()
            if self.path == "/live-views":
                return self._live_views()
            if self.path == "/live-views/lookup":
                return self._live_view_lookup()
            if self.path == "/live-views/site":
                return self._live_view_site()
            if self.path in {"/runtime-schema/discover", "/runtime-schema/extract", "/runtime-schema/associate", "/runtime-schema/ssh-scan"}:
                import runtime_schema
                body = self._read_json(16384)
                operation = self.path.rsplit("/", 1)[-1]
                if body is None:
                    return self._json(400, {"detail": "Invalid Runtime schema request."})
                if not self._authorized(operation="runtime-schema-" + operation):
                    return self._json(403, {"detail": "Runtime schema authorization is invalid or expired."})
                try:
                    result = runtime_schema.handle(operation, body, self.headers.get("Authorization", "")[7:],
                                                   self.headers.get("Origin", ""), sys.modules[__name__])
                except runtime_schema.SchemaError as exc:
                    return self._json(exc.status, {"detail": str(exc)})
                except Exception:
                    return self._json(422, {"detail": "Runtime catalog inspection failed. Check Docker, SSH access, and the container database client configuration."})
                return self._json(200, result)
            if self.path in {"/runtime-data-checks/describe", "/runtime-data-checks/check", "/runtime-data-checks/preview"}:
                return self._data_check(self.path.rsplit("/", 1)[-1])
            if self.path == "/working-tree/grant":
                return self._working_tree_grant()
            if self.path == "/notify":
                return self._notify()
            if self.path in {"/code-quality-github", "/code-quality-github-use"}:
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 12 * 1024:
                    return self._json(400, {"detail": "Invalid GitHub source credential request."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                    if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                            or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                        raise ValueError
                except (ValueError, json.JSONDecodeError):
                    return self._json(400, {"detail": "Invalid GitHub source credential identity."})
                use = self.path == "/code-quality-github-use"
                operation = "code-quality-github-fetch" if use else "code-quality-github-manage"
                if not self._authorized(operation=operation, project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "GitHub source credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This GitHub source credential authorization has already been used."})
                try:
                    if use:
                        token = ssh_credentials.use_github_token_for_fetch(target_id)
                        return self._json(200, {"token": token})
                    if body.get("action") == "save":
                        result = ssh_credentials.save_github_token(target_id, body.get("token"))
                    elif body.get("action") == "status":
                        result = ssh_credentials.github_token_status(target_id)
                    else:
                        raise ValueError("Choose save or status.")
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The GitHub token operation could not complete."})
            if self.path in {"/code-quality-outline", "/code-quality-outline-use"}:
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 12 * 1024:
                    return self._json(400, {"detail": "Invalid Outline credential request."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                    if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                            or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                        raise ValueError
                except (ValueError, json.JSONDecodeError):
                    return self._json(400, {"detail": "Invalid Outline credential identity."})
                use = self.path == "/code-quality-outline-use"
                operation = "code-quality-outline-fetch" if use else "code-quality-outline-manage"
                if not self._authorized(operation=operation, project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "Outline credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Outline credential authorization has already been used."})
                try:
                    if use:
                        return self._json(200, {"token": ssh_credentials.use_outline_token(target_id)})
                    if body.get("action") == "save":
                        result = ssh_credentials.save_outline_token(target_id, body.get("token"))
                    elif body.get("action") == "status":
                        result = ssh_credentials.outline_token_status(target_id)
                    else:
                        raise ValueError("Choose save or status.")
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The Outline token operation could not complete."})
            if self.path in {"/code-quality-sentry", "/code-quality-sentry-use"}:
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 12 * 1024:
                    return self._json(400, {"detail": "Invalid Sentry credential request."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                    if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                            or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                        raise ValueError
                except (ValueError, json.JSONDecodeError):
                    return self._json(400, {"detail": "Invalid Sentry credential identity."})
                use = self.path == "/code-quality-sentry-use"
                operation = "code-quality-sentry-fetch" if use else "code-quality-sentry-manage"
                if not self._authorized(operation=operation, project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "Sentry credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Sentry credential authorization has already been used."})
                try:
                    if use:
                        return self._json(200, {"token": ssh_credentials.use_sentry_token(target_id)})
                    if body.get("action") == "save":
                        result = ssh_credentials.save_sentry_token(target_id, body.get("token"))
                    elif body.get("action") == "status":
                        result = ssh_credentials.sentry_token_status(target_id)
                    else:
                        raise ValueError("Choose save or status.")
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The Sentry token operation could not complete."})
            if self.path in {"/code-quality-sonarqube", "/code-quality-sonarqube-use"}:
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 12 * 1024:
                    return self._json(400, {"detail": "Invalid SonarQube credential request."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                    if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                            or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                        raise ValueError
                except (ValueError, json.JSONDecodeError):
                    return self._json(400, {"detail": "Invalid SonarQube credential identity."})
                use = self.path == "/code-quality-sonarqube-use"
                operation = "code-quality-sonarqube-fetch" if use else "code-quality-sonarqube-manage"
                if not self._authorized(operation=operation, project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "SonarQube credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This SonarQube credential authorization has already been used."})
                try:
                    if use:
                        return self._json(200, {"token": ssh_credentials.use_sonarqube_token(target_id)})
                    if body.get("action") == "save":
                        result = ssh_credentials.save_sonarqube_token(target_id, body.get("token"))
                    elif body.get("action") == "status":
                        result = ssh_credentials.sonarqube_token_status(target_id)
                    else:
                        raise ValueError("Choose save or status.")
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The SonarQube token operation could not complete."})
            if self.path in {"/code-quality-bearer", "/code-quality-bearer-use"}:
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 12 * 1024:
                    return self._json(400, {"detail": "Invalid Code Quality credential request."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    if not isinstance(body, dict):
                        raise ValueError
                    target_id = body.get("target_id")
                    if not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id):
                        raise ValueError
                except (ValueError, json.JSONDecodeError):
                    return self._json(400, {"detail": "Invalid Code Quality target identity."})
                if self.path == "/code-quality-bearer-use":
                    if not self._authorized(operation="code-quality-benchmark-use", target_id=target_id):
                        return self._json(403, {"detail": "Benchmark credential authorization is invalid or expired."})
                    if not self._consume_authorization():
                        return self._json(403, {"detail": "This benchmark credential authorization has already been used."})
                    try:
                        token = ssh_credentials.use_bearer_token_for_benchmark(target_id)
                        return self._json(200, {"token": token})
                    except ssh_credentials.CredentialStoreError as exc:
                        return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                    except ValueError as exc:
                        return self._json(422, {"detail": str(exc)})
                if not self._authorized(operation="code-quality-bearer-manage", target_id=target_id):
                    return self._json(403, {"detail": "Code Quality credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Code Quality credential authorization has already been used."})
                try:
                    if body.get("action") == "save":
                        result = ssh_credentials.save_bearer_token(target_id, body.get("token"))
                    elif body.get("action") == "status":
                        result = ssh_credentials.bearer_token_status(target_id)
                    else:
                        raise ValueError("Choose save or status.")
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The Bearer token could not be saved to the OS credential store."})
            if self.path == "/runtime-ssh-config":
                if not self._authorized(unscoped=True):
                    return self._json(403, {"detail": "Runtime credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Runtime SSH configuration authorization has already been used."})
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 4096:
                    return self._json(400, {"detail": "Provide an SSH host or alias to resolve."})
                try:
                    payload = json.loads(self.rfile.read(int(length)))
                    if not isinstance(payload, dict):
                        raise ValueError("Provide an SSH host or alias to resolve.")
                    return self._json(200, resolve_ssh_config_target(payload))
                except ValueError as exc:
                    return self._json(422, {"detail": str(exc)})
                except RuntimeError as exc:
                    return self._json(503, {"detail": str(exc)})
            if self.path == "/runtime-ssh-credentials":
                if not self._authorized(unscoped=True):
                    return self._json(403, {"detail": "Runtime credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Runtime credential authorization has already been used."})
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 70 * 1024:
                    return self._json(400, {"detail": "Provide a valid SSH key and optional passphrase."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    if not isinstance(body, dict):
                        raise ValueError("Provide a valid SSH key and optional passphrase.")
                    if body.get("action") == "reload":
                        ssh_credentials.reload_credentials()
                        return self._json(200, ssh_credentials.credential_status())
                    result = ssh_credentials.save_credentials(body.get("private_key"), body.get("passphrase", ""))
                    return self._json(200, result)
                except (ValueError, ssh_credentials.CredentialStoreError) as exc:
                    status = 423 if isinstance(exc, ssh_credentials.CredentialStoreError) and exc.locked else 422
                    return self._json(status, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The SSH credential could not be saved. Unlock the OS keyring and retry."})
            if self.path in {"/compose-projects", "/compose-project", "/setup/plan"}:
                return self._setup_wizard_step()
            if self.path == "/live-setup/plan":
                return self._live_setup_plan()
            if self.path == "/live-setup/apply":
                return self._live_setup_apply()
            if self.path == "/live-setup/probe":
                return self._live_setup_probe()
            if self.path not in {"/setup/apply", "/cleanup", "/remove-project-containers", "/instrumentation/install", "/instrumentation/install-extension", "/instrumentation/install-index-hook"}:
                return self._json(404, {"detail": "Not found."})
            if not self._authorized(): return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
            if self.path in {"/setup/apply", "/cleanup", "/instrumentation/install", "/instrumentation/install-extension", "/instrumentation/install-index-hook"} and not self._authorized(unscoped=True):
                return self._json(403, {"detail": "This authorization is not valid for Runtime setup or cleanup."})
            project_id = None
            plan_id = None
            cleanup_target: tuple[str, str] | None = None
            install_request: dict | None = None
            if self.path == "/instrumentation/install-extension":
                body = self._read_json(4096)
                if body is None or not isinstance(body.get("project_name"), str) or not SLUG.fullmatch(body["project_name"]):
                    return self._json(400, {"detail": "Choose a Compose project."})
                install_request = {"project_name": body["project_name"]}
            if self.path == "/instrumentation/install-index-hook":
                body = self._read_json(4096)
                if body is None or not all(isinstance(body.get(key), str) and SLUG.fullmatch(body[key]) for key in ("project_name", "project_id")):
                    return self._json(400, {"detail": "Choose a Compose project and a project ID."})
                install_request = {"project_name": body["project_name"], "project_id": body["project_id"]}
            if self.path == "/instrumentation/install":
                body = self._read_json(4096)
                if body is None:
                    return self._json(400, {"detail": "Invalid Runtime operation request."})
                install_request = {"project_name": body.get("project_name"), "project_id": body.get("project_id"),
                                   "version": body.get("version") or DEFAULT_INDEXR_VERSION}
                if not (isinstance(install_request["project_name"], str) and SLUG.fullmatch(install_request["project_name"])
                        and isinstance(install_request["project_id"], str) and SLUG.fullmatch(install_request["project_id"])
                        and isinstance(install_request["version"], str) and PACKAGE_VERSION.fullmatch(install_request["version"])):
                    return self._json(400, {"detail": "Choose a Compose project, a project ID and a version such as ^0.1.1."})
            if self.path == "/cleanup":
                body = self._read_json(4096)
                if body is None:
                    return self._json(400, {"detail": "Invalid Runtime operation request."})
                chosen = (body.get("project_id"), body.get("environment"))
                if chosen != (None, None):
                    if not all(isinstance(item, str) and SLUG.fullmatch(item) for item in chosen):
                        return self._json(400, {"detail": "Invalid Runtime project or environment."})
                    cleanup_target = chosen  # the setup to clean up; the status stays unscoped, unlike container removal
            if self.path in {"/setup/apply", "/remove-project-containers"}:
                body = self._read_json(4096)
                if body is None:
                    return self._json(400, {"detail": "Invalid Runtime operation request."})
                if self.path == "/setup/apply":
                    plan_id = body.get("plan_id")
                    if not isinstance(plan_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", plan_id):
                        return self._json(400, {"detail": "Invalid setup preview."})
                else:
                    project_id = body.get("project_id")
                    if not isinstance(project_id, str) or not SLUG.fullmatch(project_id):
                        return self._json(400, {"detail": "Invalid Runtime project ID."})
                    if not self._authorized(operation="runtime-local-container-removal", project_id=project_id):
                        return self._json(403, {"detail": "Runtime removal authorization is not scoped to this project."})
            plan = None
            token_id = hashlib.sha256(self.headers.get("Authorization", "").encode()).hexdigest()
            with HELPER_LOCK:
                if token_id in HELPER_USED_TOKENS:
                    return self._json(403, {"detail": "This Runtime setup authorization has already been used."})
                if HELPER_STATE["status"] in {"starting", "running"}:
                    return self._json(409, {"detail": "A Runtime operation is already running. Wait for it to finish before starting another."})
                if plan_id is not None:
                    entry = SETUP_PLANS.pop(plan_id, None)
                    if entry is None or entry["expires"] < time.time():
                        return self._json(410, {"detail": "This setup preview expired or was already used. Review the changes again."})
                    plan = entry["plan"]
                HELPER_USED_TOKENS.add(token_id)
                action = ("cleanup" if self.path == "/cleanup" else
                          "install extension" if self.path == "/instrumentation/install-extension" else
                          "install index hook" if self.path == "/instrumentation/install-index-hook" else
                          "install library" if self.path == "/instrumentation/install" else
                          "remove local containers" if self.path == "/remove-project-containers" else "setup")
                HELPER_STATE.update(status="starting", message=f"Starting Runtime {action}", updated=time.time())
                for key in ("project_id", "removed_count", "target_count", "already_absent", "failed_containers", "awaiting_approval", "code", "registry"):
                    HELPER_STATE.pop(key, None)
                if project_id is not None:
                    HELPER_STATE["project_id"] = project_id
            def execute() -> None:
                with HELPER_LOCK: HELPER_STATE.update(status="running", message=f"Runtime {action} is running", updated=time.time())
                try:
                    result = run_helper_operation(action, project_id=project_id, plan=plan, cleanup_target=cleanup_target, install=install_request)
                    outcome = result.get("status", "complete") if isinstance(result, dict) else "complete"
                    message = result.get("message", f"Runtime {action} completed") if isinstance(result, dict) else f"Runtime {action} completed"
                    with HELPER_LOCK:
                        HELPER_STATE.update(status=outcome, message=message, updated=time.time())
                        if isinstance(result, dict):
                            HELPER_STATE.update({key: result[key] for key in
                                ("project_id", "removed_count", "target_count", "already_absent", "failed_containers", "code", "registry")
                                if key in result})
                except Exception as exc:
                    with HELPER_LOCK:
                        message = str(exc)
                        cancelled = isinstance(exc, ApprovalCancelled) or "cancel" in message.lower() or "not approved" in message.lower()
                        HELPER_STATE.update(status="cancelled" if cancelled else "error", message=message, updated=time.time())
            threading.Thread(target=execute, name="runtime-setup", daemon=True).start()
            return self._json(202, {"status": "starting"})

        def do_GET(self) -> None:
            if self.path == "/health": return self._json(200, {
                "ok": True, "api_version": HELPER_API_VERSION, "helper_bind": HELPER_HOST,
                "live_views": {key: live_views_local.STATS[key] for key in ("received", "forwarded", "failed", "last_error", "via")},
            })
            if self.path == "/runtime-ssh-credentials":
                if not self._authorized(unscoped=True):
                    return self._json(403, {"detail": "Runtime credential authorization is invalid or expired."})
                return self._json(200, ssh_credentials.credential_status())
            if self.path not in {"/status", "/setup-state"}: return self._json(404, {"detail": "Not found."})
            if self.path == "/setup-state":
                if not self._authorized(unscoped=True):
                    return self._json(403, {"detail": "Runtime setup authorization is invalid or expired."})
                try:
                    setups = [{"phase": saved.get("phase", "incomplete"), "project_id": saved.get("project_id"),
                               "environment": saved.get("environment"), "commit": saved.get("commit"),
                               "revision_id": saved.get("revision_id") or (saved.get("app_env") or {}).get("revision_id"),
                               "compose_project": (saved.get("project") or {}).get("name") if isinstance(saved.get("project"), dict) else None,
                               "services": saved.get("services", [])} for saved in list_states()]
                    if not setups: return self._json(200, {"configured": False, "setups": []})
                    # The first setup's fields stay at the top level for pages that show only one.
                    return self._json(200, {"configured": True, "setups": setups, **setups[0]})
                except RuntimeError as exc:
                    return self._json(500, {"detail": str(exc)})
            with HELPER_LOCK: state = dict(HELPER_STATE)
            project_id = state.get("project_id")
            if project_id:
                authorized = self._authorized(operation="runtime-local-container-removal", project_id=project_id)
            else:
                authorized = self._authorized(unscoped=True)
            if not authorized:
                return self._json(403, {"detail": "Runtime operation status authorization is invalid or expired."})
            return self._json(200, state)

        def do_DELETE(self) -> None:
            if self.path == "/code-quality-sentry":
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 2 * 1024:
                    return self._json(400, {"detail": "Invalid Sentry credential identity."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                except (ValueError, json.JSONDecodeError):
                    project_id = target_id = None
                if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                        or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                    return self._json(400, {"detail": "Invalid Sentry credential identity."})
                if not self._authorized(operation="code-quality-sentry-manage", project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "Sentry credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Sentry credential authorization has already been used."})
                try:
                    return self._json(200, ssh_credentials.remove_sentry_token(target_id))
                except ssh_credentials.CredentialStoreError as exc:
                    return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The Sentry token could not be removed from the OS credential store."})
            if self.path == "/code-quality-sonarqube":
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 2 * 1024:
                    return self._json(400, {"detail": "Invalid SonarQube credential identity."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                except (ValueError, json.JSONDecodeError):
                    project_id = target_id = None
                if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                        or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                    return self._json(400, {"detail": "Invalid SonarQube credential identity."})
                if not self._authorized(operation="code-quality-sonarqube-manage", project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "SonarQube credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This SonarQube credential authorization has already been used."})
                try:
                    return self._json(200, ssh_credentials.remove_sonarqube_token(target_id))
                except ssh_credentials.CredentialStoreError as exc:
                    return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The SonarQube token could not be removed from the OS credential store."})
            if self.path == "/code-quality-outline":
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 2 * 1024:
                    return self._json(400, {"detail": "Invalid Outline credential identity."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                except (ValueError, json.JSONDecodeError):
                    project_id = target_id = None
                if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                        or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                    return self._json(400, {"detail": "Invalid Outline credential identity."})
                if not self._authorized(operation="code-quality-outline-manage", project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "Outline credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Outline credential authorization has already been used."})
                try:
                    return self._json(200, ssh_credentials.remove_outline_token(target_id))
                except ssh_credentials.CredentialStoreError as exc:
                    return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                except Exception:
                    return self._json(503, {"detail": "The Outline token could not be removed from the OS credential store."})
            if self.path == "/code-quality-github":
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 2048:
                    return self._json(400, {"detail": "Invalid GitHub source credential identity."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    project_id = body.get("project_id") if isinstance(body, dict) else None
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                except (ValueError, json.JSONDecodeError):
                    project_id = target_id = None
                if (not isinstance(project_id, str) or not SLUG.fullmatch(project_id)
                        or not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id)):
                    return self._json(400, {"detail": "Invalid GitHub source credential identity."})
                if not self._authorized(operation="code-quality-github-manage", project_id=project_id, target_id=target_id):
                    return self._json(403, {"detail": "GitHub source credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This GitHub source credential authorization has already been used."})
                try:
                    return self._json(200, ssh_credentials.remove_github_token(target_id))
                except ssh_credentials.CredentialStoreError as exc:
                    return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                except ValueError as exc:
                    return self._json(422, {"detail": str(exc)})
            if self.path == "/code-quality-bearer":
                length = self.headers.get("Content-Length", "0")
                if not length.isdigit() or not 1 <= int(length) <= 2048:
                    return self._json(400, {"detail": "Invalid Code Quality target identity."})
                try:
                    body = json.loads(self.rfile.read(int(length)))
                    target_id = body.get("target_id") if isinstance(body, dict) else None
                except (ValueError, json.JSONDecodeError):
                    target_id = None
                if not isinstance(target_id, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", target_id):
                    return self._json(400, {"detail": "Invalid Code Quality target identity."})
                if not self._authorized(operation="code-quality-bearer-manage", target_id=target_id):
                    return self._json(403, {"detail": "Code Quality credential authorization is invalid or expired."})
                if not self._consume_authorization():
                    return self._json(403, {"detail": "This Code Quality credential authorization has already been used."})
                try:
                    return self._json(200, ssh_credentials.remove_bearer_token(target_id))
                except ssh_credentials.CredentialStoreError as exc:
                    return self._json(423 if exc.locked else 503, {"detail": str(exc)})
                except ValueError as exc:
                    return self._json(422, {"detail": str(exc)})
            if self.path != "/runtime-ssh-credentials":
                return self._json(404, {"detail": "Not found."})
            if not self._authorized(unscoped=True):
                return self._json(403, {"detail": "Runtime credential authorization is invalid or expired."})
            if not self._consume_authorization():
                return self._json(403, {"detail": "This Runtime credential authorization has already been used."})
            try:
                return self._json(200, ssh_credentials.remove_credentials())
            except ssh_credentials.CredentialStoreError as exc:
                status = 423 if exc.locked else 503
                return self._json(status, {"detail": str(exc)})

        def log_message(self, _format: str, *_args) -> None: return

    try:
        helper_secret()
        server = ThreadingHTTPServer((HELPER_HOST, HELPER_PORT), Handler)
        import working_tree_sync
        if working_tree_sync.read_grants():
            working_tree_sync.start_watcher()  # resume folders granted before a restart
    except OSError as exc:
        raise RuntimeError(f"Cannot bind Runtime setup helper to {HELPER_HOST}:{HELPER_PORT}: {exc}") from exc
    print(f"Runtime setup helper listening on http://{HELPER_HOST}:{HELPER_PORT}")
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    server.serve_forever(poll_interval=0.5)
    server.server_close()


def write_record(state: dict) -> None:
    _write_json_atomic(record_path(state_key(state)), state)


def delete_record(state: dict) -> None:
    record_path(state_key(state)).unlink(missing_ok=True)


def write_host_state(value: dict | None) -> None:
    if value is None:
        host_state_path().unlink(missing_ok=True)
    else:
        _write_json_atomic(host_state_path(), value)


def gum_executable() -> str:
    executable = shutil.which("gum")
    if not executable:
        raise GumError("Runtime setup requires Gum. Install Gum, then restart the Runtime helper with 'just up'.")
    return executable


def terminal_device() -> str:
    return "CON" if os.name == "nt" else "/dev/tty"


def terminal_streams() -> tuple[object, object, int | None]:
    if sys.stdin.isatty() and sys.stderr.isatty():
        return sys.stdin, sys.stderr, None
    try:
        descriptor = os.open(terminal_device(), os.O_RDWR)
    except OSError as exc:
        raise GumError(f"Could not open the Runtime terminal for Gum: {exc}. Run 'just up' from a terminal session.") from exc
    if not os.isatty(descriptor):
        os.close(descriptor)
        raise GumError("Runtime setup needs an interactive terminal. Run 'just up' from a terminal session.")
    return descriptor, descriptor, descriptor


def _run_gum(args: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    """Run Gum against the host terminal, even when the helper's standard streams are redirected."""
    command = [gum_executable(), *args]
    terminal_input, terminal_error, owned_descriptor = terminal_streams()
    try:
        return subprocess.run(command, stdin=terminal_input, stdout=subprocess.PIPE, stderr=terminal_error,
                              text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GumError(f"Gum prompt timed out after {timeout} seconds.") from exc
    finally:
        if owned_descriptor is not None:
            os.close(owned_descriptor)


def _gum_cancelled(result: subprocess.CompletedProcess, label: str) -> None:
    if result.returncode in {1, 130, 143}:
        raise ApprovalCancelled(f"Runtime {label} was cancelled in Gum.")
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise GumError(f"Gum {label} failed (exit {result.returncode}){': ' + detail if detail else '.'}")


def gum_choose(items: list[str], *, title: str, multi: bool = False) -> list[str]:
    if not items:
        return []
    args = ["choose", "--height", "12", "--header", title, "--cursor", "› ",
            "--cursor.foreground", "213", "--selected.foreground", "255"]
    if multi:
        args.extend(["--no-limit", "--ordered", "--selected-prefix", "☑ ", "--unselected-prefix", "☐ "])
    args.extend(items)
    result = _run_gum(args)
    _gum_cancelled(result, "selection")
    return [choice for choice in result.stdout.splitlines() if choice]


def gum_input(text: str, default: str = "") -> str:
    args = ["input", "--header", text, "--width", "80"]
    if default:
        args.extend(["--value", default])
    result = _run_gum(args)
    _gum_cancelled(result, "input")
    return (result.stdout or "").rstrip("\r\n")


def gum_confirm(text: str) -> bool:
    result = _run_gum(["confirm", "--affirmative", "Continue", "--negative", "Cancel", text])
    if result.returncode in {130, 143}:
        raise ApprovalCancelled("Runtime confirmation was cancelled in Gum.")
    if result.returncode == 1:
        return False
    _gum_cancelled(result, "confirmation")
    return True


def required_approval(title: str, items: list[str], summary: str = "") -> None:
    """Require explicit continuation; checklist boxes are optional acknowledgements."""
    if not items:
        return
    header = f"{title} · x toggles acknowledgements; Enter continues or Esc cancels"
    if summary:
        header = f"{header}\n{summary}"
    gum_choose(items, title=header, multi=True)


def prompt(text: str, default: str | None = None) -> str:
    answer = gum_input(text, default=default or "")
    return answer.strip() or (default or "")


def confirm(text: str) -> bool:
    return gum_confirm(text)


def require_terminal() -> None:
    gum_executable()
    terminal_input, _, owned_descriptor = terminal_streams()
    del terminal_input
    if owned_descriptor is not None:
        os.close(owned_descriptor)


def docker_socket_group_id(socket_path: Path) -> str:
    # Docker Desktop and OrbStack expose the host socket inside Linux containers
    # as root:root, even when the host socket has a different group ID.
    if sys.platform == "darwin":
        return "0"
    return str(socket_path.stat().st_gid)


def run_reporting(args: list[str], on_line, *, cwd: Path | None = None, env: dict | None = None,
                  timeout: float = HELPER_COMMAND_TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    """Run a command, hand each output line to ``on_line`` as it appears, and return the whole output like ``run``."""
    try:
        process = subprocess.Popen(args, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required command not found: {args[0]}") from exc
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        process.kill()

    timer = threading.Timer(timeout, stop)
    timer.start()
    lines: list[str] = []
    try:
        for line in process.stdout:
            lines.append(line)
            try:
                on_line(line.rstrip("\n"))
            except Exception:  # progress is a courtesy; never let it stop the command
                pass
        process.wait()
    finally:
        timer.cancel()
    if timed_out.is_set():
        raise RuntimeError(f"Command timed out after {timeout:g} seconds: {args[0]}")
    return subprocess.CompletedProcess(args, process.returncode, stdout="".join(lines), stderr="")


_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def report_setup_progress(prefix: str):
    """A line callback that shows a setup script's current step (``▸ …``) and its ``state:`` lines as the helper's status."""
    def on_line(line: str) -> None:
        text = _ANSI.sub("", line).strip()
        if not (text.startswith("▸") or text.startswith("state:") or text.startswith("✓") or text.startswith("still ")):
            return
        text = text.lstrip("▸ ").strip()
        with HELPER_LOCK:
            if HELPER_STATE.get("status") in {"starting", "running"}:
                HELPER_STATE.update(message=f"{prefix}: {text}", updated=time.time())
    return on_line


def run(args: list[str], *, cwd: Path | None = None, env: dict | None = None,
        capture: bool = False, check: bool = True,
        timeout: float = HELPER_COMMAND_TIMEOUT_SECONDS, on_line=None) -> subprocess.CompletedProcess:
    if on_line is not None:
        result = run_reporting(args, on_line, cwd=cwd, env=env, timeout=timeout)
        if check and result.returncode:
            raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(args)}\n{(result.stdout or '').strip()}")
        return result
    try:
        result = subprocess.run(args, cwd=cwd, env=env, text=True,
                                stdout=subprocess.PIPE if capture else None,
                                stderr=subprocess.PIPE if capture else None, check=False,
                                timeout=timeout)
    except FileNotFoundError as exc:
        raise RuntimeError(f"Required command not found: {args[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Command timed out after {timeout:g} seconds: {args[0]}") from exc
    if check and result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(args)}\n{detail}")
    return result


def local_docker_command_prefix(*, timeout: float | None = None) -> list[str]:
    """Pin Docker commands to a local Unix socket or Windows named pipe."""
    command_timeout = timeout if timeout is not None else LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS
    docker_host = os.environ.get("DOCKER_HOST", "").strip()
    if docker_host:
        endpoint = docker_host
    else:
        context_name = os.environ.get("DOCKER_CONTEXT", "").strip()
        if not context_name:
            context_name = run(["docker", "context", "show"], capture=True,
                               timeout=command_timeout).stdout.strip()
        if not context_name:
            raise RuntimeError("A local Docker context could not be identified.")
        try:
            contexts = json.loads(run(["docker", "context", "inspect", context_name], capture=True,
                                      timeout=command_timeout).stdout)
            endpoint = contexts[0]["Endpoints"]["docker"]["Host"]
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError):
            raise RuntimeError("The selected Docker context could not be verified as local.") from None
    if not isinstance(endpoint, str):
        raise RuntimeError("The selected Docker endpoint could not be verified as local.")
    scheme, separator, socket_path = endpoint.partition("://")
    is_local_socket = separator and scheme.lower() == "unix" and socket_path.startswith("/")
    is_local_named_pipe = separator and scheme.lower() == "npipe" and socket_path.startswith("/")
    if not (is_local_socket or is_local_named_pipe):
        raise RuntimeError("The selected Docker endpoint is not local. Switch to a local socket or named-pipe context and retry.")
    # Pin every following command to the endpoint that was just validated so
    # a concurrent Docker context switch cannot redirect a mutation.
    return ["docker", "--host", endpoint]


def inspect_local_runtime_container(docker: list[str], container_id: str) -> dict | None:
    """Read and validate one container without exposing Docker errors to the UI."""
    result = run(docker + ["inspect", "--format", "{{json .}}", container_id], capture=True, check=False,
                 timeout=LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
    if result.returncode:
        detail = (result.stderr or "").lower()
        if "no such object" in detail or "not found" in detail:
            return None
        raise RuntimeError("Docker could not inspect a local Runtime container.")
    try:
        record = json.loads(result.stdout)
        if isinstance(record, list):
            record = record[0]
        if not isinstance(record, dict) or record.get("Id") != container_id:
            raise ValueError
        labels = record.get("Config", {}).get("Labels") or {}
        if not isinstance(labels, dict):
            labels = {}
        return {
            "container_id": container_id,
            "enabled": labels.get(LABELS["enabled"]) == "true",
            "project_id": labels.get(LABELS["project"]),
            "running": bool(record.get("State", {}).get("Running")),
        }
    except (IndexError, AttributeError, TypeError, ValueError, json.JSONDecodeError):
        raise RuntimeError("Docker returned unreadable metadata for a local container.") from None


def discover_local_runtime_containers(docker: list[str], project_id: str) -> list[dict]:
    result = run(docker + ["ps", "--all", "--quiet", "--no-trunc",
                           "--filter", f"label={LABELS['enabled']}=true",
                           "--filter", f"label={LABELS['project']}={project_id}"], capture=True,
                 timeout=LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
    containers = []
    for container_id in dict.fromkeys(line.strip() for line in result.stdout.splitlines() if line.strip()):
        record = inspect_local_runtime_container(docker, container_id)
        if record and record["enabled"] and record["project_id"] == project_id:
            containers.append(record)
    return containers


def remove_project_containers(project_id: str, approve=None) -> dict:
    """Stop and remove only this project's opted-in containers on the local daemon."""
    if approve is None:
        require_terminal()
    docker = local_docker_command_prefix()
    targets = discover_local_runtime_containers(docker, project_id)
    if not targets:
        return {"status": "complete", "project_id": project_id, "removed_count": 0,
                "target_count": 0, "already_absent": 0, "failed_containers": [],
                "message": f"No matching local Runtime containers were found for {project_id}; nothing was changed."}

    running_count = sum(bool(item["running"]) for item in targets)
    stopped_count = len(targets) - running_count
    approval_item = (f"Stop and remove {len(targets)} local containers for project {project_id} "
                     f"({running_count} running, {stopped_count} stopped). Container writable-layer data will be lost.")
    summary = (f"Project: {project_id}\nLocal Docker endpoint: verified socket or named pipe\n"
               f"Matching containers: {len(targets)}\n"
               "Only exact Runtime-enabled and project labels are in scope. Images, volumes, Runtime history, and remote hosts remain.")
    (approve or required_approval)("Remove local Runtime containers", [approval_item], summary=summary)

    approved_ids = {item["container_id"] for item in targets}
    current = discover_local_runtime_containers(docker, project_id)
    added_ids = {item["container_id"] for item in current} - approved_ids
    if added_ids:
        return {"status": "error", "project_id": project_id, "removed_count": 0,
                "target_count": len(targets), "already_absent": 0,
                "failed_containers": sorted(added_ids),
                "message": "New matching local containers appeared after approval. Nothing was removed; refresh and approve again."}

    removed = []
    already_absent = 0
    failures = []
    for container_id in sorted(approved_ids):
        try:
            before_stop = inspect_local_runtime_container(docker, container_id)
            if before_stop is None:
                already_absent += 1
                continue
            if not before_stop["enabled"] or before_stop["project_id"] != project_id:
                failures.append(container_id)
                continue
            if before_stop["running"]:
                stopped = run(docker + ["stop", container_id], capture=True, check=False,
                              timeout=LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
                if stopped.returncode:
                    failures.append(container_id)
                    continue
            before_remove = inspect_local_runtime_container(docker, container_id)
            if before_remove is None:
                already_absent += 1
                continue
            if not before_remove["enabled"] or before_remove["project_id"] != project_id:
                failures.append(container_id)
                continue
            removed_result = run(docker + ["rm", container_id], capture=True, check=False,
                                 timeout=LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
            if removed_result.returncode:
                failures.append(container_id)
                continue
            removed.append(container_id)
        except RuntimeError:
            failures.append(container_id)

    if failures:
        return {"status": "error", "project_id": project_id, "removed_count": len(removed),
                "target_count": len(targets), "already_absent": already_absent,
                "failed_containers": failures,
                "message": f"Removed {len(removed)} of {len(targets)} approved local containers for {project_id}; "
                           f"{len(failures)} could not be safely removed. Refresh and retry."}
    return {"status": "complete", "project_id": project_id, "removed_count": len(removed),
            "target_count": len(targets), "already_absent": already_absent,
            "failed_containers": [],
            "message": f"Removed {len(removed)} local containers for {project_id}; "
                       f"{already_absent} were already absent. Runtime history and remote containers were preserved."}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def yaml_module():
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("Local setup needs PyYAML in the Python 3 environment. Install it with: python3 -m pip install -r api/telemetry-dev/requirements.txt") from exc
    return yaml


def yaml_services(text: str) -> dict:
    yaml = yaml_module()
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise RuntimeError(f"Compose YAML cannot be safely edited: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise RuntimeError("Compose file has no top-level services mapping")
    return data["services"]


def yaml_node(text: str):
    yaml = yaml_module()
    try:
        return yaml.compose(text)
    except yaml.YAMLError as exc:
        raise RuntimeError(f"Compose YAML cannot be safely edited: {exc}") from exc


def map_pair(node, key: str):
    yaml = yaml_module()
    if not isinstance(node, yaml.MappingNode):
        return None
    for key_node, value_node in node.value:
        if isinstance(key_node, yaml.ScalarNode) and key_node.value == key:
            return key_node, value_node
    return None


def line_offset(text: str, line: int) -> int:
    lines = text.splitlines(keepends=True)
    return sum(len(value) for value in lines[:min(line, len(lines))])


def line_indent(node, fallback: int) -> int:
    yaml = yaml_module()
    if isinstance(node, yaml.MappingNode):
        columns = [key.start_mark.column for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
        if columns:
            return min(columns)
    if isinstance(node, yaml.SequenceNode):
        # Scalar marks in block sequences point after the dash and its space.
        columns = [max(0, item.start_mark.column - 2) for item in node.value]
        if columns:
            return min(columns)
    return fallback


def child_indent_step(node, parent_column: int) -> int:
    yaml = yaml_module()
    if isinstance(node, yaml.MappingNode):
        columns = [key.start_mark.column for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
        if columns and min(columns) > parent_column:
            return min(columns) - parent_column
    return 2


def add_service_labels(text: str, service: str, values: dict[str, str]) -> str:
    """Patch only YAML scalar spans, preserving comments and unrelated formatting."""
    yaml = yaml_module()
    root = yaml_node(text)
    services_pair = map_pair(root, "services")
    service_pair = map_pair(services_pair[1], service) if services_pair else None
    if not service_pair:
        return text
    service_node = service_pair[1]
    if not isinstance(service_node, yaml.MappingNode) or service_node.flow_style:
        raise RuntimeError(f"Service {service} is not a block mapping; refusing an unsafe edit")
    service_indent = line_indent(service_node, service_pair[0].start_mark.column + 2)
    service_step = max(1, service_indent - service_pair[0].start_mark.column)
    labels_pair = map_pair(service_node, "labels")
    edits: list[tuple[int, int, str]] = []
    missing = dict(values)

    def append_block_lines(line: int, rows: list[str]) -> None:
        offset = line_offset(text, line)
        prefix = ""
        if offset == len(text) and text and not text.endswith(("\n", "\r")):
            prefix = "\n"
        edits.append((offset, offset, prefix + "".join(rows)))

    if labels_pair:
        labels_node = labels_pair[1]
        if isinstance(labels_node, yaml.MappingNode):
            for key_node, value_node in labels_node.value:
                if not isinstance(key_node, yaml.ScalarNode) or key_node.value not in values:
                    continue
                if not isinstance(value_node, yaml.ScalarNode):
                    raise RuntimeError(f"Service {service} has a complex value for {key_node.value}; refusing an unsafe edit")
                edits.append((value_node.start_mark.index, value_node.end_mark.index,
                              json.dumps(values[key_node.value])))
                missing.pop(key_node.value, None)
            if missing and labels_node.flow_style:
                start = labels_node.end_mark.index - 1
                items = ", ".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in missing.items())
                separator = ", " if labels_node.value else ""
                edits.append((start, start, separator + items))
            elif missing:
                step = child_indent_step(service_node, service_pair[0].start_mark.column)
                indent = line_indent(labels_node, labels_pair[0].start_mark.column + step)
                newline = "\r\n" if "\r\n" in text else "\n"
                append_block_lines(labels_node.end_mark.line,
                                   [" " * indent + f"{json.dumps(k)}: {json.dumps(v)}" + newline
                                    for k, v in missing.items()])
        elif isinstance(labels_node, yaml.SequenceNode):
            for item in labels_node.value:
                if not isinstance(item, yaml.ScalarNode):
                    raise RuntimeError(f"Service {service} has a complex labels list; refusing an unsafe edit")
                key = item.value.split("=", 1)[0]
                if key not in values:
                    continue
                edits.append((item.start_mark.index, item.end_mark.index,
                              json.dumps(f"{key}={values[key]}")))
                missing.pop(key, None)
            if missing and labels_node.flow_style:
                start = labels_node.end_mark.index - 1
                items = ", ".join(json.dumps(f"{k}={v}") for k, v in missing.items())
                separator = ", " if labels_node.value else ""
                edits.append((start, start, separator + items))
            elif missing:
                step = child_indent_step(service_node, service_pair[0].start_mark.column)
                indent = line_indent(labels_node, labels_pair[0].start_mark.column + step)
                newline = "\r\n" if "\r\n" in text else "\n"
                append_block_lines(labels_node.end_mark.line,
                                   [" " * indent + "- " + json.dumps(f"{k}={v}") + newline
                                    for k, v in missing.items()])
        else:
            raise RuntimeError(f"Service {service} uses an unsupported labels format; refusing an unsafe edit")
    elif values:
        indent = service_indent
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = [" " * indent + "labels:" + newline]
        lines.extend(" " * (indent + service_step) + f"{json.dumps(k)}: {json.dumps(v)}" + newline
                     for k, v in values.items())
        append_block_lines(service_node.end_mark.line, lines)

    updated = text
    for start, end, replacement in sorted(edits, key=lambda edit: edit[0], reverse=True):
        updated = updated[:start] + replacement + updated[end:]
    try:
        yaml.safe_load(updated)
    except yaml.YAMLError as exc:
        raise RuntimeError(f"Proposed labels for service {service} would make Compose YAML invalid: {exc}") from exc
    return updated


def compose_args(project: dict) -> list[str]:
    args = ["docker", "compose", "--project-directory", project["directory"], "-p", project["name"]]
    for path in project["files"]:
        args.extend(["-f", path])
    return args


def discover_projects() -> list[dict]:
    result = run(["docker", "compose", "ls", "--all", "--format", "json"], capture=True)
    try:
        rows = json.loads(result.stdout or "[]")
    except ValueError as exc:
        raise RuntimeError("Docker Compose returned an unreadable project list") from exc
    projects = []
    for row in rows:
        config_files = row.get("ConfigFiles") or row.get("configFiles") or ""
        if isinstance(config_files, list):
            files = [str(part).strip() for part in config_files if str(part).strip()]
        else:
            files = [part.strip() for part in str(config_files).split(",") if part.strip()]
        if files:
            projects.append({"name": row.get("Name") or row.get("name"),
                             "status": row.get("Status") or row.get("status") or "unknown",
                             "files": [str(Path(path).expanduser().resolve()) for path in files],
                             "directory": str(Path(files[0]).expanduser().resolve().parent)})
    return projects


def choose_project(projects: list[dict]) -> dict:
    if not projects:
        raise RuntimeError("Docker Compose did not report any local projects with config files")
    choices = [f"{item['name']} ({item['status']}) — {', '.join(item['files'])}" for item in projects]
    selected = gum_choose(choices, title="Choose the Compose project whose services should report")
    if not selected:
        raise ApprovalCancelled("Runtime project selection was cancelled in Gum.")
    return projects[choices.index(selected[0])]


def update_env_scope(fingerprint: str, project_id: str, environment: str,
                     *, remove: bool = False) -> tuple[str, str]:
    before = ENV_FILE.read_text() if ENV_FILE.exists() else ""
    lines = before.splitlines(True)
    found = None
    for i, line in enumerate(lines):
        if line.startswith("TELEMETRY_HOST_SCOPES="):
            found = i
            break
    raw = lines[found].split("=", 1)[1].strip() if found is not None else "{}"
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        raw = raw[1:-1]
    try:
        scopes = json.loads(raw or "{}")
    except ValueError as exc:
        raise RuntimeError("api/.env has invalid TELEMETRY_HOST_SCOPES JSON; it was left unchanged") from exc
    if not isinstance(scopes, dict):
        raise RuntimeError("TELEMETRY_HOST_SCOPES must be a JSON object")
    old_scope = json.loads(json.dumps(scopes.get(fingerprint)))
    if remove:
        host = scopes.get(fingerprint)
        projects = host.get("projects", {}) if isinstance(host, dict) else {}
        envs = projects.get(project_id, []) if isinstance(projects, dict) else []
        if environment in envs:
            envs.remove(environment)
        if isinstance(projects, dict):
            if envs:
                projects[project_id] = envs
            else:
                projects.pop(project_id, None)
            if not projects:
                scopes.pop(fingerprint, None)
    else:
        host = scopes.setdefault(fingerprint, {"projects": {}})
        if not isinstance(host, dict) or not isinstance(host.get("projects", {}), dict):
            raise RuntimeError("Existing host scope has an unsupported structure; it was left unchanged")
        projects = host.setdefault("projects", {})
        envs = projects.setdefault(project_id, [])
        if not isinstance(envs, list) or not all(isinstance(value, str) for value in envs):
            raise RuntimeError("Existing project scope has an unsupported structure; it was left unchanged")
        if environment not in envs:
            envs.append(environment)
    value = json.dumps(scopes, separators=(",", ":"), sort_keys=True)
    line = f"TELEMETRY_HOST_SCOPES={value}\n"
    if found is None:
        after = before + ("" if not before or before.endswith("\n") else "\n") + line
    else:
        lines[found] = line
        after = "".join(lines)
    return before, after


def write_text_atomic(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            stream.write(text)
        os.chmod(temp_name, mode if mode is not None else (path.stat().st_mode & 0o777 if path.exists() else 0o600))
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def cert_fingerprint(*, timeout: float | None = None) -> str:
    cert = CERT_DIR / "agent" / "host.crt"
    result = run(["openssl", "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256"], capture=True,
                 timeout=timeout if timeout is not None else LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
    value = result.stdout.strip().split("=", 1)[-1].replace(":", "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        raise RuntimeError("Could not read a valid local host certificate fingerprint")
    return value


def cert_directory_is_empty_scaffold() -> bool:
    if not CERT_DIR.exists():
        return True
    if CERT_DIR.is_symlink() or not CERT_DIR.is_dir():
        return False
    return all(path.is_dir() and not path.is_symlink() for path in CERT_DIR.rglob("*"))


def start_ingress_and_agent() -> tuple[dict, str]:
    created_certs = cert_directory_is_empty_scaffold()
    if created_certs:
        run([str(API / "telemetry-dev" / "host" / "bootstrap-dev-certs.sh"), str(CERT_DIR)])
    needed = [CERT_DIR / "ingress" / name for name in ("ca.pem", "server.crt", "server.key")]
    needed += [CERT_DIR / "agent" / name for name in ("ca.pem", "host.crt", "host.key")]
    if not all(path.is_file() for path in needed):
        raise RuntimeError(f"Local identity directory is incomplete: {CERT_DIR}")
    fingerprint = cert_fingerprint()
    # Certificates are shared by every setup: remember once whether setup created them, so only the last cleanup removes them.
    write_host_state({"certificates_created": bool(created_certs or read_host_state().get("certificates_created")),
                      "fingerprint": fingerprint})
    CURRENT_SETUP.update({"fingerprint": fingerprint, "certificates_created": created_certs,
                          "scope_added": False, "scope_original": False})
    write_record(CURRENT_SETUP)
    before, after = update_env_scope(fingerprint, CURRENT_SETUP["project_id"], CURRENT_SETUP["environment"])
    if before != after:
        CURRENT_SETUP.update({"scope_added": True, "scope_original": True,
                              "scope_file_before": before, "scope_file_after_hash": digest(after)})
        write_record(CURRENT_SETUP)
        write_text_atomic(ENV_FILE, after)
    CURRENT_SETUP.update({"scope_added": before != after, "scope_original": before != after})
    write_record(CURRENT_SETUP)
    start_host_containers()
    return CURRENT_SETUP, fingerprint


def host_agent_env(socket_path: Path) -> dict:
    """What the agent's Compose files read. Every start of the agent goes through here."""
    env = os.environ.copy()
    env.update({"HOST_IDENTITY_DIR": str(CERT_DIR / "agent"),
                "BACKEND_URL": "https://telemetry-caddy:9443",
                "DOCKER_SOCK_PATH": str(socket_path),
                "DOCKER_SOCK_GID": docker_socket_group_id(socket_path)})
    key = (CERT_DIR / "agent" / "host.key").stat()
    if key.st_uid:  # only its owner can read the key on Linux; never run the agent as root
        env["HOST_AGENT_USER"] = f"{key.st_uid}:{key.st_gid}"
    return env


def start_host_containers() -> None:
    """Start the local API ingress and the host telemetry agent (the certificates must exist)."""
    print("\nStarting local API ingress and host agent…")
    run(["docker", "compose", "--profile", "runtime-host", "up", "-d", "python-api", "telemetry-caddy"], cwd=API, env=compose_env())
    socket_path = Path(os.environ.get("DOCKER_SOCK_PATH", "/var/run/docker.sock"))
    if not socket_path.exists():
        raise RuntimeError(f"Docker socket not found at {socket_path}; set DOCKER_SOCK_PATH and retry")
    env = host_agent_env(socket_path)
    run(["docker", "compose", "-f", "telemetry-agent/docker-compose.yml", "-f",
         "telemetry-agent/docker-compose.local.yml", "up", "-d", "--build"], cwd=API, env=env)


def host_agent_exists() -> bool:
    return (CERT_DIR / "agent" / "host.crt").is_file()


def ensure_host_agent() -> bool:
    """Create the local host identity and start the agent and ingress when there is none; True when it did.

    The library install needs the agent to authorize and report the project, and must not depend on an earlier
    Runtime setup (which edits the app's Compose files and would leave the checkout dirty). The certificates are
    recorded in host.json like those of a Runtime setup, so a later cleanup of the last setup removes them too.
    """
    if host_agent_exists():
        return False
    if not cert_directory_is_empty_scaffold():
        raise RuntimeError(f"Local identity directory is incomplete: {CERT_DIR}")
    run([str(API / "telemetry-dev" / "host" / "bootstrap-dev-certs.sh"), str(CERT_DIR)])
    needed = [CERT_DIR / "ingress" / name for name in ("ca.pem", "server.crt", "server.key")]
    needed += [CERT_DIR / "agent" / name for name in ("ca.pem", "host.crt", "host.key")]
    if not all(path.is_file() for path in needed):
        raise RuntimeError(f"Local identity directory is incomplete: {CERT_DIR}")
    write_host_state({"certificates_created": True, "fingerprint": cert_fingerprint()})
    start_host_containers()
    return True


CURRENT_SETUP: dict = {}


def setup_blocker(project: dict | None = None, services: list[str] | None = None,
                  project_id: str | None = None, environment: str | None = None) -> tuple[str | None, bool]:
    """Why a new setup cannot start, and whether that is because the same setup is already active.

    Recovery records are never overwritten: each holds the Compose originals its cleanup restores.
    Several setups can be active together. A new one is refused when a record is not active (it may have
    left the host half changed), or when it would label the same Compose project or files as another
    setup, whose saved originals would then conflict. Without a project, only unfinished records block.
    """
    states = list_states()
    for saved in states:
        phase = saved.get("phase", "incomplete")
        if phase != "active":
            return (f"A local Runtime recovery record for {saved.get('project_id')} · {saved.get('environment')} is in phase "
                    f"'{phase}' at {record_path(state_key(saved))}. Clean it up (or run just runtime-status, then "
                    "just runtime-cleanup) before starting a new setup; the recovery record was preserved."), False
    if project is None:
        return None, False
    files = {str(path) for path in project.get("files", [])}
    for saved in states:
        name = (saved.get("project") or {}).get("name") if isinstance(saved.get("project"), dict) else None
        who = f"{saved.get('project_id')} · {saved.get('environment')}"
        if project_id is not None and state_key(saved) == record_key(project_id, environment):
            return f"Runtime is already active for {who}. No changes were made. Clean it up before setting it up again.", True
        if name == project.get("name") or files & set((saved.get("compose_originals") or {}).keys()):
            return (f"Compose project {project.get('name')} is already set up for {who}, and a second setup would edit the "
                    "same Compose files. No changes were made. Clean up that setup first."), False
    return None, False


def find_compose_project(name) -> dict:
    if not isinstance(name, str) or not SLUG.fullmatch(name):
        raise SetupInputError("Choose a Compose project from the list.")
    project = next((item for item in discover_projects() if item["name"] == name), None)
    if project is None:
        raise SetupInputError("The selected Compose project is no longer available. Reload the project list and try again.")
    return project


# The published packages (Packagist) and the names the monorepo uses for a local checkout.
INDEXR_PUBLISHED_PREFIX = "aminmh/developer-assistant-otel-"
INDEXR_PACKAGE_PREFIXES = (INDEXR_PUBLISHED_PREFIX, "indexr/indexer-otel-")
# The oldest framework version each published adapter (0.1.1 and later) supports, as (locked package, minimum (major, minor), label).
INDEXR_ADAPTER_FRAMEWORKS = {"symfony": ("symfony/http-kernel", (6, 3), "Symfony 6.3"),
                             "laravel": ("illuminate/support", (10, 0), "Laravel 10")}


def _composer_requirements(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text()) if path.is_file() else {}
    except (OSError, ValueError):
        return set()
    names: set[str] = set()
    for group in ("require", "require-dev"):
        if isinstance(data, dict) and isinstance(data.get(group), dict):
            names.update(key for key in data[group] if isinstance(key, str))
    return names


def _locked_version(lock_path: Path, package: str) -> tuple[int, int, int] | None:
    """A package's locked version as (major, minor, patch), from composer.lock, or None."""
    try:
        data = json.loads(lock_path.read_text()) if lock_path.is_file() else {}
    except (OSError, ValueError):
        return None
    rows = [*(data.get("packages") or []), *(data.get("packages-dev") or [])] if isinstance(data, dict) else []
    version = next((row.get("version") for row in rows if isinstance(row, dict) and row.get("name") == package), None)
    match = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", version or "")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)) if match else None


def _adapter_compatibility(lock_path: Path, adapter: str) -> str | None:
    """A warning when the app's locked framework is older than the published adapter supports, else None."""
    needs = INDEXR_ADAPTER_FRAMEWORKS.get(adapter)
    if needs is None:
        return None
    package, minimum, label = needs
    try:
        data = json.loads(lock_path.read_text()) if lock_path.is_file() else {}
    except (OSError, ValueError):
        return None
    rows = [*(data.get("packages") or []), *(data.get("packages-dev") or [])] if isinstance(data, dict) else []
    version = next((row.get("version") for row in rows if isinstance(row, dict) and row.get("name") == package), None)
    match = re.match(r"v?(\d+)\.(\d+)", version or "")
    if not match or (int(match.group(1)), int(match.group(2))) >= minimum:
        return None
    return (f"This app locks {package} {version}, but the published {adapter} adapter needs {label} or newer. "
            "Composer will refuse to install it until the framework is upgraded or the adapter supports this version.")


def instrumentation_status(project: dict) -> dict:
    """Whether the app in the Compose project's folder includes the Indexr OpenTelemetry library.

    Runtime setup only labels containers. Request spans exist only when the PHP app itself has the library
    (``aminmh/developer-assistant-otel-core``, ``-laravel`` or ``-symfony``, or the monorepo's ``indexr/indexer-otel-*``), so the wizard says so before containers appear
    without spans. Read from ``composer.json`` and ``composer.lock``; nothing is run or changed.
    """
    root = Path(project.get("directory") or "")

    def packages(name: str, groups: tuple[str, ...]) -> list[str] | None:
        path = root / name
        try:
            data = json.loads(path.read_text()) if path.is_file() else None
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        found: set[str] = set()
        for group in groups:
            entries = data.get(group)
            if isinstance(entries, dict):
                found.update(key for key in entries if isinstance(key, str))
            elif isinstance(entries, list):
                found.update(item["name"] for item in entries if isinstance(item, dict) and isinstance(item.get("name"), str))
        return sorted(item for item in found if item.startswith(INDEXR_PACKAGE_PREFIXES))

    declared = packages("composer.json", ("require", "require-dev"))
    required = _composer_requirements(root / "composer.json")
    # The adapter for the app's framework; it pulls in the core package itself.
    adapter = ("laravel" if "laravel/framework" in required
               else "symfony" if {"symfony/framework-bundle", "symfony/symfony"} & required else "core")
    install = f"composer require {INDEXR_PUBLISHED_PREFIX}{adapter}"
    compatibility = _adapter_compatibility(root / "composer.lock", adapter)
    if declared is None:
        return {"status": "unknown", "packages": [], "adapter": adapter, "install_command": install, "compatibility": compatibility,
                "message": f"No readable composer.json was found in {root}, so the Indexr library could not be checked."}
    locked = packages("composer.lock", ("packages", "packages-dev")) or []
    if locked:
        core_version = _locked_version(root / "composer.lock", INDEXR_PUBLISHED_PREFIX + "core")
        needs_update = core_version is not None and core_version < INDEXR_MINIMUM_SAFE
        env_text = (root / ".env").read_text(errors="ignore") if (root / ".env").is_file() else ""
        configured = bool(re.search(r"(?m)^\s*INDEXER_(?:PROJECT|REVISION)_ID\s*=", env_text))
        # A Symfony app only loads the bundle that config/bundles.php lists (the package has no Flex recipe).
        bundles = root / "config" / "bundles.php"
        bundle_missing = adapter == "symfony" and bundles.is_file() and "IndexerOtelBundle" not in bundles.read_text(errors="ignore")
        configured = configured and not bundle_missing
        configured = configured and not needs_update
        return {"status": "installed", "packages": locked, "adapter": adapter, "install_command": install, "compatibility": compatibility,
                "configured": configured, "needs_update": needs_update,
                "update_command": f"composer update {INDEXR_PUBLISHED_PREFIX}core {INDEXR_PUBLISHED_PREFIX}{adapter}",
                "message": (f"The installed library {'.'.join(map(str, core_version))} can crash `cache:clear` in debug mode once tracing is on. "
                            "Update it to 0.1.2 or newer first." if needs_update else
                            f"The app includes {', '.join(locked)}. It can export request spans once it runs at an indexed commit."
                            if configured else
                            f"The app includes {', '.join(locked)}, but setup was not finished: "
                            + ("IndexerOtelBundle is not registered in config/bundles.php, so no spans are produced."
                               if bundle_missing else
                               "its .env has no INDEXER_PROJECT_ID or INDEXER_REVISION_ID.")
                            + " The telemetry settings, bundle, indexing and restart are still to do.")}
    if declared:
        return {"status": "declared", "packages": declared, "adapter": adapter, "install_command": "composer install", "compatibility": compatibility,
                "message": f"composer.json requires {', '.join(declared)}, but composer.lock does not include it, so it is not installed yet. "
                           "Run composer install, then restart the PHP service."}
    return {"status": "missing", "packages": [], "adapter": adapter, "install_command": install, "compatibility": compatibility,
            "message": "The app does not include the Indexr OpenTelemetry library (indexr/indexer-otel-*). "
                       "Containers will be listed, but no request spans will arrive until it is installed."}


PACKAGE_VERSION = re.compile(r"^[\^~]?\d{1,3}(?:\.\d{1,3}){0,2}$")
DEFAULT_INDEXR_VERSION = "^0.1.2"
# 0.1.1 added Symfony 6.3 and Doctrine DBAL 3 support. Before 0.1.2 a span left open when a command rebuilt the container
# (cache:clear) leaked its scope, which is a fatal error in debug mode, so a container that runs cache:clear at start crash-looped.
INDEXR_MINIMUM_SAFE = (0, 1, 2)
INSTALL_TIMEOUT_SECONDS = 1800
# The setup script's exit status for a revision that is still indexing after its wait (everything else is done).
SETUP_INDEXING_PENDING = 3
_AUTH_REQUIRED = re.compile(r"https?://([A-Za-z0-9.-]+)[^\s'\"]*[^\n]*required authentication", re.I)


def composer_auth_problem(output: str, directory: str) -> dict | None:
    """The private registry that refused Composer, when its output shows an HTTP 401, else None."""
    if "required authentication" not in output and "HTTP 401" not in output:
        return None
    match = _AUTH_REQUIRED.search(output) or re.search(r"https?://([A-Za-z0-9.-]+)/", output)
    host = match.group(1) if match else "the private registry"
    return {"code": "composer_auth", "registry": host,
            "message": (f"Composer cannot read packages from {host}, a private registry listed in {directory}/composer.json (HTTP 401). "
                        "Composer asks every registry about the library's own dependencies, so this happens even though the library is on "
                        "Packagist, and a local copy of the library would not avoid it. Nothing was committed. "
                        f"Give Composer a token for {host}, then install again. For GitLab, create a personal access token with the "
                        f"read_api scope and add it to {directory}/auth.json under gitlab-token for {host}. Do not commit that file.")}


def install_indexr_library(project_name: str, project_id: str, version: str, approve=None) -> dict:
    """Install the Indexr library in a Compose project's app with the one-step setup script, after approval.

    The script installs it with Composer, commits composer.json and composer.lock, writes the telemetry settings into
    the app's .env, labels and restarts the services, and waits for indexing. Uncommitted changes are kept out of
    that commit; it refuses only when the files it commits already have some. A Composer HTTP 401 from a private registry is reported with what to do about it.
    """
    if not isinstance(project_id, str) or not SLUG.fullmatch(project_id):
        raise SetupInputError("Project ID must be 1–128 letters, numbers, dots, dashes, or underscores.")
    if not isinstance(version, str) or not PACKAGE_VERSION.fullmatch(version):
        raise SetupInputError("Version must look like ^0.1.1.")
    project = find_compose_project(project_name)
    directory = project["directory"]
    status = instrumentation_status(project)
    if status["status"] == "installed" and status.get("configured"):
        return {"status": "complete", "message": status["message"], "already_installed": True}
    if status.get("needs_update"):
        raise SetupInputError(f"{status['message']} Run {status['update_command']}, commit composer.json and composer.lock, then try again.")
    # An installed but unconfigured library means an earlier run stopped part way: the script resumes from there.
    if status["status"] not in ("missing", "installed"):
        raise SetupInputError(status["message"] if status["status"] == "unknown"
                              else f"{status['message']} Install it with {status['install_command']} instead.")
    # The script restarts the whole Compose project after committing, so an unresolved image would stop it halfway.
    problem = unresolved_image_problem(project, compose_project_details(project)["services"])
    if problem:
        raise RuntimeError(problem)
    package = f"{INDEXR_PUBLISHED_PREFIX}{status['adapter']}"
    creates_agent = not host_agent_exists()
    command = ["bash", str(ROOT / "scripts" / "setup-php-telemetry.sh"), directory, "--project-id", project_id,
               "--version", version, "--yes", "--non-interactive"]
    (approve or required_approval)("Approve installing the Indexr library", [
        f"Run Composer in {directory} to install {package} {version}",
        "Commit composer.json and composer.lock on the branch that is checked out there"
        + (" and register the bundle in config/bundles.php" if status["adapter"] == "symfony" else ""),
        f"Write the telemetry settings into {directory}/.env",
        f"Label the PHP and database services and restart Compose project {project['name']} (they are recreated)",
        f"Index the committed source as Runtime project {project_id}",
        *([f"Create local development certificates under {CERT_DIR} and start the telemetry agent and Runtime ingress"] if creates_agent else []),
    ], summary=f"Project: {project_id} · {project['name']}\nPackage: {package} {version}")
    ensure_host_agent()
    # Composer runs in the project's PHP container when it can (composer-host.sh), else on this computer.
    env = {**os.environ, "COMPOSER_NO_INTERACTION": "1", "COMPOSER_BIN": str(ROOT / "scripts" / "composer-host.sh")}
    result = run(command, cwd=ROOT, env=env, capture=True, check=False, timeout=INSTALL_TIMEOUT_SECONDS,
                 on_line=report_setup_progress("Installing the Indexr library"))
    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if result.returncode == SETUP_INDEXING_PENDING:
        # Everything is installed and configured; only the source index of a large project is still running.
        return {"status": "complete", "message": f"The Indexr library is installed in {directory} and Runtime project {project_id} is configured. "
                "Indexing of the source is still running, which takes longer on a large project; Runtime fills in when it finishes.",
                "output": output[-2000:]}
    if result.returncode == 0:
        return {"status": "complete", "message": f"The Indexr library is installed in {directory}. {status['adapter'].capitalize()} adapter {version}; "
                f"Runtime project {project_id}. Open a page in the app, then refresh Runtime.", "output": output[-2000:]}
    problem = composer_auth_problem(output, directory)
    if problem:
        return {"status": "error", **problem}
    lines = [line for line in output.splitlines() if line.strip() and not line.startswith("== ")]
    detail = "\n".join(lines[-12:]) or ("The script printed no message. Run it in a terminal to see why: "
                                         + " ".join(shlex.quote(part) for part in command[1:] if part != "--non-interactive"))
    return {"status": "error", "code": "install_failed", "message": f"The install stopped (exit {result.returncode}). {detail}"}


def index_hook_installed(directory: str) -> bool:
    """Whether the checkout already has all three of our index hooks (the marker line identifies them)."""
    git = run(["git", "-C", directory, "rev-parse", "--absolute-git-dir", "--show-toplevel"], capture=True, check=False, timeout=30)
    if git.returncode != 0:
        raise SetupInputError(f"{directory} is not a Git checkout, so there is nowhere to install the hooks.")
    hooks_path = run(["git", "-C", directory, "config", "core.hooksPath"], capture=True, check=False, timeout=30).stdout.strip()
    git_dir, top = git.stdout.split("\n")[:2]
    hooks_dir = (Path(hooks_path) if hooks_path.startswith("/") else Path(top) / hooks_path) if hooks_path else Path(git_dir) / "hooks"
    marker = "# developer-assistant-index-hook"
    return all((hooks_dir / name).is_file() and marker in (hooks_dir / name).read_text(errors="ignore")
               for name in ("post-commit", "post-merge", "post-rewrite"))


def install_index_hook(project_name: str, project_id: str, approve=None) -> dict:
    """Index every new commit of a Compose project's checkout in the background, with the Git hooks of scripts/index-hook.sh.

    The checkout comes from the Compose project's working directory, never from the page. Hooks that are not ours
    are left alone (the script refuses to replace them), and the upload credential for the project is created only
    when it is missing.
    """
    if not isinstance(project_id, str) or not SLUG.fullmatch(project_id):
        raise SetupInputError("Project ID must be 1–128 letters, numbers, dots, dashes, or underscores.")
    project = find_compose_project(project_name)
    directory = project["directory"]
    if index_hook_installed(directory):
        return {"status": "complete", "already_installed": True,
                "message": f"Every new commit in {directory} is already indexed in the background."}
    (approve or required_approval)("Approve indexing every new commit in the background", [
        f"Write post-commit, post-merge and post-rewrite Git hooks in the Git hooks folder of {directory}",
        "Each hook runs scripts/index-commit.sh in the background to upload the new commit's source as the project; it never blocks the commit",
        f"Create the source-upload credential for {project_id} in api/.env and recreate the local API container, only if it is missing",
        "Hooks that are not ours are never replaced. Remove ours with just uninstall-index-hook",
    ], summary=f"Project: {project_id} · {project['name']}\nCheckout: {directory}")
    command = ["bash", str(ROOT / "scripts" / "index-hook.sh"), "install", directory, project_id, "--configure-credentials"]
    result = run(command, cwd=ROOT, capture=True, check=False, timeout=300)
    output = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
    if result.returncode == 0:
        return {"status": "complete", "message": f"Every new commit in {directory} is now indexed in the background as {project_id}. "
                "Progress goes to developer-assistant-index.log inside the checkout's .git folder.", "output": output[-1000:]}
    lines = [line for line in output.splitlines() if line.strip()]
    return {"status": "error", "code": "index_hook_failed",
            "message": "The hooks were not installed. " + ("\n".join(lines[-4:]) or f"The script exited with {result.returncode}.")}


def method_activity_status(project: dict) -> dict:
    """Whether the app's PHP container has ext-opentelemetry, which the Indexr library's method hooks need.

    Without it the hook manifest is written but never registered, so Method activity stays empty for every request
    while request and database spans are unaffected. Asked of the running container, since that is where PHP runs.
    """
    directory = project["directory"]
    try:
        found = run([sys.executable, str(ROOT / "scripts" / "php-compose-telemetry.py"), "detect", directory],
                    capture=True, check=False, timeout=60)
        service = json.loads(found.stdout or "{}").get("service")
    except (RuntimeError, ValueError):
        service = None
    if not isinstance(service, str) or not SLUG.fullmatch(service):
        return {"status": "unknown", "service": None, "message": "The PHP service could not be detected, so ext-opentelemetry was not checked."}
    probe = ('php -r \'echo extension_loaded("opentelemetry") ? "yes" : "no";\'; echo; '
             'command -v install-php-extensions >/dev/null 2>&1 && echo installer || echo no-installer')
    try:
        result = run(compose_args(project) + ["exec", "-T", service, "sh", "-c", probe], cwd=Path(directory),
                     capture=True, check=False, timeout=30)
    except RuntimeError:
        result = None
    lines = (result.stdout or "").split() if result is not None and result.returncode == 0 else []
    if not lines or lines[0] not in ("yes", "no"):
        return {"status": "unknown", "service": service,
                "message": f"Service {service} is not running, so ext-opentelemetry was not checked. Start the project and check again."}
    if lines[0] == "yes":
        return {"status": "loaded", "service": service, "message": f"ext-opentelemetry is loaded in service {service}, so Method activity can record calls."}
    installer = len(lines) > 1 and lines[1] == "installer"
    return {"status": "missing", "service": service, "installer": installer,
            "message": (f"ext-opentelemetry is not installed in service {service}. Request and database spans are unaffected, but "
                        "Method activity will stay empty (\"No method-call data was captured\") for every request."),
            "image_fix": "install-php-extensions opentelemetry" if installer else "pecl install opentelemetry && docker-php-ext-enable opentelemetry",
            "quick_fix": (f"docker compose exec {service} install-php-extensions opentelemetry" if installer else
                          f"docker compose exec {service} sh -c 'pecl install opentelemetry && docker-php-ext-enable opentelemetry'")}


EXTENSION_BUILD_SCRIPT = r'''set -e
if command -v install-php-extensions >/dev/null 2>&1; then
  install-php-extensions opentelemetry >/tmp/build.log 2>&1 || { tail -15 /tmp/build.log; exit 1; }
elif command -v apk >/dev/null 2>&1; then
  { apk add --no-cache $PHPIZE_DEPS && printf '\n' | pecl install opentelemetry; } >/tmp/build.log 2>&1 || { tail -15 /tmp/build.log; exit 1; }
else
  echo "This image has neither install-php-extensions nor apk, so the extension cannot be built automatically."; exit 2
fi
dir=$(php -r 'echo ini_get("extension_dir");')
cp "$dir/opentelemetry.so" /out/opentelemetry.so
echo "extension=opentelemetry.so" > /out/opentelemetry.ini
'''


def _service_image(project: dict, service: str) -> tuple[str, str]:
    """The image the service runs (its running container's, else the configured one) and its platform."""
    directory = Path(project["directory"])
    ps = run(compose_args(project) + ["ps", "-q", service], cwd=directory, capture=True, check=False, timeout=30)
    container = (ps.stdout or "").strip().splitlines()[:1]
    image = ""
    if container:
        inspected = run(["docker", "inspect", "--format", "{{.Image}}", container[0]], capture=True, check=False, timeout=30)
        image = (inspected.stdout or "").strip()
    if not image:
        config = run(compose_args(project) + ["config", "--format", "json"], cwd=directory, capture=True, check=False, timeout=60)
        try:
            image = str(((json.loads(config.stdout or "{}").get("services") or {}).get(service) or {}).get("image") or "")
        except ValueError:
            image = ""
    if not image:
        raise SetupInputError(f"Could not tell which image service {service} runs. Build or start the project first.")
    platform = run(["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image], capture=True, check=False, timeout=30)
    return image, (platform.stdout or "").strip()


def php_extension_dir(project_id_hint: str = "") -> Path:
    return state_path().parent / "php-extensions"


def install_php_extension(project_name: str, approve=None) -> dict:
    """Make ext-opentelemetry available to the app's PHP service without rebuilding its image.

    The extension is built once in a throwaway container from the service's own image (so PHP version, thread
    safety and operating system match), saved on this computer, and mounted read-only into the service through an
    uncommitted Compose file. The image is checked first and left alone when it already has the extension.
    """
    project = find_compose_project(project_name)
    status = method_activity_status(project)
    if status["status"] == "loaded":
        return {"status": "complete", "message": status["message"], "already_installed": True}
    service = status.get("service")
    if not service:
        raise SetupInputError(status["message"])
    image, platform = _service_image(project, service)
    platform_args = ["--platform", platform] if re.fullmatch(r"[a-z]+/[a-z0-9]+", platform) else []
    probe = run(["docker", "run", "--rm", *platform_args, "--entrypoint", "php", image, "-r",
                 'echo extension_loaded("opentelemetry") ? "yes" : "no", "\n", ini_get("extension_dir"), "\n", PHP_CONFIG_FILE_SCAN_DIR, "\n";'],
                capture=True, check=False, timeout=300)
    lines = (probe.stdout or "").split()
    if probe.returncode != 0 or len(lines) < 3:
        raise RuntimeError(f"Could not inspect PHP in image {image}: {(probe.stderr or probe.stdout or '').strip()[-300:]}")
    if lines[0] == "yes":
        raise SetupInputError(f"The image of service {service} already contains ext-opentelemetry, but the running container does not load it. "
                              "Check whether a php.ini file disables it; nothing was changed.")
    extension_dir, ini_dir = lines[1], lines[2]
    digest = hashlib.sha256(f"{image}|{platform}".encode()).hexdigest()[:12]
    out_dir = php_extension_dir() / digest
    so_path, ini_path = out_dir / "opentelemetry.so", out_dir / "opentelemetry.ini"
    reuse = so_path.is_file() and ini_path.is_file()
    items = [
        *([] if reuse else [f"Start a temporary container from the image of service {service} ({platform or 'default platform'}) and build "
                            "ext-opentelemetry in it with install-php-extensions or PECL; the container is removed afterwards"]),
        f"Keep the built extension on this computer under {out_dir}",
        f"Write {project['directory']}/{'compose.indexr-ext.yaml'} (not committed) with two read-only mounts and add it to COMPOSE_FILE in .env",
        f"Recreate service {service} so it loads the extension. Other services are not touched",
    ]
    (approve or required_approval)("Approve installing ext-opentelemetry without rebuilding", items,
                                   summary=f"Project: {project['name']}\nService: {service}\nImage: {image[:19]}")
    if not reuse:
        out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        built = run(["docker", "run", "--rm", *platform_args, "--entrypoint", "sh", "-v", f"{out_dir}:/out", image, "-c", EXTENSION_BUILD_SCRIPT],
                    capture=True, check=False, timeout=INSTALL_TIMEOUT_SECONDS)
        if built.returncode != 0 or not so_path.is_file():
            detail = "\n".join(line for line in ((built.stdout or "") + (built.stderr or "")).splitlines() if line.strip())[-600:]
            return {"status": "error", "code": "extension_build_failed",
                    "message": f"The extension could not be built in a temporary container. Nothing was changed in the project. {detail}".strip()}
    mounted = run([sys.executable, str(ROOT / "scripts" / "php-compose-telemetry.py"), "extension-mounts", project["directory"],
                   "--service", service, "--so", str(so_path), "--ini", str(ini_path), "--extension-dir", extension_dir, "--ini-dir", ini_dir],
                  capture=True, check=False, timeout=120)
    if mounted.returncode != 0:
        return {"status": "error", "code": "extension_mount_failed",
                "message": f"The Compose mount file could not be written: {(mounted.stderr or mounted.stdout or '').strip()[-400:]}"}
    head = run(["git", "rev-parse", "HEAD"], cwd=Path(project["directory"]), capture=True, check=False, timeout=30)
    env = {**os.environ, "GIT_COMMIT_SHA": (head.stdout or "").strip() or "unknown"}
    run(["docker", "compose", "up", "-d", service], cwd=Path(project["directory"]), env=env, timeout=HELPER_COMMAND_TIMEOUT_SECONDS)
    for _ in range(20):
        after = method_activity_status(project)
        if after["status"] == "loaded":
            return {"status": "complete", "message": f"ext-opentelemetry is loaded in service {service}. Method activity records calls from the next request. "
                    f"To remove it, delete {project['directory']}/compose.indexr-ext.yaml and its entry in COMPOSE_FILE (.env), then recreate the service."}
        time.sleep(3)
    return {"status": "error", "code": "extension_not_loaded",
            "message": f"The mounts are in place and service {service} was recreated, but PHP does not report the extension yet. Check docker compose logs {service}."}


def compose_project_details(project: dict) -> dict:
    """Services of a Compose project and the commit checked out in its directory."""
    result = run(compose_args(project) + ["config", "--services"], cwd=Path(project["directory"]), capture=True)
    services = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if not services:
        raise RuntimeError("The selected Compose project has no services")
    commit_result = run(["git", "rev-parse", "HEAD"], cwd=Path(project["directory"]), capture=True, check=False)
    detected = commit_result.stdout.strip().lower() if commit_result.returncode == 0 else ""
    return {"services": services, "commit": detected if COMMIT.fullmatch(detected) else None,
            "instrumentation": instrumentation_status(project), "method_activity": method_activity_status(project)}


def plan_app_env(project: dict, revision_id: str) -> dict | None:
    """The revision-ID lines of the app's own ``.env`` rewritten to ``revision_id``; None when nothing changes.

    Only INDEXER_REVISION_ID and the indexer.revision_id part of OTEL_RESOURCE_ATTRIBUTES are touched, and only
    where they already exist: setup never installs tracing or creates these settings.
    """
    path = Path(project["directory"]) / ".env"
    if not path.is_file():
        return None
    original = path.read_text()
    previous: dict[str, str] = {}

    def swap_line(match: re.Match) -> str:
        previous["indexer_revision_id"] = match.group(2)
        return match.group(1) + revision_id

    def swap_resource(match: re.Match) -> str:
        line = match.group(0)
        found = _RESOURCE_REVISION.search(line)
        if found:
            previous["resource_revision"] = found.group(2)
        return _RESOURCE_REVISION.sub(lambda hit: hit.group(1) + revision_id, line)

    proposed = _ENV_RESOURCE_LINE.sub(swap_resource, _ENV_REVISION_LINE.sub(swap_line, original))
    if proposed == original:
        return None
    lines = [line for line in proposed.splitlines()
             if line.startswith(("INDEXER_REVISION_ID=", "OTEL_RESOURCE_ATTRIBUTES=")) and line not in original.splitlines()]
    return {"path": str(path), "original": original, "proposed": proposed, "previous": previous, "added": lines}


def revert_app_env(record: dict) -> str | None:
    """Put the app's previous revision ID back; None when its ``.env`` is gone or no longer has setup's value."""
    path = Path(record.get("path", ""))
    if not path.is_file():
        return None
    current, new = path.read_text(), record.get("revision_id", "")
    previous = record.get("previous") or {}
    restored = current
    if previous.get("indexer_revision_id") is not None:
        restored = _ENV_REVISION_LINE.sub(
            lambda match: match.group(1) + previous["indexer_revision_id"] if match.group(2) == new else match.group(0), restored)
    if previous.get("resource_revision"):
        restored = _ENV_RESOURCE_LINE.sub(
            lambda match: match.group(0).replace(f"indexer.revision_id={new}", f"indexer.revision_id={previous['resource_revision']}"), restored)
    if restored == current:
        return None
    write_text_atomic(path, restored)
    return str(path)


_UNSET_VARIABLE = re.compile(r'The \\?"([A-Za-z_][A-Za-z0-9_]*)\\?" variable is not set')  # Compose escapes the quotes in its log lines


def unresolved_image_problem(project: dict, selected: list[str]) -> str | None:
    """Why Compose could not recreate the selected services as configured, or None.

    Setup recreates services with the host's environment, which can lack variables the project normally gets from
    a shell or an .env file (for example ``image: mariadb:${MARIA_VERSION}``). Recreating then fails after the
    Compose files were already edited, so this is checked while previewing, before anything changes.
    """
    try:
        result = run(compose_args(project) + ["config", "--format", "json"], cwd=Path(project["directory"]),
                     capture=True, check=False, timeout=LOCAL_DOCKER_COMMAND_TIMEOUT_SECONDS)
        services = (json.loads(result.stdout or "{}").get("services") or {}) if result.returncode == 0 else {}
    except (RuntimeError, ValueError):
        return None  # a Compose failure unrelated to this check surfaces when the services are recreated
    broken = [name for name in selected if isinstance(services.get(name, {}).get("image"), str)
              and (services[name]["image"].endswith(":") or services[name]["image"].startswith(":"))]
    if not broken:
        return None
    unset = sorted(set(_UNSET_VARIABLE.findall(result.stderr or "")))
    names = ", ".join(unset) or "variables"
    return (f"Compose cannot resolve the image of {', '.join(broken)} in {project['name']}: {names} "
            f"{'is' if len(unset) == 1 else 'are'} not set where Runtime setup runs. Put "
            f"{'it' if len(unset) == 1 else 'them'} in {project['directory']}/.env (or export "
            f"{'it' if len(unset) == 1 else 'them'} before just up) and preview again. No changes were made.")


def build_setup_plan(project: dict, services: list[str], selected, project_id, environment, commit, revision_id=None) -> dict:
    """Compute every change setup would make, without making any of them."""
    if not isinstance(selected, list) or not selected or not all(isinstance(item, str) for item in selected):
        raise SetupInputError("Choose at least one service.")
    unknown = [item for item in selected if item not in services]
    if unknown:
        raise SetupInputError(f"These services are not in the Compose project: {', '.join(unknown)}.")
    selected = [service for service in services if service in set(selected)]
    if not isinstance(project_id, str) or not SLUG.fullmatch(project_id):
        raise SetupInputError("Project ID must be 1–128 letters, numbers, dots, dashes, or underscores.")
    if not isinstance(environment, str) or not SLUG.fullmatch(environment):
        raise SetupInputError("Environment must be 1–128 letters, numbers, dots, dashes, or underscores.")
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise SetupInputError("Commit must be a full lowercase 40-character SHA-1 or 64-character SHA-256.")

    if revision_id not in (None, "") and (not isinstance(revision_id, str) or not REVISION.fullmatch(revision_id)):
        raise SetupInputError("Revision ID must look like rev_ followed by 32 lowercase hexadecimal characters.")
    blocker, _ = setup_blocker(project, selected, project_id, environment)
    if blocker:
        raise SetupInputError(blocker)
    problem = unresolved_image_problem(project, selected)
    if problem:
        raise RuntimeError(problem)
    app_env = plan_app_env(project, revision_id) if revision_id else None

    files = [Path(path) for path in project["files"]]
    for path in files:
        if not path.is_file():
            raise RuntimeError(f"Compose file no longer exists: {path}")
    contents = {path: path.read_text() for path in files}
    services_by_file = {}
    for path in files:
        try:
            services_by_file[path] = yaml_services(contents[path])
        except RuntimeError as exc:
            raise RuntimeError(f"Could not safely read Compose file {path}: {exc}") from exc
    owners = {}
    for service in selected:
        for path in files:
            if service in services_by_file[path]:
                owners[service] = path
    if set(owners) != set(selected):
        raise RuntimeError("Could not locate all selected service definitions in the Compose files")
    labels = {}
    proposed_texts = dict(contents)
    for service in selected:
        values = {LABELS["enabled"]: "true", LABELS["project"]: project_id,
                  LABELS["environment"]: environment, LABELS["commit"]: commit, LABELS["service"]: service}
        path = owners[service]
        try:
            proposed_texts[path] = add_service_labels(proposed_texts[path], service, values)
        except RuntimeError as exc:
            raise RuntimeError(f"Could not safely propose labels for {service} in {path}: {exc}") from exc
        labels[service] = values
    changed = [path for path in files if contents[path] != proposed_texts[path]]
    if not changed and not app_env:
        raise RuntimeError("Selected services already have the requested telemetry labels")
    changed_paths = ", ".join([str(path) for path in changed] + ([app_env["path"]] if app_env else []))
    creates_certificates = cert_directory_is_empty_scaffold()
    items = [
        f"Read the selected Compose files and Git commit ({', '.join(str(path) for path in files)})",
        f"Create local certificates under {CERT_DIR}" if creates_certificates else "Reuse the existing local certificates",
        "Update API host authorization scope",
        f"Apply telemetry labels to selected services: {', '.join(selected)}",
        f"Recreate selected services in Compose project {project['name']}",
        "Start or refresh the local API ingress and telemetry agent",
    ]
    if app_env:
        items.insert(4, f"Set the revision ID to {revision_id} in {app_env['path']} (INDEXER_REVISION_ID and "
                        "OTEL_RESOURCE_ATTRIBUTES only), so the app's request spans use that revision")
    # Only added lines are previewed (no context), so other settings in the files stay on this computer.
    changes = [{"file": str(path), "added": [line[1:] for line in difflib.unified_diff(
                    contents[path].splitlines(), proposed_texts[path].splitlines(), lineterm="", n=0)
                if line.startswith("+") and not line.startswith("+++")]} for path in changed]
    if app_env:
        changes.append({"file": app_env["path"], "added": app_env["added"]})  # never the rest of the file: it holds secrets
    return {"project": project, "services": selected, "project_id": project_id, "environment": environment,
            "commit": commit, "labels": labels, "certificates": "create" if creates_certificates else "reuse",
            "revision_id": revision_id or None, "app_env": app_env, "instrumentation": instrumentation_status(project),
            "originals": {str(path): contents[path] for path in files},
            "proposed": {str(path): proposed_texts[path] for path in changed},
            "approval_items": items, "changes": changes,
            "summary": f"Compose project: {project['name']}\nServices: {', '.join(selected)}\nAffected files: {changed_paths}"}


def apply_setup_plan(plan: dict, approve=None) -> dict:
    """Ask for approval, then label the Compose files, start the agent and recreate services."""
    blocker, _ = setup_blocker(plan["project"], plan["services"], plan["project_id"], plan["environment"])
    if blocker:
        raise RuntimeError(blocker)
    originals = {Path(path): text for path, text in plan["originals"].items()}

    app_env = plan.get("app_env")

    def unchanged_since_preview() -> None:
        for path, text in originals.items():
            if not path.is_file() or digest(path.read_text()) != digest(text):
                raise RuntimeError(f"Compose file changed since the preview: {path}; no edits were applied. Review the changes again.")
        if app_env and (not Path(app_env["path"]).is_file() or digest(Path(app_env["path"]).read_text()) != digest(app_env["original"])):
            raise RuntimeError(f"The app's .env changed since the preview: {app_env['path']}; no edits were applied. Review the changes again.")

    unchanged_since_preview()
    (approve or required_approval)("Approve Runtime setup", plan["approval_items"], summary=plan["summary"])
    project = plan["project"]
    CURRENT_SETUP.clear()
    CURRENT_SETUP.update({"version": 1, "project_id": plan["project_id"], "environment": plan["environment"],
                          "commit": plan["commit"], "revision_id": plan.get("revision_id"), "project": project, "services": plan["services"],
                          "label_values": plan["labels"], "compose_originals": {}, "compose_hashes": {},
                          "phase": "starting"})
    changed = [Path(path) for path in plan["proposed"]]
    for path in changed:
        CURRENT_SETUP["compose_originals"][str(path)] = originals[path]
        CURRENT_SETUP["compose_hashes"][str(path)] = digest(plan["proposed"][str(path)])
    write_record(CURRENT_SETUP)
    unchanged_since_preview()
    for path in changed:
        write_text_atomic(path, plan["proposed"][str(path)])
    if app_env:
        # Only the previous revision values are recorded for cleanup, never the rest of the file (it holds secrets).
        CURRENT_SETUP["app_env"] = {"path": app_env["path"], "revision_id": plan["revision_id"], "previous": app_env["previous"]}
        write_record(CURRENT_SETUP)
        write_text_atomic(Path(app_env["path"]), app_env["proposed"])
    CURRENT_SETUP["phase"] = "compose-labeled"
    write_record(CURRENT_SETUP)
    start_ingress_and_agent()
    run(compose_args(project) + ["up", "-d", "--no-deps", *plan["services"]], cwd=Path(project["directory"]))
    if app_env and not changed:
        # Nothing was recreated for labels, so restart the services to make the app read its new .env.
        run(compose_args(project) + ["restart", *plan["services"]], cwd=Path(project["directory"]))
    CURRENT_SETUP["phase"] = "active"
    write_record(CURRENT_SETUP)
    message = (f"Runtime is active for {plan['project_id']} · {plan['environment']} · {plan['commit'][:12]}. "
               f"Recreated {', '.join(plan['services'])} with telemetry labels.")
    if app_env:
        message += f" The app's .env now uses revision {plan['revision_id']}."
    problem = verify_agent_report()
    if problem:
        message += (f" However, the host agent cannot report to the API yet ({problem}); containers will not appear "
                    "until it can. See docker logs devassistant-telemetry-agent-agent-1.")
    return {"status": "complete", "message": message, "agent_reporting": problem is None}


def verify_agent_report(attempts: int = 6, delay: float = 5) -> str | None:
    """Make one real report from the host agent; return a reason when it cannot report.

    python-api restarts during setup when the host scope changes, so early failures are retried.
    """
    command, compose = managed_agent_environment()
    if command is None:
        return "the host agent is not configured"
    script = ("import agent\n"
              "try:\n    agent.Reporter().reconcile(); print('ok')\n"
              "except Exception as exc:\n    print(agent.failure_reason(exc))")
    reason = "the host agent did not answer"
    for attempt in range(attempts):
        result = run(compose["args"] + ["exec", "-T", "agent", "python", "-c", script], cwd=command["cwd"],
                     env=command["env"], capture=True, check=False, timeout=60)
        lines = (result.stdout or "").strip().splitlines()
        if lines and lines[-1] == "ok":
            return None
        if lines and re.fullmatch(r"[A-Za-z0-9_:.-]{1,120}", lines[-1]):
            reason = lines[-1]
        if attempt + 1 < attempts:
            time.sleep(delay)
    return reason


def setup(project_name: str | None = None) -> dict | None:
    """Terminal setup with Gum prompts; the browser wizard uses the same plan and apply steps."""
    require_terminal()
    blocker, _ = setup_blocker()
    if blocker:
        raise RuntimeError(blocker)
    yaml_module()
    print("Runtime setup runs in this terminal. The browser cannot access your Docker daemon or project files.")
    print("The command requests permission before reading Docker metadata and the selected project files.")
    if not confirm("Allow this command to query Docker for local Compose project metadata?"):
        raise RuntimeError("Setup cancelled before Docker metadata was read.")
    projects = discover_projects()
    if project_name is None:
        project = choose_project(projects)
    else:
        project = next((item for item in projects if item["name"] == project_name), None)
        if project is None:
            raise RuntimeError("The selected Compose project is no longer available. Reload the project list and try again.")
    print(f"Selected project directory: {project['directory']}")
    details = compose_project_details(project)
    services = details["services"]
    while True:
        picked = gum_choose(
            services,
            title="Choose Runtime services · x toggles; select at least one, then press Enter",
            multi=True,
        )
        selected = [service for service in services if service in set(picked)]
        if selected:
            break
    while True:
        project_id = prompt("Runtime project ID (letters, numbers, dot, dash, underscore)")
        if SLUG.fullmatch(project_id): break
        print("Project ID must be 1–128 letters, numbers, dots, dashes, or underscores.")
    while True:
        environment = prompt("Environment", "development")
        if SLUG.fullmatch(environment): break
        print("Environment must be 1–128 letters, numbers, dots, dashes, or underscores.")
    print(f"Detected Git commit: {details['commit'] or 'not available'}")
    commit = details["commit"]
    while not commit:
        entered = prompt("Enter the full lowercase Git commit SHA-1 or SHA-256")
        if COMMIT.fullmatch(entered):
            commit = entered
        else:
            print("Commit must be a full lowercase 40-character SHA-1 or 64-character SHA-256.")
    plan = build_setup_plan(project, services, selected, project_id, environment, commit)
    print(f"\nRuntime setup summary: Compose project {project['name']}; services {', '.join(selected)}; "
          f"files {', '.join(plan['proposed'])}; selected services will be recreated.")
    try:
        result = apply_setup_plan(plan)
    except Exception:
        if list_states():
            print(f"\nSetup stopped. Recovery copies and progress are recorded under {setups_dir()}.")
            print("Run just runtime-status for the current setup state.")
        raise
    print("\nSetup complete.")
    if not result.get("agent_reporting", True):
        print(result["message"])
    print(f"Runtime project: {project_id} · {environment} · {commit}")
    print("Open Runtime and select the project/commit. Container reporting needs no source snapshot.")
    print("Optional: add source snapshots for code matching, and spans for routes and database activity.")
    print("Check setup: just runtime-status")
    print("Remove setup: just runtime-cleanup")
    return result


def approval_text(items: list[str], summary: str = "") -> str:
    text = (summary + "\n\n" if summary else "") + "\n".join(f"• {item}" for item in items)
    return text if len(text) <= 1800 else text[:1797] + "…"


def native_approval(title: str, items: list[str], summary: str = "") -> None:
    """Ask on this computer's desktop, outside the browser, so a web page alone cannot approve changes."""
    text = approval_text(items, summary)
    expected = None
    if sys.platform == "darwin" and shutil.which("osascript"):
        script = ("on run argv\n"
                  "activate\n"
                  "set answer to display dialog (item 2 of argv) with title (item 1 of argv) "
                  "buttons {\"Cancel\", \"Allow\"} default button \"Cancel\" cancel button \"Cancel\" "
                  f"with icon caution giving up after {APPROVAL_TIMEOUT_SECONDS}\n"
                  "if gave up of answer then return \"timeout\"\n"
                  "return button returned of answer\n"
                  "end run")
        command = ["osascript", "-e", script, f"Developer Assistant: {title}", text]
        expected = "Allow"
    elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        if shutil.which("zenity"):
            command = ["zenity", "--question", "--no-markup", "--title", f"Developer Assistant: {title}",
                       "--text", text, "--ok-label", "Allow", "--cancel-label", "Cancel", "--default-cancel",
                       f"--timeout={APPROVAL_TIMEOUT_SECONDS}"]
        elif shutil.which("kdialog"):
            command = ["kdialog", "--title", f"Developer Assistant: {title}", "--warningcontinuecancel", text,
                       "--continue-label", "Allow"]
        else:
            raise ApprovalUnavailable("Install zenity or kdialog to approve Runtime changes in a desktop dialog.")
    else:
        raise ApprovalUnavailable("No desktop session is available for an approval dialog.")
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=APPROVAL_TIMEOUT_SECONDS + 15)
    except subprocess.TimeoutExpired as exc:
        raise ApprovalCancelled(f"{title}: the approval dialog timed out; nothing was changed.") from exc
    except OSError as exc:
        raise ApprovalUnavailable(f"The approval dialog could not be shown: {exc}") from exc
    answer = result.stdout.strip()
    if answer == "timeout" or (result.returncode == 5 and "zenity" in command[0]):
        raise ApprovalCancelled(f"{title}: the approval dialog timed out; nothing was changed.")
    if result.returncode != 0 or (expected is not None and answer != expected):
        raise ApprovalCancelled(f"{title} was not approved on this computer; nothing was changed.")


def native_notification(title: str, text: str) -> None:
    """Show a desktop notification. The texts are arguments, never part of a script."""
    title, text = (" ".join("".join(char if char.isprintable() else " " for char in value).split())[:limit]
                   for value, limit in ((title, 200), (text, 400)))
    if sys.platform == "darwin" and shutil.which("osascript"):
        script = ("on run argv\n"
                  "display notification (item 2 of argv) with title \"Developer Assistant\" subtitle (item 1 of argv)\n"
                  "end run")
        command = ["osascript", "-e", script, "--", title, text]
    elif sys.platform.startswith("linux") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        if not shutil.which("notify-send"):
            raise NotificationUnavailable("Install notify-send (package libnotify-bin) to see Runtime alerts on this desktop.")
        # Notification servers read the body as markup.
        command = ["notify-send", "--app-name=Developer Assistant", "--", title, html.escape(text, quote=False)]
    else:
        raise NotificationUnavailable("This computer has no desktop session that can show notifications.")
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotificationUnavailable("The notification could not be shown on this computer.") from exc
    if result.returncode != 0:
        raise NotificationUnavailable("The desktop refused the notification.")


def helper_approval(title: str, items: list[str], summary: str = "") -> None:
    """Approval for operations started from the browser: a desktop dialog, else Gum in the helper's terminal."""
    with HELPER_LOCK:
        HELPER_STATE.update(message="Waiting for your approval in the dialog on this computer…",
                            awaiting_approval=True, updated=time.time())
    try:
        try:
            native_approval(title, items, summary)
        except ApprovalUnavailable as unavailable:
            try:
                require_terminal()
            except GumError as exc:
                raise RuntimeError(f"{unavailable} No terminal is attached to the helper either; "
                                   "run the matching just runtime-… command from a terminal instead.") from exc
            with HELPER_LOCK:
                HELPER_STATE.update(message="Approve in the terminal where you ran just up…", updated=time.time())
            required_approval(title, items, summary)
    finally:
        with HELPER_LOCK:
            HELPER_STATE.pop("awaiting_approval", None)
            HELPER_STATE.update(message="Applying the approved changes…", updated=time.time())


def run_helper_operation(action: str, *, project_id: str | None = None, plan: dict | None = None,
                         cleanup_target: tuple[str, str] | None = None, install: dict | None = None) -> dict:
    """Run a browser-started operation in the helper; every change waits for helper_approval."""
    if action == "setup" and plan is not None:
        return apply_setup_plan(plan, approve=helper_approval)
    if action == "cleanup":
        if cleanup_target is not None:
            return cleanup(approve=helper_approval, project_id=cleanup_target[0], environment=cleanup_target[1])
        return cleanup(approve=helper_approval)
    if action == "install extension" and install is not None:
        return install_php_extension(install["project_name"], approve=helper_approval)
    if action == "install library" and install is not None:
        return install_indexr_library(install["project_name"], install["project_id"], install["version"], approve=helper_approval)
    if action == "install index hook" and install is not None:
        return install_index_hook(install["project_name"], install["project_id"], approve=helper_approval)
    if action == "remove local containers" and project_id is not None:
        return remove_project_containers(project_id, approve=helper_approval)
    raise RuntimeError(f"Unknown Runtime helper operation: {action}")


def status() -> None:
    require_terminal()
    states = list_states()
    if not states:
        print("No local Runtime tracking setup is recorded.")
        return
    for state in states:
        print(f"Runtime setup: {state.get('phase', 'incomplete')}")
        print(f"Project: {state.get('project_id')} · {state.get('environment')} · {state.get('commit')}")
        print(f"Compose project: {state.get('project', {}).get('name')}")
        print(f"Services: {', '.join(state.get('services', []))}")
        print(f"Recovery state: {record_path(state_key(state))}\n")
    print(f"Host certificate: {read_host_state().get('fingerprint', 'not provisioned')}")
    if confirm("Allow Docker status inspection for the local API ingress and host agent?"):
        run(["docker", "compose", "--profile", "runtime-host", "ps", "python-api", "telemetry-caddy"], cwd=API, check=False)
        env = os.environ.copy()
        env.update({"HOST_IDENTITY_DIR": str(CERT_DIR / "agent"), "BACKEND_URL": "https://telemetry-caddy:9443"})
        run(["docker", "compose", "-f", "telemetry-agent/docker-compose.yml", "-f",
             "telemetry-agent/docker-compose.local.yml", "ps"], cwd=API, env=env, check=False)


def managed_agent_environment(*, require_active: bool = True) -> tuple[dict, dict] | tuple[None, None]:
    states = list_states()
    if not states and not read_host_state().get("fingerprint"):
        return None, None
    # The shared agent serves every setup, so it starts when any setup is usable. An agent created by the library
    # install has no setup record, only the host record.
    if require_active and states and not any(item.get("phase") in {"active", "labels-applied-services-not-recreated"} for item in states):
        phase = states[0].get("phase", "incomplete")
        print(f"Local Runtime setup is {phase}; recover it with runtime status/cleanup before starting services.")
        return None, None
    required = [CERT_DIR / "agent" / name for name in ("ca.pem", "host.crt", "host.key")]
    if not all(path.is_file() for path in required):
        print(f"Local host identity is incomplete at {CERT_DIR}; the telemetry agent was not started.")
        return None, None
    socket_path = Path(os.environ.get("DOCKER_SOCK_PATH", "/var/run/docker.sock"))
    if not socket_path.exists():
        print(f"Docker socket not found at {socket_path}; the telemetry agent was not started.")
        return None, None
    env = host_agent_env(socket_path)
    args = ["docker", "compose", "-f", "telemetry-agent/docker-compose.yml", "-f",
            "telemetry-agent/docker-compose.local.yml"]
    return {"env": env, "cwd": API}, {"args": args}


def ensure_host_services() -> None:
    command, compose = managed_agent_environment()
    if command is None:
        # Clean up a Caddy container left behind by older default-profile startup.
        run(["docker", "compose", "--profile", "runtime-host", "stop", "telemetry-caddy"], cwd=API, check=False)
        if not list_states() and not read_host_state().get("fingerprint"):
            print("No configured local Runtime agent to start.")
        return
    print("==> Starting local Runtime ingress and host agent")
    run(["docker", "compose", "--profile", "runtime-host", "up", "-d", "python-api", "telemetry-caddy"],
        cwd=API, env=compose_env())
    run(compose["args"] + ["up", "-d"], cwd=command["cwd"], env=command["env"])


def stop_host_services() -> None:
    run(["docker", "compose", "--profile", "runtime-host", "stop", "telemetry-caddy"], cwd=API, check=False)
    command, compose = managed_agent_environment(require_active=False)
    if command is None:
        if not list_states() and not read_host_state().get("fingerprint"):
            print("No configured local Runtime agent to stop.")
        return
    print("==> Stopping local Runtime host agent")
    run(compose["args"] + ["down"], cwd=command["cwd"], env=command["env"])


def setup_proposed_text(state: dict, raw_path: str, original: str) -> str | None:
    """Rebuild the text setup wrote to a Compose file; None unless it matches the hash recorded then."""
    try:
        services = yaml_services(original)
        proposed = original
        for service, values in (state.get("label_values") or {}).items():
            if service in services:
                proposed = add_service_labels(proposed, service, values)
    except RuntimeError:
        return None
    expected = (state.get("compose_hashes") or {}).get(raw_path)
    return proposed if expected and digest(proposed) == expected else None


def revert_setup_edits(current: str, original: str, proposed: str) -> str | None:
    """Undo only setup's own edits, keeping anything changed in the file since then.

    Each block setup inserted or rewrote must appear exactly once in the current text. When none
    of them is present the edits were already removed; any other case returns None (unsafe).
    """
    if current == proposed:
        return original
    old, new, now = original.splitlines(True), proposed.splitlines(True), current.splitlines(True)
    edits, missing = [], 0
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        block = new[j1:j2]
        if not block:
            return None  # setup only deleted lines here; there is nothing to locate them by
        positions = [k for k in range(len(now) - len(block) + 1) if now[k:k + len(block)] == block]
        if not positions:
            missing += 1
            continue
        if len(positions) > 1:
            return None
        edits.append((positions[0], len(block), old[i1:i2]))
    if not edits:
        # Already reverted only if no telemetry labels beyond the original's remain (none edited by hand).
        return current if missing and current.count(LABEL_PREFIX) <= original.count(LABEL_PREFIX) else None
    if missing:
        return None
    edits.sort(reverse=True)
    for (start, length, _), (next_start, _, _) in zip(edits[1:], edits):
        if start + length > next_start:
            return None
    for start, length, replacement in edits:
        now[start:start + length] = replacement
    return "".join(now)


def restore_compose(state: dict) -> list[str]:
    """Remove setup's labels from each Compose file; return the files that could not be restored safely.

    Writing back the whole saved copy would also erase anything added to the file after setup
    (for example volume mounts or environment variables), so only setup's own edits are reverted.
    """
    problems = []
    for raw_path, original in state.get("compose_originals", {}).items():
        path = Path(raw_path)
        if not path.exists():
            problems.append(f"{path} is missing (its recovery copy remains in the setup record)")
            continue
        current = path.read_text()
        if current == original:
            continue
        proposed = setup_proposed_text(state, raw_path, original)
        reverted = revert_setup_edits(current, original, proposed) if proposed is not None else None
        if reverted is None:
            problems.append(f"{path} changed after setup and its Runtime labels could not be removed safely; "
                            "remove the com.devassistant.telemetry.* labels by hand")
            continue
        if reverted != current:
            write_text_atomic(path, reverted)
    return problems

def pick_cleanup_target(states: list[dict], project_id: str | None, environment: str | None, interactive: bool) -> dict:
    """The setup to clean up: the named one, the only one, or one chosen in the terminal."""
    if project_id is not None:
        found = next((item for item in states if state_key(item) == record_key(project_id, environment)), None)
        if found is None:
            raise RuntimeError(f"No Runtime setup is recorded for {project_id} · {environment}.")
        return found
    if len(states) == 1:
        return states[0]
    labels = {f"{item.get('project_id')} · {item.get('environment')}": item for item in states}
    if interactive:
        return labels[gum_choose(list(labels), title="Choose the Runtime setup to clean up")[0]]
    raise RuntimeError("Several Runtime setups are recorded; choose which one to clean up: " + ", ".join(labels))


def cleanup(approve=None, project_id: str | None = None, environment: str | None = None) -> dict:
    """Clean up one setup. The shared host agent, ingress and certificates go only with the last one."""
    if approve is None:
        require_terminal()
    states = list_states()
    if not states:
        print("No local Runtime tracking setup is recorded.")
        return {"status": "complete", "message": "No local Runtime setup record was present."}
    state = pick_cleanup_target(states, project_id, environment, interactive=approve is None)
    key = state_key(state)
    others = [item for item in states if state_key(item) != key]
    compose_files = list(state.get("compose_originals", {}).keys())
    # Certificates are shared: the host record says whether setup created them; a record from before it existed says so itself.
    created_certs = read_host_state().get("certificates_created", state.get("certificates_created"))
    certs_applicable = bool(not others and created_certs and CERT_DIR.exists())
    actions = [
        *(["Stop the telemetry agent and Runtime ingress"] if not others else
          [f"Keep the telemetry agent and Runtime ingress running for {len(others)} other setup{'s' if len(others) != 1 else ''}"]),
        f"Restore every saved Compose file ({', '.join(compose_files) or 'none'})",
        *([f"Put the app's previous revision ID back in {state['app_env'].get('path')}"] if isinstance(state.get("app_env"), dict) else []),
        f"Recreate selected Compose services without Runtime labels ({', '.join(state.get('services', [])) or 'none'})",
        "Remove the host/project/environment authorization",
        "Refresh python-api when required",
    ]
    if certs_applicable:
        actions.append(f"Permanently remove generated development certificates under {CERT_DIR}")
    print(f"\nRuntime cleanup summary: files {', '.join(compose_files) or 'none'}; project {state.get('project_id')}; services {', '.join(state.get('services', [])) or 'none'}.")
    (approve or required_approval)("Approve Runtime cleanup", actions,
                      summary=f"Project: {state.get('project_id')} · {state.get('environment')}\nAffected files: {', '.join(compose_files) or 'none'}")
    try:
        project = state.get("project") if isinstance(state.get("project"), dict) else None
        services = [item for item in state.get("services", []) if isinstance(item, str) and SLUG.fullmatch(item)]
        if not project or not services:
            raise RuntimeError("Saved Runtime project metadata is incomplete; selected services could not be recreated safely")
        problems = restore_compose(state)
        if problems:
            raise RuntimeError("; ".join(problems))
        if isinstance(state.get("app_env"), dict):
            revert_app_env(state["app_env"])  # best effort: a hand-edited .env is left as it is
        run(compose_args(project) + ["up", "-d", "--no-deps", *services], cwd=Path(project["directory"]))
        if not others:
            env = os.environ.copy()
            env.update({"HOST_IDENTITY_DIR": str(CERT_DIR / "agent"), "BACKEND_URL": "https://telemetry-caddy:9443"})
            run(["docker", "compose", "-f", "telemetry-agent/docker-compose.yml", "-f",
                 "telemetry-agent/docker-compose.local.yml", "down"], cwd=API, env=env, check=False)
            run(["docker", "compose", "--profile", "runtime-host", "stop", "telemetry-caddy"], cwd=API, check=False)
        fingerprint = state.get("fingerprint")
        if fingerprint and state.get("scope_original"):
            before, after = update_env_scope(fingerprint, state["project_id"], state["environment"], remove=True)
            if before != after:
                write_text_atomic(ENV_FILE, after)
                run(["docker", "compose", "up", "-d", "python-api"], cwd=API, env=compose_env(), check=False)
        if certs_applicable:
            shutil.rmtree(CERT_DIR)
    except Exception as exc:
        state["phase"] = "cleanup-incomplete"
        state["cleanup_error"] = str(exc)
        write_record(state)
        return {"status": "error", "message": f"Cleanup is incomplete; recovery state was retained: {exc}"}
    delete_record(state)
    if not others:
        write_host_state(None)
    return {"status": "complete", "message": "Local Runtime setup cleaned up."}


def main() -> int:
    commands = {"setup": setup, "status": status, "cleanup": cleanup,
                "ensure-host-services": ensure_host_services, "stop-host-services": stop_host_services,
                "helper": serve_helper}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        print("Usage: just {runtime-setup|runtime-status|runtime-cleanup}; internal helper commands are managed by the root justfile", file=sys.stderr)
        return 2
    try:
        commands[sys.argv[1]]()
        return 0
    except (RuntimeError, OSError, KeyboardInterrupt) as exc:
        if isinstance(exc, KeyboardInterrupt):
            print("\nInterrupted. Any completed changes remain recorded for recovery.", file=sys.stderr)
            return 130
        print(f"Runtime setup error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
