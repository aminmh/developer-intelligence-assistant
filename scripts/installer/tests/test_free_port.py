"""`just up-dev` moves the app off a taken port."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import free_port  # noqa: E402


class FreePortTests(unittest.TestCase):
    def test_a_taken_port_moves_to_the_first_free_one(self):
        self.assertEqual(free_port.moves(config.defaults(), {443, 8443}.__contains__), {443: 8444})

    def test_free_ports_stay(self):
        self.assertEqual(free_port.moves(config.defaults(), lambda port: False), {})

    def test_it_stops_when_nothing_is_free(self):
        with self.assertRaisesRegex(RuntimeError, "no port"):
            free_port.moves(config.defaults(), lambda port: True)


if __name__ == "__main__":
    unittest.main()
