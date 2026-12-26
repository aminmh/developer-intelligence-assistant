"""The IDE gateway and tunnel as services, and the two tunnel scripts.

Spec: .archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 30-36, F4).
Run from the repository root: ``python3 -m unittest discover -s scripts/tests``. The service managers and the tunnel
programs are stand-ins: nothing is installed or published on this computer.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
import plistlib
import shlex
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "frp-s3cr3t-value"
GATEWAY = {"/healthz": 200, "/api/ide/me": 401}                       # everything else is 404
WEB_APP = {"/healthz": 200, "/api/ide/me": 401, "/api/config": 200}


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ide services ")    # a path with spaces, as many checkouts have
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root, self.home, self.tools = self.base / "app", self.base / "home", self.base / "tools"
        for folder in (self.root / "scripts", self.root / "deploy/frp", self.root / "deploy/cloudflare", self.home, self.tools):
            folder.mkdir(parents=True)
        for name in ("lib-ide-gateway.sh", "ide-tunnel-frp.sh", "ide-tunnel-cloudflare.sh"):
            shutil.copy(ROOT / "scripts" / name, self.root / "scripts")
        self.frp = self.root / "deploy/frp/frpc.env"
        self.frp.write_text(f"FRP_SERVER_ADDR=frp.example.com\nFRP_TOKEN={TOKEN}\nFRP_DOMAIN=dia.example.com\n")
        self.frp.chmod(0o600)
        (self.root / "deploy/cloudflare/tunnel.env").write_text("CLOUDFLARE_TUNNEL=dia\nCLOUDFLARE_HOSTNAME=cf.example.com\n")

    def tool(self, name: str, body: str = "") -> None:
        path = self.tools / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.base}/calls"\n{body}\n')
        path.chmod(0o755)

    def calls(self) -> str:
        path = self.base / "calls"
        return path.read_text() if path.exists() else ""

    def serve(self, routes: dict[str, int]) -> int:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(routes.get(self.path, 404))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def closed_port(self) -> int:
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        server.server_close()
        return server.server_address[1]


class ServicesTest(Case):
    def setUp(self):
        super().setUp()
        for name in ("node", "frpc", "cloudflared"):
            self.tool(name)
        self.tool("launchctl", '[ "$1" = print ] && { [ -f "' + str(self.base) + '/up" ] && echo "state = running" && exit 0; exit 1; }; exit 0')
        self.tool("systemctl", '[ "$2" = is-active ] && { [ -f "' + str(self.base) + '/up" ] && echo active || echo inactive; }; exit 0')
        self.tool("loginctl", "echo no")
        env = {"INSTALL_ROOT": str(self.root), "HOME": str(self.home), "XDG_STATE_HOME": str(self.base / "state"),
               "XDG_CONFIG_HOME": str(self.home / ".config"), "PATH": f"{self.tools}:/usr/bin:/bin"}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        spec = importlib.util.spec_from_file_location("ide_services", ROOT / "scripts/ide-services.py")
        self.services = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.services)

    def run_as(self, platform: str, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with patch.object(self.services.sys, "platform", platform), redirect_stdout(out), redirect_stderr(out):
            code = self.services.main(list(argv))
        return code, out.getvalue()

    def files(self) -> list[Path]:
        return sorted(path for path in self.home.rglob("*") if path.is_file())

    def test_launchd_services_have_absolute_paths_and_no_token(self):
        port = self.closed_port()
        code, text = self.run_as("darwin", "install", "--tunnel", "frp", "--port", str(port))
        self.assertEqual(code, 0, text)
        gateway, tunnel = (plistlib.loads(path.read_bytes()) for path in self.files())
        self.assertEqual(gateway["ProgramArguments"], [str(self.tools / "node"), str(self.root / "web/scripts/ide-gateway.mjs")])
        self.assertEqual(gateway["EnvironmentVariables"], {"IDE_GATEWAY_PORT": str(port)})
        self.assertEqual(tunnel["ProgramArguments"][1:], [str(self.root / "scripts/ide-tunnel-frp.sh"), str(port)])
        self.assertIn(str(self.tools), tunnel["EnvironmentVariables"]["PATH"].split(":"))       # where frpc is
        for service in (gateway, tunnel):
            self.assertTrue(service["RunAtLoad"] and service["KeepAlive"])
            self.assertTrue(all(os.path.isabs(part) for part in service["ProgramArguments"][:2]))
        self.assertIn(f"bootstrap gui/{os.getuid()} {self.files()[0]}", self.calls())
        self.assert_no_token()

    def test_systemd_services_restart_and_say_when_they_stop_at_sign_out(self):
        code, text = self.run_as("linux", "install", "--tunnel", "cloudflare", "--port", str(self.closed_port()))
        self.assertEqual(code, 0, text)
        self.assertIn("sudo loginctl enable-linger", text)
        gateway, tunnel = (path.read_text() for path in self.files())
        [command] = [line.partition("=")[2] for line in tunnel.splitlines() if line.startswith("ExecStart=")]
        self.assertEqual(shlex.split(command)[1], str(self.root / "scripts/ide-tunnel-cloudflare.sh"))      # the space is kept
        for unit in (gateway, tunnel):
            self.assertIn("Restart=always", unit)
            self.assertIn("WantedBy=default.target", unit)
        self.assertIn("systemctl --user enable --now developer-assistant-ide-tunnel.service", self.calls())
        self.tool("loginctl", "echo yes")
        self.assertNotIn("enable-linger", self.run_as("linux", "install", "--tunnel", "cloudflare", "--port", str(self.closed_port()))[1])

    def assert_no_token(self):
        for path in [*self.files(), *(self.base / "state").rglob("*")]:
            if path.is_file():
                self.assertNotIn(TOKEN, path.read_text(errors="replace"), path)
        self.assertNotIn(TOKEN, self.calls())

    def test_nothing_is_written_when_something_is_missing(self):
        def refused(expected: str, tunnel: str = "frp") -> None:
            code, text = self.run_as("darwin", "install", "--tunnel", tunnel, "--port", str(port))
            self.assertEqual((code, self.files(), self.calls()), (2, [], ""), text)
            self.assertIn(expected, text)
            self.assertNotIn(TOKEN, text)
        port = self.closed_port()
        self.frp.chmod(0o644)
        refused("chmod 600")
        self.frp.chmod(0o600)
        self.frp.write_text(f"FRP_TOKEN={TOKEN}\n#FRP_DOMAIN=x\n")
        refused("FRP_SERVER_ADDR, FRP_DOMAIN")
        self.frp.unlink()
        refused("frpc.env.example")
        (self.tools / "frpc").unlink()
        refused("frpc is not installed")
        (self.tools / "cloudflared").unlink()
        refused("cloudflared is not installed", "cloudflare")

    def test_a_gateway_started_by_hand_is_not_replaced(self):
        code, text = self.run_as("darwin", "install", "--tunnel", "frp", "--port", str(self.serve(GATEWAY)))
        self.assertEqual((code, self.files()), (2, []))
        self.assertIn("Stop the gateway you started by hand", text)

    def test_uninstall_stops_both_and_deletes_their_files(self):
        self.run_as("darwin", "install", "--tunnel", "frp", "--port", str(self.closed_port()))
        self.assertEqual(self.run_as("darwin", "uninstall")[0], 0)
        self.assertEqual(self.files(), [])
        for name in ("ide-gateway", "ide-tunnel"):
            self.assertIn(f"bootout gui/{os.getuid()}/dev.developer-assistant.{name}", self.calls())
        self.assertIn("were not installed", self.run_as("darwin", "uninstall")[1])

    def test_status_names_the_first_step_that_fails_and_its_fix(self):
        self.assertIn("not installed", self.run_as("linux", "status")[1])
        port = self.closed_port()
        self.run_as("linux", "install", "--tunnel", "frp", "--port", str(port))
        gateway, app, public, leaking, no_app = (self.serve(routes) for routes in (
            GATEWAY, WEB_APP, GATEWAY, {**GATEWAY, "/api/config": 200}, {**GATEWAY, "/api/ide/me": 502}))
        record = self.services.RECORD

        def check(app_port: int, gateway_port: int, public_port: int) -> tuple[int, list[str], str]:
            record.write_text(json.dumps({"tunnel": "frp", "port": gateway_port, "public_url": f"http://127.0.0.1:{public_port}"}))
            with patch.object(self.services, "WEB_APP", f"http://127.0.0.1:{app_port}"):
                code, text = self.run_as("linux", "status")
            return code, [line[8:] for line in text.splitlines() if line.startswith("ok")], text

        code, passed, text = check(port, port, port)
        self.assertEqual((code, passed), (1, []))
        self.assertIn("The app: nothing answers", text)
        self.assertIn("just up", text)
        code, passed, text = check(app, port, port)
        self.assertEqual(passed, ["The app"])
        self.assertIn("journalctl --user -u developer-assistant-ide-gateway", text)
        self.assertIn("/api/config answered 200", check(app, app, port)[2])            # the web app is not the gateway
        self.assertIn("The tunnel service: it is not running", check(app, gateway, public)[2])
        (self.base / "up").touch()
        self.assertIn("The public address: nothing answers", check(app, gateway, port)[2])
        self.assertIn("just ide-services uninstall", check(app, gateway, leaking)[2])
        self.assertIn("The public API asks for a token", check(app, gateway, no_app)[2])
        code, passed, text = check(app, gateway, public)
        self.assertEqual((code, len(passed)), (0, 6), text)


class TunnelScriptsTest(Case):
    def run_script(self, name: str, port: int) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(self.root / "scripts" / name), str(port)], text=True, capture_output=True, timeout=30,
                              env={"PATH": f"{self.tools}:/usr/bin:/bin", "HOME": str(self.home), "TMPDIR": str(self.base)})

    def test_only_a_gateway_is_published(self):
        self.tool("frpc")
        self.tool("cloudflared")
        silent, web_app = self.closed_port(), self.serve(WEB_APP)
        broken = self.serve({"/healthz": 200, "/api/config": 500})     # an app in trouble is still not the gateway
        for script in ("ide-tunnel-frp.sh", "ide-tunnel-cloudflare.sh"):
            for port, reason in ((silent, "No IDE gateway answers"), (web_app, "refusing to publish"), (broken, "refusing to publish")):
                with self.subTest(script=script, reason=reason):
                    done = self.run_script(script, port)
                    self.assertEqual(done.returncode, 2, done.stderr)
                    self.assertIn(reason, done.stderr)
        self.assertEqual(self.calls(), "")

    def test_a_gateway_is_published_at_the_configured_name(self):
        self.tool("frpc", 'cat "$2"')
        self.tool("cloudflared", 'cat "$3"')
        port = self.serve(GATEWAY)
        frp, cloudflare = (self.run_script(name, port) for name in ("ide-tunnel-frp.sh", "ide-tunnel-cloudflare.sh"))
        self.assertEqual((frp.returncode, cloudflare.returncode), (0, 0), frp.stderr + cloudflare.stderr)
        self.assertIn(f"localPort = {port}", frp.stdout)
        self.assertIn(f"service: http://127.0.0.1:{port}\n  - service: http_status:404", cloudflare.stdout)
        self.assertIn("--protocol auto run dia", self.calls())
        self.assertNotIn(TOKEN, self.calls())
        self.assertEqual(list(self.base.glob("*-dia.*")), [])           # the temporary configuration is gone

    def test_frp_settings_others_can_read_are_refused(self):
        self.tool("frpc")
        self.frp.chmod(0o640)
        self.assertIn("chmod 600", self.run_script("ide-tunnel-frp.sh", self.serve(GATEWAY)).stderr)


if __name__ == "__main__":
    unittest.main()
