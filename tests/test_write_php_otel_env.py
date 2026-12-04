"""write-php-otel-env.py: the Excimer profile upload settings."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "write-php-otel-env.py"
TOKEN = "a1" * 32
ENDPOINT = "http://python-api:9002/telemetry/runtime/profiles"
BASE = ["app", "billing", "rev_" + "1" * 32, "http://telemetry-collector-runtime:4318"]


def run(env_path: Path, *extra: str, token: str | None = TOKEN):
    env = {**os.environ}
    env.pop("INDEXER_PROFILE_TOKEN", None)
    if token is not None:
        env["INDEXER_PROFILE_TOKEN"] = token
    return subprocess.run([sys.executable, str(SCRIPT), str(env_path), *BASE, *extra], env=env, capture_output=True, text=True)


def values(env_path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in env_path.read_text().splitlines() if "=" in line)


class ProfileSettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.env = Path(self.dir.name) / ".env"

    def test_profile_upload_is_written_with_the_project_token_and_the_profiler_turned_on(self):
        self.env.write_text("APP_ENV=dev\n")
        result = run(self.env, "--profile-endpoint", ENDPOINT)
        self.assertEqual(result.returncode, 0, result.stderr)
        written = values(self.env)
        self.assertEqual(written["INDEXER_OTEL_PROFILE_ENDPOINT"], ENDPOINT)
        self.assertEqual(written["INDEXER_OTEL_PROFILE_TOKEN"], TOKEN)
        self.assertEqual(written["INDEXER_OTEL_PROFILER"], "true")
        self.assertEqual(written["APP_ENV"], "dev")
        self.assertNotIn(TOKEN, result.stdout + result.stderr)

    def test_a_deliberate_profiler_false_stays_and_a_rerun_replaces_the_token_in_place(self):
        self.env.write_text("INDEXER_OTEL_PROFILER=false\nINDEXER_OTEL_PROFILE_TOKEN=old\n")
        self.assertEqual(run(self.env, "--profile-endpoint", ENDPOINT).returncode, 0)
        written = values(self.env)
        self.assertEqual(written["INDEXER_OTEL_PROFILER"], "false")
        self.assertEqual(written["INDEXER_OTEL_PROFILE_TOKEN"], TOKEN)
        self.assertEqual(self.env.read_text().count("INDEXER_OTEL_PROFILE_TOKEN="), 1)

    def test_nothing_about_profiles_is_written_without_the_option(self):
        self.assertEqual(run(self.env).returncode, 0)
        self.assertFalse([key for key in values(self.env) if "PROFILE" in key])

    def test_a_missing_or_malformed_token_or_endpoint_is_refused_without_writing(self):
        for token in (None, "short", "x y" * 20):
            result = run(self.env, "--profile-endpoint", ENDPOINT, token=token)
            self.assertEqual(result.returncode, 2)
        self.assertEqual(run(self.env, "--profile-endpoint", "ftp://x").returncode, 2)
        self.assertFalse(self.env.exists())


if __name__ == "__main__":
    unittest.main()
