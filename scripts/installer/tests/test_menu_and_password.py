"""The command menu's tools, and resetting an app password."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

INSTALLER = Path(__file__).resolve().parents[1]
ROOT = INSTALLER.parents[1]
sys.path.insert(0, str(INSTALLER))

import mcp_setup  # noqa: E402
import reset_password  # noqa: E402
import system  # noqa: E402


class MenuTests(unittest.TestCase):
    def test_every_menu_recipe_exists(self):
        menu = (ROOT / "scripts/devassistant-menu.sh").read_text()
        justfile = (ROOT / "justfile").read_text()
        recipes = [w.split()[0] for line in menu.splitlines() for w in
                   (line.split("recipe=")[1:] or line.split("run_recipe ")[1:]) if not w.startswith(("''", '"'))]
        self.assertIn("reset-password", recipes)
        self.assertIn("mcp-setup", recipes)
        for recipe in recipes:
            self.assertRegex(justfile, rf"(?m)^{recipe}[ :]", recipe)

    def test_missing_tools_are_installed_from_apt(self):
        with mock.patch.object(system.platform, "system", return_value="Linux"), \
                mock.patch.object(system, "on_system_path", return_value=None), \
                mock.patch.object(system, "apt_candidate", return_value="1.45.0-1"), \
                mock.patch.object(system.Path, "exists", return_value=False), \
                mock.patch.object(system.subprocess, "run") as run:
            system.install_menu_tools()
        self.assertEqual(run.call_args.args[0][-2:], ["just", "gum"])


class ResetPasswordTests(unittest.TestCase):
    web = {"KEYCLOAK_ADMIN_USERNAME": "admin", "KEYCLOAK_ADMIN_PASSWORD": "admin-secret"}

    def responses(self, *answers):
        return mock.patch.object(reset_password, "request", side_effect=[(s, json.dumps(b).encode(), {}) for s, b in answers])

    def test_sets_a_permanent_password(self):
        with self.responses((200, {"access_token": "t"}), (200, [{"id": "u1"}]), (204, None), (204, None)) as request:
            self.assertEqual(reset_password.set_password(None, "https://kc", self.web, "developer-admin", "new-password"), ("u1", True))
        self.assertTrue(request.call_args.args[1].endswith("/users/u1/logout"))
        last = request.call_args_list[-2]
        self.assertTrue(last.args[1].endswith("/users/u1/reset-password"))
        self.assertEqual(json.loads(last.kwargs["data"]), {"type": "password", "value": "new-password", "temporary": False})

    def test_an_unknown_account_changes_nothing(self):
        with self.responses((200, {"access_token": "t"}), (200, [])) as request:
            with self.assertRaisesRegex(RuntimeError, "No account"):
                reset_password.set_password(None, "https://kc", self.web, "nobody", "new-password")
        self.assertEqual(request.call_count, 2)

    def test_reports_whether_the_app_signed_the_account_out(self):
        with self.responses((200, {"ended": 1, "sign_in_required": True})) as request:
            self.assertIn("signed out", reset_password.end_app_sessions(None, "https://app", "secret", "u1"))
        self.assertTrue(request.call_args.args[1].endswith("/api/auth/internal/sessions/u1"))
        with mock.patch.object(reset_password, "request", side_effect=OSError):
            self.assertIn("Warning", reset_password.end_app_sessions(None, "https://app", "secret", "u1"))


class McpSetupTests(unittest.TestCase):
    env = {"DIA_URL": "https://app", "DIA_TOKEN": "ide_x"}

    def test_cursor_keeps_the_other_servers(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mcp.json"
            path.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}))
            mcp_setup.write_cursor(path, self.env)
            servers = json.loads(path.read_text())["mcpServers"]
        self.assertEqual(set(servers), {"other", "developer-assistant"})
        self.assertEqual(servers["developer-assistant"]["env"], self.env)

    def test_cli_commands_end_with_the_adapter(self):
        for agent in ("claude", "codex"):
            command = mcp_setup.add_command(agent, self.env)
            self.assertEqual(command[:4], [agent, "mcp", "add", "developer-assistant"])
            self.assertTrue(command[-1].endswith("ide/mcp/dia_mcp.py"))
            self.assertTrue(Path(command[-1]).is_file())


if __name__ == "__main__":
    unittest.main()
