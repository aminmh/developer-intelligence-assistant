"""Offline uninstall contracts (.archcore/clean-uninstall.spec.md).

Run: python3 -m unittest discover -s scripts/installer/tests -p test_uninstall.py
Every test uses a temporary application folder and state home; nothing touches the real host.
"""
import importlib
import io
import json
import os
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
