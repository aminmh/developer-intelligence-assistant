"""The memory the installer gives the API container, which decides how many PHP language servers run."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

INSTALLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSTALLER))

import config  # noqa: E402


class ApiMemoryTests(unittest.TestCase):
    def limit(self, answer, env=None):
        with mock.patch.object(config.subprocess, "run", return_value=mock.Mock(stdout=answer)):
            return config.api_memory(env or {})

    def test_a_16_gb_machine_gets_room_for_three_servers(self):
        self.assertEqual(self.limit("16500000000\n"), {"PYTHON_API_MEM_LIMIT": "2560m"})

    def test_a_smaller_machine_keeps_the_default(self):
        self.assertEqual(self.limit("8200000000\n"), {})

    def test_a_value_already_set_stays(self):
        self.assertEqual(self.limit("33000000000", {"PYTHON_API_MEM_LIMIT": "4g"}), {})

    def test_docker_that_does_not_answer_keeps_the_default(self):
        self.assertEqual(self.limit(""), {})
        for error in (OSError(), subprocess.TimeoutExpired("docker", 30)):
            with mock.patch.object(config.subprocess, "run", side_effect=error):
                self.assertEqual(config.api_memory({}), {})


if __name__ == "__main__":
    unittest.main()
