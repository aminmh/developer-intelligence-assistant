"""Authenticated API surface for saved code quality assessments."""
from __future__ import annotations

import hmac
import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from code_quality.service import (
    AssessmentCancelled, AssessmentModelUnavailable, AssessmentReportStoreUnavailable, ReportStore,
    assess_revision, model_failure_diagnostic,
)
from inspection.source_inventory import AssessmentError
from code_quality.performance import (
    PerformanceBusy,
    PerformanceError,
    PerformanceStore,
    benchmark_traces,
    cancel_job,
    compare_runs,
    export_script,
    live_progress,
    start_run,
)
from uuid import UUID
from static_rules.rules import CustomRuleStore, MAX_RULE_BYTES
from static_rules.analyzers import validate_semgrep_yaml
from code_quality.service import preview_custom_rule
from code_quality.source_view import (
    SourceViewError,
    list_indexed_source_tree,
    list_source_tree,
    MAX_DIRECTORY_ARCHIVE_BYTES,
    read_source_window,
)
from code_quality.business_rules import BusinessRuleStore
from code_quality.frontend_reports import ToolReportStore, parse_report
from code_quality.outline import OutlineConnectionStore, OutlineError, discover_collections, fetch_business_rule_documents
from analyzer_worker.client import RemoteWorkerError, check_worker, get_worker_fingerprint
from analyzer_worker.settings import (
    ExternalAnalyzerError,
    ExternalAnalyzerSettingsStore,
    effective_worker_target,
    normalize_settings,
)
from code_quality.external_analyzers import capability_snapshot
from code_quality.remote_worker import (
    check_sonarqube_access as check_worker_sonarqube_access,
    list_sonarqube_issues as list_worker_sonarqube_issues,
)
from telemetry.snapshot import source_reference, validate_project_id, validate_revision_id
from index.revision_removal import RevisionBusy, RevisionStorageUnavailable, remove_revision

router = APIRouter(prefix="/code-quality", tags=["Code quality assessment"])
MAX_PERFORMANCE_REQUEST_BYTES = 100_000
MAX_EXCLUSION_REQUEST_BYTES = 32_000
logger = logging.getLogger(__name__)
MAX_RULE_REQUEST_BYTES = MAX_RULE_BYTES + 10 * 64_000 + 8_000  # rule document plus test fixtures
MAX_BUSINESS_RULE_REQUEST_BYTES = 4_000
MAX_OUTLINE_REQUEST_BYTES = 12_000
MAX_EXTERNAL_ANALYZER_REQUEST_BYTES = 8_000


def _authorize(request: Request) -> str:
    expected = os.environ.get("RAG_CALLBACK_SECRET", "")
    supplied = request.headers.get("x-internal-secret", "")
    if (not expected or len(expected) < 32
            or not hmac.compare_digest(supplied.encode(), expected.encode())):
        raise HTTPException(401, "Internal service credentials required")
    user_id = request.headers.get("x-user-id", "")
    if not user_id or len(user_id) > 512:
        raise HTTPException(401, "Authenticated user identity required")
    return user_id


async def _read_business_rule_payload(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BUSINESS_RULE_REQUEST_BYTES:
        raise HTTPException(413, "Business rule request exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Business rule request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Business rule settings are invalid.")
    return payload


async def _read_outline_payload(request: Request) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    if len(raw) > MAX_OUTLINE_REQUEST_BYTES:
        raise HTTPException(413, "Outline request exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Outline request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Outline settings are invalid.")
    return payload


@router.get("/projects/{project_id}/outline")
def get_outline_connection(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    connection = OutlineConnectionStore().get(project_id)
    return {"connection": connection}


@router.put("/projects/{project_id}/outline")
async def put_outline_connection(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        payload = await _read_outline_payload(request)
        connection = OutlineConnectionStore().save(project_id, payload)
        return {"connection": connection}
    except HTTPException:
        raise
    except OutlineError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc


@router.delete("/projects/{project_id}/outline")
def delete_outline_connection(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"connection": OutlineConnectionStore().delete(project_id)}


@router.get("/projects/{project_id}/external-analyzers")
def get_external_analyzer_settings(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    settings = ExternalAnalyzerSettingsStore().get(project_id)
    return {"settings": settings, "capabilities": capability_snapshot(settings)}


@router.post("/projects/{project_id}/external-analyzers/worker/check")
async def check_external_analyzer_worker(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 4_000:
            raise HTTPException(413, "Worker settings exceed the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict):
            raise HTTPException(422, "Worker settings are invalid.")
        submitted_worker = payload.get("worker", {})
        if not isinstance(submitted_worker, dict):
            raise ExternalAnalyzerError("Worker settings must be an object.")
        # This endpoint checks capabilities only and never transfers source.
        # Keep it independent from the project's separate source-consent gate.
        normalized = normalize_settings({"worker": {
            **submitted_worker,
            "enabled": False,
            "source_transfer_consent": False,
        }})
        worker = normalized["worker"]
        if not worker["endpoint"] or not worker["certificate_sha256"]:
            raise ExternalAnalyzerError("Enter the worker HTTPS address and certificate fingerprint before testing.")
        target = {"enabled": True, "endpoint": worker["endpoint"],
                  "certificate_sha256": worker["certificate_sha256"],
                  "source_transfer_consent": False}
        return check_worker(target)
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Worker settings are invalid.") from exc


@router.post("/projects/{project_id}/external-analyzers/worker/fingerprint")
async def get_external_analyzer_worker_fingerprint(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 4_000:
            raise HTTPException(413, "Worker settings exceed the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict) or set(payload) != {"endpoint"}:
            raise HTTPException(422, "Provide only the analyzer worker HTTPS endpoint.")
        normalized = normalize_settings({"worker": {
            "endpoint": payload.get("endpoint"),
            "enabled": False,
            "source_transfer_consent": False,
        }})["worker"]
        if not normalized["endpoint"]:
            raise ExternalAnalyzerError("Enter the worker HTTPS address before fetching its fingerprint.")
        return await run_in_threadpool(get_worker_fingerprint, normalized["endpoint"])
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Worker endpoint is invalid.") from exc


@router.post("/projects/{project_id}/external-analyzers/sonarqube/check")
async def check_external_sonarqube_access(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 16_000:
            raise HTTPException(413, "SonarQube access-check request exceeds the size limit.")
        payload = json.loads(raw or b"{}")
        if (not isinstance(payload, dict)
                or set(payload) - {"server_url", "project_key", "sonarqube_token", "worker"}):
            raise HTTPException(422, "SonarQube access-check settings are invalid.")
        token = payload.get("sonarqube_token")
        if not isinstance(token, str) or not token.strip() or len(token) > 8192:
            raise HTTPException(422, "Save a valid SonarQube token before testing access.")

        store = ExternalAnalyzerSettingsStore()
        saved = store.get(project_id)
        sonar = normalize_settings({"sonarqube": {
            "server_url": payload.get("server_url"),
            "project_key": payload.get("project_key"),
            "enabled": False,
            "source_upload_consent": False,
        }}, saved)["sonarqube"]

        submitted_worker = payload.get("worker", saved.get("worker", {}))
        if not isinstance(submitted_worker, dict):
            raise ExternalAnalyzerError("Worker settings must be an object.")
        normalized_worker = normalize_settings({"worker": {
            **submitted_worker,
            "enabled": False,
            "source_transfer_consent": False,
        }}, saved)["worker"]
        if not normalized_worker["endpoint"] or not normalized_worker["certificate_sha256"]:
            raise ExternalAnalyzerError("Configure the worker HTTPS address and certificate fingerprint before testing SonarQube access.")
        target = {"enabled": True, "endpoint": normalized_worker["endpoint"],
                  "certificate_sha256": normalized_worker["certificate_sha256"],
                  "source_transfer_consent": False}

        return await run_in_threadpool(
            check_worker_sonarqube_access, target, sonar["server_url"], sonar["project_key"], token,
        )
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "SonarQube access-check settings are invalid.") from exc


@router.post("/projects/{project_id}/external-analyzers/sonarqube/issues")
async def list_external_sonarqube_issues(project_id: str, request: Request) -> dict:
    """Open SonarQube issues of the saved project settings, for the Check-ins view; reads results only."""
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 16_000:
            raise HTTPException(413, "SonarQube findings request exceeds the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict) or set(payload) - {"sonarqube_token"}:
            raise HTTPException(422, "SonarQube findings request is invalid.")
        token = payload.get("sonarqube_token")
        if not isinstance(token, str) or not token.strip() or len(token) > 8192:
            raise HTTPException(422, "Save a valid SonarQube token before reading findings.")
        saved = ExternalAnalyzerSettingsStore().get(project_id)
        sonar, worker = saved.get("sonarqube", {}), saved.get("worker", {})
        if not sonar.get("server_url") or not sonar.get("project_key"):
            raise ExternalAnalyzerError("Set the SonarQube server and project key before reading findings.")
        if not worker.get("endpoint") or not worker.get("certificate_sha256"):
            raise ExternalAnalyzerError("Configure the worker HTTPS address and certificate fingerprint before reading SonarQube findings.")
        target = {"enabled": True, "endpoint": worker["endpoint"],
                  "certificate_sha256": worker["certificate_sha256"], "source_transfer_consent": False}
        return await run_in_threadpool(
            list_worker_sonarqube_issues, target, sonar["server_url"], sonar["project_key"], token,
        )
    except HTTPException:
        raise
    except (ExternalAnalyzerError, RemoteWorkerError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "SonarQube findings request is invalid.") from exc


@router.put("/projects/{project_id}/external-analyzers")
async def put_external_analyzer_settings(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > MAX_EXTERNAL_ANALYZER_REQUEST_BYTES:
            raise HTTPException(413, "External analyzer settings exceed the size limit.")
        payload = json.loads(raw)
        store = ExternalAnalyzerSettingsStore()
        settings = normalize_settings(payload, store.get(project_id))
        target = effective_worker_target(settings)
        if settings.get("worker", {}).get("enabled"):
            try:
                check_worker(target)
            except RemoteWorkerError as exc:
                raise HTTPException(422, str(exc)) from exc
        settings = store.save(project_id, settings)
        return {"settings": settings, "capabilities": capability_snapshot(settings)}
    except HTTPException:
        raise
    except ExternalAnalyzerError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "External analyzer settings are invalid.") from exc


@router.post("/projects/{project_id}/outline/collections")
async def get_outline_collections(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        payload = await _read_outline_payload(request)
        collections = await run_in_threadpool(
            discover_collections, payload.get("instance_url"), payload.get("token"),
        )
        return {"collections": collections}
    except HTTPException:
        raise
    except OutlineError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    except Exception as exc:
        logger.warning("code_quality_outline_collection_list_failed project=%s error_type=%s",
                       project_id, type(exc).__name__)
        raise HTTPException(503, "Outline collections could not be loaded. Check the connection and retry.") from exc


@router.post("/projects/{project_id}/outline/documents")
async def get_outline_documents(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        payload = await _read_outline_payload(request)
        connection = OutlineConnectionStore().get(project_id)
        if not connection:
            raise HTTPException(404, "Connect an Outline collection before loading business rules.")
        documents = await run_in_threadpool(
            fetch_business_rule_documents, connection, payload.get("token"),
        )
        return {"documents": documents}
    except HTTPException:
        raise
    except OutlineError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    except Exception as exc:
        logger.warning("code_quality_outline_document_list_failed project=%s error_type=%s",
                       project_id, type(exc).__name__)
        raise HTTPException(503, "Outline documents could not be loaded. Check the connection and retry.") from exc


@router.get("/projects/{project_id}/business-rules")
def list_business_rules(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"rules": BusinessRuleStore().list(project_id)}


@router.post("/projects/{project_id}/business-rules")
async def create_business_rule(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        payload = await _read_business_rule_payload(request)
        return {"rule": BusinessRuleStore().save(project_id, payload)}
    except HTTPException:
        raise
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc


@router.put("/projects/{project_id}/business-rules/{rule_id}")
async def update_business_rule(project_id: str, rule_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        payload = await _read_business_rule_payload(request)
        rule = BusinessRuleStore().save(project_id, payload, rule_id)
    except HTTPException:
        raise
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    if rule is None:
        raise HTTPException(404, "Business rule was not found.")
    return {"rule": rule}


@router.delete("/projects/{project_id}/business-rules/{rule_id}")
def delete_business_rule(project_id: str, rule_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    if not BusinessRuleStore().delete(project_id, rule_id):
        raise HTTPException(404, "Business rule was not found.")
    return {"deleted": True}


# ----- Business rule knowledge: synced Outline index, rule <-> code links and developer aids -----

MAX_RULE_KNOWLEDGE_REQUEST_BYTES = 8_000
MAX_RULE_IMPACT_REQUEST_BYTES = 220_000


async def _read_json(request: Request, limit: int) -> dict:
    raw = await request.body()
    if not raw:
        return {}
    if len(raw) > limit:
        raise HTTPException(413, "The request exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "The request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "The request body must be an object.")
    return payload


def _rule_revision(project_id: str, revision_id) -> "object":
    from inspection.revisions import load_revision
    validate_revision_id(revision_id)
    return load_revision(project_id, revision_id)


def _rule_error(exc: Exception, action: str, project_id: str) -> HTTPException:
    from inspection.revisions import RevisionUnavailable
    from code_quality.rule_index import RuleIndexError
    if isinstance(exc, HTTPException):
        return exc
    from code_quality.rule_assist import RuleModelUnavailable
    if isinstance(exc, RevisionUnavailable):
        return HTTPException(409, str(exc))
    if isinstance(exc, RuleModelUnavailable):
        return HTTPException(503, str(exc))
    if isinstance(exc, (RuleIndexError, OutlineError)):
        return HTTPException(422, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(422, "Invalid project or revision identity.")
    logger.warning("business_rule_%s_failed project=%s error_type=%s", action, project_id, type(exc).__name__)
    return HTTPException(503, f"Business rule {action.replace('_', ' ')} failed. Check the API logs and retry.")


@router.get("/outline/connections")
def list_outline_connections(request: Request) -> dict:
    """Projects with an Outline collection, for the Node scheduler that keeps the rule index fresh."""
    _authorize(request)
    return {"connections": [{"project_id": item["project_id"], "credential_id": item["credential_id"]}
                            for item in OutlineConnectionStore().list()]}


@router.post("/projects/{project_id}/outline/sync")
async def sync_outline_rules(project_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.outline import fetch_business_rules
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        payload = await _read_outline_payload(request)
        connection = OutlineConnectionStore().get(project_id)
        if not connection:
            raise HTTPException(404, "Connect an Outline collection before syncing business rules.")
        index = RuleIndex()
        try:
            rules, summary = await run_in_threadpool(fetch_business_rules, connection, payload.get("token"))
        except OutlineError as exc:
            index.record_failure(project_id, str(exc))
            raise
        result = await run_in_threadpool(index.sync, project_id, rules, summary, connection.get("instance_url"))
        changed = [event["doc_id"] for event in result["events"]]
        if changed:
            from code_quality.rule_search import refresh_rule_vectors
            await run_in_threadpool(refresh_rule_vectors, project_id, changed)
        return {"sync": index.status(project_id), "events": result["events"]}
    except Exception as exc:
        raise _rule_error(exc, "sync", project_id) from exc


@router.get("/projects/{project_id}/rule-knowledge")
def get_rule_knowledge(project_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        index = RuleIndex()
        return {"sync": index.status(project_id), "documents": index.documents(project_id),
                "instance_url": index.instance_url(project_id),
                "settings": {"allow_remote": index.allow_remote(project_id)}}
    except Exception as exc:
        raise _rule_error(exc, "index", project_id) from exc


@router.put("/projects/{project_id}/rule-knowledge/settings")
async def put_rule_knowledge_settings(project_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        payload = await _read_json(request, MAX_RULE_KNOWLEDGE_REQUEST_BYTES)
        return {"settings": {"allow_remote": RuleIndex().set_allow_remote(project_id, payload.get("allow_remote"))}}
    except Exception as exc:
        raise _rule_error(exc, "settings", project_id) from exc


@router.get("/projects/{project_id}/rule-knowledge/links")
def get_rule_links(project_id: str, request: Request, doc_id: list[str] | None = Query(None),
                   symbol_id: list[str] | None = Query(None), file: str | None = Query(None, max_length=300)) -> dict:
    _authorize(request)
    from code_quality.rule_index import RuleIndex, validate_doc_id, validate_symbol_id
    try:
        validate_project_id(project_id)
        doc_ids = [validate_doc_id(value) for value in doc_id[:100]] if doc_id else None
        symbol_ids = [validate_symbol_id(value) for value in symbol_id[:200]] if symbol_id else None
        index = RuleIndex()
        links = index.links(project_id, doc_ids=doc_ids, symbol_ids=symbol_ids, files=[file] if file else None)
        documents = {item["doc_id"]: item for item in index.documents(project_id)}
        return {"links": [{**link, "title": documents[link["doc_id"]]["title"], "url": documents[link["doc_id"]]["url"],
                           "synced_at": documents[link["doc_id"]]["synced_at"]} for link in links
                          if link["doc_id"] in documents],
                "instance_url": index.instance_url(project_id)}
    except Exception as exc:
        raise _rule_error(exc, "links", project_id) from exc


@router.post("/projects/{project_id}/rule-knowledge/links/suggest")
async def suggest_rule_links(project_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.rule_code import suggest_links
    from code_quality.rule_index import validate_doc_id
    try:
        validate_project_id(project_id)
        payload = await _read_json(request, MAX_RULE_KNOWLEDGE_REQUEST_BYTES)
        doc_ids = payload.get("doc_ids")
        if doc_ids is not None:
            if not isinstance(doc_ids, list):
                raise HTTPException(422, "doc_ids must be a list.")
            doc_ids = [validate_doc_id(value) for value in doc_ids[:50]]
        revision = await run_in_threadpool(_rule_revision, project_id, payload.get("revision_id"))
        return await run_in_threadpool(suggest_links, project_id, revision, doc_ids)
    except Exception as exc:
        raise _rule_error(exc, "link_suggestion", project_id) from exc


@router.put("/projects/{project_id}/rule-knowledge/links")
async def put_rule_link(project_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    from inspection.revisions import symbol_hashes
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        payload = await _read_json(request, MAX_RULE_KNOWLEDGE_REQUEST_BYTES)
        code_hash = file = line = revision_id = None
        if payload.get("revision_id") is not None and payload.get("state") in {"confirmed", "manual"}:
            revision = await run_in_threadpool(_rule_revision, project_id, payload["revision_id"])
            definition = revision.definitions.get(payload.get("symbol_id"))
            if definition:
                hashes = await run_in_threadpool(symbol_hashes, revision.archive_loader(), revision.definitions,
                                                 [payload["symbol_id"]])
                code_hash, file, line = hashes.get(payload["symbol_id"]), definition["file"], definition["line"]
            revision_id = revision.revision_id
        link = RuleIndex().set_link_state(project_id, payload.get("doc_id"), payload.get("symbol_id"),
                                          payload.get("state"), user_id, code_hash=code_hash, file=file,
                                          line=line, revision_id=revision_id)
        return {"link": link}
    except Exception as exc:
        raise _rule_error(exc, "link_update", project_id) from exc


@router.get("/projects/{project_id}/rule-knowledge/coverage")
async def get_rule_coverage(project_id: str, request: Request, revision_id: str = Query(...)) -> dict:
    """Refresh code-drift hashes for reviewed links and report which rules have tagged tests."""
    _authorize(request)
    from code_quality.rule_assist import has_rule_tests
    from code_quality.rule_code import refresh_code_hashes
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        index = RuleIndex()
        revision = await run_in_threadpool(_rule_revision, project_id, revision_id)
        refreshed = await run_in_threadpool(refresh_code_hashes, project_id, revision, index)
        archive = await run_in_threadpool(revision.archive_loader)
        tested = await run_in_threadpool(has_rule_tests, archive, [item["doc_id"] for item in index.documents(project_id)])
        return {"revision_id": revision_id, "tested": tested, "links_refreshed": refreshed}
    except Exception as exc:
        raise _rule_error(exc, "coverage", project_id) from exc


@router.post("/projects/{project_id}/rule-knowledge/impact")
async def check_rule_impact(project_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.rule_assist import check_impact
    try:
        validate_project_id(project_id)
        payload = await _read_json(request, MAX_RULE_IMPACT_REQUEST_BYTES)
        revision = await run_in_threadpool(_rule_revision, project_id, payload.get("revision_id"))
        return await run_in_threadpool(check_impact, project_id, revision, payload.get("diff"))
    except Exception as exc:
        raise _rule_error(exc, "impact_check", project_id) from exc


def _sentry_errors(project_id: str) -> dict[str, dict]:
    """Recent Sentry issues per symbol; rule health stands without them (spec clause 33)."""
    try:
        from telemetry.sentry.store import SentryIssueStore

        return SentryIssueStore().errors_by_symbol(project_id)
    except Exception:  # noqa: BLE001 — informational
        logger.warning("Sentry errors could not be read for rule health", exc_info=True)
        return {}


@router.get("/projects/{project_id}/rule-knowledge/runtime")
async def get_rule_runtime(project_id: str, request: Request, revision_id: str = Query(...)) -> dict:
    _authorize(request)
    from code_quality.rule_assist import runtime_health
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from telemetry.registry import default_registry
        from telemetry.runtime import project_runtime_by_revision
        try:
            runtime = await run_in_threadpool(project_runtime_by_revision, project_id, revision_id, default_registry())
        except KeyError as exc:
            raise HTTPException(404, "The selected revision is not indexed.") from exc
        sentry_errors = await run_in_threadpool(_sentry_errors, project_id)
        return {"revision_id": revision_id, **runtime_health(project_id, runtime.get("telemetry") or runtime,
                                                             sentry_errors=sentry_errors)}
    except Exception as exc:
        raise _rule_error(exc, "runtime", project_id) from exc


@router.post("/projects/{project_id}/rule-knowledge/{doc_id}/tests")
async def generate_rule_tests(project_id: str, doc_id: str, request: Request) -> dict:
    _authorize(request)
    from code_quality.rule_assist import generate_tests
    from code_quality.rule_index import validate_doc_id
    try:
        validate_project_id(project_id)
        validate_doc_id(doc_id)
        payload = await _read_json(request, MAX_RULE_KNOWLEDGE_REQUEST_BYTES)
        revision = await run_in_threadpool(_rule_revision, project_id, payload.get("revision_id"))
        return await run_in_threadpool(generate_tests, project_id, revision, doc_id)
    except Exception as exc:
        raise _rule_error(exc, "test_generation", project_id) from exc


@router.get("/rules")
def list_custom_rules(request: Request, project_id: str | None = Query(None)) -> dict:
    user_id = _authorize(request)
    if project_id:
        validate_project_id(project_id)
    return {"rules": CustomRuleStore().list(user_id, project_id)}


async def _read_rule_payload(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_RULE_REQUEST_BYTES:
        raise HTTPException(413, "Custom rule request exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Custom rule request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Custom rule settings are invalid.")
    return payload


def _run_rule_tests(document: str, tests: dict) -> dict:
    from static_rules.rules import validate_rule_yaml, validate_test_files
    from static_rules.engine import EngineUnavailable, RuleRejected, default_engine

    validate_rule_yaml(document)
    files = validate_test_files(tests)
    try:
        return default_engine().test(document, files)
    except RuleRejected as exc:
        raise AssessmentError(str(exc)) from exc
    except EngineUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/rules")
async def create_custom_rule(request: Request) -> dict:
    user_id = _authorize(request)
    payload = await _read_rule_payload(request)
    try:
        await run_in_threadpool(validate_semgrep_yaml, payload.get("yaml"))
        return {"rule": CustomRuleStore().save(user_id, payload.get("title"), payload.get("yaml"),
                                               scope=payload.get("scope"), project_id=payload.get("project_id"),
                                               tests=payload.get("tests"))}
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.put("/rules/{rule_id}")
async def update_custom_rule(rule_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    payload = await _read_rule_payload(request)
    try:
        await run_in_threadpool(validate_semgrep_yaml, payload.get("yaml"))
        rule = CustomRuleStore().save(user_id, payload.get("title"), payload.get("yaml"), rule_id,
                                      scope=payload.get("scope"), project_id=payload.get("project_id"),
                                      tests=payload.get("tests"))
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    if rule is None:
        raise HTTPException(404, "Custom rule set was not found.")
    return {"rule": rule}


@router.post("/rules/test")
async def test_unsaved_rule(request: Request) -> dict:
    """Run ``semgrep --test`` for a rule document and its annotated fixtures without saving."""
    _authorize(request)
    payload = await _read_rule_payload(request)
    try:
        return {"result": await run_in_threadpool(_run_rule_tests, payload.get("yaml"), payload.get("tests") or {})}
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/rules/generate")
async def generate_rule_draft(request: Request) -> dict:
    """Draft a rule set and tests from a plain-language request; the draft is tested, not saved."""
    _authorize(request)
    payload = await _read_rule_payload(request)
    from static_rules.rule_generation import RuleGenerationError, generate_rule
    from static_rules.engine import EngineUnavailable

    try:
        return {"draft": await run_in_threadpool(
            generate_rule, payload.get("prompt"), languages=payload.get("languages") or None,
            category=payload.get("category") or None, example=payload.get("example") or None,
            current_yaml=payload.get("current_yaml") or None)}
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuleGenerationError as exc:
        raise HTTPException(503, str(exc)) from exc
    except EngineUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/rules/{rule_id}/test")
async def test_saved_rule(rule_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    store = CustomRuleStore()
    rule = store.get(user_id, rule_id)
    if rule is None:
        raise HTTPException(404, "Custom rule set was not found.")
    try:
        result = await run_in_threadpool(_run_rule_tests, rule["yaml"], rule["tests"])
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    store.record_test_result(user_id, rule_id, result)
    return {"result": result}


@router.patch("/rules/{rule_id}/enabled")
async def set_custom_rule_enabled(rule_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    payload = await _read_rule_payload(request)
    if type(payload.get("enabled")) is not bool:
        raise HTTPException(422, "Enabled must be true or false.")
    rule = CustomRuleStore().set_enabled(user_id, rule_id, payload["enabled"])
    if rule is None:
        raise HTTPException(404, "Custom rule set was not found.")
    return {"rule": rule}


@router.delete("/rules/{rule_id}")
def delete_custom_rule(rule_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    if not CustomRuleStore().delete(user_id, rule_id):
        raise HTTPException(404, "Custom rule set was not found.")
    return {"deleted": True}


@router.post("/projects/{project_id}/revisions/{revision_id}/rules/preview")
async def preview_rule(project_id: str, revision_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        payload = await _read_rule_payload(request)
        document = payload.get("yaml")
        await run_in_threadpool(validate_semgrep_yaml, document)
        from hashlib import sha256
        from telemetry.registry import default_registry
        registry = default_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None or snapshot.get("state") != "ready":
            raise HTTPException(404, "The selected indexed revision is unavailable.")
        archive_key = registry.archive_key(project_id, source_reference(snapshot))
        if not archive_key:
            raise HTTPException(409, "The source archive for this revision is no longer available.")
        from index.storage import storage
        archive = await run_in_threadpool(storage.get_snapshot_archive, archive_key)
        user_rule = {"rule_id": "preview", "title": "Preview", "yaml": document,
                     "content_hash": sha256(document.encode("utf-8")).hexdigest()}
        exclusion_patterns = ReportStore().exclusions(project_id)
        return await run_in_threadpool(preview_custom_rule, project_id, revision_id, snapshot, archive,
                                       user_rule, exclusion_patterns, payload.get("sarif") is True)
    except HTTPException:
        raise
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    except Exception as exc:
        logger.warning("code_quality_rule_preview_failed project=%s revision=%s user=%s error_type=%s",
                       project_id, revision_id, user_id[:24], type(exc).__name__)
        raise HTTPException(503, "Rule preview could not complete. Check the selected revision and retry.") from exc


@router.get("/preferences")
def get_preferences(request: Request) -> dict:
    user_id = _authorize(request)
    return {"weights": ReportStore().weights(user_id)}


@router.put("/preferences")
async def put_preferences(request: Request) -> dict:
    user_id = _authorize(request)
    try:
        payload = await request.json()
        weights = ReportStore().save_weights(user_id, payload.get("weights") if isinstance(payload, dict) else None)
        return {"weights": weights}
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid assessment preferences.") from exc


@router.get("/projects/{project_id}/exclusions")
def get_project_exclusions(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"patterns": ReportStore().exclusions(project_id)}


@router.put("/projects/{project_id}/exclusions")
async def put_project_exclusions(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > MAX_EXCLUSION_REQUEST_BYTES:
            raise HTTPException(413, "Assessment exclusion settings exceed the size limit.")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Assessment exclusion settings must be an object.")
        patterns = ReportStore().save_exclusions(project_id, payload.get("patterns"))
        return {"patterns": patterns}
    except HTTPException:
        raise
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, str(exc) or "Assessment exclusion settings are invalid.") from exc


MAX_TOOL_REPORT_BYTES = 21 * 1024 * 1024    # the web server caps the report itself at 20 MB
_COMMIT_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")


@router.post("/projects/{project_id}/tool-reports")
async def post_tool_report(project_id: str, request: Request) -> dict:
    """Store a front-end tool report the project's CI produced for a commit (spec frontend-tool-reports)."""
    uploader = _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    raw = await request.body()
    if len(raw) > MAX_TOOL_REPORT_BYTES:
        raise HTTPException(413, "The tool report exceeds the size limit.")
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, "The tool report request must be JSON.") from exc
    commit, kind = payload.get("commit") if isinstance(payload, dict) else None, payload.get("kind") if isinstance(payload, dict) else None
    if not isinstance(commit, str) or not _COMMIT_SHA.match(commit):
        raise HTTPException(400, "Name the full commit SHA.")
    try:
        rows = parse_report(str(kind), payload.get("report"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    await run_in_threadpool(ToolReportStore().put, project_id, commit, str(kind), rows, uploader)
    return {"stored": True, "kind": kind, "commit": commit, "rows": len(rows)}


@router.get("/projects/{project_id}/reports")
def list_reports(project_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"reports": ReportStore().history(project_id)}


@router.get("/projects/{project_id}/reports/{report_id}")
def get_report(project_id: str, report_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    report = ReportStore().get_report(project_id, report_id)
    if report is None:
        raise HTTPException(404, "Assessment report was not found.")
    return report


_REPORT_ID = re.compile(r"^qa_[0-9a-f]{32}$")
_EVIDENCE_ID = re.compile(r"^[\w.:\-]{1,120}$")


def _run_suggestion_in_background(run_id: str, project_id: str, report: dict, kind: str, evidence_id: str | None,
                                  finding: dict | None, window: dict | None) -> None:
    """Generate one suggestion on its own thread and save it; the run row carries the outcome."""
    from code_quality.ai_suggestions import SuggestionError, SuggestionStore, generate_fix, generate_plan
    from runs.model import FAILED, SUCCEEDED
    from runs.store import default_store

    store = default_store()
    try:
        if kind == "fix":
            content, model, provider = generate_fix(finding or {}, window)
        else:
            from code_quality.false_positives import FalsePositiveStore

            # The marks current now, not only the ones the assessment used: findings marked afterwards must not be planned.
            content, model, provider = generate_plan(report, FalsePositiveStore().active_for(project_id))
        saved = SuggestionStore().save(project_id, report["report_id"], kind, evidence_id, content, model, provider)
        store.finish(run_id, SUCCEEDED, result_ref=saved["output_id"])
    except SuggestionError as exc:
        store.finish(run_id, FAILED, error=str(exc), error_code="suggestion_failed")
    except Exception as exc:  # noqa: BLE001 — every failure becomes the run's recorded outcome
        category, _status, detail = model_failure_diagnostic(exc)
        logger.warning("code_quality_ai_suggestion_failed project=%s kind=%s category=%s error_type=%s",
                       project_id, kind, category, type(exc).__name__)
        store.finish(run_id, FAILED, error=detail.replace("scoring", "this suggestion").replace("assessment", "request"),
                     error_code=category)


@router.get("/projects/{project_id}/reports/{report_id}/suggestions")
async def list_suggestions(project_id: str, report_id: str, request: Request) -> dict:
    """Saved AI fixes and plan of a report, the ones being written now, and recent failures."""
    from code_quality.ai_suggestions import SuggestionStore
    from datetime import datetime, timedelta, timezone
    from runs.model import AI_SUGGESTION
    from runs.store import default_store

    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    if not _REPORT_ID.fullmatch(report_id):
        raise HTTPException(422, "Invalid report identity.")
    outputs = await run_in_threadpool(SuggestionStore().for_report, project_id, report_id)
    runs = await run_in_threadpool(default_store().list, project_id=project_id, analysis_type=AI_SUGGESTION, limit=100)
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat()
    running, failed = [], []
    for run in runs:
        parts = (run.get("detail") or "").split("|")
        if len(parts) != 3 or parts[0] != report_id:
            continue
        item = {"run_id": run["id"], "kind": parts[1], "evidence_id": parts[2] or None}
        if run["status"] in ("queued", "running"):
            running.append(item)
        elif run["status"] == "failed" and (run.get("finished_at") or "") >= cutoff:
            failed.append({**item, "error": run.get("error") or "The suggestion failed. Try again."})
    return {"outputs": outputs, "running": running, "failed": failed}


@router.post("/projects/{project_id}/reports/{report_id}/suggestions")
async def start_suggestion(project_id: str, report_id: str, request: Request) -> dict:
    """Start an AI fix for one piece of evidence, or an improvement plan for the report. Nothing is applied."""
    import threading
    from uuid import uuid4
    from code_quality.ai_suggestions import KINDS, SuggestionError, find_finding
    from infra.remote_consent import NOT_ALLOWED_REASON, RemoteSourceNotAllowed, require_remote_source_allowed
    from runs.model import AI_SUGGESTION
    from runs.store import RunBusy, default_store

    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        if not _REPORT_ID.fullmatch(report_id):
            raise HTTPException(422, "Invalid report identity.")
        raw = await request.body()
        payload = json.loads(raw or b"{}") if len(raw) <= 2_000 else None
        if not isinstance(payload, dict) or payload.get("kind") not in KINDS:
            raise HTTPException(422, "Choose a fix or a plan.")
        kind = payload["kind"]
        evidence_id = payload.get("evidence_id") if kind == "fix" else None
        if kind == "fix" and (not isinstance(evidence_id, str) or not _EVIDENCE_ID.fullmatch(evidence_id)):
            raise HTTPException(422, "Choose the evidence to fix.")
        report = await run_in_threadpool(ReportStore().get_report, project_id, report_id)
        if report is None:
            raise HTTPException(404, "Assessment report was not found.")
        try:
            await run_in_threadpool(require_remote_source_allowed, project_id)   # the suggestion sends report text and source to the model
        except RemoteSourceNotAllowed as exc:
            raise HTTPException(409, NOT_ALLOWED_REASON) from exc
        finding = window = None
        if kind == "fix":
            finding = find_finding(report, evidence_id)
            window = await run_in_threadpool(_source_window_for, project_id, report, finding)
        run_id = f"ais_{uuid4().hex}"
        try:
            await run_in_threadpool(
                default_store().claim, run_id, AI_SUGGESTION, project_id,
                limits=[(f"ai_suggestion:{report_id}:{kind}:{evidence_id or ''}", 1)], revision_id=report.get("revision_id"),
                owner_sub=user_id, detail=f"{report_id}|{kind}|{evidence_id or ''}")
        except RunBusy as exc:
            raise HTTPException(409, "This suggestion is already being written.") from exc
        threading.Thread(target=_run_suggestion_in_background, name=f"suggestion-{run_id}", daemon=True,
                         args=(run_id, project_id, report, kind, evidence_id, finding, window)).start()
        return {"run_id": run_id, "status": "running", "kind": kind, "evidence_id": evidence_id}
    except HTTPException:
        raise
    except SuggestionError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "The suggestion request is invalid.") from exc


def _source_window_for(project_id: str, report: dict, finding: dict) -> dict | None:
    """The source around a finding, or None when the revision or file is no longer available."""
    from index.storage import storage
    from telemetry.registry import default_registry

    file, line = finding.get("file"), finding.get("line")
    if not isinstance(file, str) or type(line) is not int or line < 1:
        return None
    try:
        registry = default_registry()
        snapshot = registry.get_by_revision_id(project_id, report["revision_id"])
        key = registry.archive_key(project_id, source_reference(snapshot)) if snapshot else None
        if not key:
            return None
        return read_source_window(storage.get_snapshot_archive(key), file, line)
    except Exception:  # noqa: BLE001 — the suggestion then rests on the finding text alone
        return None


@router.delete("/projects/{project_id}/reports/{report_id}")
def delete_report(project_id: str, report_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    if not ReportStore().delete_report(project_id, report_id):
        raise HTTPException(404, "Assessment report was not found.")
    from code_quality.ai_suggestions import SuggestionStore
    SuggestionStore().delete_for_report(project_id, report_id)   # its AI fixes and plan go with it
    return {"deleted": True}


def _performance_uuid(value, label: str) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(422, f"Invalid performance {label} identity.") from exc


async def _performance_payload(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_PERFORMANCE_REQUEST_BYTES:
        raise HTTPException(413, "Performance request exceeds the size limit.")
    try:
        payload = json.loads(raw or b"{}")
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Performance request must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(422, "Performance request settings are invalid.")
    return payload


def _performance_project(project_id: str) -> None:
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc


@router.get("/projects/{project_id}/performance/targets")
def list_performance_targets(project_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    return {"targets": PerformanceStore().targets(user_id, project_id)}


@router.post("/projects/{project_id}/performance/targets")
async def save_performance_target(project_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    payload = await _performance_payload(request)
    if payload.get("target_id") is not None:
        payload["target_id"] = _performance_uuid(payload["target_id"], "target")
    try:
        return {"target": PerformanceStore().save_target(user_id, project_id, payload)}
    except PerformanceError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/projects/{project_id}/performance/targets/{target_id}")
def get_performance_target(project_id: str, target_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    target = PerformanceStore().get_target(user_id, project_id, _performance_uuid(target_id, "target"))
    if target is None:
        raise HTTPException(404, "Performance target was not found.")
    return {"target": target}


@router.delete("/projects/{project_id}/performance/targets/{target_id}")
def delete_performance_target(project_id: str, target_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    if not PerformanceStore().delete_target(user_id, project_id, _performance_uuid(target_id, "target")):
        raise HTTPException(404, "Performance target was not found.")
    return {"deleted": True}


@router.get("/projects/{project_id}/revisions/{revision_id}/performance/routes")
def performance_routes(project_id: str, revision_id: str, request: Request) -> dict:
    """GET routes seen for this revision in the Runtime window, with production volume and latency."""
    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from telemetry.registry import default_registry
        if default_registry().get_by_revision_id(project_id, revision_id) is None:
            raise HTTPException(404, "Indexed revision was not found.")
        from code_quality.performance import route_parameters
        from telemetry.runtime import ClickHouseRuntime
        summary = ClickHouseRuntime().summary(project_id, revision_id, set())
        routes = []
        for item in summary.get("routes", []):
            route = item.get("route")
            if str(item.get("method", "")).upper() not in {"GET", "HEAD"}:
                continue
            if not isinstance(route, str) or not route.startswith("/") or route.startswith("//") or "?" in route:
                continue
            routes.append({"method": "GET", "route": route, "parameters": route_parameters(route),
                           "requests": int(item.get("requests") or 0), "failures": int(item.get("failures") or 0),
                           "error_rate": item.get("error_rate"), "p95_ms": item.get("p95_ms"),
                           "last_seen": item.get("last_seen")})
        merged: dict[str, dict] = {}
        for item in routes:  # GET and HEAD of one route are one benchmark choice
            current = merged.get(item["route"])
            if current is None or item["requests"] > current["requests"]:
                merged[item["route"]] = item
        return {"available": bool(summary.get("available")), "reason": summary.get("reason"),
                "window_hours": summary.get("aggregation_window_hours"),
                "routes": sorted(merged.values(), key=lambda item: (-item["requests"], item["route"]))}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    except Exception as exc:
        logger.warning("code_quality_performance_routes_failed project=%s error_type=%s", project_id, type(exc).__name__)
        raise HTTPException(503, "Sampled Runtime routes are unavailable.") from exc


@router.post("/projects/{project_id}/performance/runs", status_code=202)
async def create_performance_run(project_id: str, request: Request):
    """Start a background benchmark; poll GET .../runs/{run_id} for progress and the result."""
    user_id = _authorize(request)
    _performance_project(project_id)
    payload = await _performance_payload(request)
    store = PerformanceStore()
    target = store.get_target(user_id, project_id, _performance_uuid(payload.get("target_id"), "target"))
    if target is None:
        raise HTTPException(404, "Performance target was not found.")
    if target.get("unassigned"):
        raise HTTPException(409, "Save this target under the current project before running it.")
    revision = None
    if payload.get("revision_id"):
        try:
            validate_revision_id(payload["revision_id"])
        except ValueError as exc:
            raise HTTPException(422, "Invalid project revision identity.") from exc
        from telemetry.registry import default_registry
        revision = default_registry().get_by_revision_id(project_id, payload["revision_id"])
        if revision is None:
            raise HTTPException(404, "Indexed revision was not found.")
    try:
        job = await run_in_threadpool(start_run, store, user_id, project_id, target, payload.get("routes"), revision,
                                      payload.get("bearer_token"), payload.get("login_credentials"))
    except PerformanceBusy as exc:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={"detail": str(exc), "active_run_id": exc.active_run_id})
    except PerformanceError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {**job, "progress": live_progress(job)}


@router.get("/projects/{project_id}/performance/runs")
def list_performance_runs(project_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    store = PerformanceStore()
    jobs = store.jobs(user_id, project_id)
    return {"runs": store.history(user_id, project_id),
            "active": [{**job, "progress": live_progress(job)} for job in jobs if job["state"] == "running"],
            "failed": [job for job in jobs if job["state"] == "failed"][:5]}


@router.get("/projects/{project_id}/performance/runs/{run_id}")
def get_performance_run(project_id: str, run_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    run_id = _performance_uuid(run_id, "run")
    store = PerformanceStore()
    result = store.get_run(user_id, project_id, run_id)
    if result is not None:
        return result
    job = store.job(user_id, project_id, run_id)
    if job is None:
        raise HTTPException(404, "Performance run was not found.")
    return {**job, "progress": live_progress(job)}


@router.delete("/projects/{project_id}/performance/runs/{run_id}")
def delete_or_cancel_performance_run(project_id: str, run_id: str, request: Request) -> dict:
    """Cancel a running benchmark (its partial result is saved) or delete a saved run."""
    user_id = _authorize(request)
    _performance_project(project_id)
    run_id = _performance_uuid(run_id, "run")
    store = PerformanceStore()
    job = store.job(user_id, project_id, run_id)
    if job is not None and job["state"] == "running":
        return {"cancelling": cancel_job(job, store.run_store)}
    if not store.delete_run(user_id, project_id, run_id) and job is None:
        raise HTTPException(404, "Performance run was not found.")
    return {"deleted": True}


@router.get("/projects/{project_id}/performance/runs/{run_id}/script")
def export_performance_script(project_id: str, run_id: str, request: Request):
    user_id = _authorize(request)
    _performance_project(project_id)
    result = PerformanceStore().get_run(user_id, project_id, _performance_uuid(run_id, "run"))
    if result is None:
        raise HTTPException(404, "Performance run was not found.")
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(export_script(result), media_type="text/javascript")


@router.get("/projects/{project_id}/performance/runs/{run_id}/traces")
async def performance_run_traces(project_id: str, run_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    result = PerformanceStore().get_run(user_id, project_id, _performance_uuid(run_id, "run"))
    if result is None:
        raise HTTPException(404, "Performance run was not found.")
    return await run_in_threadpool(benchmark_traces, project_id, result.get("revision_id"), result["run_id"],
                                  route_results=result.get("route_results"))


@router.post("/projects/{project_id}/performance/compare")
async def compare_performance_runs(project_id: str, request: Request) -> dict:
    user_id = _authorize(request)
    _performance_project(project_id)
    payload = await _performance_payload(request)
    store = PerformanceStore()
    left = store.get_run(user_id, project_id, _performance_uuid(payload.get("left_run_id"), "run"))
    right = store.get_run(user_id, project_id, _performance_uuid(payload.get("right_run_id"), "run"))
    if not left or not right:
        raise HTTPException(404, "One or both performance runs were not found.")
    return {"comparison": compare_runs(left, right), "runs": [left, right]}


@router.get("/projects/{project_id}/revisions/{revision_id}/precheck")
async def assessment_precheck(project_id: str, revision_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    from code_quality.index_readiness import assessment_index_readiness
    from telemetry.registry import default_registry
    return await run_in_threadpool(assessment_index_readiness, project_id, revision_id, default_registry())


@router.delete("/projects/{project_id}/revisions/{revision_id}")
async def delete_revision(project_id: str, revision_id: str, request: Request) -> dict:
    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        if not await run_in_threadpool(remove_revision, project_id, revision_id):
            raise HTTPException(404, "Project revision was not found.")
        return {"deleted": True}
    except HTTPException:
        raise
    except RevisionBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except RevisionStorageUnavailable as exc:
        logger.warning("revision_removal_storage_unavailable project=%s revision=%s error_type=%s", project_id, revision_id, type(exc.__cause__).__name__)
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    except Exception as exc:
        logger.exception("revision_removal_failed project=%s revision=%s", project_id, revision_id)
        raise HTTPException(503, "Revision removal is incomplete. Check storage availability and retry removal.") from exc


@router.post("/projects/{project_id}/revisions/{revision_id}/reindex")
async def reindex_revision(project_id: str, revision_id: str, request: Request) -> dict:
    """Rebuild a Git revision's vectors and graph from its stored source archive."""
    from telemetry.registry import default_registry

    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    outcome = await run_in_threadpool(registry.queue_reindex, project_id, source_reference(item))
    if outcome == "missing":
        raise HTTPException(409, "Only a Git revision with a stored source archive can be re-indexed.")
    if outcome == "busy":
        raise HTTPException(409, "This revision is already being indexed.")
    return {"queued": True, "revision_id": revision_id}


@router.post("/projects/{project_id}/revisions/{revision_id}/cancel-index")
async def cancel_revision_index(project_id: str, revision_id: str, request: Request) -> dict:
    """Stop a revision's unfinished index job. A running job stops at its next checkpoint."""
    from telemetry.registry import default_registry
    from telemetry.snapshot import Snapshot
    from index.job_status import cancel_for_collection

    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    # An uploaded archive indexes in its own thread, found through the collection its status file names.
    upload_stopped = await run_in_threadpool(
        cancel_for_collection, Snapshot.from_row(project_id, item).collection)
    queued_stopped = await run_in_threadpool(registry.cancel_index, project_id, source_reference(item))
    if not (upload_stopped or queued_stopped):
        raise HTTPException(409, "This revision is not being indexed.")
    return {"cancelled": True, "revision_id": revision_id}


@router.get("/projects/{project_id}/revisions/{revision_id}/index-progress")
async def revision_index_progress(project_id: str, revision_id: str, request: Request) -> dict:
    """Stage and overall percent of a revision's running index job, for the progress bar."""
    from telemetry.registry import default_registry

    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    registry = default_registry()
    item = await run_in_threadpool(registry.get_by_revision_id, project_id, revision_id)
    if item is None:
        raise HTTPException(404, "Project revision was not found.")
    return await run_in_threadpool(registry.index_progress, project_id, source_reference(item))


def _assess_locked(registry, project_id, revision_id, snapshot, archive, user_id,
                   outline_token, outline_credential_error, sonarqube_token, *, live_plan=None, cancel_requested=None):
    with registry.lock(project_id, source_reference(snapshot)):
        current = registry.get_by_revision_id(project_id, revision_id)
        if not current or current.get("state") != "ready":
            raise AssessmentError("The selected revision is no longer available for assessment.")
        return assess_revision(project_id, revision_id, snapshot, archive, user_id,
                               None, outline_token, outline_credential_error, sonarqube_token,
                               live_plan=live_plan, cancel_requested=cancel_requested)


class LiveBusy(RuntimeError):
    """The user already has a benchmark, replay or live part running (live spec clause 5); answered as 409."""

    def __init__(self, message: str, active_run_id: str | None):
        super().__init__(message)
        self.active_run_id = active_run_id


def _live_plan(user_id: str, project_id: str, value, background: bool) -> dict | None:
    """Clauses 1-4 and failure clauses 1-2: validate the optional live part before any run is claimed."""
    from code_quality import live

    if value is None:
        return None
    if not isinstance(value, dict):
        raise HTTPException(422, "Live-check settings are invalid.")
    if not background:
        raise HTTPException(422, "Assessments with live checks run in the background; start them with background=true.")
    performance_store = PerformanceStore()
    target = performance_store.get_target(user_id, project_id, _performance_uuid(value.get("target_id"), "target"))
    bearer = value.get("bearer_token")
    if bearer is not None and (not isinstance(bearer, str) or len(bearer) > 8192):
        raise HTTPException(422, "The target's Bearer token is invalid.")
    credentials = value.get("login_credentials")
    try:
        plan = live.prepare(target, value.get("level"), bearer_token=bearer,
                            login_credentials=credentials if isinstance(credentials, dict) else None)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except live.LiveError as exc:
        raise HTTPException(422, str(exc)) from exc
    if value.get("auth") is not None:
        from code_quality import live_auth

        try:
            answer = live_auth.parse_answer(value["auth"])
        except live_auth.AuthError as exc:
            raise HTTPException(422, str(exc)) from exc
        if answer["method"] != "skip":
            plan["auth_answer"] = answer  # tried by the authenticate stage; the plan is never persisted
    from code_quality.performance import benchmark_profile

    # Clause 27: the target's saved benchmark profile, run unchanged; None when it has none here yet.
    profile = benchmark_profile(performance_store, user_id, project_id, target) if target else None
    return {**plan, "run_id": live.new_run_id(), "benchmark": profile}


def _assessment_http_error(exc: Exception, project_id: str, revision_id: str) -> HTTPException:
    """The HTTP error an assessment failure maps to, shared by the blocking and the background path."""
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, AssessmentError):
        return HTTPException(422, str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(422, "Invalid indexed revision identity.")
    if isinstance(exc, AssessmentModelUnavailable):
        category, provider_status, detail = model_failure_diagnostic(exc.__cause__)
        logger.warning(
            "code_quality_model_unavailable project=%s revision=%s category=%s provider_status=%s error_type=%s",
            project_id, revision_id, category, provider_status,
            type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
        )
        return HTTPException(503, detail)
    if isinstance(exc, AssessmentReportStoreUnavailable):
        logger.error(
            "code_quality_report_store_unavailable project=%s revision=%s error_type=%s",
            project_id, revision_id, type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
        )
        return HTTPException(
            503, "The assessment completed but its report could not be saved. Check API storage and retry.")
    logger.error("code_quality_unexpected_failure project=%s revision=%s error_type=%s",
                 project_id, revision_id, type(exc).__name__)
    return HTTPException(503, "The assessment failed during internal processing. Check API logs and retry.")


def _run_assessment_in_background(run_id: str, project_id: str, revision_id: str, *assessment_args,
                                  live_plan: dict | None = None) -> None:
    """Run one assessment on its own thread; the run row, not this request, carries the outcome."""
    from runs.model import CANCELLED, FAILED, SUCCEEDED
    from code_quality import run_progress
    from runs.store import default_store

    store = default_store()
    try:
        with run_progress.tracking(run_id):
            report = _assess_locked(*assessment_args, live_plan=live_plan,
                                    cancel_requested=lambda: store.is_cancel_requested(run_id))
        store.finish(run_id, SUCCEEDED, result_ref=str(report.get("report_id") or "") or None)
    except AssessmentCancelled as exc:
        store.finish(run_id, CANCELLED, error=str(exc), error_code="cancelled")
    except Exception as exc:  # noqa: BLE001 — every failure becomes the run's recorded outcome
        failure = _assessment_http_error(exc, project_id, revision_id)
        store.finish(run_id, FAILED, error=str(failure.detail), error_code=f"http_{failure.status_code}")


def _start_background_assessment(project_id: str, revision_id: str, user_id: str, *assessment_args,
                                 live_plan: dict | None = None) -> dict:
    import threading
    from uuid import uuid4
    from code_quality.performance import LIVE_K6_API_PORTS, MAX_ACTIVE_RUNS, replay_user_key, user_run_limit
    from runs.model import ASSESSMENT
    from runs.store import RunBusy, default_store

    run_id = f"asr_{uuid4().hex}"
    limits = [(f"assessment:{project_id}:{revision_id}", 1)]
    slots = None
    benchmarks = live_plan is not None and bool(live_plan.get("benchmark")) and live_plan.get("level", 0) >= 1
    if live_plan is not None:
        # The live part counts as the user's active run: no benchmark, replay or other live part beside it (clause 5).
        limits += [(user_run_limit(user_id), 1), (replay_user_key(user_id), 1)]
    if benchmarks:
        # Its benchmark counts against the global benchmark limit and takes a k6 control port of its own.
        limits.append(("performance", MAX_ACTIVE_RUNS))
        slots = LIVE_K6_API_PORTS
    try:
        run = default_store().claim(run_id, ASSESSMENT, project_id, limits=limits, slots=slots,
                                    revision_id=revision_id, owner_sub=user_id,
                                    detail="with live checks" if live_plan is not None else None)
    except RunBusy as exc:
        if exc.key in {user_run_limit(user_id), replay_user_key(user_id)}:
            raise LiveBusy("You already have a benchmark, replay or assessment with live checks running. "
                           "Wait for it or cancel it first.", exc.active_run_id) from exc
        if benchmarks and exc.key != f"assessment:{project_id}:{revision_id}":
            raise HTTPException(409, "The maximum number of concurrent benchmarks is running. Retry when one finishes.") from exc
        raise HTTPException(409, "An assessment of this revision is already running.") from exc
    if benchmarks:
        live_plan["k6_port"] = run["slot"]
    result = {"run_id": run_id, "status": run["status"]}
    if live_plan is not None:
        result["live_run_id"] = live_plan["run_id"]
        live_plan["assessment_run_id"] = run_id
    threading.Thread(target=_run_assessment_in_background, args=(run_id, project_id, revision_id, *assessment_args),
                     kwargs={"live_plan": live_plan}, name=f"assessment-{run_id}", daemon=True).start()
    return result


@router.post("/projects/{project_id}/revisions/{revision_id}/assessment-run/{run_id}/cancel")
async def cancel_assessment_run(project_id: str, revision_id: str, run_id: str, request: Request) -> dict:
    """Ask a running assessment to stop; its live part stops probes at once and no report is saved."""
    from runs.model import ACTIVE, ASSESSMENT
    from runs.store import RunNotFound, default_store

    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    if not re.fullmatch(r"asr_[0-9a-f]{32}", run_id or ""):
        raise HTTPException(422, "Invalid assessment run identity.")
    store = default_store()
    try:
        run = await run_in_threadpool(store.get, run_id)
    except RunNotFound as exc:
        raise HTTPException(404, "The assessment run was not found.") from exc
    if (run.get("analysis_type") != ASSESSMENT or run.get("project_id") != project_id
            or run.get("revision_id") != revision_id):
        raise HTTPException(404, "The assessment run was not found.")
    if run.get("owner_sub") != user_id:
        raise HTTPException(403, "Only the user who started this assessment can cancel it.")
    if run.get("status") not in ACTIVE:
        return {"run_id": run_id, "cancel_requested": False, "status": run.get("status")}
    await run_in_threadpool(store.request_cancel, run_id)
    return {"run_id": run_id, "cancel_requested": True, "status": run.get("status")}


@router.post("/projects/{project_id}/revisions/{revision_id}/assessment-run/{run_id}/authenticate")
async def authenticate_assessment_run(project_id: str, revision_id: str, run_id: str, request: Request) -> dict:
    """Answer a live part waiting for authentication: try a token or a login against the target, or skip."""
    from code_quality.live_auth import AuthError, AuthNotWaiting, broker, parse_answer
    from runs.model import ASSESSMENT
    from runs.store import RunNotFound, default_store

    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    if not re.fullmatch(r"asr_[0-9a-f]{32}", run_id or ""):
        raise HTTPException(422, "Invalid assessment run identity.")
    try:
        run = await run_in_threadpool(default_store().get, run_id)
    except RunNotFound as exc:
        raise HTTPException(404, "The assessment run was not found.") from exc
    if (run.get("analysis_type") != ASSESSMENT or run.get("project_id") != project_id
            or run.get("revision_id") != revision_id):
        raise HTTPException(404, "The assessment run was not found.")
    if run.get("owner_sub") != user_id:
        raise HTTPException(403, "Only the user who started this assessment can authenticate it.")
    raw = await request.body()
    if len(raw) > 20_000:
        raise HTTPException(413, "The authentication request is too large.")
    try:
        answer = parse_answer(json.loads(raw or b"{}"))
        return await run_in_threadpool(broker.submit, run_id, answer)
    except AuthError as exc:
        raise HTTPException(422, str(exc)) from exc
    except AuthNotWaiting as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "The authentication request is invalid.") from exc


@router.get("/projects/{project_id}/false-positives")
async def list_false_positives(project_id: str, request: Request) -> dict:
    """This project's false-positive marks plus the ones marked for all projects."""
    from code_quality.false_positives import FalsePositiveStore

    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"marks": await run_in_threadpool(FalsePositiveStore().active_for, project_id)}


@router.post("/projects/{project_id}/false-positives")
async def add_false_positive(project_id: str, request: Request) -> dict:
    """Mark a finding's rule as a false positive, with a short reason, for this project or all projects."""
    from code_quality.false_positives import FalsePositiveError, FalsePositiveStore

    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        raw = await request.body()
        if len(raw) > 8_000:
            raise HTTPException(413, "The false-positive mark exceeds the size limit.")
        payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict):
            raise HTTPException(422, "The false-positive mark is invalid.")
        return {"mark": await run_in_threadpool(FalsePositiveStore().add, project_id, user_id, payload)}
    except HTTPException:
        raise
    except FalsePositiveError as exc:
        raise HTTPException(422, str(exc)) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "The false-positive mark is invalid.") from exc


@router.delete("/projects/{project_id}/false-positives/{mark_id}")
async def revoke_false_positive(project_id: str, mark_id: str, request: Request) -> dict:
    from code_quality.false_positives import FalsePositiveStore

    _authorize(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    if not re.fullmatch(r"fp_[0-9a-f]{32}", mark_id):
        raise HTTPException(422, "Invalid false-positive identity.")
    if not await run_in_threadpool(FalsePositiveStore().revoke, project_id, mark_id):
        raise HTTPException(404, "The false-positive mark was not found.")
    return {"revoked": True}


@router.get("/projects/{project_id}/revisions/{revision_id}/assessment-run")
async def latest_assessment_run(project_id: str, revision_id: str, request: Request) -> dict:
    """The newest background assessment of a revision, so a reloaded page can pick it up again."""
    from runs.model import ASSESSMENT
    from runs.store import default_store

    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Invalid project revision identity.") from exc
    runs = await run_in_threadpool(default_store().list, project_id=project_id, analysis_type=ASSESSMENT, limit=20)
    run = next((item for item in runs if item.get("revision_id") == revision_id), None)
    if run is None:
        return {"run": None}
    keys = ("id", "status", "stage", "percent", "detail", "error", "error_code", "result_ref", "created_at",
            "started_at", "finished_at")
    from code_quality import run_progress

    view = {key: run.get(key) for key in keys}
    view["steps"] = run_progress.steps(run["id"])
    if run.get("owner_sub") == user_id:
        from code_quality.live_auth import broker

        view["auth_request"] = broker.pending(run["id"])
    return {"run": view}


@router.post("/projects/{project_id}/revisions/{revision_id}/assess")
async def assess(project_id: str, revision_id: str, request: Request, background: bool = False) -> dict:
    """Assess a revision. With ``background=true`` it starts a run and returns its id at once."""
    user_id = _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        assessment_payload = await _read_outline_payload(request)
        outline_token = assessment_payload.get("outline_token")
        if outline_token is not None and (not isinstance(outline_token, str) or len(outline_token) > 8192):
            raise HTTPException(422, "Outline credential is invalid.")
        sonarqube_token = assessment_payload.get("sonarqube_token")
        if sonarqube_token is not None and (not isinstance(sonarqube_token, str) or len(sonarqube_token) > 8192):
            raise HTTPException(422, "SonarQube credential is invalid.")
        outline_credential_error = assessment_payload.get("outline_credential_error")
        if outline_credential_error is not None and not isinstance(outline_credential_error, str):
            raise HTTPException(422, "Outline credential status is invalid.")
        live_plan = await run_in_threadpool(_live_plan, user_id, project_id, assessment_payload.get("live"), background)
        from telemetry.registry import default_registry
        registry = default_registry()
        from code_quality.index_readiness import assessment_index_readiness
        readiness = await run_in_threadpool(assessment_index_readiness, project_id, revision_id, registry)
        if not readiness["ready"]:
            raise HTTPException(503 if readiness["status"] == "index_unavailable" else 409, readiness["reason"])
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None or snapshot.get("state") != "ready":
            raise HTTPException(404, "The selected indexed revision is unavailable.")
        archive_key = registry.archive_key(project_id, source_reference(snapshot))
        if not archive_key:
            raise HTTPException(409, "The source archive for this revision is no longer available for assessment.")
        from index.storage import storage
        try:
            archive = await run_in_threadpool(storage.get_snapshot_archive, archive_key)
        except Exception as exc:
            logger.warning(
                "code_quality_source_archive_unavailable project=%s revision=%s error_type=%s",
                project_id,
                revision_id,
                type(exc).__name__,
            )
            raise HTTPException(
                503,
                "The selected revision's source archive could not be retrieved. Retry or re-index the project.",
            ) from exc
        assessment_args = (registry, project_id, revision_id, snapshot, archive, user_id,
                           outline_token, outline_credential_error, sonarqube_token)
        if background:
            return await run_in_threadpool(_start_background_assessment, project_id, revision_id, user_id,
                                           *assessment_args, live_plan=live_plan)
        return await run_in_threadpool(_assess_locked, *assessment_args)
    except HTTPException:
        raise
    except LiveBusy as exc:
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=409, content={"detail": str(exc), "active_run_id": exc.active_run_id})
    except AssessmentError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid indexed revision identity.") from exc
    except AssessmentModelUnavailable as exc:
        category, provider_status, detail = model_failure_diagnostic(exc.__cause__)
        logger.warning(
            "code_quality_model_unavailable project=%s revision=%s category=%s provider_status=%s error_type=%s",
            project_id,
            revision_id,
            category,
            provider_status,
            type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
        )
        raise HTTPException(503, detail) from exc
    except AssessmentReportStoreUnavailable as exc:
        logger.error(
            "code_quality_report_store_unavailable project=%s revision=%s error_type=%s",
            project_id,
            revision_id,
            type(exc.__cause__).__name__ if exc.__cause__ else type(exc).__name__,
        )
        raise HTTPException(
            503,
            "The assessment completed but its report could not be saved. Check API storage and retry.",
        ) from exc
    except Exception as exc:
        logger.error(
            "code_quality_unexpected_failure project=%s revision=%s error_type=%s",
            project_id,
            revision_id,
            type(exc).__name__,
        )
        raise HTTPException(
            503,
            "The assessment failed during internal processing. Check API logs and retry.",
        ) from exc


@router.get("/projects/{project_id}/revisions/{revision_id}/source")
async def source_window(
    project_id: str,
    revision_id: str,
    request: Request,
    file_path: str = Query(..., min_length=1, max_length=1024),
    line: int = Query(1, ge=1),
    start_line: int | None = Query(None, ge=1),
) -> dict:
    """Read a bounded source window from one authorized immutable revision."""
    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from telemetry.registry import default_registry
        registry = default_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None or snapshot.get("state") != "ready":
            raise HTTPException(404, "The selected indexed revision is unavailable.")
        archive_key = registry.archive_key(project_id, source_reference(snapshot))
        if not archive_key:
            raise HTTPException(409, "The source archive for this revision is no longer available.")
        from index.storage import storage
        archive = await run_in_threadpool(storage.get_snapshot_archive, archive_key)
        return await run_in_threadpool(read_source_window, archive, file_path, line, start_line)
    except HTTPException:
        raise
    except SourceViewError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid indexed revision or source location.") from exc
    except Exception as exc:
        logger.warning(
            "code_quality_source_view_failed project=%s revision=%s error_type=%s",
            project_id,
            revision_id,
            type(exc).__name__,
        )
        raise HTTPException(503, "Source for this revision could not be retrieved. Retry or re-index the project.") from exc


@router.get("/projects/{project_id}/revisions/{revision_id}/directories")
async def source_directories(project_id: str, revision_id: str, request: Request) -> dict:
    """Return directory paths, without file names, for the selected immutable revision."""
    _authorize(request)
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from telemetry.registry import default_registry
        registry = default_registry()
        snapshot = registry.get_by_revision_id(project_id, revision_id)
        if snapshot is None or snapshot.get("state") != "ready":
            raise HTTPException(404, "The selected indexed revision is unavailable.")
        archive_key = registry.archive_key(project_id, source_reference(snapshot))
        if not archive_key:
            raise HTTPException(409, "The source archive for this revision is no longer available.")
        from index.storage import storage
        archive = await run_in_threadpool(storage.get_snapshot_archive, archive_key)
        if archive and len(archive) > MAX_DIRECTORY_ARCHIVE_BYTES:
            directories, wrapper = await run_in_threadpool(
                list_indexed_source_tree, project_id, revision_id, snapshot,
            )
        else:
            directories, wrapper = await run_in_threadpool(list_source_tree, archive)
        return {"directories": directories, "wrapper": wrapper}
    except HTTPException:
        raise
    except SourceViewError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Invalid indexed revision identity.") from exc
    except Exception as exc:
        logger.warning("code_quality_directory_tree_failed project=%s revision=%s error_type=%s",
                       project_id, revision_id, type(exc).__name__)
        raise HTTPException(503, "Directories for this revision could not be retrieved. Retry or re-index the project.") from exc
