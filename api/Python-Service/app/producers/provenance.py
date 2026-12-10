"""Per-language, per-category producer provenance for assessment reports.

Spec rules 39-41 of @.archcore/code-quality/language-fact-producers.spec.md. A report lists every
producer that fed a category for a language, with name, version, kind, tier and where it ran, and
every design rule reported unavailable for a missing metric field. The comparison view treats a
category as non-equivalent when its producer set or tiers differ for any language; where a producer
ran (``ran_on``) is shown but never compared and never enters a score hash.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from producers.contract import ProducerSpec

# Origins written on chunks and edges before producers were named after their producer.
ALIASES = {"php-parser": "php-cli", "code-parse": "php-cli"}

# Symbol-graph sources that are not language producers: SCIP indexers and language servers resolve
# names across files (semantic); runtime edges come from telemetry.
GRAPH_SOURCES: dict[str, dict[str, str]] = {
    "scip": {"kind": "symbol-graph", "tier": "semantic"},
    "lsp": {"kind": "symbol-graph", "tier": "semantic"},
    "runtime": {"kind": "runtime", "tier": "runtime"},
}


def registered_specs(registry: Any | None = None) -> dict[str, ProducerSpec]:
    """Every producer the language plugins register, by producer name."""
    if registry is None:
        from agent.core.registry import PluginRegistry
        from agent.plugins import register_builtins

        registry = register_builtins(PluginRegistry())
    specs: dict[str, ProducerSpec] = {}
    for plugin in registry.languages.values():
        for spec in getattr(plugin, "producers", lambda: [])() or []:
            specs[spec.producer] = spec
    return specs


def canonical_name(origin: str | None) -> str:
    name = str(origin or "").strip()
    return ALIASES.get(name, name)


class Provenance:
    """Collects ``coverage.producers`` and ``coverage.unavailable_rules`` for one report."""

    def __init__(self, specs: Mapping[str, ProducerSpec]) -> None:
        self._specs = dict(specs)
        self._rows: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._unavailable: dict[tuple[str, str, str], dict[str, str]] = {}

    def add(self, category: str, origin: str | None, language: str | None = None, *,
            ran_on: str = "api", version: str | None = None) -> None:
        """Record that ``origin`` fed ``category`` for ``language``; unknown origins are ignored."""
        name = canonical_name(origin)
        if not name:
            return
        spec = self._specs.get(name)
        if spec is not None:
            row = {key: value for key, value in spec.identity().items() if key != "schema"}
            row["language"] = language or spec.language
        elif name in GRAPH_SOURCES:
            row = {"producer": name, "version": version or "unknown", **GRAPH_SOURCES[name],
                   "language": language or "unknown"}
        else:
            return
        row["category"] = category
        row["ran_on"] = ran_on
        self._rows[(row["language"], category, name)] = row

    def add_chunks(self, category: str, chunks: Iterable[Mapping[str, Any]]) -> None:
        """Record the producers of chunks that fed ``category`` (``producer`` or legacy ``origin``)."""
        seen: set[tuple[str, str]] = set()
        for chunk in chunks:
            language = str(chunk.get("language") or "").strip()
            origin = chunk.get("producer") or chunk.get("origin")
            if not origin and language:
                origin = _LEGACY_ORIGIN_BY_LANGUAGE.get(language)
            if origin and language and (language, str(origin)) not in seen:
                seen.add((language, str(origin)))
                self.add(category, str(origin), language)

    def unavailable_rule(self, language: str, rule: str, missing_field: str) -> None:
        self._unavailable[(language, rule, missing_field)] = {
            "language": language, "rule": rule, "missing_field": missing_field}

    def producers(self) -> list[dict[str, Any]]:
        return [self._rows[key] for key in sorted(self._rows)]

    def unavailable_rules(self) -> list[dict[str, str]]:
        return [self._unavailable[key] for key in sorted(self._unavailable)]

    def syntax_only(self, category: str, language: str) -> bool:
        """True when the category's evidence for ``language`` comes only from syntax-tier producers (rule 40)."""
        tiers = {row["tier"] for row in self._rows.values()
                 if row["category"] == category and row["language"] == language}
        return bool(tiers) and tiers == {"syntax"}


# Chunks indexed before the producer was stamped on payloads carry only ``language``.
_LEGACY_ORIGIN_BY_LANGUAGE = {"php": "php-cli", "python": "python-ast"}


def comparison_key(rows: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    """``{category: ["language:producer@version/tier", ...]}``: what the comparison view compares.

    ``ran_on`` is left out on purpose (spec rule 15).
    """
    out: dict[str, set[str]] = {}
    for row in rows:
        out.setdefault(str(row.get("category")), set()).add(
            f"{row.get('language')}:{row.get('producer')}@{row.get('version')}/{row.get('tier')}")
    return {category: sorted(values) for category, values in sorted(out.items())}
