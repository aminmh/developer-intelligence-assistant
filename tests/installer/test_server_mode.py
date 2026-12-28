"""Server mode of the installer (.archcore/installation/public-server-mode.spec.md, clauses 1-5, F1, F4)."""
import contextlib
import copy
import io
import json
import re
import os
from pathlib import Path
import shutil
import socket
import subprocess
import unittest
from unittest import mock

import test_compose
import test_config as fixture
import test_flow
import test_system

HOSTS = {"app": "dia.example.com", "keycloak": "login.example.com", "uploads": "uploads.example.com"}


def server_choices(config):
    choices = config.defaults()
    choices.update(mode="server", acme_email="ops@example.com")
    for name, hostname in HOSTS.items():
        choices["hosts"][name] = {"hostname": hostname, "port": 443}
    return choices


class ServerConfigTest(unittest.TestCase):
    write_env = fixture.ConfigTest.write_env
    read_env = fixture.ConfigTest.read_env
    save_choices = fixture.ConfigTest.save_choices
    snapshot = fixture.ConfigTest.snapshot

    def setUp(self):
        fixture.ConfigTest.setUp(self)
        self.choices = server_choices(self.config)
        self.save_choices()

    def test_an_install_without_a_mode_stays_local(self):
        choices = self.config.defaults()
        del choices["mode"]
        self.assertFalse(self.config.is_server(self.config.validate(choices)))

    def test_unusable_choices_are_refused(self):
        def changed(**change):
            choices = copy.deepcopy(self.choices)
            choices.update(change)
            return choices

        def host(name, **entry):
            choices = copy.deepcopy(self.choices)
            choices["hosts"][name].update(entry)
            return choices
        for choices, message in ((changed(mode="public"), "local or server"), (changed(optional=["outline"]), "local installs only"),
                                 (changed(acme_email=""), "e-mail"), (changed(acme_email="a@b.c }\n"), "e-mail"),
                                 (host("app", hostname="app.localhost.dev"), "public DNS hostname for app"),
                                 (host("app", hostname="dia.internal"), "public DNS hostname"), (host("app", hostname="203.0.113.7"), "public DNS hostname"),
                                 (host("keycloak", port=8443), "port 443"), (host("uploads", hostname=HOSTS["app"]), "own hostname")):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.config.validate(choices)

    def test_generated_settings_turn_server_mode_on_with_strong_secrets(self):
        self.config.generate()
        api, web = self.read_env("api"), self.read_env("web")
        self.assertRegex(api["APP_SECRETS_KEY"], r"^[0-9a-f]{64}$")
        self.assertEqual((api["APP_DEPLOYMENT_MODE"], web["APP_DEPLOYMENT_MODE"]), ("production", "production"))
        self.assertEqual(api["DIA_MODULES"], "team,chat,frontend,schema,data-checks,test-checks")
        self.assertEqual(web["WEB_ORIGIN"], "https://dia.example.com")
        self.assertEqual(web["OIDC_ISSUER"], "https://login.example.com/realms/developer-assistant")
        self.assertEqual(web["SESSION_COOKIE_SECURE"], "true")
        before = self.snapshot()
        self.config.generate()
        self.assertEqual(self.snapshot(), before)

    def test_a_local_install_gets_none_of_it(self):
        self.choices = self.config.defaults()
        self.save_choices()
        self.config.generate()
        for name in ("APP_DEPLOYMENT_MODE", "APP_SECRETS_KEY", "DIA_MODULES"):
            self.assertNotIn(name, self.read_env("api"))

    def test_weak_existing_secrets_stop_before_any_file_changes_and_are_not_shown(self):
        self.write_env("api", {"NEO4J_PASSWORD": "password", "MINIO_ROOT_PASSWORD": "hunter2"})
        before = self.snapshot()
        with self.assertRaises(ValueError) as stopped:
            self.config.generate()
        self.assertIn("NEO4J_PASSWORD in api/.env is a published default", str(stopped.exception))
        self.assertIn("MINIO_ROOT_PASSWORD in api/.env is shorter than", str(stopped.exception))
        self.assertNotIn("hunter2", str(stopped.exception))
        self.assertEqual(self.snapshot(), before)

    def test_selected_modules_are_kept(self):
        self.write_env("api", {"DIA_MODULES": "chat"})
        self.config.generate()
        self.assertEqual(self.read_env("api")["DIA_MODULES"], "chat")

    def test_the_proxy_serves_sign_in_only_and_no_console(self):
        self.config.generate()
        proxy = (self.state.STATE / "Caddyfile").read_text()
        self.assertEqual([line[:-2] for line in proxy.splitlines() if line.endswith(".example.com {")], list(HOSTS.values()))
        self.assertIn("path /realms/developer-assistant/* /resources/*", proxy)
        self.assertIn(r"not path_regexp (\.\.|;|//)", proxy)
        for name in ("qdrant", "neo4j", "minio", "drawio", "outline", "python-api"):
            self.assertNotIn(name, proxy)

    def test_the_first_administrator_can_manage_accounts_and_guessing_is_slowed(self):
        self.config.generate()
        realm = json.loads((self.state.STATE / "realm/developer-assistant-realm.json").read_text())
        self.assertTrue(realm["bruteForceProtected"])
        self.assertEqual(realm["users"][0]["clientRoles"], {"realm-management": ["realm-admin"]})
        self.assertTrue(realm["users"][0]["firstName"] and realm["users"][0]["lastName"])

    def test_going_back_to_a_local_install_restores_local_addresses(self):
        with mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)), \
                mock.patch("builtins.input", side_effect=lambda prompt: "local" if prompt.startswith("Install for") else ""):
            choices = self.config.choose(edit=True)
        self.assertFalse(self.config.is_server(choices))
        self.assertEqual(choices["hosts"]["app"]["hostname"], "app.localhost.dev")


@unittest.skipUnless(shutil.which("docker"), "Docker CLI is unavailable")
class ServerComposeTest(unittest.TestCase):
    document = test_compose.ComposeTest.document

    def setUp(self):
        test_compose.ComposeTest.setUp(self)
        self.choices = server_choices(self.config)
        self.state.save(self.state.STATE / "choices.json", self.choices)
        self.config.generate()

    def test_only_the_proxy_is_published(self):
        api, web = self.document("api", []), self.document("web", [])
        published = {(name, port["published"], port.get("host_ip", "0.0.0.0")) for document in (api, web)
                     for name, service in document.items() for port in service.get("ports", [])}
        self.assertEqual({entry for entry in published if entry[2] != "127.0.0.1"},
                         {("local-https", "80", "0.0.0.0"), ("local-https", "443", "0.0.0.0")})
        self.assertIn(("keycloak", "8180", "127.0.0.1"), published)
        self.assertIn(" start --import-realm", " ".join(web["keycloak"]["command"]))
        self.assertEqual(api["python-api"]["environment"]["APP_DEPLOYMENT_MODE"], "production")
        self.assertEqual(web["web"]["environment"]["APP_DEPLOYMENT_MODE"], "production")
        self.assertTrue(api["python-api"]["environment"]["APP_SECRETS_KEY"])

    def test_uploads_are_checked_before_they_start(self):
        self.assertIn("-hooks-enabled-events=pre-create,post-finish", self.document("api", [])["tusd"]["command"])


class ServerSystemTest(unittest.TestCase):
    host_output = test_system.SystemTest.host_output
    host = test_system.SystemTest.host

    def setUp(self):
        fixture.ConfigTest.setUp(self)
        self.choices = server_choices(self.config)
        self.state.save(self.state.STATE / "choices.json", self.choices)

    def resolve(self, addresses):
        return mock.patch.object(self.system.socket, "getaddrinfo",
                                 side_effect=lambda *_args, **_kw: [(None, None, None, "", (address, 443)) for address in addresses])

    def test_certificates_change_neither_hosts_nor_trust(self):
        with self.resolve(["8.8.8.8"]), mock.patch.object(self.system, "run") as run, \
                mock.patch.object(self.system.subprocess, "run") as commands, contextlib.redirect_stdout(io.StringIO()):
            self.system.certificates()
        run.assert_not_called()
        commands.assert_not_called()

    def test_a_name_without_a_public_address_stops_the_install(self):
        for addresses in (["10.0.0.4"], ["127.0.0.1"], ["8.8.8.8", "fd00::1"]):
            with self.subTest(addresses=addresses), self.resolve(addresses), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "dia.example.com resolves to .* not a public address"):
                    self.system.certificates()
        with mock.patch.object(self.system.socket, "getaddrinfo", side_effect=socket.gaierror), \
                self.assertRaisesRegex(RuntimeError, "dia.example.com does not resolve"):
            self.system.certificates()

    def test_local_tools_are_not_required_and_macos_is_refused(self):
        original = Path.read_text

        def read(path, *args, **kwargs):
            return "ID=ubuntu\n" if str(path) == "/etc/os-release" else original(path, *args, **kwargs)
        missing = {"mkcert", "ollama", "node"}
        with self.host() as stream, mock.patch.object(self.system.platform, "system", return_value="Linux"), \
                mock.patch.object(Path, "read_text", read), \
                mock.patch.object(self.system.shutil, "which", side_effect=lambda name: None if name in missing else name):
            self.assertTrue(self.system.report(strict=True))
        self.assertNotIn("mkcert |", stream.getvalue())
        with self.host() as stream:
            self.assertFalse(self.system.report(strict=False))
        self.assertIn("needs Ubuntu or Debian", stream.getvalue())

    def test_the_review_names_what_becomes_public(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.system.review()
        for expected in ("https://dia.example.com", "https://login.example.com", "https://uploads.example.com", "ops@example.com", "SSH tunnel"):
            self.assertIn(expected, stream.getvalue())


class ServerFlowTest(unittest.TestCase):
    def start(self, **env):
        test_flow.FlowTest.setUp(self)
        just = self.state / "bin/just"
        just.write_text('#!/bin/bash\necho "$*" >> "$INSTALL_ROOT/.install/just-calls"\n')
        (self.root / "api/telemetry-dev/runtime_stack.py").write_text(
            "import os; open(os.environ['INSTALL_ROOT'] + '/.install/just-calls', 'a').write('runtime-stack\\n')\n")
        result = subprocess.run(["bash", str(self.root / "scripts/installer/install.sh"), "install"], input="yes\n", text=True,
                                capture_output=True, env=dict(self.env, INSTALL_ROOT=str(self.root), HOME=str(self.root), **env))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.state / "just-calls"
        return calls.read_text() if calls.exists() else ""

    def test_a_server_starts_no_host_helper_and_a_local_install_starts_them_all(self):
        self.assertEqual(self.start(SERVER="1"), "")
        local = self.start()
        for name in ("_ensure-runtime-helper", "_ensure-host-services", "_ensure-sysmon", "runtime-stack"):
            self.assertIn(name, local)

    def test_recipes_ask_whether_this_is_a_server(self):
        script = fixture.SOURCE.parents[1] / "scripts/is-server-mode.sh"
        folder = fixture.ConfigTest
        folder.setUp(self)
        (self.root / "scripts").mkdir(exist_ok=True)
        copied = shutil.copy2(script, self.root / "scripts/is-server-mode.sh")
        for content, expected in (('APP_DEPLOYMENT_MODE="production"\n', 0), ("APP_DEPLOYMENT_MODE=production\n", 0),
                                  ('APP_DEPLOYMENT_MODE="developer"\n', 1), ("# APP_DEPLOYMENT_MODE=production\n", 1), ("", 1)):
            (self.root / "api/.env").write_text(content)
            self.assertEqual(subprocess.run(["bash", str(copied)]).returncode, expected, content)
        recipes = (fixture.SOURCE.parents[1] / "justfile").read_text()
        for name in ("_ensure-runtime-helper", "_ensure-sysmon", "_ensure-host-services", "_api-runtime-up"):
            self.assertIn("is-server-mode.sh", re.split(rf"\n{name}:[^\n]*\n", recipes)[1].split("\n\n")[0], name)


if __name__ == "__main__":
    unittest.main()
