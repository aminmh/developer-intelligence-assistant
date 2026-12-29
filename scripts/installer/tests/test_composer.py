"""Composer for the Runtime library install runs in the project's container, or else on this computer."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "composer-host.sh"


class ComposerTests(unittest.TestCase):
    def run_script(self, docker: str) -> str:
        with tempfile.TemporaryDirectory() as folder:
            tools = Path(folder)
            for name, body in (("docker", docker), ("composer", 'echo "host $*"')):
                (tools / name).write_text(f"#!/bin/sh\n{body}\n")
                (tools / name).chmod(0o755)
            env = {"PATH": f"{tools}:/usr/bin:/bin", "HOME": folder}
            return subprocess.run(["bash", str(SCRIPT), "--working-dir=/app/shop", "require", "a/b"], env=env,
                                  capture_output=True, text=True, check=True).stdout.strip()

    def test_runs_in_the_container_that_has_the_project_as_its_owner(self):
        docker = '''case "$1" in
ps) echo c1 ;;
inspect) echo "/app/shop|/var/www/html" ;;
exec) case "$*" in *"command -v"*) ;; *stat*) echo 1000:1000 ;; *) echo "$*" ;; esac ;;
esac'''
        ran = self.run_script(docker)
        self.assertIn("--user 1000:1000 --workdir /var/www/html", ran)
        self.assertTrue(ran.endswith("c1 composer require a/b --ignore-platform-req=ext-opentelemetry --no-scripts"), ran)

    def test_runs_on_this_computer_without_such_a_container(self):
        self.assertEqual(self.run_script("exit 0"), "host --working-dir=/app/shop require a/b --ignore-platform-reqs --no-scripts")


if __name__ == "__main__":
    unittest.main()
