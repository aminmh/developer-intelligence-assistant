"""The hook's upload skips a commit whose source bytes equal the newest ready revision."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "upload-php-source-snapshot.py"
spec = importlib.util.spec_from_file_location("upload_snapshot", SCRIPT)
upload = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upload)

SAME = "a" * 64


def registry_returning(latest=None, error=None):
    class Registry:
        def latest_ready(self, project_id, kinds):
            if error:
                raise error
            self.asked = (project_id, kinds)
            return latest
    module = types.ModuleType("telemetry.registry")
    module.default_registry = lambda: Registry()
    return patch.dict(sys.modules, {"telemetry": types.ModuleType("telemetry"), "telemetry.registry": module})


class UnchangedRevisionTests(unittest.TestCase):
    def test_equal_source_bytes_return_the_existing_revision(self):
        latest = {"revision_id": "rev_" + "1" * 32, "source_archive_sha256": SAME, "commit_sha": "c" * 40}
        with registry_returning(latest):
            self.assertEqual(upload.unchanged_revision("billing", SAME), latest)

    def test_different_bytes_no_revision_or_an_unreadable_registry_mean_upload_as_usual(self):
        other = {"revision_id": "rev_" + "1" * 32, "source_archive_sha256": "b" * 64}
        with registry_returning(other):
            self.assertIsNone(upload.unchanged_revision("billing", SAME))
        with registry_returning(None):
            self.assertIsNone(upload.unchanged_revision("billing", SAME))
        with registry_returning(error=RuntimeError("registry locked")):
            self.assertIsNone(upload.unchanged_revision("billing", SAME))

    def test_without_the_registry_module_it_uploads_as_usual(self):
        with patch.dict(sys.modules, {"telemetry": None, "telemetry.registry": None}):
            self.assertIsNone(upload.unchanged_revision("billing", SAME))


if __name__ == "__main__":
    unittest.main()
