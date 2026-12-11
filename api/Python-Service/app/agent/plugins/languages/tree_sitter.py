"""Language plugins for languages read by the generic Tree-sitter producer (syntax tier).

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Go, Java, C#, Ruby and Rust are
chunked by @api/Python-Service/app/projects/ts_index.py, one plugin per language.
"""
from __future__ import annotations

from agent.plugins.languages.base import SourceLanguagePlugin
from producers.contract import ProducerLimits, ProducerSpec

TREE_SITTER_VERSION = "tree-sitter-index-1"


def tree_sitter_spec(language: str, extensions: tuple[str, ...]) -> ProducerSpec:
    return ProducerSpec(
        producer=f"tree-sitter-{language}", version=TREE_SITTER_VERSION, kind="tree-sitter", tier="syntax",
        language=language, schemas=("tree-sitter-chunk-1",), suffixes=extensions,
        limits=ProducerLimits(timeout_seconds=600, memory_bytes=None, output_bytes=512 * 1024 * 1024, max_files=400),
        entry=f"index.producer_entries:tree_sitter_{language}",
    )


# Kept here, not read from ``ts_index.LANGS``, so registering plugins never loads the grammar pack;
# a test checks the two agree.
EXTENSIONS: dict[str, tuple[str, ...]] = {
    "csharp": (".cs",), "go": (".go",), "java": (".java",), "ruby": (".rb",), "rust": (".rs",),
}


# Quality tools and test runners checks recognize in CI and build scripts (spec rule 38).
_TOOLS: dict[str, tuple[tuple[str, str], ...]] = {
    "ruby": (("quality_tool", "rubocop"), ("test_runner", "rspec")),
}


def _toolchain(language: str) -> list:
    from agent.core.records import ToolchainRecord

    return [ToolchainRecord(language, kind, name) for kind, name in _TOOLS.get(language, ())]


def tree_sitter_plugins() -> list[SourceLanguagePlugin]:
    """Plugins for the Tree-sitter languages without a plugin of their own (Go has one: languages/go)."""
    return [SourceLanguagePlugin(language, extensions, [tree_sitter_spec(language, extensions)], _toolchain(language))
            for language, extensions in sorted(EXTENSIONS.items()) if language != "go"]
