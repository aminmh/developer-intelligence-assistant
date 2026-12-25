"""A project's analyzer-worker and SonarQube settings, saved beside its assessments."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

SONAR_KEY = re.compile(r"^[A-Za-z0-9_.:-]{1,200}$")
_CERT_SHA256 = re.compile(r"^[A-Fa-f0-9]{64}$")


class ExternalAnalyzerError(ValueError):
    """Safe configuration error for optional external analyzers."""


def _store_path() -> Path:
    # The assessment store's file: earlier versions saved these settings there.
    from data_admin.paths import sqlite_files

    return sqlite_files()["code_quality"]


def effective_worker_target(settings: dict[str, Any]) -> dict[str, Any] | None:
    """The project's remote analyzer worker, when it is enabled and the project consented to source transfer."""
    worker = settings.get("worker", {})
    if worker.get("enabled") and worker.get("source_transfer_consent"):
        return {"enabled": True, "endpoint": worker.get("endpoint"),
                "certificate_sha256": worker.get("certificate_sha256"),
                "source_transfer_consent": True}
    return None


def normalize_sonar_url(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 2048:
        raise ExternalAnalyzerError("Enter a valid SonarQube server URL.")
    parsed = urlsplit(value.strip().rstrip("/"))
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ExternalAnalyzerError("Use a SonarQube URL without credentials, query parameters, or fragments.")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1", "sonarqube"}:
        raise ExternalAnalyzerError("Remote SonarQube servers must use HTTPS.")
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def normalize_settings(value: Any, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ExternalAnalyzerError("External analyzer settings must be an object.")
    previous = existing or {}
    sonar = value.get("sonarqube", {})
    worker = value.get("worker", {})
    if not isinstance(sonar, dict) or not isinstance(worker, dict):
        raise ExternalAnalyzerError("SonarQube and worker settings must be objects.")
    sonar_enabled = sonar.get("enabled", previous.get("sonarqube", {}).get("enabled", False))
    consent = sonar.get("source_upload_consent", previous.get("sonarqube", {}).get("source_upload_consent", False))
    worker_enabled = worker.get("enabled", previous.get("worker", {}).get("enabled", False))
    worker_consent = worker.get("source_transfer_consent", previous.get("worker", {}).get("source_transfer_consent", False))
    if any(type(flag) is not bool for flag in (sonar_enabled, consent, worker_enabled, worker_consent)):
        raise ExternalAnalyzerError("Analyzer enablement and source upload consent must be true or false.")
    url_value = sonar.get("server_url", previous.get("sonarqube", {}).get("server_url", ""))
    project_key = sonar.get("project_key", previous.get("sonarqube", {}).get("project_key", ""))
    if not isinstance(url_value, str) or not isinstance(project_key, str):
        raise ExternalAnalyzerError("SonarQube server URL and project key must be text values.")
    server_url = normalize_sonar_url(url_value) if url_value else ""
    worker_endpoint = worker.get("endpoint", previous.get("worker", {}).get("endpoint", ""))
    certificate_sha256 = worker.get("certificate_sha256", previous.get("worker", {}).get("certificate_sha256", ""))
    if not isinstance(worker_endpoint, str) or not isinstance(certificate_sha256, str):
        raise ExternalAnalyzerError("Worker endpoint and certificate fingerprint must be text values.")
    worker_endpoint = worker_endpoint.strip()
    certificate_sha256 = certificate_sha256.strip().lower()
    if worker_endpoint:
        parsed_worker = urlsplit(worker_endpoint.rstrip("/"))
        if (parsed_worker.scheme != "https" or not parsed_worker.hostname or parsed_worker.username
                or parsed_worker.password or parsed_worker.query or parsed_worker.fragment
                or parsed_worker.path not in {"", "/"}):
            raise ExternalAnalyzerError("Use an HTTPS worker origin without credentials, a path, query, or fragment.")
        worker_endpoint = urlunsplit(("https", parsed_worker.netloc, "", "", ""))
    if certificate_sha256 and not _CERT_SHA256.fullmatch(certificate_sha256):
        raise ExternalAnalyzerError("Enter the worker TLS certificate's 64-character SHA-256 fingerprint.")
    if worker_enabled and not (worker_endpoint and certificate_sha256 and worker_consent):
        raise ExternalAnalyzerError("Configure and verify the worker certificate, then consent to source transfer before enabling the worker.")
    if project_key and not SONAR_KEY.fullmatch(project_key):
        raise ExternalAnalyzerError("Use a SonarQube project key containing letters, numbers, period, underscore, colon, or hyphen.")
    credential_id = sonar.get("credential_id", previous.get("sonarqube", {}).get("credential_id"))
    if credential_id:
        try:
            credential_id = str(UUID(credential_id))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ExternalAnalyzerError("SonarQube credential identity is invalid.") from exc
    if sonar_enabled and not (server_url and project_key and consent):
        raise ExternalAnalyzerError("Enable SonarQube only after configuring its URL, project key, and explicit source upload consent.")
    now = datetime.now(timezone.utc).isoformat()
    return {
        "sonarqube": {"enabled": sonar_enabled, "server_url": server_url,
                      "project_key": project_key, "source_upload_consent": consent,
                      "credential_id": credential_id},
        "worker": {"enabled": worker_enabled, "endpoint": worker_endpoint,
                   "certificate_sha256": certificate_sha256,
                   "source_transfer_consent": worker_consent},
        "updated_at": now,
    }


class ExternalAnalyzerSettingsStore:
    """Persist non-secret integration configuration per authorized project."""

    def __init__(self, path=None):
        self.path = path or _store_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS code_quality_external_analyzers (
                project_id TEXT PRIMARY KEY, settings_json TEXT NOT NULL, updated_at TEXT NOT NULL)""")

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def get(self, project_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT settings_json FROM code_quality_external_analyzers WHERE project_id=?",
                             (project_id,)).fetchone()
        if not row:
            return normalize_settings({})
        saved = json.loads(row["settings_json"])
        return normalize_settings(saved)

    def save(self, project_id: str, value: Any) -> dict[str, Any]:
        current = self.get(project_id)
        settings = normalize_settings(value, current)
        with self._connect() as db:
            db.execute("""INSERT INTO code_quality_external_analyzers(project_id,settings_json,updated_at)
                VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET settings_json=excluded.settings_json,
                updated_at=excluded.updated_at""",
                       (project_id, json.dumps(settings, separators=(",", ":")), settings["updated_at"]))
        return settings
