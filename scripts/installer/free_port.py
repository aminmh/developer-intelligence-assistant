"""Move an installed app off a port that another program holds (`just up-dev`).

``ports`` runs before the services start. ``sign-in`` runs after them: the sign-in server keeps the app's address from
its first start, so a new port has to be written to it. A public server is never moved.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time

from config import generate, is_server, selected, url, validate
from state import ROOT, STATE, env_read, load, save

PENDING = STATE / "sign-in-pending"
CANDIDATES = range(8443, 8463)


def listening(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def own_ports() -> set[int]:
    """What this app's own proxy publishes now; its ports are not somebody else's."""
    result = subprocess.run(["docker", "compose", "--project-directory", str(ROOT / "web"), "ps", "--format", "json",
                             "local-https"], capture_output=True, text=True)
    raw = result.stdout.strip() if result.returncode == 0 else ""
    rows = json.loads(raw) if raw.startswith("[") else [json.loads(line) for line in raw.splitlines() if line]
    return {int(p["PublishedPort"]) for row in rows for p in row.get("Publishers") or [] if p.get("PublishedPort")}


def moves(choices: dict, busy) -> dict[int, int]:
    """Each taken HTTPS port of the app, and the free one that replaces it."""
    used = {choices["hosts"][name]["port"] for name in selected(choices)} | {choices["bolt_port"], choices["grpc_port"]}
    found = {}
    for port in sorted({choices["hosts"][name]["port"] for name in selected(choices)}):
        if busy(port):
            free = next((p for p in CANDIDATES if p not in used and not busy(p)), None)
            if free is None:
                raise RuntimeError(f"Port {port} is in use, and no port from 8443 to 8462 is free.")
            found[port] = free
            used.add(free)
    return found


def move_ports() -> None:
    choices = validate(load(STATE / "choices.json"))
    if is_server(choices):
        return
    own = own_ports()
    found = moves(choices, lambda port: port not in own and listening(port))
    if not found:
        return
    for entry in choices["hosts"].values():
        entry["port"] = found.get(entry["port"], entry["port"])
    validate(choices)
    save(STATE / "choices.json", choices)
    PENDING.touch()
    generate()
    from verify import report
    report({}, "A port was in use, so the addresses changed")
    for old, new in found.items():
        print(f"Port {old} is used by another program, so the app moved to port {new}.")
    print(f"The app is now at {url(choices, 'app')}. It stays there; `just install` changes it back.")


def update_sign_in(attempts: int = 30) -> None:
    if not PENDING.exists():
        return
    from verify import browser, configure_oidc
    choices = validate(load(STATE / "choices.json"))
    web = env_read(ROOT / "web/.env")
    for attempt in range(1, attempts + 1):
        try:
            configure_oidc(browser()[0], choices, web)
            break
        except (OSError, RuntimeError, ValueError) as error:  # the sign-in server takes a while to start
            if attempt == attempts:
                print(f"Sign-in still has the old address: {error}. Run `bash install.sh` to finish.", file=sys.stderr)
                return
            time.sleep(4)
    PENDING.unlink()


if __name__ == "__main__":
    {"ports": move_ports, "sign-in": update_sign_in}[sys.argv[1]]()
