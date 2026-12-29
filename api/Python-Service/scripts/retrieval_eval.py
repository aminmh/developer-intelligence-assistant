"""How often code search finds the expected code: by keywords, by embeddings, and by both combined.

Run it where the API runs, on a revision that is indexed with embeddings:

    python scripts/retrieval_eval.py --collection snapshot_<key> [--questions questions.jsonl] [--json out.json]

Two sets of questions:

* ``comments``: doc comments of the revision, each expected to find the method or function below it. The comments
  are taken out of the searched text first, so a comment never finds itself.
* ``--questions``: hand-written ones, one JSON object per line: ``{"question": "...", "files": ["src/A.php"],
  "kind": "paraphrase"}``. A question counts as found when a result lies in one of its files. ``kind`` is optional
  and groups the figures. With ``--names`` the configured external model guesses names of the code for each of
  these questions, as chat does, and the searches look for them as chat's do. A line can also bring its own ``names``.
  Doc comments are never sent to it: they are source text.

With ``EMBEDDING_PROVIDER=builtIn`` every chunk is embedded again with the built-in model, which takes seconds, so it can
be measured on a revision that was indexed with another model. ``BUILT_IN_MODEL_DIR`` names the folder of a model2vec
model to use in its place.

The searched copy is a new collection ``retrieval_eval_<id>``, deleted at the end; the revision is only read.
Questions and changed chunks go to the configured embedding model. The searches are the product's own
(@.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

SEARCHES = ("keywords", "embeddings", "combined")
TOP = (1, 5, 10)
MIN_COMMENT_WORDS = 5
_TEXT_FIELDS = ("docblock", "docstring", "summary")
_BATCH = 64


def comment_questions(payloads: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Doc comments that describe one symbol only, as questions with the point that answers them."""
    containers: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for payload in payloads.values():
        if payload.get("node_type") in ("class", "trait", "interface", "enum"):
            containers[payload.get("file_path"), payload.get("class_fqn")].append(payload)
    found = []
    for point_id, payload in payloads.items():
        if payload.get("node_type") not in ("method", "function"):
            continue
        comment = payload.get("docblock") or next(
            (above for container in containers[payload.get("file_path"), payload.get("class_fqn")]
             if (above := _comment_above(container, payload))), "")
        text = _comment_text(comment)
        if len(text.split()) >= MIN_COMMENT_WORDS:
            found.append({"question": text, "point": point_id, "comment": comment, "set": "comments"})
    uses = Counter(item["question"] for item in found)  # "Get the validation constraints" describes many methods
    return [item for item in found if uses[item["question"]] == 1]


def _comment_above(container: dict[str, Any], symbol: dict[str, Any]) -> str:
    """The doc comment directly above a symbol, read from the code of the class around it."""
    lines = str(container.get("code") or "").split("\n")
    end = int(symbol.get("start_line") or 0) - int(container.get("start_line") or 0) - 1
    while 0 <= end < len(lines) and lines[end].strip().startswith(("#[", "@", "//")):
        end -= 1
    if not 0 <= end < len(lines) or not lines[end].strip().endswith("*/"):
        return ""
    start = end
    while start > 0 and "/*" not in lines[start]:
        start -= 1
    return "\n".join(lines[start:end + 1])


def _comment_text(comment: str) -> str:
    """The description of a doc comment, without its markers and tags."""
    words: list[str] = []
    for line in comment.split("\n"):
        line = line.strip().strip("/*").strip()
        if line.startswith("@"):
            break
        words += line.split()
    return " ".join(words)


def without_comments(payload: dict[str, Any], comments: list[str]) -> dict[str, Any]:
    """The chunk with the given comments removed; the same object when it holds none of them."""
    changed = {}
    code = original = str(payload.get("code") or "")
    for comment in comments:
        code = code.replace(comment, "")
    if code != original:
        changed["code"] = code
    # These fields hold the comment, or the first sentence of it, without its markers.
    for field in _TEXT_FIELDS:
        text = _comment_text(str(payload.get(field) or ""))
        if text and any(text in described or described in text for described in map(_comment_text, comments)):
            changed[field] = ""
    return {**payload, **changed} if changed else payload


def read_questions(path: Path) -> list[dict[str, Any]]:
    questions = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row.get("question"), str) or not row.get("files"):
            raise SystemExit(f"{path}:{number}: a question needs `question` and `files`")
        questions.append({**row, "set": f"written: {row['kind']}" if row.get("kind") else "written"})
    return questions


def rank_of(question: dict[str, Any], rows: list[dict[str, Any]]) -> int | None:
    """Position of the first result that answers the question, from 1; None when no result does."""
    for rank, row in enumerate(rows, start=1):
        path = str(row["payload"].get("file_path") or row["payload"].get("file") or "")
        if (row["point_id"] == question.get("point")
                or any(path == file or path.endswith("/" + file) for file in question.get("files", []))):
            return rank
    return None


def rates(ranks: list[int | None]) -> dict[str, float]:
    return {f"top{limit}": round(100 * sum(rank is not None and rank <= limit for rank in ranks) / len(ranks), 1)
            for limit in TOP}


def _points(client: Any, collection: str, **options: Any) -> Iterator[Any]:
    offset = None
    while True:
        records, offset = client.scroll(collection, limit=256, offset=offset, with_payload=True, **options)
        yield from records
        if offset is None:
            return


def evaluate(client: Any, collection: str, written: list[dict[str, Any]], sample: int, seed: int) -> dict[str, Any]:
    from qdrant_client.models import PointStruct, SparseVector

    from index import llamaindex_layer as layer
    from index.embeddings import embed_texts, embeddings_built_in
    from index.keywords import keyword_vector, query_vector

    payloads = {str(point.id): point.payload for point in _points(client, collection)}
    comments = comment_questions(payloads)
    comments = random.Random(seed).sample(comments, min(sample, len(comments)))
    hidden: dict[str, list[str]] = defaultdict(list)
    for item in comments:
        hidden[payloads[item["point"]].get("file_path")].append(item["comment"])
    chunks = len(payloads)
    del payloads
    questions = comments + written
    if not questions:
        raise SystemExit("No questions: the revision has no usable doc comments, and --questions was not given")

    copy = f"retrieval_eval_{uuid.uuid4().hex[:12]}"
    graph = layer.CodePropertyGraph()
    embedded, embedding_seconds = 0, 0.0
    batch: list[tuple[Any, dict[str, Any], list[float] | None]] = []

    def store() -> None:
        nonlocal embedded, embedding_seconds
        texts = [layer.build_embeddable_text(payload) for _, payload, embedding in batch if embedding is None]
        started = time.perf_counter()
        made = iter(embed_texts(texts, input_type="search_document") if texts else [])
        embedding_seconds += time.perf_counter() - started
        embedded += len(texts)
        points = []
        for point_id, payload, embedding in batch:
            ids, weights = keyword_vector(payload)
            points.append(PointStruct(id=point_id, payload=payload, vector={
                layer.EMBEDDING_VECTOR: next(made) if embedding is None else embedding,
                layer.KEYWORD_VECTOR: SparseVector(indices=ids, values=weights)}))
        if not client.collection_exists(copy):
            graph._create_chunk_collection(client, copy, len(points[0].vector[layer.EMBEDDING_VECTOR]))
        client.upsert(copy, points=points, wait=True)
        batch.clear()

    try:
        embed_all = embeddings_built_in()
        for point in _points(client, collection, with_vectors=not embed_all):
            embedding = None if embed_all else layer.stored_embedding(point.vector)
            if embedding is None and not embed_all:
                raise SystemExit("The revision has chunks without an embedding; wait until its index is complete")
            payload = without_comments(point.payload, hidden.get(point.payload.get("file_path"), []))
            # The stored embedding of a changed chunk was made from text with the comment.
            batch.append((point.id, payload, embedding if payload is point.payload else None))
            if len(batch) == _BATCH:
                store()
        if batch:
            store()

        layouts = {copy: layer.vector_layout(client, copy)}
        seconds: dict[str, list[float]] = defaultdict(list)
        for item in questions:
            started = time.perf_counter()
            text = layer.query_to_embed(item["question"], item.get("names", ""))
            vector = embed_texts([text], input_type="search_query")[0]
            seconds["question embedding"].append(time.perf_counter() - started)
            words = query_vector(f"{item['question']} {item.get('names', '')}")
            item["ranks"] = {}
            for name, use_vector, use_words in (("keywords", None, words), ("embeddings", vector, ([], [])),
                                                ("combined", vector, words)):
                if use_vector is None and not use_words[0]:
                    item["ranks"][name] = None
                    continue
                started = time.perf_counter()
                hits, failed = graph._text_search(client, layouts, use_vector, use_words, max(TOP))
                seconds[name].append(time.perf_counter() - started)
                if failed:
                    raise SystemExit(f"The {name} search failed")
                item["ranks"][name] = rank_of(item, hits[copy])
    finally:
        client.delete_collection(copy)

    sets = sorted({item["set"] for item in questions})
    if len([name for name in sets if name.startswith("written")]) > 1:
        sets.append("written")
    return {
        "collection": collection, "chunks": chunks, "chunks_embedded_again": embedded,
        "embedding_seconds": round(embedding_seconds, 1),
        "results": {name: {"questions": len(rows), **{search: rates([row["ranks"][search] for row in rows])
                                                      for search in SEARCHES}}
                    for name in sets
                    if (rows := [item for item in questions
                                 if item["set"] == name or name == "written" and item["set"].startswith("written")])},
        "milliseconds_p95": {name: round(1000 * sorted(values)[int(0.95 * (len(values) - 1))], 1)
                             for name, values in seconds.items()},
        "questions": [{key: value for key, value in item.items() if key != "comment"} for item in questions],
    }


def report(result: dict[str, Any]) -> str:
    lines = [f"{result['chunks']} chunks, {result['chunks_embedded_again']} embedded here in "
             f"{result['embedding_seconds']:g} seconds"]
    for name, row in result["results"].items():
        lines.append(f"\n{name} ({row['questions']} questions)")
        lines += [f"  {search:<11}" + "".join(f"  top{limit} {row[search][f'top{limit}']:5.1f}%" for limit in TOP)
                  for search in SEARCHES]
    lines.append("\n95% answered within: " + ", ".join(
        f"{name} {value:g} ms" for name, value in result["milliseconds_p95"].items()))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--qdrant", help="Qdrant address; the API's own by default")
    parser.add_argument("--questions", type=Path)
    parser.add_argument("--names", action="store_true", help="ask the external model for names of the code")
    parser.add_argument("--comments", type=int, default=100, help="how many doc comments to use (default 100)")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    from qdrant_client import QdrantClient

    from infra.settings import settings

    client = QdrantClient(url=args.qdrant or settings.qdrant_url, api_key=settings.qdrant_api_key or None, timeout=60)
    written = read_questions(args.questions) if args.questions else []
    if args.names:
        from index.code_names import code_names

        for item in written:
            item.setdefault("names", code_names(item["question"]))
        print(f"names for {sum(bool(item['names']) for item in written)} of {len(written)} questions")
    result = evaluate(client, args.collection, written, args.comments, args.seed)
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(report(result))


if __name__ == "__main__":
    main()
