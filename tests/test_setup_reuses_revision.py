"""The PHP setup reuses the newest ready revision when the source is identical, instead of indexing again."""
from __future__ import annotations

import unittest
from pathlib import Path

SETUP = (Path(__file__).resolve().parents[1] / "scripts" / "setup-php-telemetry.sh").read_text()


class SetupReusesRevisionTest(unittest.TestCase):
    def test_upload_asks_to_skip_an_unchanged_source(self):
        self.assertIn('"$project_id" "$commit_sha" --no-wait --skip-if-unchanged', SETUP)

    def test_an_unchanged_answer_switches_to_the_reused_revisions_commit_and_counts_as_ready(self):
        block = SETUP[SETUP.index('if [[ "$state" == unchanged ]]'):SETUP.index('ui_note "Revision $revision_id ($state)"')]
        self.assertIn('commit_sha="$reused_commit"', block)
        self.assertIn("state=ready", block)

    def test_an_unchanged_answer_without_a_commit_falls_back_to_indexing_this_commit(self):
        block = SETUP[SETUP.index('if [[ "$state" == unchanged ]]'):SETUP.index('ui_note "Revision $revision_id ($state)"')]
        self.assertIn("same source but no usable commit", block)
        self.assertIn('"$project_id" "$commit_sha" --no-wait))"', block)

    def test_the_printed_restart_command_uses_the_commit_the_revision_has(self):
        self.assertIn('restart_command="GIT_COMMIT_SHA=$commit_sha docker compose up -d"', SETUP)


class SetupChecksTheExtensionTest(unittest.TestCase):
    def test_setup_ends_by_checking_that_the_app_loads_the_extension(self):
        self.assertIn('extension_loaded("opentelemetry")', SETUP)
        self.assertLess(SETUP.rindex("\ncheck_extension\n"), SETUP.index("After new commits, rerun this command"))

    def test_a_missing_extension_is_reported_with_the_fix_and_an_unreadable_one_only_hinted(self):
        block = SETUP[SETUP.index("check_extension() {"):SETUP.index("extension_missing=0")]
        self.assertIn("Method activity will stay empty", block)
        self.assertIn("Add ext-opentelemetry without rebuilding", block)
        self.assertIn("unknown)", block)


if __name__ == "__main__":
    unittest.main()
