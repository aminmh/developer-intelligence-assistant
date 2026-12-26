"""Authenticated routes for business rules: the Outline connection, saved rules, and what DIA knows about them.

The paths stay under ``/code-quality``, where the web server and the editors call them.
"""
from __future__ import annotations

import json
import logging

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from code_quality.business_rules import BusinessRuleStore
from code_quality.outline import OutlineConnectionStore, OutlineError, discover_collections, fetch_business_rule_documents
from infra.internal_auth import authorize_user
from infra.request_body import read_outline_payload
from inspection.source_inventory import AssessmentError
from telemetry.snapshot import validate_project_id, validate_revision_id

router = APIRouter(prefix="/code-quality", tags=["Code quality assessment"])
logger = logging.getLogger(__name__)
MAX_BUSINESS_RULE_REQUEST_BYTES = 4_000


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


@router.get("/projects/{project_id}/outline")
def get_outline_connection(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    connection = OutlineConnectionStore().get(project_id)
    return {"connection": connection}


@router.put("/projects/{project_id}/outline")
async def put_outline_connection(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        payload = await read_outline_payload(request)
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
    authorize_user(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"connection": OutlineConnectionStore().delete(project_id)}


@router.post("/projects/{project_id}/outline/collections")
async def get_outline_collections(project_id: str, request: Request) -> dict:
    authorize_user(request)
    try:
        validate_project_id(project_id)
        payload = await read_outline_payload(request)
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
    authorize_user(request)
    try:
        validate_project_id(project_id)
        payload = await read_outline_payload(request)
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
    authorize_user(request)
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        raise HTTPException(422, "Invalid project identity.") from exc
    return {"rules": BusinessRuleStore().list(project_id)}


@router.post("/projects/{project_id}/business-rules")
async def create_business_rule(project_id: str, request: Request) -> dict:
    authorize_user(request)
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
    authorize_user(request)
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
    authorize_user(request)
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
    authorize_user(request)
    return {"connections": [{"project_id": item["project_id"], "credential_id": item["credential_id"]}
                            for item in OutlineConnectionStore().list()]}


@router.post("/projects/{project_id}/outline/sync")
async def sync_outline_rules(project_id: str, request: Request) -> dict:
    authorize_user(request)
    from code_quality.outline import fetch_business_rules
    from code_quality.rule_index import RuleIndex
    try:
        validate_project_id(project_id)
        payload = await read_outline_payload(request)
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
    authorize_user(request)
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
    authorize_user(request)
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
    authorize_user(request)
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
    authorize_user(request)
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
    user_id = authorize_user(request)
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
    authorize_user(request)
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
    authorize_user(request)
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
    from modules.registry import why_off

    if why_off("check-ins"):
        return {}
    try:
        from telemetry.sentry.store import SentryIssueStore

        return SentryIssueStore().errors_by_symbol(project_id)
    except Exception:  # noqa: BLE001 — informational
        logger.warning("Sentry errors could not be read for rule health", exc_info=True)
        return {}


@router.get("/projects/{project_id}/rule-knowledge/runtime")
async def get_rule_runtime(project_id: str, request: Request, revision_id: str = Query(...)) -> dict:
    authorize_user(request)
    from code_quality.rule_assist import runtime_health
    try:
        validate_project_id(project_id)
        validate_revision_id(revision_id)
        from modules.registry import why_off
        from telemetry.registry import default_registry
        if off := why_off("runtime"):
            if await run_in_threadpool(default_registry().get_by_revision_id, project_id, revision_id) is None:
                raise HTTPException(404, "The selected revision is not indexed.")
            runtime = {"available": False, "reason": off}
        else:
            from telemetry.runtime import project_runtime_by_revision
            try:
                runtime = await run_in_threadpool(project_runtime_by_revision, project_id, revision_id, default_registry())
            except KeyError as exc:
                raise HTTPException(404, "The selected revision is not indexed.") from exc
        sentry_errors = await run_in_threadpool(_sentry_errors, project_id)
        errors_off = {"errors_reported_reason": reason} if (reason := why_off("check-ins")) else {}
        return {"revision_id": revision_id, **runtime_health(project_id, runtime.get("telemetry") or runtime,
                                                             sentry_errors=sentry_errors), **errors_off}
    except Exception as exc:
        raise _rule_error(exc, "runtime", project_id) from exc


@router.post("/projects/{project_id}/rule-knowledge/{doc_id}/tests")
async def generate_rule_tests(project_id: str, doc_id: str, request: Request) -> dict:
    authorize_user(request)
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
