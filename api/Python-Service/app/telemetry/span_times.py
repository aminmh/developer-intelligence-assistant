"""Where the time of one request went, from the spans it recorded."""
from __future__ import annotations

from datetime import datetime, timezone


def _timestamp_epoch_ms(value) -> float | None:
    if isinstance(value, datetime):
        timestamp = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return timestamp.timestamp() * 1000
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.timestamp() * 1000


def span_time_breakdown(root: dict | None, children: list[dict], total_ms: float, bucket_of) -> dict[str, float]:
    """Time inside one request spent in each child-span bucket, counting overlapping time once.

    ``bucket_of`` maps a child span to a bucket name or ``None`` to ignore it. When spans of different
    buckets overlap, the time goes to the first bucket in name order. Without a root start time,
    child durations are summed (capped at the request duration).
    """
    buckets: dict[str, list[tuple[float, float]]] = {}
    root_start = _timestamp_epoch_ms((root or {}).get("timestamp"))
    for row in children:
        bucket = bucket_of(row)
        if bucket is None:
            continue
        duration_ms = max(0.0, float(row.get("duration_ms") or 0.0))
        if duration_ms <= 0 or total_ms <= 0:
            continue
        start = _timestamp_epoch_ms(row.get("timestamp"))
        if root_start is None or start is None:
            buckets.setdefault(bucket, []).append((0.0, min(total_ms, duration_ms)))
            continue
        offset = start - root_start
        begin = max(0.0, offset)
        end = min(total_ms, offset + duration_ms)
        if end > begin:
            buckets.setdefault(bucket, []).append((begin, end))

    spent = {name: 0.0 for name in buckets}
    if root_start is None:
        for name, intervals in buckets.items():
            spent[name] = min(total_ms, sum(end - start for start, end in intervals))
        return spent
    boundaries = sorted({point for intervals in buckets.values() for interval in intervals for point in interval})
    for start, end in zip(boundaries, boundaries[1:]):
        if end <= start:
            continue
        covering = next((name for name in sorted(buckets) if any(left <= start and right >= end for left, right in buckets[name])), None)
        if covering is not None:
            spent[covering] += end - start
    return spent
