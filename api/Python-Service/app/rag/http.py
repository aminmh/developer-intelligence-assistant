"""Chat over HTTP: classify a question, answer it from the project's indexes, keep saved chats, take feedback."""
from __future__ import annotations

import json
import re
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse

from index.code_names import code_names
from infra.bug_reporting import capture_exception
from infra.exception_logger import get_exception_logger
from infra.settings import CONTEXT_PREVIEW_MODES, settings
from rag.answer_service import AnswerService, InvalidAnswerRequest
from rag.intent import extract_intent
from rag.linked import with_linked_projects
from rag.router import classify, submit_feedback as store_feedback

router = APIRouter()


@router.post(
    "/classify",
    tags=["Code Intelligence"],
    summary="Classify User Prompt",
    description=(
        "Uses Semantic Router with Ollama embeddings to classify a user prompt "
        "into one of six categories: code_explain, code_refactor, debug, search, "
        "knowledge, or chat. Returns the route name and confidence score."
    ),
)
def classify_prompt(body: dict):
    prompt = body.get("prompt", "")
    if not prompt or not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="Missing or invalid prompt")
    return classify(prompt)


@router.post(
    "/extract",
    tags=["Code Intelligence"],
    summary="Extract Intent & Entities",
    description=(
        "Extracts structured intent and entities (target file, class, method, "
        "action type, error code, framework, constraints) from a user prompt via "
        "a structured-output LLM. Degrades to a neutral intent on failure."
    ),
)
def extract_prompt(body: dict):
    prompt = body.get("prompt", "")
    if not prompt or not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="Missing or invalid prompt")
    return extract_intent(prompt).model_dump()


@router.get(
    "/retrieval-insights/{trace_id}",
    tags=["Code Intelligence"],
    summary="Get Retrieval Insights",
)
def retrieval_insights(
    trace_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
):
    if x_internal_secret != settings.internal_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")
    from index.llamaindex_layer import get_retrieval_trace

    trace = get_retrieval_trace(trace_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Retrieval trace not found")
    return trace


def _index_plan_for(body: dict, query: str, route: str) -> dict:
    """Resolve the index-aware grounding plan for an answer request.

    Lazy import of ``rag.context_plan.build_index_plan`` stays behind this tiny
    total helper: anything unexpected degrades to an off/empty plan dict, never
    a raise into ``_answer_context``.
    """
    try:
        from rag.context_plan import build_index_plan

        plan = build_index_plan(
            route=route,
            filename=body.get("filename"),
            collection=body.get("collection"),
        )
        if not isinstance(plan, dict):
            raise TypeError(f"build_index_plan returned {type(plan).__name__}")
        return plan
    except Exception:  # noqa: BLE001 — planning must never raise
        return {
            "mode": "off",
            "route": route,
            "stem": None,
            "collections": [],
            "saved_kinds": [],
            "has_sym": False,
            "notes": ["plan error"],
        }


def _plan_searches(collections: list[str]) -> list[tuple[str, bool]]:
    """``(collection, join its knowledge sibling)`` for each search of a plan.

    A result's ``score`` is a rank within one search, so the best hit of a second search would score as high as the
    best of the first, however weak it is. A revision and its saved knowledge are therefore ranked in one search.
    """
    from index.llamaindex_layer import knowledge_sibling

    joined = {sibling for name in collections if (sibling := knowledge_sibling(name)) in collections}
    return [(name, knowledge_sibling(name) in joined) for name in collections if name not in joined]


def _merge_plan_results(outputs: list[dict]) -> tuple[list, list[str]]:
    """Merge per-collection hybrid retrievals, dedup by identity keeping score.

    The same code symbol can surface from two plan collections (a chunk and its
    knowledge sibling); a payload is deduped on its stable identity — the Qdrant
    ``node_id`` for vector/rehydrated rows and the ``graph_key`` attached by
    ``llamaindex_layer`` to graph-evidence rows (sym evidence and metadata-only
    rehydration fallbacks carry no node id) — so identical evidence returned by
    two per-collection calls collapses instead of surviving as duplicates. A
    row wins only when a later hit scores higher.
    Returns (results sorted by score desc, union of searched collections).
    """
    best: dict[object, dict] = {}
    searched: set[str] = set()
    for out in outputs:
        searched.update(out.get("searched_collections") or [])
        for r in out.get("results") or []:
            payload = r.get("payload") or {}
            key = (
                payload.get("node_id")
                or payload.get("graph_key")
                or ("unkeyed", id(r))
            )
            current = best.get(key)
            if current is None or (r.get("score") or 0.0) > (current.get("score") or 0.0):
                best[key] = r
    merged = sorted(best.values(), key=lambda r: r.get("score") or 0.0, reverse=True)
    return merged, sorted(searched)


def _answer_context(
    body: dict, query: str, x_rag_trace_id: str | None
) -> tuple[list, list, str | None]:
    """Resolve retrieval contexts for an answer request.

    Returns (results, contexts, extra_context). An explicit tool context (e.g.
    project structure from the `knowledge` route) with NO project context
    grounds the answer directly (legacy byte-identical short circuit). When a
    project context (filename and/or collection) is present and the route is
    not chat, the persisted-index plan decides which Qdrant collections are
    searched — structure/tool text still flows through ``extra_context`` so
    both retrieval and structure evidence reach the model. Chat never grounds
    from the PLANNED project indexes.

    Pinned-collection nuance (legacy client safety): a pinned ``collection`` on
    a chat or unknown route is retrieved exactly like the pre-plan /answer path
    (one ``hybrid_retrieve`` call, default graph legs, no plan) — a route label
    that is missing, defaults to ``chat``, or names a route the planner does
    not know can never silently zero-out a pinned retrieval. Chat only blocks
    NEW index use (the no-pin project path); an unknown route with a filename
    (no pinned collection) still runs plan discovery because the filename is
    the caller's project-grounding decision.
    """
    from index.llamaindex_layer import CodePropertyGraph
    from index.llamaindex_layer import record_retrieval_trace
    from rag.context_plan import PROJECT_ROUTES

    collection = body.get("collection")
    class_name = body.get("class_name")
    file = body.get("file")
    extra_context = body.get("extra_context")
    filename = body.get("filename")
    raw_route = body.get("route")
    route = (
        raw_route.strip()
        if isinstance(raw_route, str) and raw_route.strip()
        else "chat"
    )

    # Legacy type guard: only STRING extra_context is honoured (short-circuit /
    # evidence). A non-string truthy value (list/dict/…) was ignored before
    # Phase 3 and stays ignored — never forwarded to the model.
    if extra_context is not None and not isinstance(extra_context, str):
        extra_context = None

    has_extra_context = isinstance(extra_context, str) and bool(extra_context.strip())
    has_project_context = bool(filename or collection)
    pinned = isinstance(collection, str) and bool(collection.strip())

    def _trace(payload: dict) -> None:
        record_retrieval_trace(x_rag_trace_id or "", payload)

    def _query_hash() -> str:
        return __import__("hashlib").sha1(
            query.encode("utf-8")
        ).hexdigest()[:12]

    def _sources_for(results: list) -> list[dict]:
        return [
            {
                "file": (r.get("payload") or {}).get("file", ""),
                "class_name": (
                    (r.get("payload") or {}).get("class")
                    or (r.get("payload") or {}).get("class_fqn", "")
                ),
                "name": (r.get("payload") or {}).get("name", ""),
                "via_graph": bool(r.get("via_graph")),
                "score": round(float(r.get("score", 0.0)), 4),
            }
            for r in results
        ]

    def _empty_trace(mode: str, searched: list) -> dict:
        return {
            "query_hash": _query_hash(),
            "mode": mode,
            "collection": collection,
            "searched_collections": list(searched),
            "vector_result_count": 0,
            "graph_neighbor_count": 0,
            "graph_context_count": 0,
            "graph_context_with_code_count": 0,
            "graph_available": False,
            "graph_fallback": False,
            "sources": [],
        }

    # Legacy explicit-context grounding: tool/structure text with NO project
    # context short-circuits exactly as it did before Phase 3.
    if has_extra_context and not has_project_context:
        _trace(_empty_trace("explicit_context", []))
        return [], [], extra_context

    is_project_route = route in PROJECT_ROUTES
    # Only for an answer from the external model: the project's consent for it was checked before this.
    asks_model = body.get("use_remote", True) is True and body.get("preview") is not True
    names = partial(code_names, query) if asks_model else None

    # Chat + filename only (no pinned collection): chat never grounds from the
    # planned project indexes — structure text still flows through.
    if route == "chat" and not pinned and has_project_context:
        _trace(_empty_trace("chat_no_index", []))
        return [], [], extra_context

    # Legacy pinned retrieval: a pinned collection on a chat or unknown
    # (non-project) route is retrieved exactly like the pre-plan /answer path —
    # ONE call, default graph legs, no plan. Keeps old /answer clients that pin
    # a collection (even with a default/unknown route label) from getting a
    # silent empty result.
    if pinned and not is_project_route:
        result = CodePropertyGraph().hybrid_retrieve(
            query=query,
            collection_name=collection,
            limit=10,
            class_name=class_name,
            file=file,
            trace_id=x_rag_trace_id,
            code_names=names,
        )
        results = result.get("results", []) or []
        contexts = [(r.get("payload") or {}) for r in results]
        return results, contexts, extra_context

    # No project context at all — legacy retrieval semantics unchanged.
    if not has_project_context:
        result = CodePropertyGraph().hybrid_retrieve(
            query=query,
            collection_name=collection,
            limit=10,
            class_name=class_name,
            file=file,
            trace_id=x_rag_trace_id,
            code_names=names,
        )
        results = result.get("results", []) or []
        contexts = [(r.get("payload") or {}) for r in results]
        return results, contexts, extra_context

    # Project context + non-chat route: ground from the persisted indexes the
    # plan resolves (Qdrant collections; sym graph leg when it exists). Each
    # plan collection is searched ONCE: a revision and its knowledge sibling in
    # one call that ranks them together, any other collection on its own.
    plan = _index_plan_for(body, query, route)
    plan_collections = plan.get("collections") or []
    if not plan_collections:
        # Honest no-persisted-indexes case: nothing to search. extra_context is
        # still honoured so structure text never disappears.
        _trace(_empty_trace("no_index", []))
        return [], [], extra_context

    graph_legs = ["calls", "has_knowledge"]
    if plan.get("has_sym"):
        # Only a pinned revision's sym_snapshot_<key> graph sets has_sym
        # (.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 14).
        graph_legs.append("sym")

    outputs = []
    for col, join_sibling in _plan_searches(plan_collections):
        outputs.append(
            CodePropertyGraph().hybrid_retrieve(
                query=query,
                collection_name=col,
                limit=20 if join_sibling else 10,
                class_name=class_name,
                file=file,
                trace_id=x_rag_trace_id,
                graph_legs=list(graph_legs),
                join_sibling=join_sibling,
                apply_rerank=False,
                code_names=names,
            )
        )
    results, searched = _merge_plan_results(outputs)
    rerank_summary = None
    if settings.reranker_enabled and results:
        from index.reranker import rerank

        results = results[:min(len(results), int(settings.reranker_max_candidates))]
        rerank_summary = rerank(query, results)
        if rerank_summary.get("reranked_count"):
            results.sort(
                key=lambda r: (
                    float(r.get("rerank_score", float("-inf"))),
                    float(r.get("score") or 0.0),
                ),
                reverse=True,
            )
    vector_count = sum(1 for r in results if not r.get("via_graph"))
    graph_count = len(results) - vector_count
    with_code = sum(
        1 for r in results if r.get("via_graph") and (r.get("payload") or {}).get("code")
    )
    _trace(
        {
            "query_hash": _query_hash(),
            "mode": "project",
            "route": route,
            "collection": collection,
            "stem": plan.get("stem"),
            "has_sym": bool(plan.get("has_sym")),
            "plan_notes": plan.get("notes") or [],
            "searched_collections": searched,
            "embedding_coverage": next((out["embedding_coverage"] for out in outputs if out.get("embedding_coverage")), None),
            "vector_result_count": vector_count,
            "graph_neighbor_count": graph_count,
            "graph_context_count": graph_count,
            "graph_context_with_code_count": with_code,
            "graph_available": any(bool(r.get("via_graph")) for r in results),
            "graph_fallback": False,
            "reranker": rerank_summary or {
                "enabled": bool(settings.reranker_enabled),
                "model": settings.reranker_model,
                "candidate_count": len(results),
                "reranked_count": 0,
                "latency_ms": 0,
                "fallback_reason": None,
            },
            "sources": _sources_for(results),
        }
    )
    contexts = [(r.get("payload") or {}) for r in results]
    return results, contexts, extra_context


_PROJECT_QUESTION_HINTS = re.compile(
    r"api|endpoint|route|router|payment|checkout|stripe|mollie|table|column|"
    r"schema|migration|model|eloquent|controller|middleware|auth|login|register|"
    r"config|mail|queue|provider|binding|service container|db|database|"
    r"which .* (does|handles|store|has)|how .* (works|is .* wired|stored)",
    re.IGNORECASE,
)


def _resolve_project_profile(body: dict, query: str) -> dict | None:
    """Auto-inject framework knowledge for project-aware questions.

    Priority: explicit ``project_profile`` in the request body, else the
    knowledge cache keyed by the pinned revision collection (clause 17 of
    .archcore/knowledge-base/project-scoped-graph-identity.spec.md). Only attached
    when the query looks project-knowledge oriented (auto-detect intent — no
    UI mode needed) and the collection/profile belongs to an analyzed upload.
    """
    explicit = body.get("project_profile")
    if isinstance(explicit, dict) and explicit.get("framework"):
        return explicit
    query_text = str(query or "")
    if not _PROJECT_QUESTION_HINTS.search(query_text):
        return None
    try:
        from projects.knowledge_cache import get_for_collection

        collection = body.get("collection") or body.get("collection_name")
        return get_for_collection(str(collection)) if collection else None
    except Exception:  # noqa: BLE001 — best-effort enrichment
        return None


def _maybe_inspect_context(results: list, body: dict) -> str | None:
    """Agent-style symbol-graph grounding for /answer requests.

    Opt-in via ``auto_inspect: true`` + ``project_dir``, ``project_id`` and
    ``revision_id`` in the body; reads that ready revision's symbol graph
    (.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 14).
    Bounded, best-effort; any failure degrades to None (no inspection block).
    """
    if not body.get("auto_inspect"):
        return None
    project_dir = body.get("project_dir")
    project_id = body.get("project_id")
    revision_id = body.get("revision_id")
    if not all(isinstance(v, str) and v for v in (project_dir, project_id, revision_id)):
        return None
    if not results:
        return None
    try:
        from inspection.auto import build_inspection_grounding
        from telemetry.registry import default_registry
        from telemetry.snapshot import Snapshot

        row = default_registry().get_by_revision_id(project_id, revision_id)
        if not row or row.get("state") != "ready":
            return None
        collection = "sym_" + Snapshot.from_row(project_id, row).collection
        return build_inspection_grounding(results, project_dir, collection)
    except Exception:  # noqa: BLE001 — inspection is optional enrichment
        get_exception_logger().warning("Auto-inspection grounding skipped", exc_info=True)
        return None


def _resolve_preview_mode(body: dict) -> str:
    mode = body.get("preview_mode")
    if not isinstance(mode, str) or mode not in CONTEXT_PREVIEW_MODES:
        mode = settings.context_preview_mode
    if mode not in CONTEXT_PREVIEW_MODES:
        mode = "off"
    return mode


def _maybe_business_rule_context(body: dict, query: str) -> tuple[str | None, list[dict]]:
    """Ground project questions in the synced Outline business rules.

    Rule text reaches a remote chat model only when the project allows it.
    """
    project_id = body.get("project_id")
    # The web server sets business_rules=true only after checking the user's project access.
    if not isinstance(project_id, str) or not project_id or body.get("business_rules") is not True:
        return None, []
    from telemetry.snapshot import validate_project_id
    try:
        validate_project_id(project_id)
    except ValueError:
        return None, []
    from modules.registry import why_off
    if why_off("business-rules"):   # AnswerService says so in the answer
        return None, []
    from code_quality.rule_index import RuleIndex
    from code_quality.rule_search import chat_context
    from runtime.llm import remote_configured
    index = RuleIndex()
    remote_chat = body.get("use_remote", True) is True and remote_configured()
    if remote_chat and not index.allow_remote(project_id):
        return None, []
    context, sources = chat_context(project_id, query, index=index)
    return (context or None), sources


def _report_stream_error(exc: Exception):
    capture_exception(exc, "api", "stream", handled=True)
    get_exception_logger().error("SSE answer failed: %s", exc)


def _answer_service() -> AnswerService:
    return AnswerService(
        answer_context=_answer_context,
        resolve_profile=_resolve_project_profile,
        inspect_context=_maybe_inspect_context,
        resolve_preview_mode=_resolve_preview_mode,
        report_stream_error=_report_stream_error,
        rule_context=_maybe_business_rule_context,
    )


def _request_owner(secret: str | None, user_id: str | None) -> str | None:
    """The authenticated user the web server vouches for, used to own paused agent runs."""
    if user_id and settings.internal_secret and secret == settings.internal_secret:
        return user_id[:256]
    return None


@router.post(
    "/answer",
    tags=["LLM"],
    summary="Generate Answer",
    description=(
        "Generate a final answer from retrieved code context, optional "
        "metadata filters (class_name/file) and extracted entities. "
        "An optional `filename` anchors the request to a project's persisted "
        "indexes (Qdrant + Neo4j); `extra_context` structure/tool text is "
        "always honoured alongside retrieval. "
        "Context-window preview is optional: the request may send "
        "`preview_mode` (\"off\"|\"inline\"|\"gate\") and `preview`: true. "
        "When previewing, the response carries `context_preview`/`preview_only` "
        "with `answer` and `llmUsed` null and no model call is made."
    ),
)
def answer_prompt(
    body: dict,
    x_rag_trace_id: Annotated[str | None, Header(alias="X-RAG-Trace-Id")] = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from index.revision_source import RevisionUnavailable, resolve_revision

    try:
        body = with_linked_projects(resolve_revision(body), trusted=_request_owner(x_internal_secret, x_user_id) is not None)
        return _answer_service().answer(body, x_rag_trace_id, owner=_request_owner(x_internal_secret, x_user_id))
    except RevisionUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidAnswerRequest as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post(
    "/answer/stream",
    tags=["LLM"],
    summary="Streaming Answer (SSE)",
    description=(
        "Generate an answer and stream it as Server-Sent Events: start, delta, "
        "validation and done events. Same retrieval semantics as /answer "
        "(an optional `filename` anchors project-index grounding). When "
        "context preview is enabled (preview_mode inline/gate) a leading "
        "\"context\" event carrying the rendered context window precedes the "
        "stream; gate-preview requests emit only the context event followed by "
        "a done event (no start/delta) and never invoke the model."
    ),
)
def answer_stream(
    body: dict,
    x_rag_trace_id: Annotated[str | None, Header(alias="X-RAG-Trace-Id")] = None,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    if not isinstance(body.get("query"), str) or not body.get("query"):
        raise HTTPException(status_code=400, detail="Missing or invalid query")
    from index.revision_source import RevisionUnavailable, resolve_revision

    try:
        # Resolved before streaming starts, so an unavailable revision is a clean 409, not a broken stream.
        body = with_linked_projects(resolve_revision(body), trusted=_request_owner(x_internal_secret, x_user_id) is not None)
        stream = _answer_service().stream(body, x_rag_trace_id, owner=_request_owner(x_internal_secret, x_user_id))
    except RevisionUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except InvalidAnswerRequest as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete(
    "/answer/conversations/{conversation_id}",
    tags=["Code Intelligence"],
    summary="Forget a chat conversation",
    description="Deletes the remembered questions and answers of one chat conversation of the calling user.",
)
def forget_conversation(
    conversation_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore, valid_id

    if not valid_id(conversation_id):
        raise HTTPException(status_code=422, detail="Invalid conversation identity.")
    owner = _request_owner(x_internal_secret, x_user_id)
    if not owner:
        raise HTTPException(status_code=401, detail="Authenticated user identity required")
    return {"deleted": ConversationStore().delete(owner, conversation_id)}


def _thread_owner(secret: str | None, user_id: str | None) -> str:
    owner = _request_owner(secret, user_id)
    if not owner:
        raise HTTPException(status_code=401, detail="Authenticated user identity required")
    return owner


def _thread_id(conversation_id: str) -> str:
    from agent_tools.conversations import valid_id

    if not valid_id(conversation_id):
        raise HTTPException(status_code=422, detail="Invalid conversation identity.")
    return conversation_id


@router.get("/answer/threads", tags=["Code Intelligence"], summary="List saved chats",
         description="The calling user's saved chats, newest first; archived=true lists the archived ones.")
def list_chat_threads(
    archived: bool = False,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore

    return {"threads": ConversationStore().list_threads(_thread_owner(x_internal_secret, x_user_id), archived)}


@router.get("/answer/threads/{conversation_id}", tags=["Code Intelligence"], summary="Read a saved chat")
def get_chat_thread(
    conversation_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore

    thread = ConversationStore().get_thread(_thread_owner(x_internal_secret, x_user_id), _thread_id(conversation_id))
    if thread is None:
        raise HTTPException(status_code=404, detail="This chat was not found.")
    return thread


@router.put("/answer/threads/{conversation_id}", tags=["Code Intelligence"], summary="Save a chat",
         description="Creates or replaces the saved transcript of one chat of the calling user.")
def save_chat_thread(
    conversation_id: str,
    body: dict,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore

    saved = ConversationStore().save_thread(_thread_owner(x_internal_secret, x_user_id), _thread_id(conversation_id), body.get("messages"))
    if saved is None:
        raise HTTPException(status_code=422, detail="This chat could not be saved.")
    return saved


@router.post("/answer/threads/{conversation_id}/archive", tags=["Code Intelligence"], summary="Archive or restore a saved chat")
def archive_chat_thread(
    conversation_id: str,
    body: dict,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore

    archived = body.get("archived", True) is not False
    if not ConversationStore().set_archived(_thread_owner(x_internal_secret, x_user_id), _thread_id(conversation_id), archived):
        raise HTTPException(status_code=404, detail="This chat was not found.")
    return {"archived": archived}


@router.delete("/answer/threads/{conversation_id}", tags=["Code Intelligence"], summary="Remove a saved chat",
            description="Deletes a saved chat and the follow-up memory of it.")
def delete_chat_thread(
    conversation_id: str,
    x_internal_secret: Annotated[str | None, Header(alias="X-Internal-Secret")] = None,
    x_user_id: Annotated[str | None, Header(alias="X-User-Id")] = None,
):
    from agent_tools.conversations import ConversationStore

    if not ConversationStore().delete_thread(_thread_owner(x_internal_secret, x_user_id), _thread_id(conversation_id)):
        raise HTTPException(status_code=404, detail="This chat was not found.")
    return {"deleted": True}


@router.post(
    "/feedback",
    tags=["Code Intelligence"],
    summary="Submit Routing Feedback",
    description=(
        "Stores a user correction for a query so future identical queries are "
        "routed to the corrected route. The query is embedded and upserted into "
        "the route_feedback Qdrant collection."
    ),
)
def submit_feedback(body: dict):
    query = body.get("query", "")
    correct_route = body.get("route") or body.get("correct_route", "")
    result = store_feedback(query, correct_route)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Failed to submit feedback"))
    return result


_eval_cache: dict = {}


@router.post(
    "/evaluate",
    tags=["Code Intelligence"],
    summary="Evaluate a Response",
    description=(
        "Scores a single (query, answer, retrieved contexts) triple with "
        "reference-free RAGAS metrics: faithfulness, answer_relevancy, and "
        "context_precision. Returns per-metric score (0-1) and a human-readable "
        "tier. On evaluation failure (e.g. judge model timeout) returns success=false."
    ),
)
def evaluate_prompt(body: dict):
    query = body.get("query", "")
    answer = body.get("answer", "")
    contexts = body.get("contexts") or []
    if not query or not answer:
        raise HTTPException(status_code=400, detail="Missing query or answer")

    cache_key = json.dumps([query, answer, contexts], sort_keys=True, default=str)
    if cache_key in _eval_cache:
        return {"success": True, "metrics": _eval_cache[cache_key]}

    from rag.evaluation import evaluate_response

    try:
        metrics = evaluate_response(query, answer, contexts)
    except Exception as exc:
        get_exception_logger().error("Response evaluation failed: %s", exc)
        return {"success": False, "error": "Evaluation unavailable for this response"}

    _eval_cache[cache_key] = metrics
    return {"success": True, "metrics": metrics}
