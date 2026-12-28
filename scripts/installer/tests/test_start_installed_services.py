"""`just up` starts what the installer added to the Web stack."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "start-installed-services.sh"


class StartInstalledServicesTests(unittest.TestCase):
    def run_in(self, installed: bool) -> str:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("scripts", "web", ".install", "bin"):
                (root / name).mkdir()
            shutil.copy(SCRIPT, root / "scripts" / SCRIPT.name)
            if installed:
                (root / ".install/choices.json").write_text('{"optional": ["drawio"]}')
                (root / "web/docker-compose.override.yml").write_text("services:\n  local-https:\n")
            docker = root / "bin/docker"
            docker.write_text('#!/bin/sh\necho "$@"\n')
            docker.chmod(0o755)
            env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}"}
            return subprocess.run(["bash", str(root / "scripts" / SCRIPT.name)], env=env,
                                  check=True, capture_output=True, text=True).stdout

    def test_starts_the_proxy_and_the_chosen_services(self):
        self.assertTrue(self.run_in(True).rstrip().endswith("--profile drawio up -d local-https drawio"))

    def test_does_nothing_without_an_installation(self):
        self.assertEqual(self.run_in(False), "")


if __name__ == "__main__":
    unittest.main()
