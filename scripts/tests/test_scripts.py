"""The shell scripts that run Python inside the API container.

Run from the repository root: ``python3 -m unittest discover -s scripts/tests``. No container is needed.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "api/Python-Service/app"
SECRET = "s" * 40
KEEP, OLD, OLDER = ("rev_" + letter * 32 for letter in "abc")

# Stands in for ``docker compose exec -T python-api python -c CODE ARGS``: the listing is canned, everything else
# runs as it is, without the app on its path and against the test's own API.
FAKE_DOCKER = '''#!{python}
import os, sys
code, args = sys.argv[sys.argv.index("-c") + 1], sys.argv[sys.argv.index("-c") + 2:]
if "SELECT revision_id" in code:
    print(os.environ["TEST_REVISIONS"])
else:
    code = code.replace("127.0.0.1:9002", "127.0.0.1:" + os.environ["TEST_API_PORT"])
    os.execv(sys.executable, [sys.executable, "-I", "-c", code, *args])
'''


class PruneIndexedRevisionsTests(unittest.TestCase):
    def setUp(self):
        self.answers: dict[str, tuple[int, str]] = {}
        self.deleted: list[tuple[str, str | None, str | None]] = []
        case = self

        class Api(BaseHTTPRequestHandler):
            def answer(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.answer(200, {"status": "ok"})

            def do_DELETE(self):
                case.deleted.append((self.path, self.headers["X-Internal-Secret"], self.headers["X-User-Id"]))
                status, detail = case.answers.get(self.path.rsplit("/", 1)[-1], (200, ""))
                self.answer(status, {"detail": detail} if detail else {"deleted": True})

            def log_message(self, *args):
                pass

        self.api = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)
        temp = tempfile.TemporaryDirectory(prefix="prune-")
        self.addCleanup(temp.cleanup)
        docker = Path(temp.name) / "docker"
        docker.write_text(FAKE_DOCKER.format(python=sys.executable))
        docker.chmod(0o755)
        rows = [(KEEP, "ready", "3" * 40, "2026-01-03"), (OLD, "ready", "2" * 40, "2026-01-02"),
                (OLDER, "failed", "1" * 40, "2026-01-01")]
        self.env = {**os.environ, "PATH": f"{temp.name}{os.pathsep}{os.environ['PATH']}", "RAG_CALLBACK_SECRET": SECRET,
                    "TEST_API_PORT": str(self.api.server_port), "TEST_REVISIONS": "\n".join("\t".join(r) for r in rows)}

    def prune(self, *args: str) -> tuple[int, str]:
        done = subprocess.run(["bash", str(ROOT / "scripts/prune-indexed-revisions.sh"), "--project-id", "pizza",
                               "--non-interactive", *args], env=self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        return done.returncode, done.stdout

    def test_removes_all_but_the_newest_ready_revision_through_the_api(self):
        code, output = self.prune("--yes")
        self.assertEqual(code, 0, output)
        self.assertEqual([(path, secret) for path, secret, _ in self.deleted],
                         [(f"/code-quality/projects/pizza/revisions/{r}", SECRET) for r in (OLD, OLDER)])
        self.assertTrue(all(user for _, _, user in self.deleted))
        self.assertIn(f"{OLD}: removed", output)
        self.assertNotIn(SECRET, output)

    def test_a_refused_revision_is_reported_and_the_others_are_still_removed(self):
        self.answers[OLD] = (409, "Stop the running deployment for this revision before removing it.")
        code, output = self.prune("--yes")
        self.assertEqual(code, 1, output)
        self.assertIn(f"{OLD}: refused: Stop the running deployment", output)
        self.assertIn(f"{OLDER}: removed", output)

    def test_a_revision_that_is_already_gone_is_not_a_failure(self):
        self.answers[OLD] = (404, "Project revision was not found.")
        code, output = self.prune("--yes")
        self.assertEqual(code, 0, output)
        self.assertIn(f"{OLD}: not found", output)

    def test_a_missing_secret_says_what_to_set(self):
        self.answers[OLD] = self.answers[OLDER] = (401, "Internal service credentials required")
        code, output = self.prune("--yes")
        self.assertEqual(code, 1, output)
        self.assertIn("RAG_CALLBACK_SECRET", output)

    def test_a_dry_run_removes_nothing(self):
        code, output = self.prune("--dry-run")
        self.assertEqual((code, self.deleted), (0, []), output)
        self.assertIn(OLD, output)


# Stands in for ``docker``: notes each ``up`` with its SSH agent source; the API has its credentials after the first one.
RECREATE_DOCKER = '''#!{python}
import json, os, sys
log = os.environ["TEST_LOG"]
if "up" in sys.argv:
    with open(log, "a") as out:
        out.write(json.dumps([os.getcwd(), sys.argv[1:], os.environ.get("RUNTIME_SSH_AGENT_SOURCE")]) + "\\n")
elif "exec" in sys.argv:
    print("ready" if os.path.exists(log) else "missing")
'''


class RecreateApiTests(unittest.TestCase):
    """Only the caller's environment says where the SSH agent is, so a bare ``compose up`` drops it on macOS."""

    def test_new_credentials_keep_the_ssh_agent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            shutil.copytree(ROOT / "scripts", root / "scripts")
            (root / "api/telemetry-dev").mkdir(parents=True)
            shutil.copy(ROOT / "api/telemetry-dev/runtime_stack.py", root / "api/telemetry-dev")
            (root / "api/.env").write_text("")
            (root / "bin").mkdir()
            (root / "bin/docker").write_text(RECREATE_DOCKER.format(python=sys.executable))
            (root / "bin/docker").chmod(0o755)
            env = {**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "TEST_LOG": str(root / "log"), "HOME": str(root)}
            env.pop("RUNTIME_SSH_AGENT_SOURCE", None)
            run = subprocess.run(["bash", str(root / "scripts/ensure-local-api-credentials.sh"), "shop"],
                                 env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 0, run.stderr)
            [(cwd, args, agent)] = [json.loads(line) for line in (root / "log").read_text().splitlines()]
        self.assertEqual(cwd, str(root / "api"))
        self.assertTrue(args[-1] == "python-api" and "--force-recreate" in args and "--no-deps" in args, args)
        self.assertEqual(agent, "/run/host-services/ssh-auth.sock" if sys.platform == "darwin"
                         else str(root / ".local/state/devassistant/runtime-host/ssh-agent.sock"))

    def test_nothing_recreates_the_api_without_the_ssh_agent(self):
        files = [*ROOT.glob("scripts/*.sh"), *ROOT.glob("docs/*.md"), ROOT / "README.md", *ROOT.glob("api/*/README.md"),
                 ROOT / "api/telemetry-dev/runtime_setup.py"]
        bare = re.compile(r"docker compose[^\n]* up [^\n]*python-api|\"docker\", \"compose\"[^\]]*\"up\"[^\]]*\"python-api\"[^\]]*\](?![^)]*compose_env\()")
        found = [f"{path.relative_to(ROOT)}: {match[0]}" for path in files for match in bare.finditer(path.read_text(encoding="utf-8"))]
        self.assertEqual(found, [], "use `just api-up`, runtime_stack.py recreate-api or compose_env()")


class AppImportTests(unittest.TestCase):
    """``python -c`` code in a script is outside the app's own tests, so moving a module breaks it silently."""

    def test_every_app_import_in_a_shell_script_exists(self):
        found, missing = 0, []
        for script in sorted((ROOT / "scripts").glob("*.sh")):
            for module, names in re.findall(r"^\s*from ([a-z_][\w.]*) import ([\w, ]+)$", script.read_text(), re.M):
                if not any((APP / (module.split(".")[0] + end)).exists() for end in ("", ".py")):
                    continue  # the standard library
                found += 1
                path = APP / module.replace(".", "/")
                source = path / "__init__.py" if path.is_dir() else path.with_suffix(".py")
                if not source.exists():
                    missing.append(f"{script.name}: {module}")
                    continue
                defined = {getattr(node, "name", None) for node in ast.parse(source.read_text()).body}
                missing += [f"{script.name}: {module}.{name}" for name in (n.strip().split(" as ")[0] for n in names.split(","))
                            if name not in defined and not (path / f"{name}.py").exists()]
        self.assertGreater(found, 0)
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
