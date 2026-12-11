"""Entry points of the chunk producers language plugins register.

Each producer's ``ProducerSpec.entry`` names one of these functions
(@.archcore/code-quality/language-fact-producers.spec.md, rule 5). Each takes the extracted
revision root and returns ``{"chunks", "symbol_index", "files", "error", "coverage",
"unsupported_constructs", "malformed_files"}``; only ``chunks`` is required. They never parse
source themselves: they call the language's own parser (PHP CLI, Python ``ast``) or Tree-sitter.
"""
from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger("download_jobs")


def php_cli(workdir: str, *, strict: bool = False) -> dict[str, Any]:
    """PHP CLI chunks (``code-metrics-1``) and the project-wide symbol export.

    ``strict`` (Git snapshots) rejects partial parses: the CLI's exit code 2 raises.
    """
    from infra.php_cli import PhpCli, PhpCliError

    cli = PhpCli()
    if strict:
        result = cli.run("code-parse", ["--path", workdir, "--output", "json"], timeout=600)
        if result.returncode != 0:
            raise PhpCliError("Source parsing failed or was incomplete", result)
        chunks = json.loads(result.stdout)
        coverage = "complete"
    else:
        chunks = cli.code_parse(workdir)
        coverage = "complete"
    try:
        index = cli.inspect_index(workdir)
    except Exception as exc:  # noqa: BLE001 — the symbol graph is best-effort outside strict mode
        if strict:
            raise
        logger.warning("Symbol export failed: %s", exc)
        index = {"definitions": [], "references": []}
        coverage = "partial"
    return {"chunks": chunks if isinstance(chunks, list) else [], "symbol_index": index, "error": None,
            "coverage": coverage, "unsupported_constructs": [], "malformed_files": []}


def python_ast(workdir: str, *, strict: bool = False) -> dict[str, Any]:
    from projects.lang_index import produce_chunks

    return produce_chunks(workdir, "python")


def js_ts_index(workdir: str, *, strict: bool = False) -> dict[str, Any]:
    from projects.js_ts_index import produce_chunks

    return produce_chunks(workdir, "typescript")


def _tree_sitter(language: str):
    def entry(workdir: str, *, strict: bool = False) -> dict[str, Any]:
        from projects import ts_index

        return ts_index.produce_chunks(workdir, language)

    entry.__name__ = f"tree_sitter_{language}"
    return entry


tree_sitter_go = _tree_sitter("go")
tree_sitter_java = _tree_sitter("java")
tree_sitter_csharp = _tree_sitter("csharp")
tree_sitter_ruby = _tree_sitter("ruby")
tree_sitter_rust = _tree_sitter("rust")
