#!/usr/bin/env python3
"""Add this install's MCP server (ide/mcp/dia_mcp.py) to the developer's coding agent. The token is asked for."""
from __future__ import annotations

import getpass
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.request import HTTPSHandler, ProxyHandler, build_opener
import ssl

from config import is_server, url, validate
from state import ROOT, STATE, load
from system import run
from verify import request

NAME = "developer-assistant"
ADAPTER = ROOT / "ide/mcp/dia_mcp.py"
AGENTS = (("claude", "Claude Code"), ("codex", "Codex"), ("cursor", "Cursor"), ("other", "Another agent (show the settings)"))


def install() -> tuple[str, str]:
    """This install's address, and the certificate authority a local install signs itself with."""
    if not (STATE / "choices.json").exists():
        return "http://localhost:3000", ""
    c = validate(load(STATE / "choices.json"))
    return url(c, "app"), "" if is_server(c) else run("mkcert", "-CAROOT") + "/rootCA.pem"


def server(env: dict) -> dict:
    return {"command": shutil.which("python3") or "python3", "args": [str(ADAPTER)], "env": env}


def add_command(agent: str, env: dict) -> list[str]:
    entry = server(env)
    scope = ["--scope", "user"] if agent == "claude" else []  # every project, not only this folder
    pairs = [item for key, value in env.items() for item in ("--env", f"{key}={value}")]
    return [agent, "mcp", "add", NAME, *scope, *pairs, "--", entry["command"], *entry["args"]]


def write_cursor(path: Path, env: dict) -> None:
    try:
        settings = json.loads(path.read_text()) if path.exists() else {}
        servers = settings.setdefault("mcpServers", {})
        servers[NAME] = server(env)
    except (ValueError, AttributeError, TypeError):
        raise RuntimeError(f"{path} is not valid JSON; fix it first. Nothing was changed.") from None
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch(mode=0o600)
    path.write_text(json.dumps(settings, indent=2) + "\n")


def check_token(address: str, ca: str, token: str) -> None:
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=ca or None)))
    try:
        status, _, _ = request(opener, address + "/api/ide/projects/match?remote=check",
                               headers={"Authorization": "Bearer " + token})
    except OSError as error:
        raise RuntimeError(f"{address} does not answer ({error}). Start the app first. Nothing was changed.") from None
    if status == 401:
        raise RuntimeError("The app refused this token. Nothing was changed.")


def main() -> int:
    if not sys.stdin.isatty():
        raise RuntimeError("Setting up MCP needs a terminal.")
    for number, (_, label) in enumerate(AGENTS, 1):
        print(f"  {number}. {label}")
    choice = input("Coding agent [1]: ").strip() or "1"
    if choice not in {str(n) for n in range(1, len(AGENTS) + 1)}:
        raise RuntimeError("Choose a number from the list. Nothing was changed.")
    agent = AGENTS[int(choice) - 1][0]
    address, ca = install()
    env = {"DIA_URL": address, **({"SSL_CERT_FILE": ca} if ca else {})}
    if agent == "other" or (agent != "cursor" and not shutil.which(agent)):
        if agent != "other":
            print(f"The `{agent}` command is not on this computer's PATH. Add these settings by hand.")
        print(json.dumps({"mcpServers": {NAME: server({**env, "DIA_TOKEN": "<your IDE token>"})}}, indent=2))
        print(f"Create the token in the app under Settings -> IDE tokens: {address}")
        return 0
    print(f"Create a token in the app under Settings -> IDE tokens: {address}")
    token = getpass.getpass("IDE token (hidden): ").strip()
    if not token:
        raise RuntimeError("No token was given. Nothing was changed.")
    check_token(address, ca, token)
    env["DIA_TOKEN"] = token
    if agent == "cursor":
        write_cursor(Path(os.path.expanduser("~/.cursor/mcp.json")), env)
    else:
        if agent == "claude":  # `add` refuses a name that exists
            subprocess.run([agent, "mcp", "remove", NAME, "--scope", "user"], capture_output=True)
        if subprocess.run(add_command(agent, env), capture_output=True).returncode != 0:
            # The command line holds the token, so it is not printed.
            raise RuntimeError(f"`{agent} mcp add` failed.")
    print(f"Added {NAME} to {dict(AGENTS)[agent]}. Restart the agent to load it.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError, OSError, KeyboardInterrupt) as error:
        print(f"MCP setup: {error or 'cancelled'}", file=sys.stderr)
        raise SystemExit(1)
