"""Make the embeddings a ready revision still lacks, in short runs of the index worker.

Contract: @.archcore/knowledge-base/staged-indexing.spec.md. A chunk without an embedding is searchable by keywords
and carries the text to embed (``PENDING_TEXT``), so what is left to do is read from the collection itself: a run
continues wherever the last one stopped, for whatever reason it stopped.
"""
from __future__ import annotations

import logging
import time
from typing import Any
from urllib.error import HTTPError, URLError

from qdrant_client.models import (
    DeletePayload, DeletePayloadOperation, FieldCondition, Filter, IsEmptyCondition, MatchValue, PayloadField,
    PointVectors, SetPayload, SetPayloadOperation, UpdateVectors, UpdateVectorsOperation,
)

from index import llamaindex_layer as layer
from index.embeddings import EmbeddingProviderError
from telemetry.snapshot import Snapshot

logger = logging.getLogger(__name__)

# One run holds the index worker this long, so that cleanup, removals and checks get their turn between runs.
RUN_SECONDS = 30
# Chunks per request. A CPU embeds about three a second and a hosted model hundreds, so the size follows the time a
# request takes: an index job that arrives waits for one request only.
_FIRST_BATCH, _MAX_BATCH = 8, 96
_SHORT_SECONDS, _LONG_SECONDS = 3, 8

_WITHOUT_EMBEDDING = Filter(must_not=[IsEmptyCondition(is_empty=PayloadField(key=layer.PENDING_TEXT))])
_PENDING = Filter(must=[IsEmptyCondition(is_empty=PayloadField(key=layer.REFUSED_TEXT))],
                  must_not=_WITHOUT_EMBEDDING.must_not)
# Answers that blame the text, such as one too long for the model. Every other error is about the model or its server.
_REFUSALS = {400, 413, 422}


class EmbeddingModelChanged(RuntimeError):
    """The revision already holds embeddings of another model; two models' embeddings cannot be compared."""


class _ModelSwitched(Exception):
    """The model was changed in Settings while it was asked: nobody can tell which one made the answer."""


def make_embeddings(registry: Any, project_id: str, source_ref: str, *, seconds: float = RUN_SECONDS) -> None:
    """Embed chunks of one revision until none is left, the time is up, an index job waits, or it is stopped."""
    from telemetry.registry import EMBEDDINGS, NO_EMBEDDING_MODEL, REFUSED_BY_MODEL

    stage = (project_id, source_ref, EMBEDDINGS)
    if layer.embeddings_off():
        made = registry.stage_state(*stage)["done"]
        registry.end_stage(*stage, "partial" if made else "skipped", error=NO_EMBEDDING_MODEL)
        return
    progressed = False
    try:
        snapshot = Snapshot.from_row(project_id, registry.get(project_id, source_ref))
        graph = layer.CodePropertyGraph()
        qdrant, collection = graph._get_qdrant(), snapshot.collection
        profile = layer.embed_profile_key()
        _require_same_model(qdrant, collection, profile)
        total = qdrant.count(collection_name=collection, exact=True).count
        done = total - qdrant.count(collection_name=collection, count_filter=_WITHOUT_EMBEDDING, exact=True).count
        left = qdrant.count(collection_name=collection, count_filter=_PENDING, exact=True).count
        sources = graph._reuse_sources(snapshot)
        size, offset, spent = _FIRST_BATCH, None, 0.0
        deadline = time.monotonic() + seconds
        while True:
            next_step = registry.advance_stage(*stage, done=done, total=total, seconds=spent)
            if next_step == "stop":
                return
            if left <= 0:
                if done >= total:
                    registry.end_stage(*stage, "complete")
                else:
                    registry.end_stage(*stage, "partial", error=REFUSED_BY_MODEL)
                return
            if next_step == "pause" or time.monotonic() >= deadline:
                registry.end_stage(*stage, "pending")
                return
            started = time.monotonic()
            points, offset = qdrant.scroll(collection_name=collection, scroll_filter=_PENDING, limit=size, offset=offset,
                                           with_payload=["embed_hash", layer.PENDING_TEXT], with_vectors=False)
            if not points:
                raise RuntimeError("The revision's index changed while its embeddings were made")
            called_model, stored = _embed(graph, qdrant, collection, points, sources, profile)
            done += stored
            left -= len(points)
            progressed = True
            spent = time.monotonic() - started
            if called_model:
                size = (min(size * 2, _MAX_BATCH) if spent < _SHORT_SECONDS
                        else max(size // 2, 1) if spent > _LONG_SECONDS else size)
    except _ModelSwitched:
        registry.end_stage(*stage, "pending")   # the next run asks for the model of then
    except Exception as exc:  # noqa: BLE001 — what was made stays; the stage is tried again after a pause
        logger.warning("Embeddings stopped for project=%s: %s: %s", project_id, type(exc).__name__, str(exc)[:300])
        registry.end_stage(*stage, "failed", error=_reason(exc)[:300], progressed=progressed)


def _reason(exc: Exception) -> str:
    """What the Knowledge Base shows for a failed run."""
    if isinstance(exc, URLError) and not isinstance(exc, HTTPError):
        return f"the embedding model could not be reached: {getattr(exc.reason, 'strerror', None) or exc.reason}"
    return str(exc).strip() or type(exc).__name__


def _require_same_model(qdrant: Any, collection: str, profile: str) -> None:
    others, _ = qdrant.scroll(
        collection_name=collection, limit=1, with_payload=False, with_vectors=False,
        scroll_filter=Filter(must_not=[FieldCondition(key="embed_profile", match=MatchValue(value=profile)),
                                       IsEmptyCondition(is_empty=PayloadField(key="embed_profile"))]))
    if others:
        raise EmbeddingModelChanged("The embedding model changed since this revision was indexed. Re-index it to use "
                                    "the new model.")


def _embed(graph: Any, qdrant: Any, collection: str, points: list, sources: list[str], profile: str) -> tuple[bool, int]:
    """Store an embedding for each point, copied from another revision if one has it, and set aside the points whose
    text the model refuses. Returns whether the model was called and how many points have an embedding now."""
    texts = {point.id: point.payload[layer.PENDING_TEXT] for point in points}
    hashes = {point.id: point.payload["embed_hash"] for point in points}
    # A newer revision is embedded first, so an older one finds most of its embeddings there.
    vectors = graph._reusable_vectors(qdrant, sources, profile, set(hashes.values()), collection)
    to_embed = {hashes[point_id]: text for point_id, text in texts.items() if hashes[point_id] not in vectors}
    refused: dict[str, str] = {}
    if to_embed:
        made, refused = _ask_model(to_embed)
        # Each request reads the current settings, so a change while it ran may have reached another model.
        if layer.embed_profile_key() != profile:
            raise _ModelSwitched
        vectors.update(made)
    for reason in set(refused.values()):
        ids = [point_id for point_id in texts if refused.get(hashes[point_id]) == reason]
        logger.warning("The embedding model refused %d chunks of %s: %s", len(ids), collection, reason)
        qdrant.set_payload(collection_name=collection, payload={layer.REFUSED_TEXT: reason}, points=ids, wait=True)
    ids = [point_id for point_id in texts if hashes[point_id] in vectors]
    if not ids:
        return True, 0
    if layer.vector_layout(qdrant, collection).embedding is None:
        layer.add_embedding_vector(qdrant, collection, len(vectors[hashes[ids[0]]]))
    # Applied in this order: a point loses its text only after it has its embedding.
    qdrant.batch_update_points(collection_name=collection, wait=True, update_operations=[
        UpdateVectorsOperation(update_vectors=UpdateVectors(points=[
            PointVectors(id=point_id, vector={layer.EMBEDDING_VECTOR: vectors[hashes[point_id]]}) for point_id in ids])),
        SetPayloadOperation(set_payload=SetPayload(payload={"embed_profile": profile}, points=ids)),
        DeletePayloadOperation(delete_payload=DeletePayload(keys=[layer.PENDING_TEXT], points=ids)),
    ])
    return bool(to_embed), len(ids)


def _ask_model(texts: dict[str, str]) -> tuple[dict[str, list[float]], dict[str, str]]:
    """Embeddings by key, and by key why the model refused a text. One refused text makes it refuse the whole request,
    so the texts are then sent one by one."""
    try:
        return _request(texts), {}
    except EmbeddingProviderError as exc:
        if exc.code not in _REFUSALS:
            raise
        refusal = exc
    made: dict[str, list[float]] = {}
    refused: dict[str, str] = {}
    for key, text in texts.items() if len(texts) > 1 else ():
        try:
            made.update(_request({key: text}))
        except EmbeddingProviderError as exc:
            if exc.code not in _REFUSALS:
                raise
            refused[key] = f"HTTP {exc.code}"
    if not made:
        # Perhaps the model refuses everything, such as after a wrong name in Settings. Then no text is to blame.
        _request({"": "test"})
        refused = refused or {key: f"HTTP {refusal.code}" for key in texts}
    return made, refused


def _request(texts: dict[str, str]) -> dict[str, list[float]]:
    made = layer.embed_texts(list(texts.values()), input_type="search_document")
    if len(made) != len(texts):
        raise RuntimeError("The embedding model returned an incomplete batch")
    return dict(zip(texts, made))
