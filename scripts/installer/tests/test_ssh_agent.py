"""The agent socket the containers mount must exist before they are created."""
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "ensure-ssh-agent.sh"


@unittest.skipUnless(shutil.which("ssh-agent"), "needs OpenSSH")
class EnsureSshAgentTests(unittest.TestCase):
    def setUp(self):
        # A short path: a Unix socket name has a small length limit.
        self.home = Path(tempfile.mkdtemp(dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.socket = self.home / ".local/state/devassistant/runtime-host/ssh-agent.sock"
        stubs = self.home / "bin"
        stubs.mkdir()
        (stubs / "uname").write_text("#!/bin/sh\necho Linux\n")
        (stubs / "uname").chmod(0o755)
        self.env = {**os.environ, "HOME": str(self.home), "PATH": f"{stubs}:{os.environ['PATH']}"}
        self.addCleanup(lambda: subprocess.run(["pkill", "-f", f"ssh-agent -a {self.socket}"], check=False))

    def ensure(self):
        return subprocess.run(["bash", str(SCRIPT)], env=self.env, capture_output=True, text=True, check=True).stdout

    def assert_agent_answers(self):
        self.assertTrue(stat.S_ISSOCK(self.socket.stat().st_mode))
        listed = subprocess.run(["ssh-add", "-l"], env={**self.env, "SSH_AUTH_SOCK": str(self.socket)}, capture_output=True)
        self.assertEqual(listed.returncode, 1)  # reachable, no keys

    def test_replaces_the_folder_docker_leaves(self):
        self.socket.mkdir(parents=True)
        self.ensure()
        self.assert_agent_answers()

    def test_replaces_a_socket_nothing_answers(self):
        self.ensure()
        subprocess.run(["pkill", "-f", f"ssh-agent -a {self.socket}"], check=True)
        self.socket.touch()
        self.ensure()
        self.assert_agent_answers()

    def test_keeps_an_agent_that_answers(self):
        self.ensure()
        self.assertEqual(self.ensure(), "")


if __name__ == "__main__":
    unittest.main()
