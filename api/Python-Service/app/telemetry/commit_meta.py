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

# Author name, author email, committer name, committer date (ISO 8601), subject; unit-separated.
FORMAT = "%an%x1f%ae%x1f%cn%x1f%cI%x1f%s"
FIELDS = ("author", "author_email", "committer", "committed_at", "subject", "branch", "pushed_by")
MAX_FIELD = 200
MAX_HEADER = 4096
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def clean(meta: Any) -> dict[str, str] | None:
    """The known fields of ``meta`` as short single-line strings; None when nothing usable remains."""
    if not isinstance(meta, dict):
        return None
    result: dict[str, str] = {}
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
    return result or None


def parse_log(raw: bytes | str, branch: str | None = None) -> dict[str, str] | None:
    """Commit metadata from ``git log -1 --format=FORMAT`` output."""
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    parts = text.rstrip("\n").split("\x1f")
    if len(parts) != 5:
        return None
    return clean({**dict(zip(FIELDS[:5], parts)), "branch": branch})


def decode_header(value: str | None) -> dict[str, str] | None:
    """The ``X-Commit-Meta`` header: base64 of a JSON object. Bad input is ignored, never an error."""
    if not value or len(value) > MAX_HEADER:
        return None
    try:
        return clean(json.loads(base64.b64decode(value, validate=True)))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None


def merged(meta: dict[str, str] | None, **extra: str | None) -> dict[str, str] | None:
    return clean({**(meta or {}), **{key: value for key, value in extra.items() if value}})
