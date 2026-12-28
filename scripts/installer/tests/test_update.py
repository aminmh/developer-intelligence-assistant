"""`just update`: the default branch's commits, then a rebuild and a restart."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "update.sh"


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        (self.folder / "bin").mkdir()
        for name in ("docker", "make", "just"):
            tool = self.folder / "bin" / name
            tool.write_text(f'#!/bin/sh\necho "{name} $@" >> "{self.folder}/calls"\n')
            tool.chmod(0o755)
        self.env = {**os.environ, "PATH": f"{self.folder / 'bin'}{os.pathsep}{os.environ['PATH']}",
                    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull}
        self.origin, self.clone = self.folder / "origin", self.folder / "clone"
        self.git(self.folder, "init", "-q", "-b", "stable", "origin")
        (self.origin / "scripts").mkdir()
        shutil.copy(SCRIPT, self.origin / "scripts/update.sh")
        self.git(self.origin, "add", "-A")
        self.commit("first")
        self.git(self.folder, "clone", "-q", "origin", "clone")

    def git(self, cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], env=self.env, check=True, capture_output=True, text=True).stdout

    def commit(self, message):
        self.git(self.origin, "commit", "-q", "--allow-empty", "-m", message)

    def update(self):
        return subprocess.run(["bash", str(self.clone / "scripts/update.sh")], env=self.env, capture_output=True, text=True)

    def calls(self):
        path = self.folder / "calls"
        return path.read_text() if path.exists() else ""

    def test_new_commits_are_built_and_the_services_restarted(self):
        self.commit("second")
        done = self.update()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("second", self.git(self.clone, "log", "-1", "--format=%s"))
        self.assertLess(self.calls().index("make -C web build"), self.calls().index("just down"))
        self.assertTrue(self.calls().rstrip().endswith("just up"))

    def test_a_newer_checkout_is_not_moved_back(self):
        self.git(self.clone, "switch", "-qc", "next")
        self.git(self.clone, "commit", "-q", "--allow-empty", "-m", "newer")
        done = self.update()
        self.assertIn("Already up to date", done.stdout)
        self.assertEqual(self.git(self.clone, "branch", "--show-current").strip(), "next")
        self.assertEqual(self.calls(), "")

    def test_diverged_and_edited_checkouts_are_left_alone(self):
        (self.clone / "scripts/update.sh").write_text((self.clone / "scripts/update.sh").read_text() + "\n")
        self.assertIn("uncommitted changes", self.update().stderr)
        self.git(self.clone, "commit", "-qam", "mine")
        self.commit("theirs")
        self.assertIn("left as it is", self.update().stderr)
        self.assertEqual(self.calls(), "")


if __name__ == "__main__":
    unittest.main()
