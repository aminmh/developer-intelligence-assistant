"""Producer contract: identity, registration and output validation.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 5-9. A language plugin registers
each producer with a :class:`ProducerSpec`. Before any output is used the service validates it with
:func:`validate_records`; one bad record discards the producer's whole output (rule 6).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from typing import Any, Iterable, Mapping

KINDS = ("native-process", "native-in-process", "tree-sitter")
TIERS = ("semantic", "syntax")
MAX_EXAMPLES = 100
MAX_REASON = 300

# Producer preference for one file (rule 18): semantic before syntax, then by kind.
_TIER_ORDER = {tier: index for index, tier in enumerate(TIERS)}
_KIND_ORDER = {kind: index for index, kind in enumerate(KINDS)}


@dataclass(frozen=True)
class ProducerLimits:
    timeout_seconds: float = 600
    memory_bytes: int | None = 4_000_000_000
    output_bytes: int = 256 * 1024 * 1024
    max_files: int | None = None


@dataclass(frozen=True)
class ProducerSpec:
    """What a language plugin declares for one producer (rule 5)."""

    producer: str
    version: str
    kind: str
    tier: str
    language: str
    schemas: tuple[str, ...]
    suffixes: tuple[str, ...]
    metric_profile: str | None = None
    metric_fields: tuple[str, ...] = ()
    limits: ProducerLimits = field(default_factory=ProducerLimits)
    chunks: bool = True                      # emits index chunks
    # "module:function" taking (workdir, *, strict=False) and returning the producer output
    # (@api/Python-Service/app/index/producer_entries.py); empty for producers run elsewhere.
    entry: str = ""

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown producer kind {self.kind!r}")
        if self.tier not in TIERS:
            raise ValueError(f"unknown producer tier {self.tier!r}")
        if not self.producer or not self.version or not self.language:
            raise ValueError("a producer needs a name, a version and a language")

    def identity(self, schema: str | None = None) -> dict[str, str]:
        """``{producer, version, kind, tier, language, schema}``."""
        return {"producer": self.producer, "version": self.version, "kind": self.kind, "tier": self.tier,
                "language": self.language, "schema": schema or (self.schemas[0] if self.schemas else "")}

    def preference(self) -> tuple[int, int]:
        """Lower sorts first: the producer kept when two read the same file (rule 18)."""
        return (_TIER_ORDER[self.tier], _KIND_ORDER[self.kind])

    def reads(self, path: str) -> bool:
        lower = path.lower()
        return any(lower.endswith(suffix) for suffix in self.suffixes)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Rejection:
    """A producer output that failed validation; the whole output is discarded (failure rule 2)."""

    producer: str
    reason: str

    def as_dict(self) -> dict[str, str]:
        return {"producer": self.producer, "reason": self.reason[:MAX_REASON]}


class ProducerUnavailable(RuntimeError):
    """The producer is not installed here (no runtime or package). Never fatal, even for Git
    snapshots: the next producer for the language keeps its files (failure rule 2)."""


class OutputRejected(ValueError):
    def __init__(self, rejection: Rejection) -> None:
        super().__init__(rejection.reason)
        self.rejection = rejection


def _path_of(record: Mapping[str, Any]) -> str | None:
    for key in ("file_path", "file", "path"):
        value = record.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _lines_of(record: Mapping[str, Any]) -> tuple[Any, Any]:
    start = record.get("start_line", record.get("line"))
    end = record.get("end_line", start)
    return start, end


def _normalize(path: str) -> str:
    return path[2:] if path.startswith("./") else path


def validate_records(spec: ProducerSpec, schema: str, records: Iterable[Mapping[str, Any]], *,
                     line_counts: Mapping[str, int], excluded: Iterable[str] = (),
                     max_bytes: int | None = None) -> list[Mapping[str, Any]]:
    """Check one producer output against the contract; return its records in canonical order.

    ``line_counts`` maps every inventoried, non-excluded path of the revision to its number of
    lines. Raises :class:`OutputRejected` on the first violation (rule 6).
    """

    def reject(reason: str) -> OutputRejected:
        return OutputRejected(Rejection(spec.producer, reason))

    if schema not in spec.schemas:
        raise reject(f"{spec.producer} returned schema {schema!r}; it declares {', '.join(spec.schemas)}.")
    rows = list(records)
    limit = max_bytes if max_bytes is not None else spec.limits.output_bytes
    size = len(json.dumps(rows, separators=(",", ":"), default=str).encode("utf-8"))
    if size > limit:
        raise reject(f"{spec.producer} output is {size} bytes, over its {limit} byte limit.")
    skip = {_normalize(path) for path in excluded}
    for index, record in enumerate(rows):
        if not isinstance(record, Mapping):
            raise reject(f"{spec.producer} record {index} is not an object.")
        path = _path_of(record)
        if path is None:
            raise reject(f"{spec.producer} record {index} names no file.")
        path = _normalize(path)
        if path in skip or path not in line_counts:
            raise reject(f"{spec.producer} record {index} names {path[:200]}, which is not an inventoried file.")
        start, end = _lines_of(record)
        if start is None:
            continue
        if not isinstance(start, int) or not isinstance(end, int) or isinstance(start, bool) \
                or isinstance(end, bool):
            raise reject(f"{spec.producer} record {index} has a non-integer line range.")
        if start < 1 or end < start or end > max(line_counts[path], 1):
            raise reject(f"{spec.producer} record {index} has lines {start}-{end} outside {path[:200]}.")
    return canonical(rows)


def canonical(records: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Order records by path, start line and symbol identity (rule 8)."""

    def key(record: Mapping[str, Any]) -> tuple[str, int, str]:
        start, _ = _lines_of(record)
        symbol = record.get("symbol_identity") or record.get("fq_symbol_name") or record.get("fqn") \
            or record.get("name") or ""
        return (_normalize(_path_of(record) or ""), start if isinstance(start, int) else 0, str(symbol))

    return sorted(records, key=key)


@dataclass
class Unparsed:
    """Files or constructs a producer could not handle: counts plus at most 100 examples (rule 9)."""

    counts: dict[str, int] = field(default_factory=dict)
    examples: list[dict[str, Any]] = field(default_factory=list)

    def add(self, kind: str, example: Mapping[str, Any] | None = None) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if example is not None and len(self.examples) < MAX_EXAMPLES:
            self.examples.append({"kind": kind, **dict(example)})

    def as_dict(self) -> dict[str, Any]:
        return {"counts": dict(sorted(self.counts.items())), "examples": list(self.examples)}


def preferred(specs: Iterable[ProducerSpec]) -> ProducerSpec | None:
    """The producer kept for one file among those that read it (rule 18)."""
    ordered = sorted(specs, key=lambda spec: (*spec.preference(), spec.producer))
    return ordered[0] if ordered else None
