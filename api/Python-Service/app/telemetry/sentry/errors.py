"""Summaries of Sentry issues: what may be stored, nothing else
(.archcore/runtime-telemetry/sentry-runtime-evidence.spec.md clauses 7–9;
.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md).

The issue title, culprit, frame variables and context lines, request data, breadcrumbs,
user context and tags other than environment are never read into a summary.
"""
from __future__ import annotations

import re
from typing import Any

MAX_FRAMES = 5
MAX_MESSAGE_CHARS = 500

_PLACEHOLDERS = (
    (re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>]+", re.I), "<url>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"), "<email>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`"), "<str>"),
    (re.compile(r"\b0x[0-9a-f]+\b|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", re.I), "<hex>"),
    (re.compile(r"(?<![\w<])-?\d+(?:\.\d+)?(?![\w>])"), "<num>"),
)


def normalize_message(value: Any) -> str:
    """Replace values that identify a request or a person with placeholders (clause 8)."""
    text = " ".join(str(value or "").split())
    for pattern, placeholder in _PLACEHOLDERS:
        text = pattern.sub(placeholder, text)
    return text[:MAX_MESSAGE_CHARS]


def _exception(event: dict[str, Any]) -> dict[str, Any] | None:
    for entry in event.get("entries") or []:
        if isinstance(entry, dict) and entry.get("type") == "exception":
            values = [v for v in ((entry.get("data") or {}).get("values") or []) if isinstance(v, dict)]
            return values[-1] if values else None  # the outermost exception that was thrown
    return None


def _frame(frame: dict[str, Any]) -> dict[str, Any]:
    line = frame.get("lineNo")
    return {"path": str(frame.get("filename") or "")[:512],
            "module": str(frame.get("module") or "")[:512] or None,
            "function": str(frame.get("function") or "")[:512] or None,
            "line": line if isinstance(line, int) and line > 0 else None}


def in_app_frames(exception: dict[str, Any] | None) -> list[dict[str, Any]]:
    """At most 5 in-app frames, innermost first (clause 9). Sentry lists frames outermost first."""
    frames = ((exception or {}).get("stacktrace") or {}).get("frames") or []
    kept = [_frame(f) for f in reversed(frames) if isinstance(f, dict) and f.get("inApp")]
    return kept[:MAX_FRAMES]


def _int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _seconds(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def duration_ms(event: dict[str, Any]) -> int | None:
    """The longest offending span of a performance issue's event (a slow query), in whole milliseconds.

    Sentry names the offending spans in the event's occurrence evidence and lists every span in the ``spans``
    entry; an error event, or one without both, has no duration.
    """
    occurrence = event.get("occurrence") if isinstance(event.get("occurrence"), dict) else {}
    evidence = occurrence.get("evidenceData") or occurrence.get("evidence_data") or {}
    offenders = evidence.get("offenderSpanIds") or evidence.get("offender_span_ids") if isinstance(evidence, dict) else None
    if not isinstance(offenders, list) or not offenders:
        return None
    wanted = {str(span_id) for span_id in offenders}
    longest: float | None = None
    for entry in event.get("entries") or []:
        if not isinstance(entry, dict) or entry.get("type") != "spans" or not isinstance(entry.get("data"), list):
            continue
        for span in entry["data"]:
            if not isinstance(span, dict) or str(span.get("span_id") or span.get("spanId")) not in wanted:
                continue
            start = _seconds(span.get("start_timestamp", span.get("startTimestamp")))
            end = _seconds(span.get("timestamp"))
            if start is not None and end is not None and end >= start:
                longest = max(longest or 0.0, end - start)
    return round(longest * 1000) if longest is not None else None


def transaction_name(event: dict[str, Any]) -> str | None:
    """The request (transaction) an event belongs to, e.g. ``GET /api/orders`` or a controller action.

    Sentry names it in the occurrence evidence of a performance issue, in the ``transaction`` tag, or on the event.
    The query string is dropped; it is a route name, never request data.
    """
    occurrence = event.get("occurrence") if isinstance(event.get("occurrence"), dict) else {}
    evidence = occurrence.get("evidenceData") or occurrence.get("evidence_data") or {}
    tags = {t.get("key"): t.get("value") for t in event.get("tags") or [] if isinstance(t, dict)}
    candidates = [evidence.get("transactionName") if isinstance(evidence, dict) else None,
                  evidence.get("transaction_name") if isinstance(evidence, dict) else None,
                  tags.get("transaction"), event.get("transaction")]
    name = next((c for c in candidates if isinstance(c, str) and c.strip()), None)
    return " ".join(name.split("?")[0].split())[:200] or None if name else None


def summarize(issue: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """One stored issue summary from a Sentry issue and its latest event (clause 7)."""
    exception = _exception(event)
    release = event.get("release") if isinstance(event.get("release"), dict) else {}
    last_commit = release.get("lastCommit") if isinstance(release.get("lastCommit"), dict) else {}
    tags = {t.get("key"): t.get("value") for t in event.get("tags") or [] if isinstance(t, dict)}
    metadata = issue.get("metadata") if isinstance(issue.get("metadata"), dict) else {}
    exception_type = str((exception or {}).get("type") or metadata.get("type") or "Error")[:255]
    message = (exception or {}).get("value") if exception else metadata.get("value")
    return {
        "issue_id": str(issue.get("id") or ""),
        "exception_type": exception_type,
        "normalized_message": normalize_message(message),
        "frames": in_app_frames(exception),
        "count": _int(issue.get("count")),
        "first_seen": str(issue.get("firstSeen") or "") or None,
        "last_seen": str(issue.get("lastSeen") or "") or None,
        "permalink": str(issue.get("permalink") or "")[:1024] or None,
        "release": str(release.get("version") or "")[:200] or None,
        "release_commit": str(last_commit.get("id") or "")[:64] or None,
        "environment": str(tags.get("environment") or "")[:64] or None,
        # Sentry's word for the issue's state, e.g. "regressed" (check-in rules, sentry storage ADR).
        "substatus": str(issue.get("substatus") or "")[:32] or None,
        # Sentry's issue type, e.g. "performance_slow_db_query", and the longest offending span of a slow query.
        "issue_type": str(issue.get("issueType") or "")[:64] or None,
        "duration_ms": duration_ms(event),
        "transaction": transaction_name(event),
    }
