"""Faults a fresh Linux installation met: each one stopped it before the end."""
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

INSTALLER = Path(__file__).resolve().parents[1]
ROOT = INSTALLER.parents[1]
sys.path.insert(0, str(INSTALLER))

import cli  # noqa: E402
import config  # noqa: E402
import system  # noqa: E402
import verify  # noqa: E402


class FreshInstallTests(unittest.TestCase):
    def test_every_action_the_stages_call_exists(self):
        script = (INSTALLER / "install.sh").read_text()
        called = set(re.findall(r"\bctl ([a-z][a-z-]*)", script))
        source = (INSTALLER / "cli.py").read_text()
        handled = set(re.findall(r'action == "([a-z-]+)"', source))
        for group in re.findall(r"action in \(([^)]*)\)", source):
            handled |= set(re.findall(r'"([a-z-]+)"', group))
        self.assertEqual(called - handled, set())

    def test_the_expected_helper_version_is_the_helpers_own(self):
        source = (ROOT / "api/telemetry-dev/runtime_setup.py").read_text()
        self.assertIn(f"HELPER_API_VERSION = {verify.helper_api_version()}\n", source)

    def test_only_embedding_models_are_downloaded(self):
        self.assertEqual(config.defaults()["models"], ["bge-m3"])
        choices = {"models": ["bge-m3", "gemma3:4b"]}  # saved by an earlier installer
        with mock.patch("state.env_read", return_value={"OLLAMA_EMBED_MODEL": "bge-m3"}):
            self.assertEqual(cli.embedding_models(choices), ["bge-m3"])

    def test_no_image_comes_from_the_removed_minio_repositories(self):
        compose = (ROOT / "api/docker-compose.yml").read_text()
        self.assertNotRegex(compose, r"image:\s*(quay\.io/)?minio/")

    def test_every_module_compose_runs_is_in_the_image(self):
        compose = (ROOT / "api/docker-compose.yml").read_text()
        app = ROOT / "api/Python-Service/app"  # the image copies its contents into the working directory
        for module in re.findall(r'"python", "-m", "([\w.]+)"', compose):
            self.assertTrue((app / (module.replace(".", "/") + ".py")).is_file(), module)


class LinuxDependencyTests(unittest.TestCase):
    def install(self, present, candidate="22.22.1+dfsg-1"):
        commands = []
        with mock.patch.object(system.platform, "system", return_value="Linux"), \
                mock.patch.object(system, "server_install", return_value=False), \
                mock.patch.object(system, "satisfied", side_effect=lambda name: name in present), \
                mock.patch.object(system, "apt_candidate", return_value=candidate), \
                mock.patch.object(system, "report", return_value=True), \
                mock.patch.object(system, "install_ollama") as ollama, \
                mock.patch.object(system.subprocess, "run", side_effect=lambda args, **kwargs: commands.append(args)):
            system.install_dependencies()
        return commands[-1], ollama.called

    def test_missing_node_and_ollama_are_installed(self):
        packages, ollama = self.install(present=set())
        self.assertIn("nodejs", packages)
        self.assertTrue(ollama)

    def test_an_older_apt_node_is_not_installed(self):
        packages, _ = self.install(present=set(), candidate="18.19.1+dfsg-6")
        self.assertNotIn("nodejs", packages)

    def test_present_tools_are_left_alone(self):
        packages, ollama = self.install(present={"node", "ollama"})
        self.assertNotIn("nodejs", packages)
        self.assertFalse(ollama)


class ChromeTrustTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home)
        self.store = self.home / ".local/share/pki/nssdb"
        for patch in (mock.patch.object(system.Path, "home", return_value=self.home),
                      mock.patch.object(system.platform, "system", return_value="Linux"),
                      mock.patch.object(system.shutil, "which", return_value="/usr/bin/certutil")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_chromes_store_gets_the_certificate_authority(self):
        self.store.mkdir(parents=True)
        (self.store / "cert9.db").touch()
        with mock.patch.object(system.subprocess, "run") as run:
            system.trust_in_chrome("/ca/rootCA.pem")
        command = run.call_args.args[0]
        self.assertIn(f"sql:{self.store}", command)
        self.assertEqual(command[-1], "/ca/rootCA.pem")

    def test_without_that_store_nothing_runs(self):
        with mock.patch.object(system.subprocess, "run") as run:
            system.trust_in_chrome("/ca/rootCA.pem")
            system.distrust_in_chrome()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
