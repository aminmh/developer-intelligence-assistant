"""Capability reporting and the SonarQube runner for optional analyzers."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
try:
    import resource
except ImportError:  # pragma: no cover - Windows API runtimes do not expose resource limits.
    resource = None
import shutil
import subprocess
import tempfile
import time
from threading import Thread
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
import zipfile

from analyzer_worker.settings import SONAR_KEY, ExternalAnalyzerError, effective_worker_target, normalize_sonar_url


def deployment_mode() -> str:
    """Return the explicit application deployment mode, failing closed on unknown values."""
    value = os.environ.get("APP_DEPLOYMENT_MODE", "developer").strip().lower()
    return value if value in {"developer", "production"} else "invalid"


def _limit_analyzer_process() -> None:
    if resource is None:
        return
    resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (150, 150))


def capability_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    """Report remote-worker availability without claiming analyzer coverage."""
    target = effective_worker_target(settings)
    if target is None:
        reason = "Configure a trusted remote worker and consent to source transfer."
        return {"worker": {"enabled": False, "status": "unavailable", "reason": reason},
                "sonarqube": {"enabled": bool(settings.get("sonarqube", {}).get("enabled")),
                              "status": "unavailable", "reason": reason}}
    try:
        from analyzer_worker.client import get_worker_capabilities
        capabilities = get_worker_capabilities(target)
        worker_status = "ready"
        worker_reason = None
    except Exception as exc:
        capabilities = {}
        worker_status = "unavailable"
        worker_reason = str(exc)[:240]
    return {
        "worker": {"enabled": bool(target), "status": worker_status, "reason": worker_reason},
        "sonarqube": capabilities.get("sonarqube", {"enabled": False, "status": worker_status,
                                                       "reason": worker_reason}),
        "scip": capabilities.get("scip", {"enabled": False, "status": worker_status,
                                             "reason": worker_reason}),
    }


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _sonar_json(server_url: str, token: str, path: str, query: dict[str, Any]) -> dict[str, Any]:
    url = server_url + "/api/" + path + "?" + urlencode(query)
    request = Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            raw = response.read(2_000_001)
    except HTTPError as exc:
        if exc.code in {301, 302, 303, 307, 308}:
            raise ExternalAnalyzerError("SonarQube redirected an API request; verify the configured server URL.") from exc
        if exc.code == 401:
            raise ExternalAnalyzerError("SonarQube rejected the saved token. Check that it is valid and not expired.") from exc
        if exc.code == 403:
            raise ExternalAnalyzerError(
                "SonarQube denied access to project results. Use a User token whose owner has Browse permission for this project. Execute Analysis is required separately to submit scans."
            ) from exc
        raise ExternalAnalyzerError("SonarQube rejected the analysis credential or API request.") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise ExternalAnalyzerError("SonarQube could not be reached. Check the configured server and retry.") from exc
    if len(raw) > 2_000_000:
        raise ExternalAnalyzerError("SonarQube returned more data than the configured response limit.")
    try:
        result = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise ExternalAnalyzerError("SonarQube returned an invalid API response.") from exc
    if not isinstance(result, dict):
        raise ExternalAnalyzerError("SonarQube returned an invalid API response.")
    return result


def _sonar_server_version(server_url: str, token: str) -> str:
    request = Request(server_url + "/api/server/version", headers={
        "Authorization": "Bearer " + token, "Accept": "text/plain",
    })
    try:
        with build_opener(_NoRedirect).open(request, timeout=10) as response:
            value = response.read(512).decode("utf-8", "replace").strip()
    except (HTTPError, URLError, TimeoutError, OSError):
        return "unknown"
    return value[:80] if value and len(value) < 512 else "unknown"


def check_sonarqube_access(server_url: str, project_key: str, token: str) -> dict[str, Any]:
    """Verify saved-token access to this project's existing SonarQube results, without source upload."""
    server = normalize_sonar_url(server_url)
    if not isinstance(project_key, str) or not SONAR_KEY.fullmatch(project_key):
        raise ExternalAnalyzerError("Use a valid SonarQube project key before testing access.")
    if not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise ExternalAnalyzerError("Save a valid SonarQube token before testing access.")

    # These are the same read APIs the assessment uses after a scan. A successful
    # check confirms the token can read results, but does not submit an analysis.
    analyses = _sonar_json(server, token, "project_analyses/search",
                           {"project": project_key, "ps": 1})
    if not isinstance(analyses.get("analyses"), list):
        raise ExternalAnalyzerError("SonarQube returned an invalid project analysis response.")
    issues = _sonar_json(server, token, "issues/search",
                         {"componentKeys": project_key, "p": 1, "ps": 1})
    if not isinstance(issues.get("issues"), list):
        raise ExternalAnalyzerError("SonarQube returned an invalid project issues response.")
    return {"schema_version": 1, "status": "ready", "project_key": project_key,
            "server_version": _sonar_server_version(server, token), "read_access": "verified"}


_SONAR_ISSUE_PAGE = 100
_SONAR_ISSUE_PAGES = 2


def list_sonarqube_issues(server_url: str, project_key: str, token: str) -> dict[str, Any]:
    """Read the project's open SonarQube issues for the Check-ins view, worst first, without uploading source."""
    server = normalize_sonar_url(server_url)
    if not isinstance(project_key, str) or not SONAR_KEY.fullmatch(project_key):
        raise ExternalAnalyzerError("Use a valid SonarQube project key before reading findings.")
    if not isinstance(token, str) or not token.strip() or len(token) > 8192:
        raise ExternalAnalyzerError("Save a valid SonarQube token before reading findings.")
    issues: list[dict[str, Any]] = []
    total = 0
    for page in range(1, _SONAR_ISSUE_PAGES + 1):
        payload = _sonar_json(server, token, "issues/search", {
            "componentKeys": project_key, "resolved": "false", "s": "SEVERITY", "asc": "false",
            "p": page, "ps": _SONAR_ISSUE_PAGE,
        })
        raw = payload.get("issues")
        if not isinstance(raw, list):
            raise ExternalAnalyzerError("SonarQube returned an invalid issue list.")
        paging = payload.get("paging") if isinstance(payload.get("paging"), dict) else {}
        total = paging.get("total") if type(paging.get("total")) is int else max(total, len(issues) + len(raw))
        for issue in raw:
            if not isinstance(issue, dict) or not isinstance(issue.get("message"), str) or not issue["message"].strip():
                continue
            line = issue.get("line")
            tags = issue.get("tags") if isinstance(issue.get("tags"), list) else []
            issues.append({
                "key": str(issue.get("key") or "")[:80],
                "rule": str(issue.get("rule") or "unknown")[:180],
                "severity": str(issue.get("severity") or "INFO").lower()[:20],
                "type": str(issue.get("type") or "CODE_SMELL").lower()[:30],
                "status": str(issue.get("status") or "OPEN").lower()[:30],
                "file": str(issue.get("component") or "").split(":", 1)[-1][:500],
                "line": line if type(line) is int and line > 0 else None,
                "message": issue["message"][:600],
                "tags": [str(tag)[:60] for tag in tags if isinstance(tag, str)][:10],
                "created_at": str(issue.get("creationDate") or "")[:40] or None,
            })
        if len(raw) < _SONAR_ISSUE_PAGE:
            break
    return {"schema_version": 1, "status": "ready", "project_key": project_key,
            "server_version": _sonar_server_version(server, token),
            "issues": issues, "total": max(total, len(issues)), "truncated": total > len(issues)}


def _extract_assessment_files(archive_data: bytes, files: list[str], destination: str) -> int:
    from infra.source_archive import MAX_FILE_BYTES, safe_archive_path
    selected = set(files)
    extracted: set[str] = set()
    written = 0
    with zipfile.ZipFile(__import__("io").BytesIO(archive_data)) as archive:
        for member in sorted(archive.infolist(), key=lambda item: item.filename):
            relative = safe_archive_path(member.filename)
            if relative not in selected or relative in extracted or member.is_dir() or member.file_size > MAX_FILE_BYTES:
                continue
            path = os.path.join(destination, *relative.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = archive.read(member)
            if len(data) != member.file_size:
                continue
            with open(path, "xb") as output:
                output.write(data)
            extracted.add(relative)
            written += 1
    return written


def _run_with_bounded_output(command: list[str], *, cwd: str, env: dict[str, str],
                             timeout: int, preexec_fn: Any) -> tuple[int, bytes]:
    """Drain child output without retaining more than the final 16 KiB."""
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, preexec_fn=preexec_fn)
    output = bytearray()

    def drain() -> None:
        if process.stdout is None:
            return
        try:
            while chunk := process.stdout.read(4096):
                output.extend(chunk)
                if len(output) > 16_384:
                    del output[:-16_384]
        except OSError:
            return

    reader = Thread(target=drain, daemon=True)
    reader.start()
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    finally:
        reader.join()
        if process.stdout is not None:
            process.stdout.close()
    return return_code, bytes(output)


def _scanner_failure_reason(return_code: int, output: bytes, token: str) -> str:
    text = output.decode("utf-8", "replace")
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    if token:
        text = text.replace(token, "[redacted]")
    text = re.sub(r"(?i)(authorization|bearer|token|password)(\s*[:=]?\s+)[^\s,;]+",
                  r"\1\2[redacted]", text)
    diagnostic_lines = [line.strip() for line in text.splitlines()
                        if re.search(r"(?i)(error|exception|failed|denied|unsupported)", line)]
    diagnostic = diagnostic_lines[-1] if diagnostic_lines else ""
    diagnostic = re.sub(r"https?://[^\s]+", "configured SonarQube URL", diagnostic)
    diagnostic = re.sub(r"/tmp/[^\s:]+", "temporary scan workspace", diagnostic)
    diagnostic = " ".join(diagnostic.split())[:220]
    if diagnostic:
        return f"SonarScanner exited with code {return_code}: {diagnostic}"
    return f"SonarScanner exited with code {return_code} before submitting an analysis."


def _sonar_category(issue: dict[str, Any]) -> str | None:
    issue_type = str(issue.get("type") or "").upper()
    if issue_type in {"VULNERABILITY", "SECURITY_HOTSPOT"}:
        return "security"
    if issue_type == "BUG":
        return "reliability"
    if issue_type == "CODE_SMELL":
        tags = {str(tag).lower() for tag in issue.get("tags", []) if isinstance(tag, str)} if isinstance(issue.get("tags"), list) else set()
        return "performance" if "performance" in tags else "maintainability"
    return None


def run_sonarqube(settings: dict[str, Any], archive_data: bytes, files: list[str], token: str | None) -> dict[str, Any]:
    """Run the installed scanner on only the selected revision files and retrieve bounded issues."""
    config = settings.get("sonarqube", {})
    result = {"name": "sonarqube", "version": "unknown", "server_version": "unknown", "server_edition": "unknown",
             "status": "unavailable", "scanned_files": 0, "skipped_files": 0,
             "supported_languages": [], "unsupported_languages": [], "findings": [], "reason": None}
    if not config.get("enabled"):
        result["status"] = "disabled"
        result["reason"] = "SonarQube is disabled for this project."
        return result
    if not config.get("source_upload_consent"):
        result["reason"] = "Explicit consent is required before uploading source to SonarQube."
        return result
    executable = shutil.which("sonar-scanner")
    if not executable:
        result["reason"] = "The SonarScanner CLI is not installed in the API runtime."
        return result
    if not isinstance(token, str) or not token:
        result["reason"] = "Save a SonarQube token in the host OS credential store and retry."
        return result
    try:
        server = normalize_sonar_url(config.get("server_url"))
        project_key = config.get("project_key")
        if not isinstance(project_key, str) or not SONAR_KEY.fullmatch(project_key):
            raise ExternalAnalyzerError("The configured SonarQube project key is invalid.")
        result["server_version"] = _sonar_server_version(server, token)
        language_response = _sonar_json(server, token, "languages/list", {"ps": 500})
        installed_languages = {str(item.get("key")) for item in language_response.get("languages", [])
                               if isinstance(item, dict) and item.get("key")}
        from infra.source_archive import LANGUAGE_BY_SUFFIX
        sonar_language_keys = {
            "python": "py", "javascript": "js", "typescript": "js", "php": "php",
            "java": "java", "kotlin": "kotlin", "go": "go", "ruby": "ruby",
            "c": "cpp", "cpp": "cpp", "csharp": "cs", "swift": "swift",
            "scala": "scala", "sql": "plsql", "html": "web", "css": "css",
        }
        file_language = {path: LANGUAGE_BY_SUFFIX.get(Path(path).suffix.lower()) for path in files}
        supported_files = [path for path in files
                           if sonar_language_keys.get(file_language.get(path) or "") in installed_languages]
        selected_languages = sorted({file_language[path] for path in supported_files if file_language.get(path)})
        all_languages = sorted({language for language in file_language.values() if language})
        result["supported_languages"] = selected_languages
        result["unsupported_languages"] = sorted(set(all_languages) - set(selected_languages))
        result["skipped_files"] = len(files) - len(supported_files)
        if not supported_files:
            result["status"] = "partial"
            result["reason"] = "The configured SonarQube server has no detected language analyzer for this revision."
            return result
        try:
            version_probe = subprocess.run([executable, "--version"], capture_output=True,
                                           timeout=8, check=False, env={"PATH": os.environ.get("PATH", "")})
            version_text = (version_probe.stdout + version_probe.stderr).decode("utf-8", "replace")[:8_000]
            match = re.search(r"SonarScanner CLI\s+([0-9][A-Za-z0-9._+-]*)", version_text)
            if match:
                result["version"] = match.group(1)[:80]
        except (OSError, subprocess.TimeoutExpired):
            pass
        with tempfile.TemporaryDirectory(prefix="code-quality-sonar-") as workdir:
            source_dir = os.path.join(workdir, "source")
            os.makedirs(source_dir)
            result["scanned_files"] = _extract_assessment_files(archive_data, supported_files, source_dir)
            if result["scanned_files"] == 0:
                result["status"] = "partial"
                result["reason"] = "No eligible source files were available to SonarScanner."
                return result
            env = {key: value for key, value in os.environ.items()
                   if key in {"PATH", "HOME", "JAVA_HOME", "LANG", "LC_ALL", "TMPDIR"}}
            env.update({"SONAR_HOST_URL": server, "SONAR_TOKEN": token,
                        "SONAR_USER_HOME": os.path.join(workdir, "sonar-home"),
                        "SONAR_SCANNER_SKIP_JRE_PROVISIONING": "true",
                        "SONAR_SCANNER_JAVA_OPTS": "-Xms128m -Xmx2g -XX:MaxMetaspaceSize=768m"})
            command = [executable, "-Dsonar.projectKey=" + project_key,
                       "-Dsonar.projectBaseDir=" + source_dir,
                       "-Dsonar.sources=.", "-Dsonar.scm.disabled=true",
                       "-Dsonar.nodejs.executable=/usr/local/bin/node",
                       "-Dsonar.scanner.skipNodeProvisioning=true"]
            try:
                return_code, scanner_output = _run_with_bounded_output(
                    command, cwd=source_dir, env=env, timeout=180,
                    preexec_fn=_limit_analyzer_process if resource is not None else None)
            except subprocess.TimeoutExpired as exc:
                result["status"] = "partial"
                result["reason"] = "SonarScanner exceeded its 180-second execution limit."
                return result
            except OSError as exc:
                raise ExternalAnalyzerError("SonarScanner could not start in the API runtime.") from exc
            if return_code != 0:
                result["status"] = "failed"
                result["reason"] = _scanner_failure_reason(return_code, scanner_output, token)
                return result
            task_path = os.path.join(source_dir, ".scannerwork", "report-task.txt")
            if not os.path.isfile(task_path) or os.path.getsize(task_path) > 32_000:
                result["status"] = "failed"
                result["reason"] = "SonarScanner did not produce a bounded analysis task record."
                return result
            task = {}
            with open(task_path, encoding="utf-8", errors="replace") as task_file:
                for line in task_file:
                    if "=" in line:
                        key, value = line.rstrip("\r\n").split("=", 1)
                        task[key] = value
            if task.get("serverUrl", "").rstrip("/") != server or not task.get("ceTaskId"):
                result["status"] = "failed"
                result["reason"] = "SonarScanner returned a task for a different server or no task identity."
                return result
            deadline = time.monotonic() + 90
            task_data: dict[str, Any] = {}
            while time.monotonic() < deadline:
                task_data = _sonar_json(server, token, "ce/task", {"id": task["ceTaskId"]}).get("task", {})
                if task_data.get("status") in {"SUCCESS", "FAILED", "CANCELED"}:
                    break
                time.sleep(2)
            if task_data.get("status") != "SUCCESS" or task_data.get("componentKey") != project_key:
                result["status"] = "partial"
                result["reason"] = "SonarQube analysis was not successfully processed for the configured project."
                return result
            if result["version"] == "unknown":
                result["version"] = str(task.get("scannerVersion") or "unknown")[:80]
            analysis_id = task_data.get("analysisId")
            findings: list[dict[str, Any]] = []
            if not analysis_id:
                result["status"] = "partial"
                result["reason"] = "SonarQube completed without returning an analysis identity."
                return result
            latest = _sonar_json(server, token, "project_analyses/search", {"project": project_key, "ps": 1}).get("analyses", [])
            if not isinstance(latest, list) or not latest or latest[0].get("key") != analysis_id:
                result["status"] = "partial"
                result["reason"] = "A different SonarQube analysis replaced this revision before its findings could be read."
                return result
            for page in range(1, 6):
                payload = _sonar_json(server, token, "issues/search", {
                    "componentKeys": project_key, "p": page, "ps": 100,
                })
                issues = payload.get("issues")
                if not isinstance(issues, list):
                    raise ExternalAnalyzerError("SonarQube returned an invalid issue list.")
                for issue in issues:
                    if not isinstance(issue, dict):
                        continue
                    category = _sonar_category(issue)
                    component = str(issue.get("component") or "")
                    path = component.split(":", 1)[-1]
                    line = issue.get("line")
                    message = issue.get("message")
                    if (category and path in files and type(line) is int and line > 0
                            and isinstance(message, str) and message.strip()):
                        findings.append({"rule": "sonarqube:" + str(issue.get("rule") or "unknown")[:180],
                                         "category": category, "severity": str(issue.get("severity") or "INFO").lower(),
                                         "file": path, "line": line, "message": message[:600],
                                         "tool": "sonarqube", "version": result["version"]})
                if len(issues) < 100 or len(findings) >= 500:
                    break
            latest_after = _sonar_json(server, token, "project_analyses/search", {"project": project_key, "ps": 1}).get("analyses", [])
            if not isinstance(latest_after, list) or not latest_after or latest_after[0].get("key") != analysis_id:
                result["status"] = "partial"
                result["reason"] = "A concurrent SonarQube analysis changed the project while findings were being read."
                return result
            result["status"] = "complete"
            result["findings"] = findings[:500]
            result["reason"] = None
    except ExternalAnalyzerError as exc:
        result["status"] = "failed"
        result["reason"] = str(exc)[:300]
    except Exception as exc:
        result["status"] = "failed"
        result["reason"] = "SonarQube analysis failed (" + type(exc).__name__ + ")."
    return result
