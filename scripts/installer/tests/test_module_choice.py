"""The installer's question about which modules run."""
import sys
import unittest
from pathlib import Path
from unittest import mock

INSTALLER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSTALLER))

import config  # noqa: E402


class ModuleChoiceTests(unittest.TestCase):
    def ask(self, *answers, env=None, choices=None):
        choices = choices if choices is not None else {}
        with mock.patch("builtins.input", side_effect=answers), mock.patch("builtins.print"), \
                mock.patch.object(config, "env_read", return_value=env or {}):
            config.choose_modules(choices)
        return choices["modules"]

    def test_names_come_from_the_registry(self):
        names = config.module_names()
        self.assertIn("chat", names)
        self.assertIn("runtime", names)
        self.assertNotIn("core", names)

    def test_enter_keeps_what_the_install_has(self):
        self.assertEqual(self.ask(""), "all")
        self.assertEqual(self.ask("", env={"DIA_MODULES": "team"}), "team")

    def test_an_unknown_name_is_asked_again(self):
        self.assertEqual(self.ask("chatt", "Developer, runtime"), "developer,runtime")


if __name__ == "__main__":
    unittest.main()
