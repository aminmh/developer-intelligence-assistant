"""The core reads a project's analyzer-worker target from the file and table earlier versions wrote."""
from __future__ import annotations

import json
import sqlite3

SAVED = {
    "sonarqube": {"enabled": True, "server_url": "https://sonar.example.test", "project_key": "shop",
                  "source_upload_consent": True, "credential_id": None},
    "worker": {"enabled": True, "endpoint": "https://worker.example.test", "certificate_sha256": "a" * 64,
               "source_transfer_consent": True},
    "updated_at": "2026-12-01T00:00:00+00:00",
}


def test_settings_saved_by_an_earlier_version_are_read_and_kept_in_place(monkeypatch, tmp_path):
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    with sqlite3.connect(tmp_path / "code_quality.sqlite") as db:  # the schema as shipped in 1.9
        db.execute("""CREATE TABLE code_quality_external_analyzers (
            project_id TEXT PRIMARY KEY, settings_json TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        db.execute("INSERT INTO code_quality_external_analyzers VALUES('shop', ?, ?)",
                   (json.dumps(SAVED), SAVED["updated_at"]))

    from analyzer_worker.settings import ExternalAnalyzerSettingsStore, effective_worker_target

    store = ExternalAnalyzerSettingsStore()
    settings = store.get("shop")
    assert {key: settings[key] for key in ("sonarqube", "worker")} == {key: SAVED[key] for key in ("sonarqube", "worker")}
    assert effective_worker_target(settings) == {"enabled": True, "endpoint": "https://worker.example.test",
                                                 "certificate_sha256": "a" * 64, "source_transfer_consent": True}
    assert effective_worker_target(store.get("other")) is None

    store.save("shop", {"worker": {"enabled": False}})
    assert [path.name for path in tmp_path.glob("*.sqlite")] == ["code_quality.sqlite"]
    with sqlite3.connect(tmp_path / "code_quality.sqlite") as db:
        [(saved,)] = db.execute("SELECT settings_json FROM code_quality_external_analyzers").fetchall()
    assert json.loads(saved)["worker"]["enabled"] is False and json.loads(saved)["sonarqube"] == SAVED["sonarqube"]


def test_the_settings_share_the_assessment_store_file(monkeypatch, tmp_path):
    from analyzer_worker.settings import ExternalAnalyzerSettingsStore
    from data_admin.paths import code_quality_store

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path / "snapshots"))
    assert ExternalAnalyzerSettingsStore().path == code_quality_store()
