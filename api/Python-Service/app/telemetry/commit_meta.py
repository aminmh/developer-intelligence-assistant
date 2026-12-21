"""Who made a commit, on which branch, and when: kept with the revision so change events can say so.

Spec: @.archcore/frontend-assist/contract-change-notifications.spec.md (origin).

Commit metadata comes from Git (``git log -1 --format=FORMAT``), from the local index hook through the
``X-Commit-Meta`` upload header, and from a provider webhook (``pushed_by``). It is descriptive only:
nothing is authorized or trusted because of it, so it is validated for shape and size and nothing else.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any

# Author name, author email, committer name, committer date (ISO 8601), subject and the ``Co-authored-by`` trailers
# (record-separated; Git matches the key case-insensitively); unit-separated.
FORMAT = "%an%x1f%ae%x1f%cn%x1f%cI%x1f%s%x1f%(trailers:key=Co-authored-by,valueonly,separator=%x1e)"
FIELDS = ("author", "author_email", "committer", "committed_at", "subject", "branch", "pushed_by")
MAX_FIELD = 200
MAX_CO_AUTHORS = 10
MAX_HEADER = 4096
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def clean_co_authors(values: Any) -> list[str]:
    """At most 10 ``Name <email>`` trailers of at most 200 characters each (work-log spec clause 19)."""
    if not isinstance(values, list):
        return []
    cleaned: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        value = " ".join(value.split())
        if value and len(value) <= MAX_FIELD and value not in cleaned:
            cleaned.append(value)
    return cleaned[:MAX_CO_AUTHORS]


def clean(meta: Any) -> dict[str, Any] | None:
    """The known fields of ``meta`` as short single-line strings, plus ``co_authors``; None when nothing usable remains."""
    if not isinstance(meta, dict):
        return None
    result: dict[str, Any] = {}
    for field in FIELDS:
        value = meta.get(field)
        if not isinstance(value, str):
            continue
        value = " ".join(value.split())[:MAX_FIELD]
        if not value:
            continue
        if field == "committed_at" and not _ISO.fullmatch(value):
            continue
        if field == "author_email" and "@" not in value:
            continue
        result[field] = value
    co_authors = clean_co_authors(meta.get("co_authors"))
    if co_authors:
        result["co_authors"] = co_authors
    return result or None


def parse_log(raw: bytes | str, branch: str | None = None) -> dict[str, Any] | None:
    """Commit metadata from ``git log -1 --format=FORMAT`` output."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    parts = text.rstrip("\n").split("\x1f")
    if len(parts) not in (5, 6):  # five parts: output of the format before trailers were read
        return None
    trailers = [value for value in parts[5].split("\x1e") if value.strip()] if len(parts) == 6 else []
    return clean({**dict(zip(FIELDS[:5], parts)), "branch": branch, "co_authors": trailers})


def decode_header(value: str | None) -> dict[str, Any] | None:
    """The ``X-Commit-Meta`` header: base64 of a JSON object. Bad input is ignored, never an error."""
    if not value or len(value) > MAX_HEADER:
        return None
    try:
        return clean(json.loads(base64.b64decode(value, validate=True)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None


def merged(meta: dict[str, Any] | None, **extra: str | None) -> dict[str, Any] | None:
    return clean({**(meta or {}), **{key: value for key, value in extra.items() if value}})
