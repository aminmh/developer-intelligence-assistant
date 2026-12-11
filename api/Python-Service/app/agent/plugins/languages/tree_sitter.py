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


def tree_sitter_plugins() -> list[SourceLanguagePlugin]:
    return [SourceLanguagePlugin(language, extensions, [tree_sitter_spec(language, extensions)])
            for language, extensions in sorted(EXTENSIONS.items())]
