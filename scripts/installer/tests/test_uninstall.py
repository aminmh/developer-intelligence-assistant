"""Offline uninstall contracts (.archcore/clean-uninstall.spec.md).

Run: python3 -m unittest discover -s scripts/installer/tests -p test_uninstall.py
Every test uses a temporary application folder and state home; nothing touches the real host.
"""
import importlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
from contextlib import closing
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

INSTALLER = Path(__file__).resolve().parents[1]
SECRET = "s3cr3t-value-that-must-never-print"


class UninstallTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="uninstall test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "app"
        self.state_home = Path(self.temp.name) / "state"
        env = {"INSTALL_ROOT": str(self.root), "XDG_STATE_HOME": str(self.state_home),
               "UNINSTALL_HOSTS_FILE": str(Path(self.temp.name) / "hosts")}
        patcher = patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        sys.path.insert(0, str(INSTALLER))
        self.addCleanup(sys.path.remove, str(INSTALLER))
        for name in ("state", "uninstall"):
            sys.modules.pop(name, None)
        self.u = importlib.import_module("uninstall")
        self._sample_install()

    def _sample_install(self):
        snapshots = self.root / "api/Python-Service/app/snapshots"
        snapshots.mkdir(parents=True)
        with closing(sqlite3.connect(snapshots / "snapshots.sqlite")) as db, db:
            db.execute("CREATE TABLE git_sources (repository TEXT, credential_id TEXT)")
            db.execute("INSERT INTO git_sources VALUES ('https://gitlab.example.com/team/api', 'id-1')")
        with closing(sqlite3.connect(snapshots / "sentry.sqlite")) as db, db:
            db.execute("CREATE TABLE sentry_connections (base_url TEXT, organization TEXT, credential_id TEXT)")
            db.execute("INSERT INTO sentry_connections VALUES ('https://sentry.example.com/', 'acme', 'id-2')")
        with closing(sqlite3.connect(snapshots / "code_quality.sqlite")) as db, db:
            db.execute("CREATE TABLE code_quality_outline_connections (instance_url TEXT)")
            db.execute("INSERT INTO code_quality_outline_connections VALUES ('https://outline.example.com')")
            db.execute("CREATE TABLE code_quality_external_analyzers (settings_json TEXT)")
            db.execute("INSERT INTO code_quality_external_analyzers VALUES (?)", (json.dumps(
                {"sonarqube": {"server_url": "https://sonar.example.com/", "credential_id": "id-3"}}),))
        (self.root / "api/.env").write_text(f"GEMINI_API_KEY={SECRET}\nNEO4J_PASSWORD={SECRET}\n"
                                            f"TELEMETRY_CI_PROJECT_TOKENS='{{\"shop\":\"{SECRET}\"}}'\n")
        (self.root / "web/data").mkdir(parents=True)
        (self.root / "web/.env").write_text(f"SESSION_SECRET={SECRET}\n")
        (self.root / "web/data/auth-store.json").write_text(json.dumps({"ide_tokens": [
            {"token_sha256": SECRET}, {"token_sha256": SECRET, "ci_project": "billing"}], "checkin_tokens": []}))
        (self.root / ".install").mkdir()
        (self.state_home / "devassistant/runtime").mkdir(parents=True)

    def test_checklist_names_providers_and_never_prints_a_secret(self):
        text = "\n".join(self.u.collect_checklist())
        for expected in ("gitlab.example.com/team/api", "https://sentry.example.com/settings/acme/auth-tokens/",
                         "https://outline.example.com/settings/api", "https://sonar.example.com/account/security",
                         "GEMINI_API_KEY", "2 IDE/check-in token"):
            self.assertIn(expected, text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn("NEO4J_PASSWORD", text)  # generated locally, not a provider key
        self.assertNotIn("SESSION_SECRET", text)

    def test_checklist_names_projects_of_both_ci_token_kinds(self):
        line = next(item for item in self.u.collect_checklist() if item.startswith("CI tokens"))
        self.assertIn("billing, shop", line)  # release-gate token (auth store), source-upload token (api/.env)

    def test_hosts_block_removal_keeps_other_lines(self):
        original = "127.0.0.1 localhost\n# BEGIN DEVASSISTANT INSTALLER\n127.0.0.1 web.localhost.dev\n# END DEVASSISTANT INSTALLER\n::1 localhost\n"
        self.assertEqual(self.u.strip_hosts_block(original), "127.0.0.1 localhost\n::1 localhost\n")

    def test_mkcert_ca_removed_only_when_the_installer_created_it(self):
        never = lambda prompt: self.fail("must not ask when a record exists")  # noqa: E731
        self.assertTrue(self.u.mkcert_decision({"created_by_installer": True}, never))
        self.assertFalse(self.u.mkcert_decision({"created_by_installer": False}, never))
        self.assertTrue(self.u.mkcert_decision(None, lambda prompt: True))
        self.assertFalse(self.u.mkcert_decision(None, lambda prompt: False))

    def test_credential_store_is_purged_before_containers_and_files(self):
        titles = [title for title, _ in self.u.plan(lambda prompt: False)]
        purge = titles.index("Delete every app item from the OS credential store")
        self.assertLess(purge, titles.index("Remove containers, volumes, networks and images"))
        self.assertLess(titles.index("Remove containers, volumes, networks and images"),
                        titles.index("Delete secrets, tokens and app data files"))

    def test_gateway_and_tunnel_services_are_removed_before_the_files(self):
        titles = [title for title, _ in self.u.plan(lambda prompt: False)]
        self.assertLess(titles.index("Stop the IDE gateway and tunnel services"), titles.index("Delete secrets, tokens and app data files"))
        home, scripts = Path(self.temp.name) / "home", self.root / "scripts"
        scripts.mkdir()
        shutil.copy(INSTALLER.parent / "ide-services.py", scripts)
        tools = Path(self.temp.name) / "tools"
        tools.mkdir()
        for name in ("launchctl", "systemctl"):       # never the real service manager
            (tools / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{tools}/calls"\n[ "$1" != print ]\n')
            (tools / name).chmod(0o755)
        files = [home / "Library/LaunchAgents/dev.developer-assistant.ide-gateway.plist",
                 home / "Library/LaunchAgents/dev.developer-assistant.ide-tunnel.plist"] if sys.platform == "darwin" else [
                 home / ".config/systemd/user/developer-assistant-ide-gateway.service",
                 home / ".config/systemd/user/developer-assistant-ide-tunnel.service"]
        files[0].parent.mkdir(parents=True)
        for path in files:
            path.write_text("x")
        env = {"HOME": str(home), "PATH": f"{tools}:{os.environ['PATH']}"}
        with patch.dict(os.environ, env):
            os.environ.pop("XDG_CONFIG_HOME", None)
            self.assertIn("deleted 2 file(s)", self.u.remove_ide_services())
            self.assertIn("were not installed", self.u.remove_ide_services())      # a second run is safe
        self.assertEqual([path.exists() for path in files], [False, False])
        self.assertIn("ide-tunnel", (tools / "calls").read_text())

    def test_a_named_cloudflare_tunnel_is_on_the_checklist(self):
        settings = self.root / "deploy/cloudflare/tunnel.env"
        settings.parent.mkdir(parents=True)
        settings.write_text("CLOUDFLARE_TUNNEL=dia\nCLOUDFLARE_HOSTNAME=dia.example.com\n")
        self.assertIn("cloudflared tunnel delete dia", "\n".join(self.u.collect_checklist()))
        self.assertIn(settings.resolve(), self.u.data_paths())

    def test_locked_store_stops_every_later_step(self):
        ran = []

        def locked():
            raise self.u.Locked("Unlock the OS keyring and retry.")

        steps = [("store", locked), ("files", lambda: ran.append("files"))]
        with redirect_stdout(io.StringIO()), self.assertRaises(self.u.Locked):
            self.u.run_steps(steps)
        self.assertEqual(ran, [])

    def test_other_failures_are_reported_and_later_steps_still_run(self):
        ran = []

        def broken():
            raise RuntimeError("docker is not running")

        with redirect_stdout(io.StringIO()):
            failures = self.u.run_steps([("docker", broken), ("files", lambda: ran.append("files") or "ok")])
        self.assertEqual(ran, ["files"])
        self.assertEqual(failures, ["docker: docker is not running"])

    def test_delete_files_removes_secrets_registries_and_state(self):
        with redirect_stdout(io.StringIO()):
            self.u.delete_files()
        for gone in ("api/.env", "web/.env", ".install", "web/data", "api/Python-Service/app/snapshots"):
            self.assertFalse((self.root / gone).exists(), gone)
        self.assertFalse((self.state_home / "devassistant").exists())

    def test_compose_down_works_on_a_rerun_after_env_files_were_deleted(self):
        (self.root / "web/.env").unlink()
        (self.root / "web/docker-compose.yml").write_text("x: ${KEYCLOAK_ADMIN_PASSWORD:?set it}\n")
        seen = []

        def run(command, **kwargs):
            if "down" in command:
                seen.append((self.root / "web/.env").read_text())
            return self.u.subprocess.CompletedProcess(command, 0, "", "")

        with patch.object(self.u, "_run", side_effect=run):
            self.u.remove_containers()
        self.assertIn("KEYCLOAK_ADMIN_PASSWORD=uninstall\n", seen)
        self.assertFalse((self.root / "web/.env").exists())
        self.assertTrue((self.root / "api/.env").exists())  # a real file is left as it is

    def test_without_a_terminal_and_without_yes_nothing_changes(self):
        with patch.object(sys.stdin, "isatty", return_value=False), redirect_stdout(io.StringIO()), \
                patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.u.main([]), 2)
        self.assertTrue((self.root / "api/.env").exists())

    def test_git_checkout_is_never_deleted(self):
        (self.root / ".git").mkdir()
        with patch.object(self.u, "plan", return_value=[("noop", lambda: "ok")]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(self.u.main(["--yes"]), 0)
        self.assertTrue(self.root.exists())
        self.assertIn("is a Git checkout, so it is kept", out.getvalue())


    # --- review findings on PR #133 ---------------------------------------------------------------

    def test_failed_steps_keep_the_records_their_rerun_needs(self):
        setups = self.state_home / "devassistant/runtime/setups"
        setups.mkdir(parents=True)
        (setups / "shop.json").write_text("{}")
        (self.root / ".install/index-hooks.txt").write_text("/repo\n")
        (self.root / ".install/mkcert-ca.json").write_text("{}")
        (self.root / ".install/services.txt").write_text(SECRET)
        failures = [f"{self.u.RUNTIME_STEP}: compose failed", f"{self.u.HOOKS_STEP}: no", f"{self.u.MKCERT_STEP}: no"]
        with redirect_stdout(io.StringIO()):
            self.u.delete_files(self.u.records_to_keep(failures))
        self.assertTrue((setups / "shop.json").exists())
        self.assertTrue((self.root / ".install/index-hooks.txt").exists())
        self.assertTrue((self.root / ".install/mkcert-ca.json").exists())
        self.assertFalse((self.root / ".install/services.txt").exists())  # the credential report still goes
        self.assertFalse((self.root / "api/.env").exists())

    def test_the_file_step_sees_failures_of_earlier_steps(self):
        setups = self.state_home / "devassistant/runtime/setups"
        setups.mkdir(parents=True)

        def broken():
            raise RuntimeError("compose failed")

        failures: list[str] = []
        steps = [(title, broken if title == self.u.RUNTIME_STEP else step)
                 for title, step in self.u.plan(lambda prompt: False, failures)
                 if title in (self.u.RUNTIME_STEP, "Delete secrets, tokens and app data files")]
        with redirect_stdout(io.StringIO()):
            self.u.run_steps(steps, failures=failures)
        self.assertTrue(setups.exists())
        self.assertFalse((self.root / "api/.env").exists())

    def test_one_undeletable_path_does_not_stop_the_others(self):
        real_rmtree = self.u.shutil.rmtree

        def rmtree(path, *args, **kwargs):
            if Path(path).name == "data" and Path(path).parent.name == "web":
                raise PermissionError(13, "Permission denied")
            return real_rmtree(path, *args, **kwargs)

        with patch.object(self.u.shutil, "rmtree", side_effect=rmtree), \
                self.assertRaisesRegex(RuntimeError, "could not delete .*web/data"):
            self.u.delete_files()
        self.assertFalse((self.root / "api/Python-Service/app/snapshots").exists())
        self.assertFalse((self.state_home / "devassistant").exists())

    def test_no_credential_store_in_this_session_is_a_failure_not_a_stop(self):
        class Store:
            class CredentialStoreError(Exception):
                locked = True

            def _provider(self):
                raise self.CredentialStoreError("A macOS Keychain or an unlocked Linux Secret Service keyring is required.")

        with patch.object(self.u, "_host_modules", return_value=Store()), \
                self.assertRaisesRegex(RuntimeError, "run uninstall there"):
            self.u.purge_credential_store()

    def test_one_runtime_cleanup_error_does_not_skip_the_others(self):
        cleaned = []

        class RuntimeSetup:
            @staticmethod
            def list_states():
                return [{"project_id": "a", "compose_originals": {"a.yml": ""}}, {"project_id": "b"}]

            @staticmethod
            def cleanup(approve, project_id, environment):
                cleaned.append(project_id)
                if project_id == "a":
                    raise RuntimeError("compose recreate failed")
                return {"status": "complete"}

        with patch.object(self.u, "_host_modules"), patch.dict(sys.modules, {"runtime_setup": RuntimeSetup}), \
                self.assertRaisesRegex(RuntimeError, r"a \(a\.yml\)"):
            self.u.clean_runtime_setups()
        self.assertEqual(cleaned, ["a", "b"])

    def test_null_and_malformed_store_values_do_not_crash_the_checklist(self):
        snapshots = self.root / "api/Python-Service/app/snapshots"
        with closing(sqlite3.connect(snapshots / "sentry.sqlite")) as db, db:
            db.execute("INSERT INTO sentry_connections VALUES (NULL, NULL, 'id-9')")
        with closing(sqlite3.connect(snapshots / "code_quality.sqlite")) as db, db:
            db.execute("INSERT INTO code_quality_outline_connections VALUES (NULL)")
            db.execute("INSERT INTO code_quality_external_analyzers VALUES ('[1, 2]')")
            db.execute("INSERT INTO code_quality_external_analyzers VALUES (NULL)")
        text = "\n".join(self.u.collect_checklist())
        self.assertIn("https://sentry.example.com/settings/acme/auth-tokens/", text)
        self.assertIn("organization (unknown)", text)

    def test_checklist_failure_does_not_block_the_uninstall(self):
        with patch.object(self.u, "collect_checklist", side_effect=sqlite3.DatabaseError("malformed")), \
                patch.object(self.u, "plan", return_value=[("noop", lambda: "ok")]), \
                redirect_stdout(io.StringIO()) as out:
            (self.root / ".git").mkdir()
            self.assertEqual(self.u.main(["--yes"]), 0)
        self.assertIn("could not be built", out.getvalue())

    def test_installs_older_than_the_mkcert_record_ask_at_uninstall(self):
        sys.modules.pop("system", None)
        sys.modules.pop("config", None)
        system = importlib.import_module("system")
        self.assertEqual(system.mkcert_ca_record("/ca", key_exists=False, issued_before=False),
                         {"caroot": "/ca", "created_by_installer": True})
        self.assertEqual(system.mkcert_ca_record("/ca", key_exists=True, issued_before=False),
                         {"caroot": "/ca", "created_by_installer": False})
        self.assertIsNone(system.mkcert_ca_record("/ca", key_exists=True, issued_before=True))

if __name__ == "__main__":
    unittest.main()
