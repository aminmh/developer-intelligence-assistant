"""Code-side helpers for business rules: link suggestions and source hashes of reviewed links."""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from code_quality.rule_index import RuleIndex
from inspection.revisions import Revision, RevisionUnavailable, symbol_hashes

MAX_SUGGESTIONS_PER_RULE = 8
MAX_SUGGESTION_RULES = 50
# Below this cosine similarity a hit is usually unrelated (a rule with no implementation on Pizza
# peaked at 0.50 while real implementations scored above 0.6).
MIN_SUGGESTION_SCORE = 0.55
# The built-in model's similarities are lower. Of 15 rules about other trades one reached 0.40, and 11 of 20 rules of
# the project got a right suggestion (bge-m3 at 0.55: none and 8).
_BUILT_IN_MIN_SUGGESTION_SCORE = 0.40
_TEST_PATH = re.compile(r"(^|/)(tests?|spec)/|Test\.php$|Spec\.php$", re.I)
logger = logging.getLogger(__name__)


def refresh_code_hashes(project_id: str, revision: Revision, index: RuleIndex | None = None) -> int:
    """Record the latest source hash of every reviewed link so code drift is visible."""
    index = index or RuleIndex()
    symbols = [symbol for symbol in index.reviewed_symbols(project_id) if symbol in revision.definitions]
    if not symbols:
        return 0
    return index.record_code_hashes(project_id, revision.revision_id,
                                    symbol_hashes(revision.archive_loader(), revision.definitions, symbols))


def _require_embeddings(revision_id: str) -> None:
    """Raise while chunks of the revision still lack an embedding: the code they hold would look unrelated to every
    rule. Chunks whose text the embedding model refused never get one, so they do not count."""
    from telemetry.registry import EMBEDDINGS, REFUSED_BY_MODEL, default_registry

    stage = next((stage for stage in default_registry().index_stages(revision_id).get(revision_id, [])
                  if stage["stage"] == EMBEDDINGS), None)
    if stage is None or stage["state"] == "complete" or stage["error"] == REFUSED_BY_MODEL:
        return
    what_next = {"pending": "Try again when they are finished.", "running": "Try again when they are finished.",
                 "failed": f"DIA tries to make them again ({stage['error']})."}.get(
                     stage["state"], "Continue the revision or add its embeddings in the Knowledge Base.")
    raise RevisionUnavailable("Suggestions compare the meaning of rules and code, and only "
                              f"{stage['done']:,} of {stage['total']:,} code chunks of this revision have an embedding. "
                              + what_next)


def suggest_links(project_id: str, revision: Revision, doc_ids: list[str] | None = None, *,
                  index: RuleIndex | None = None, retrieve: Callable[..., dict] | None = None) -> dict[str, Any]:
    """Search the revision's code index with each rule and store hits that map to a canonical symbol."""
    from index.embeddings import embeddings_built_in, embeddings_off
    from telemetry.snapshot import Snapshot

    if embeddings_off():
        raise RevisionUnavailable("Suggestions compare the meaning of rules and code, which needs an embedding model. "
                                  "Choose an embedding provider in Settings, or link the code by hand.")
    _require_embeddings(revision.revision_id)
    index = index or RuleIndex()
    documents = index.documents(project_id, include_text=True)
    if doc_ids is not None:
        wanted = set(doc_ids)
        documents = [item for item in documents if item["doc_id"] in wanted]
    documents = documents[:MAX_SUGGESTION_RULES]
    snapshot = revision.snapshot
    collection = Snapshot(project_id, snapshot["commit_sha"], snapshot.get("source_archive_sha256")).collection
    if retrieve is None:
        from index.llamaindex_layer import CodePropertyGraph
        retrieve = CodePropertyGraph().hybrid_retrieve
    texts = [f"{document['title']} {document['text']}"[:800] for document in documents]
    limit, names = MIN_SUGGESTION_SCORE, [""] * len(texts)
    if embeddings_built_in():
        from index.code_names import names_for_each
        limit = _BUILT_IN_MIN_SUGGESTION_SCORE
        if index.allow_remote(project_id):
            names = names_for_each(project_id, texts)
    added, rules = 0, 0
    for document, text, guessed in zip(documents, texts, names):
        result = retrieve(query=text, collection_name=collection,
                          limit=MAX_SUGGESTIONS_PER_RULE * 3, graph_legs=["calls"], join_sibling=False,
                          apply_rerank=False, **({"code_names": lambda guessed=guessed: guessed} if guessed else {}))
        if result.get("failure_code"):
            logger.warning("business_rule_link_search_failed project=%s failure_code=%s detail=%s",
                           project_id, result.get("failure_code"), str(result.get("failure_detail") or "")[:200])
            from inspection.revisions import SEARCH_FAILURE_REASONS
            raise RevisionUnavailable(SEARCH_FAILURE_REASONS.get(result.get("failure_code"),
                                      "Code search is unavailable for this revision.") + " Retry in a moment.")
        items = []
        for hit in result.get("results") or []:
            payload = hit.get("payload") or {}
            symbol_id = payload.get("symbol_id")
            if not isinstance(symbol_id, str) or not symbol_id or payload.get("project_id") != project_id:
                continue
            definition = revision.definitions.get(symbol_id, {})
            file = definition.get("file") or payload.get("file_path") or ""
            # Not ``score``: that only orders one response and says nothing about how alike two texts are.
            similarity = hit.get("similarity")
            # Tests show a rule is checked (the Tested badge), not where it is implemented.
            if _TEST_PATH.search(file) or symbol_id.startswith("closure@tests/"):
                continue
            if similarity is None or similarity < limit:
                continue
            if len(items) >= MAX_SUGGESTIONS_PER_RULE:
                break
            items.append({"symbol_id": symbol_id, "score": similarity,
                          "file": definition.get("file") or payload.get("file_path"),
                          "line": definition.get("line") or payload.get("start_line"),
                          "revision_id": revision.revision_id})
        if items:
            rules += 1
            added += index.add_suggestions(project_id, document["doc_id"], items)
    return {"rules_searched": len(documents), "rules_with_matches": rules, "suggestions_written": added}
