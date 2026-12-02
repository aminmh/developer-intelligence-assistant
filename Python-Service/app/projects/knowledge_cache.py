"""Framework-knowledge cache keyed by project revision.

Analysis runs once per revision (during the orchestration job) and is reused
across every later question pinned to that revision — no re-extraction per
prompt. Keys are revision collections (``snapshot_<key>``), never an archive
file name, so two projects that upload ``Archive.zip`` never share a profile
(.archcore/knowledge-base/project-scoped-graph-identity.spec.md clauses 16–17).
Thread-safe LRU, bounded size.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Any

_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_LOCK = threading.Lock()
_MAX_ENTRIES = 64
_GENERATION_SUFFIX = re.compile(r"_cohere_[0-9a-f]{32}$")


def revision_key(collection: str | None) -> str | None:
    """``snapshot_<key>`` behind a revision's vector, knowledge or symbol collection; else None."""
    if not isinstance(collection, str):
        return None
    name = _GENERATION_SUFFIX.sub("", collection.strip())
    for prefix in ("knowledge_", "sym_"):
        if name.startswith(prefix + "snapshot_"):
            name = name[len(prefix):]
    if name.startswith("snapshot_") and len(name) > len("snapshot_"):
        return name
    return None


def put(collection: str | None, profile: dict[str, Any]) -> None:
    key = revision_key(collection)
    if not key or not profile:
        return
    with _LOCK:
        _CACHE[key] = profile
        _CACHE.move_to_end(key)
        while len(_CACHE) > _MAX_ENTRIES:
            _CACHE.popitem(last=False)


def get(collection: str | None) -> dict[str, Any] | None:
    key = revision_key(collection)
    if not key:
        return None
    with _LOCK:
        profile = _CACHE.get(key)
        if profile is not None:
            _CACHE.move_to_end(key)
        return profile


def get_for_collection(collection: str | None) -> dict[str, Any] | None:
    """Look up by a pinned revision collection (``snapshot_<key>`` or a sibling of it)."""
    return get(collection)


def clear() -> None:
    with _LOCK:
        _CACHE.clear()


def size() -> int:
    with _LOCK:
        return len(_CACHE)
