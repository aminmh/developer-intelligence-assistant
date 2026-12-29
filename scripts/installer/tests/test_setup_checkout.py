"""The library install runs beside uncommitted changes, but never commits them."""
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[2] / "setup-php-telemetry.sh").read_text()
CHECK = SCRIPT[SCRIPT.index("# Uncommitted changes stay as they are"):SCRIPT.index('plan="Project:')]


class CheckoutTests(unittest.TestCase):
    def check(self, changed: str, installed: str = "no") -> int:
        with tempfile.TemporaryDirectory() as folder:
            def git(*args):
                subprocess.run(["git", "-C", folder, "-c", "user.email=t@t", "-c", "user.name=t", *args], check=True,
                               capture_output=True)
            git("init", "-q")
            for name in ("composer.json", "composer.lock", "Dockerfile"):
                (Path(folder) / name).write_text("{}\n")
            git("add", "-A")
            git("commit", "-qm", "x")
            (Path(folder) / changed).write_text("changed\n")
            script = ('set -euo pipefail; ui_error() { :; }; ui_note() { :; }; '
                      f'target_dir="$1"; installed={installed}; adapter=symfony\n{CHECK}')
            return subprocess.run(["bash", "-c", script, "check", folder], capture_output=True).returncode

    def test_other_changes_do_not_stop_it(self):
        self.assertEqual(self.check("Dockerfile"), 0)

    def test_own_changes_to_a_committed_file_stop_it(self):
        self.assertEqual(self.check("composer.json"), 2)

    def test_a_stopped_run_resumes(self):
        self.assertEqual(self.check("composer.json", installed="yes"), 0)


if __name__ == "__main__":
    unittest.main()
