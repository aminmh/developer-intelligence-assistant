#!/usr/bin/env python3
"""Uninstall Developer Assistant and leave no stored credential or working token behind.

Spec: .archcore/clean-uninstall.spec.md. Standard library only, so it runs even when the installer venv is gone.
Output never contains a secret value: the checklist names providers, hosts, repositories and variable names.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
from contextlib import closing
import subprocess
import sys

from state import ROOT, STATE, env_read
from system import distrust_in_chrome

API = ROOT / "api"
WEB = ROOT / "web"
HOST_DIR = API / "telemetry-dev"
SNAPSHOTS = API / "Python-Service" / "app" / "snapshots"
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "devassistant"
HOSTS = Path(os.environ.get("UNINSTALL_HOSTS_FILE", "/etc/hosts"))
HOSTS_BEGIN, HOSTS_END = "# BEGIN DEVASSISTANT INSTALLER", "# END DEVASSISTANT INSTALLER"
HELPER_PIDS = ((Path("/tmp/devassistant-runtime-helper.pid"), "runtime_setup.py"),
               (Path("/tmp/sysmon-agent.pid"), "sysmon-agent.mjs"))
TEMP_FILES = (Path("/tmp/devassistant-runtime-helper.log"),)
# Secrets the installer or app generates locally; any other secret-looking .env value came from a provider.
LOCAL_SECRETS = {
    "DOWNLOAD_TOKEN_SECRET", "KEYCLOAK_ADMIN_PASSWORD", "KEYCLOAK_BOOTSTRAP_PASSWORD", "MINIO_ROOT_PASSWORD",
    "NEO4J_PASSWORD", "OIDC_CLIENT_SECRET", "OUTLINE_DATABASE_PASSWORD", "OUTLINE_OIDC_CLIENT_SECRET",
    "OUTLINE_SECRET_KEY", "OUTLINE_UTILS_SECRET", "RAG_CALLBACK_SECRET", "SESSION_SECRET",
    "TELEMETRY_CI_PROJECT_TOKENS", "TELEMETRY_CLICKHOUSE_PASSWORD", "TUSD_HOOK_SECRET", "UPLOAD_TOKEN_SECRET",
    "QDRANT_PUBLIC_API_KEY",
}
SECRET_NAME = re.compile(r"API_KEY|TOKEN|SECRET|PASSWORD|_KEY$")


def data_paths() -> list[Path]:
    """Files and folders that hold secrets, issued tokens or app data (clause 8)."""
    app = API / "Python-Service" / "app"
    return [
        API / ".env", WEB / ".env", STATE,
        API / "docker-compose.override.yml", WEB / "docker-compose.override.yml",
        HOST_DIR / "host" / "certs", API / "analyzer-worker" / "certs", ROOT / "deploy" / "frp" / "frpc.env",
        ROOT / "deploy" / "cloudflare" / "tunnel.env",
        WEB / "data", API / "minio-data",
        *(app / name for name in ("data", "downloads", "logs", "sandbox", "snapshots", "tmp", "workspaces")),
        app / "report.json", API / "Python-Service" / "logs",
        STATE_HOME, *TEMP_FILES,
    ]


class Locked(RuntimeError):
    """The OS credential store is locked: stop before deleting app data (failure clause 1)."""


# --- revoke checklist (read-only, before anything is deleted) ------------------------------------

def _rows(query: str) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = []
    for path in sorted(SNAPSHOTS.glob("*.sqlite")) if SNAPSHOTS.is_dir() else []:
        try:
            with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                rows += db.execute(query).fetchall()
        except sqlite3.Error:
            continue  # this database has no such table
    return rows


def collect_checklist() -> list[str]:
    items: list[str] = []
    repos = sorted({_text(row["repository"]) for row in _rows("SELECT repository FROM git_sources")} - {""})
    if repos:
        items.append("Git source tokens were saved for: " + ", ".join(repos) + ". Revoke each token at "
                     "https://github.com/settings/tokens (GitHub) or <your GitLab>/-/user_settings/personal_access_tokens, "
                     "and delete this app's webhook in each repository's settings.")
    for row in _rows("SELECT DISTINCT base_url, organization FROM sentry_connections"):
        base, org = _text(row["base_url"]), _text(row["organization"])
        page = f"{base}/settings/{org}/auth-tokens/" if base and org else "your Sentry organization's auth tokens page"
        items.append(f"Sentry token for organization {org or '(unknown)'}: revoke it at {page} "
                     "(or the internal integration it belongs to).")
    for row in _rows("SELECT DISTINCT instance_url FROM code_quality_outline_connections"):
        base = _text(row["instance_url"])
        items.append(f"Outline API key: revoke it at {base + '/settings/api' if base else 'your Outline settings, API'}.")
    sonar = set()
    for row in _rows("SELECT settings_json FROM code_quality_external_analyzers"):
        try:
            settings = json.loads(row["settings_json"]).get("sonarqube") or {}
        except (TypeError, ValueError, AttributeError):
            continue
        if isinstance(settings, dict) and settings.get("credential_id") and _text(settings.get("server_url")):
            sonar.add(settings["server_url"].rstrip("/"))
    items += [f"SonarQube token: revoke it at {url}/account/security." for url in sorted(sonar)]

    provider_keys = sorted({name for path in (API / ".env", WEB / ".env") for name, value in _env(path).items()
                            if value and SECRET_NAME.search(name) and name not in LOCAL_SECRETS})
    if provider_keys:
        items.append("Provider keys were set in the app's .env files: " + ", ".join(provider_keys)
                     + ". Revoke them in each provider's console if no other tool uses them.")
    ci_projects = sorted(_ci_projects())
    if ci_projects:
        items.append("CI tokens (source upload or tool reports) existed for projects: " + ", ".join(ci_projects)
                     + ". They no longer work; remove them from those projects' CI secrets.")
    if (ROOT / "deploy" / "frp" / "frpc.env").exists():
        items.append("An frp tunnel token was configured: rotate auth.token in your frp server's frps.toml.")
    tunnel = _env(ROOT / "deploy" / "cloudflare" / "tunnel.env").get("CLOUDFLARE_TUNNEL")
    if tunnel:
        items.append(f"A Cloudflare tunnel named {tunnel} was used: delete it with `cloudflared tunnel delete {tunnel}` and "
                     "remove its DNS record. Its credentials are in ~/.cloudflared.")
    issued = _auth_store_counts()
    if issued:
        items.append(f"{issued} IDE/check-in token(s) and calendar feed URL(s) are revoked. Remove DIA_TOKEN from "
                     "coding-agent MCP configs and unsubscribe the calendar feed.")
    items.append("In VS Code, run 'Developer Assistant: Forget token', then uninstall the extension; "
                 "remove the Live screens browser extension if you installed it.")
    return items


def _text(value) -> str:
    """A database value as text for the checklist; NULL or a non-string becomes empty."""
    return value.strip().rstrip("/") if isinstance(value, str) else ""


def _env(path: Path) -> dict[str, str]:
    try:
        return env_read(path)
    except (OSError, ValueError):
        return {}


def _ci_projects() -> set[str]:
    """Projects with a CI token: source-upload tokens in api/.env and tool-report tokens in the auth store."""
    projects: set[str] = set()
    raw = _env(API / ".env").get("TELEMETRY_CI_PROJECT_TOKENS", "")
    try:
        value = json.loads(raw.strip("'")) if raw else {}
    except ValueError:
        value = {}
    if isinstance(value, dict):
        projects.update(key for key in value if isinstance(key, str))
    projects.update(row["ci_project"] for row in _auth_store().get("ide_tokens") or []
                    if isinstance(row, dict) and isinstance(row.get("ci_project"), str))
    return projects


def _auth_store() -> dict:
    try:
        store = json.loads((WEB / "data" / "auth-store.json").read_text())
    except (OSError, ValueError):
        return {}
    return store if isinstance(store, dict) else {}


def _auth_store_counts() -> int:
    store = _auth_store()
    return sum(len(store.get(key) or []) for key in ("ide_tokens", "checkin_tokens"))


# --- steps ---------------------------------------------------------------------------------------

def _host_modules():
    if sys.platform == "darwin" and not os.environ.get("RUNTIME_SSH_AGENT_SOCKET"):
        socket = os.environ.get("SSH_AUTH_SOCK") or _run(["launchctl", "getenv", "SSH_AUTH_SOCK"]).stdout.strip()
        if socket:
            os.environ["RUNTIME_SSH_AGENT_SOCKET"] = socket
    sys.path.insert(0, str(HOST_DIR))
    import runtime_ssh_credentials as store
    return store


def _run(command: list[str], **kwargs) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, text=True, capture_output=True, check=False, timeout=600, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def remove_ssh_identity() -> str:
    store = _host_modules()
    try:
        store.remove_credentials()
    except store.CredentialStoreError as exc:
        return f"skipped ({exc})"
    finally:
        store.stop_agent()
    return "removed the app's SSH identity from the agent"


def purge_credential_store() -> str:
    store = _host_modules()
    try:
        store._provider()
    except store.CredentialStoreError as exc:
        # No store in this session (a Linux server over SSH, no secret-tool): nothing here can be locked or unlocked.
        raise RuntimeError(f"no OS credential store is reachable from this session ({exc}). If tokens were saved "
                           "from a desktop session, run uninstall there to delete them.") from exc
    try:
        counts = store.purge_all_credentials()
    except store.CredentialStoreError as exc:
        if exc.locked:
            raise Locked(str(exc)) from exc
        raise
    deleted = {kind: count for kind, count in counts.items() if count}
    return "deleted " + (", ".join(f"{count} {kind}" for kind, count in deleted.items()) or "nothing (store was empty)")


def clean_runtime_setups() -> str:
    _host_modules()
    import runtime_setup

    failed = []
    states = runtime_setup.list_states()
    for state in states:
        try:
            result = runtime_setup.cleanup(approve=lambda *args, **kwargs: None,
                                           project_id=state.get("project_id"), environment=state.get("environment"))
        except Exception as exc:  # noqa: BLE001 — the next setup must still be restored (failure clause 3)
            result = {"status": "error", "message": str(exc)}
        if result.get("status") != "complete":
            files = ", ".join(state.get("compose_originals", {}) or ["unknown files"])
            failed.append(f"{state.get('project_id')} ({files})")
    if failed:
        raise RuntimeError("cleanup incomplete for " + "; ".join(failed))
    return f"restored {len(states)} project setup(s)"


def remove_index_hooks() -> str:
    registry = STATE / "index-hooks.txt"
    repos = [line for line in registry.read_text().splitlines() if line] if registry.exists() else []
    failed = [repo for repo in repos if Path(repo).is_dir()  # a deleted checkout has no hooks left
              and _run(["bash", str(ROOT / "scripts" / "index-hook.sh"), "uninstall", repo]).returncode]
    if failed:
        raise RuntimeError("could not remove hooks from " + ", ".join(failed))
    return f"removed hooks from {len(repos)} checkout(s)"


def remove_ide_services() -> str:
    """Stop the IDE gateway and its tunnel and delete their launchd or systemd files (clause 6a)."""
    done = _run([sys.executable, str(ROOT / "scripts" / "ide-services.py"), "uninstall"])
    if done.returncode:
        raise RuntimeError((done.stderr or done.stdout).strip() or "ide-services.py failed")
    return done.stdout.strip()


def stop_helpers() -> str:
    for pid_file, script in HELPER_PIDS:
        try:
            pid = int(pid_file.read_text().strip())
        except (OSError, ValueError):
            continue
        if script in _run(["ps", "-p", str(pid), "-o", "command="]).stdout:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        pid_file.unlink(missing_ok=True)
    _run([sys.executable, str(HOST_DIR / "runtime_setup.py"), "stop-host-services"])
    return "stopped"


def remove_containers() -> str:
    if _run(["docker", "info"]).returncode:
        raise RuntimeError("Docker is not running; containers and volumes remain. Start Docker and rerun.")
    problems = []
    # A rerun after the .env files were deleted still needs Compose to parse `env_file: .env`.
    # `down` needs no real values, only every `${NAME:?…}` the Compose files require.
    stubs = [folder / ".env" for folder in (WEB, API) if not (folder / ".env").exists()]
    for stub in stubs:
        required = sorted(set(re.findall(r"\$\{([A-Z0-9_]+):\?", "".join(
            path.read_text() for path in stub.parent.glob("docker-compose*.yml")))))
        stub.write_text("".join(f"{name}=uninstall\n" for name in required))
        stub.chmod(0o600)
    try:
        problems = _compose_down()
    finally:
        for stub in stubs:
            stub.unlink(missing_ok=True)
    _run(["docker", "network", "rm", "devassistant_net"])
    if problems:
        raise RuntimeError("docker compose down failed in " + ", ".join(problems))
    return "removed containers, volumes, networks and local images"


def _compose_down() -> list[str]:
    problems = []
    for folder in (WEB, API, API / "telemetry-agent"):
        base = ["docker", "compose", "--project-directory", str(folder)]
        if folder.name == "telemetry-agent":
            base += ["-f", str(folder / "docker-compose.yml")]
        profiles = _run(base + ["config", "--profiles"]).stdout.split()
        command = base + [arg for profile in profiles for arg in ("--profile", profile)]
        if _run(command + ["down", "--volumes", "--remove-orphans", "--rmi", "local"]).returncode:
            problems.append(folder.relative_to(ROOT).as_posix())
    return problems


def strip_hosts_block(text: str) -> str:
    return re.sub(re.escape(HOSTS_BEGIN) + r".*?" + re.escape(HOSTS_END) + r"\n?", "", text, flags=re.S)


def restore_hosts() -> str:
    current = HOSTS.read_text()
    cleaned = strip_hosts_block(current)
    if cleaned == current:
        return "no installer block"
    writer = ["tee", str(HOSTS)] if os.access(HOSTS, os.W_OK) else ["sudo", "tee", str(HOSTS)]
    if subprocess.run(writer, input=cleaned, text=True, stdout=subprocess.DEVNULL, check=False).returncode:
        raise RuntimeError(f"could not rewrite {HOSTS}; delete the lines between '{HOSTS_BEGIN}' and '{HOSTS_END}'")
    return "removed the installer block"


def mkcert_decision(record: dict | None, ask) -> bool:
    """True to remove the CA: recorded as ours, or confirmed when no record exists (clause 10)."""
    if record is None:
        return ask("No record says whether this installer created the mkcert root CA. "
                   "Remove it from the system trust store and delete its key? [y/N] ")
    return record.get("created_by_installer") is True


def remove_mkcert_ca(ask) -> str:
    path = STATE / "mkcert-ca.json"
    record = json.loads(path.read_text()) if path.exists() else None
    distrust_in_chrome()  # the installer added this entry itself, whoever created the CA
    if not shutil.which("mkcert"):
        return "mkcert not found; nothing removed"
    if not mkcert_decision(record, ask):
        return "left in place (it existed before installation, or you kept it)"
    caroot = (record or {}).get("caroot") or _run(["mkcert", "-CAROOT"]).stdout.strip()
    if _run(["mkcert", "-uninstall"]).returncode:
        raise RuntimeError("mkcert -uninstall failed; the root CA is still trusted")
    if caroot:
        shutil.rmtree(caroot, ignore_errors=True)
    return "removed from the trust store and deleted its key"


def records_to_keep(failures: list[str]) -> set[Path]:
    """Records a rerun needs to finish a step that failed; deleting them would make the failure permanent."""
    failed = lambda title: any(item.startswith(title + ":") for item in failures)  # noqa: E731
    keep: set[Path] = set()
    if failed(RUNTIME_STEP):
        keep |= {STATE_HOME / "runtime" / "setups", STATE_HOME / "runtime" / "host.json",
                 STATE_HOME / "runtime" / "local-setup.json"}
    if failed(HOOKS_STEP):
        keep.add(STATE / "index-hooks.txt")
    if failed(MKCERT_STEP):
        keep.add(STATE / "mkcert-ca.json")
    return keep


def _remove(path: Path, keep: set[Path], problems: list[str]) -> bool:
    """Delete path except kept records inside it; True when something was deleted."""
    if path in keep or not (path.exists() or path.is_symlink()):
        return False
    if path.is_dir() and not path.is_symlink() and any(item.is_relative_to(path) for item in keep):
        return any([_remove(child, keep, problems) for child in path.iterdir()])
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        problems.append(f"{path} ({exc.strerror or exc})")
        return False
    return True


def delete_files(keep: set[Path] = frozenset()) -> str:
    problems: list[str] = []
    removed = sum(_remove(path, set(keep), problems) for path in data_paths())
    if problems:
        # Docker bind mounts can hold root-owned files on Linux.
        raise RuntimeError(f"deleted {removed} path(s); could not delete " + "; ".join(problems)
                           + ". Delete them with sudo, then rerun.")
    kept = f"; kept {len(keep)} record(s) for the failed steps" if keep else ""
    return f"deleted {removed} path(s){kept}"


# --- driver --------------------------------------------------------------------------------------

RUNTIME_STEP = "Restore projects changed by Runtime setup"
HOOKS_STEP = "Remove Git index hooks from your checkouts"
MKCERT_STEP = "Remove the mkcert root CA if the installer created it"


def plan(ask, failures: list[str] | None = None) -> list[tuple[str, object]]:
    """Ordered steps: store first, so a locked store stops everything; files last, Compose needs the .env files.

    The file step reads `failures` as it runs, so it keeps the records a rerun of a failed step needs.
    """
    failures = [] if failures is None else failures
    return [
        ("Remove the app's SSH identity from the SSH agent", remove_ssh_identity),
        ("Delete every app item from the OS credential store", purge_credential_store),
        (RUNTIME_STEP, clean_runtime_setups),
        (HOOKS_STEP, remove_index_hooks),
        ("Stop the IDE gateway and tunnel services", remove_ide_services),
        ("Stop host helpers", stop_helpers),
        ("Remove containers, volumes, networks and images", remove_containers),
        ("Remove the installer's /etc/hosts block", restore_hosts),
        (MKCERT_STEP, lambda: remove_mkcert_ca(ask)),
        ("Delete secrets, tokens and app data files", lambda: delete_files(records_to_keep(failures))),
    ]


def run_steps(steps, out=print, failures: list[str] | None = None) -> list[str]:
    failures = [] if failures is None else failures
    for title, step in steps:
        try:
            out(f"==> {title}: {step()}")
        except Locked as exc:
            out(f"==> {title}: STOPPED — {exc}")
            out("Nothing else was deleted. Unlock the credential store, then run: bash install.sh uninstall")
            raise
        except Exception as exc:  # noqa: BLE001 — every step is best-effort (constraints)
            failures.append(f"{title}: {exc}")
            out(f"==> {title}: FAILED — {exc}")
    return failures


def _ask(prompt: str) -> bool:
    return sys.stdin.isatty() and input(prompt).strip().lower() in ("y", "yes")


def main(argv: list[str]) -> int:
    assume_yes = "--yes" in argv
    ask = (lambda prompt: False) if assume_yes else _ask
    failures: list[str] = []
    steps = plan(ask, failures)
    print("This removes Developer Assistant from this machine:\n" + "\n".join(f"  - {title}" for title, _ in steps))
    print("All app data, including reports and indexed code, is deleted. Tokens the app issued stop working.")
    if not assume_yes:
        if not sys.stdin.isatty():
            print("Refusing to uninstall without a terminal; pass --yes to confirm.", file=sys.stderr)
            return 2
        if input("Type uninstall to continue: ").strip() != "uninstall":
            print("Cancelled; nothing was changed.")
            return 1
    try:
        checklist = collect_checklist()
    except Exception as exc:  # noqa: BLE001 — a damaged store must not block the uninstall itself
        checklist = [f"The revoke checklist could not be built ({exc}); check GitHub/GitLab, Sentry, Outline, "
                     "SonarQube and model-provider tokens yourself."]
    try:
        run_steps(steps, failures=failures)
    except Locked:
        return 3
    print("\nRevoke these yourself; the app cannot do it for you:")
    print("\n".join(f"  [ ] {item}" for item in checklist))
    if failures:
        print("\nSome steps failed; fix the cause and rerun `bash install.sh uninstall`:")
        print("\n".join(f"  - {item}" for item in failures))
    if (ROOT / ".git").exists():
        print(f"\n{ROOT} is a Git checkout, so it is kept. Delete it yourself if you no longer need it.")
    elif not failures and ask(f"\nDelete the application folder {ROOT}? [y/N] "):
        shutil.rmtree(ROOT)
        print("Application folder deleted.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
