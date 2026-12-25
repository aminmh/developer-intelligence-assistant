#!/usr/bin/env python3
"""Keep the IDE gateway and its tunnel running, so alerts still arrive after this computer restarts.

    ide-services.py install --tunnel frp|cloudflare [--port 3080]
    ide-services.py status
    ide-services.py uninstall

Spec: .archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 30-36, F4).
Uses launchd user agents on macOS and systemd user services on Linux. Standard library only.
A service file holds absolute program paths and a port, never a secret: the frp token stays in deploy/frp/frpc.env.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("INSTALL_ROOT") or Path(__file__).resolve().parents[1])
STATE_HOME = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "devassistant"
RECORD = STATE_HOME / "ide-services.json"
RETRY_SECONDS = 30
WEB_APP = "http://127.0.0.1:3000"
# service name -> (launchd label, systemd unit)
SERVICES = {"gateway": ("dev.developer-assistant.ide-gateway", "developer-assistant-ide-gateway.service"),
            "tunnel": ("dev.developer-assistant.ide-tunnel", "developer-assistant-ide-tunnel.service")}
TUNNELS = {
    "frp": {"program": "frpc", "script": "ide-tunnel-frp.sh", "settings": Path("deploy/frp/frpc.env"),
            "needs": ("FRP_SERVER_ADDR", "FRP_TOKEN", "FRP_DOMAIN"), "domain": "FRP_DOMAIN", "private": True,
            "get": "brew install frpc, or the official release from github.com/fatedier/frp"},
    "cloudflare": {"program": "cloudflared", "script": "ide-tunnel-cloudflare.sh", "settings": Path("deploy/cloudflare/tunnel.env"),
                   "needs": ("CLOUDFLARE_TUNNEL", "CLOUDFLARE_HOSTNAME"), "domain": "CLOUDFLARE_HOSTNAME", "private": False,
                   "get": "brew install cloudflared, or see developers.cloudflare.com"},
}


class Problem(RuntimeError):
    """Something the user has to fix; the message says how."""


def run(command: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, text=True, capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def mac() -> bool:
    return sys.platform == "darwin"


def service_file(name: str) -> Path:
    label, unit = SERVICES[name]
    if mac():
        return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / unit


def log_hint(name: str) -> str:
    return f"tail -n 20 {shlex.quote(str(STATE_HOME / f'ide-{name}.log'))}" if mac() else f"journalctl --user -u {SERVICES[name][1]} -n 20"


# --- what to install --------------------------------------------------------------------------------

def read_settings(path: Path) -> dict[str, str]:
    """The NAME=value lines of a settings file that the tunnel script sources."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        if separator and not name.startswith("#"):
            try:
                values[name.strip()] = " ".join(shlex.split(value, comments=True))
            except ValueError as exc:
                raise Problem(f"{path} has an unreadable value for {name.strip()}.") from exc
    return values


def program(name: str, get: str) -> str:
    found = shutil.which(name)
    if not found:
        raise Problem(f"{name} is not installed ({get}). Nothing was changed.")
    return os.path.abspath(found)


def checked_plan(tunnel: str, port: int) -> dict[str, Any]:
    """Every program and setting the services need, or a Problem before any file is written (F4)."""
    spec = TUNNELS[tunnel]
    node, bash = program("node", "nodejs.org"), program("bash", "your system's package manager")
    curl, tool = program("curl", "your system's package manager"), program(spec["program"], spec["get"])
    settings = ROOT / spec["settings"]
    if not settings.is_file():
        raise Problem(f"{spec['settings']} is missing. Copy {spec['settings']}.example and fill it in. Nothing was changed.")
    if spec["private"] and stat.S_IMODE(settings.stat().st_mode) != 0o600:
        raise Problem(f"{spec['settings']} holds a secret; make it private first: chmod 600 {shlex.quote(str(settings))}. Nothing was changed.")
    values = read_settings(settings)
    missing = [name for name in spec["needs"] if not values.get(name)]
    if missing:
        raise Problem(f"Set {', '.join(missing)} in {spec['settings']}. Nothing was changed.")
    folders = list(dict.fromkeys([os.path.dirname(tool), os.path.dirname(curl), "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]))
    return {
        "public_url": f"https://{values[spec['domain']]}",
        "gateway": {"description": "Developer Assistant IDE gateway", "command": [node, str(ROOT / "web/scripts/ide-gateway.mjs")],
                    "environment": {"IDE_GATEWAY_PORT": str(port)}},
        "tunnel": {"description": f"Developer Assistant IDE tunnel ({tunnel})", "command": [bash, str(ROOT / "scripts" / spec["script"]), str(port)],
                   "environment": {"PATH": ":".join(folders)}}}


def launchd_file(name: str, service: dict[str, Any]) -> bytes:
    log = str(STATE_HOME / f"ide-{name}.log")
    return plistlib.dumps({"Label": SERVICES[name][0], "ProgramArguments": service["command"], "EnvironmentVariables": service["environment"],
                           "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": RETRY_SECONDS,
                           "StandardOutPath": log, "StandardErrorPath": log})


def systemd_file(name: str, service: dict[str, Any]) -> bytes:
    quote = lambda value: '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'  # noqa: E731
    command = " ".join(quote(part).replace("$", "$$") for part in service["command"])
    environment = "".join(f"Environment={quote(f'{key}={value}')}\n" for key, value in service["environment"].items())
    after = f"After={SERVICES['gateway'][1]}\n" if name == "tunnel" else ""
    # StartLimitIntervalSec=0: keep trying however often it ends, for example while the web app is still starting.
    return (f"[Unit]\nDescription={service['description']}\n{after}StartLimitIntervalSec=0\n\n"
            f"[Service]\nExecStart={command}\n{environment}Restart=always\nRestartSec={RETRY_SECONDS}\n\n"
            f"[Install]\nWantedBy=default.target\n").encode()


# --- the service manager ----------------------------------------------------------------------------

def stop(name: str) -> None:
    label, unit = SERVICES[name]
    if not mac():
        run(["systemctl", "--user", "disable", "--now", unit])
        return
    target = f"gui/{os.getuid()}/{label}"
    run(["launchctl", "bootout", target])
    for _ in range(50):                        # bootout returns before the service has ended
        if run(["launchctl", "print", target]).returncode:
            return
        time.sleep(0.1)


def start(name: str) -> None:
    label, unit = SERVICES[name]
    if mac():
        done = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(service_file(name))])
    else:
        run(["systemctl", "--user", "daemon-reload"])
        done = run(["systemctl", "--user", "enable", "--now", unit])
    if done.returncode:
        raise Problem(f"The {name} service did not start: {(done.stderr or done.stdout).strip() or 'no reason was given'}. "
                      "Sign in to a desktop or SSH session of your own user, not with sudo, and run install again.")


def running(name: str) -> bool:
    label, unit = SERVICES[name]
    if mac():
        return "state = running" in run(["launchctl", "print", f"gui/{os.getuid()}/{label}"]).stdout
    return run(["systemctl", "--user", "is-active", unit]).stdout.strip() == "active"


def remove() -> list[Path]:
    """Stop both services and delete their files; the files that were there."""
    found = [service_file(name) for name in SERVICES if service_file(name).exists()]
    for name in ("tunnel", "gateway"):
        if service_file(name).exists():
            stop(name)
            service_file(name).unlink(missing_ok=True)
    if found and not mac():
        run(["systemctl", "--user", "daemon-reload"])
    RECORD.unlink(missing_ok=True)
    return found


def install(tunnel: str, port: int) -> None:
    if not mac() and not shutil.which("systemctl"):
        raise Problem("This system has no systemd, so services cannot be installed. Run just ide-gateway and the tunnel yourself.")
    plan = checked_plan(tunnel, port)
    if not service_file("gateway").exists() and fetch(f"http://127.0.0.1:{port}/healthz") is not None:
        raise Problem(f"Something already answers on port {port}. Stop the gateway you started by hand, then run install again. Nothing was changed.")
    remove()
    STATE_HOME.mkdir(parents=True, exist_ok=True)
    for name in SERVICES:
        path = service_file(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((launchd_file if mac() else systemd_file)(name, plan[name]))
    RECORD.write_text(json.dumps({"tunnel": tunnel, "port": port, "public_url": plan["public_url"]}))
    for name in SERVICES:
        start(name)
    print(f"Installed. The gateway and the {tunnel} tunnel now start by themselves and restart when they end.")
    print(f"The tunnel needs up to {RETRY_SECONDS * 2} seconds the first time. Then check everything with: just ide-services status")
    if not mac() and run(["loginctl", "show-user", getpass.getuser(), "-p", "Linger", "--value"]).stdout.strip() != "yes":
        print(f"These services stop when you sign out. To keep them running: sudo loginctl enable-linger {shlex.quote(getpass.getuser())}")


# --- status -----------------------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any) -> None:
        return None


def fetch(url: str) -> int | None:
    """The HTTP status a URL answers with; None when nothing answers."""
    request = urllib.request.Request(url, headers={"User-Agent": "developer-assistant-status"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as answer:
            return answer.status
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code
    except (OSError, ValueError):
        return None


def checks(record: dict[str, Any]) -> list[tuple[str, Any, str]]:
    """(what is checked, a test that returns None or what was found, the fix), in the order a request travels."""
    local, public = f"http://127.0.0.1:{record['port']}", record["public_url"]

    def answers(url: str, wanted: int):
        def test() -> str | None:
            got = fetch(url)
            return None if got == wanted else f"{url} answered {got}, not {wanted}" if got else f"nothing answers at {url}"
        return test

    def gateway() -> str | None:
        return next((found for path, wanted in (("/healthz", 200), ("/api/config", 404)) if (found := answers(local + path, wanted)())), None)

    reinstall = f"just ide-services install --tunnel {record['tunnel']}"
    denied = " If it says 'Operation not permitted', allow bash and node full disk access in System Settings, Privacy & Security." if mac() else ""
    return [
        ("The app", answers(f"{WEB_APP}/api/ide/me", 401), "Start it: just up"),
        ("The gateway", gateway, f"See why it does not run: {log_hint('gateway')}. Or install it again: {reinstall}.{denied}"),
        ("The tunnel service", lambda: None if running("tunnel") else "it is not running",
         f"It tries again every {RETRY_SECONDS} seconds. See why it ended: {log_hint('tunnel')}.{denied}"),
        ("The public address", answers(f"{public}/healthz", 200),
         f"Check that the name points at your tunnel and that its server runs. The tunnel's own messages: {log_hint('tunnel')}"),
        ("Only the IDE API is public", answers(f"{public}/api/config", 404),
         "The public address reaches more than the gateway. Stop it now with just ide-services uninstall, then point it at the gateway's port."),
        ("The public API asks for a token", answers(f"{public}/api/ide/me", 401),
         "The tunnel reaches the gateway, but the app does not answer through it. Look at the proxy or access rules in front of the tunnel."),
    ]


def status() -> int:
    try:
        record = json.loads(RECORD.read_text())
    except (OSError, ValueError):
        record = None
    if not record or not all(service_file(name).exists() for name in SERVICES):
        print("The services are not installed. Install them with: just ide-services install --tunnel frp (or cloudflare)")
        return 1
    for title, test, fix in checks(record):
        found = test()
        if found:
            print(f"FAILED  {title}: {found}\n        {fix}")
            return 1
        print(f"ok      {title}")
    print(f"Alerts reach developers at {record['public_url']}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="just ide-services", description="Keep the IDE gateway and its tunnel running.")
    actions = parser.add_subparsers(dest="action", required=True)
    add = actions.add_parser("install", help="install and start both services")
    add.add_argument("--tunnel", required=True, choices=sorted(TUNNELS))
    add.add_argument("--port", type=int, default=3080)
    actions.add_parser("status", help="check the whole path, from the app to the public address")
    actions.add_parser("uninstall", help="stop both services and delete their files")
    args = parser.parse_args(argv)
    try:
        if args.action == "install":
            if not 1 <= args.port <= 65535:
                raise Problem("The port must be between 1 and 65535.")
            install(args.tunnel, args.port)
        elif args.action == "status":
            return status()
        else:
            removed = remove()
            print(f"Stopped the services and deleted {len(removed)} file(s)." if removed else "The services were not installed.")
    except Problem as exc:
        print(exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
