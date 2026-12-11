"""Python language plugin: the ``ast`` producer (syntax tier).

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Python's own ``ast`` module reads
Python source in process (``native-in-process``); it sees one file at a time, so it is a syntax-tier
producer. SCIP edges, when a worker provides them, add cross-file resolution.
"""
from __future__ import annotations

from agent.plugins.languages.base import SourceLanguagePlugin
from producers.contract import ProducerLimits, ProducerSpec

PYTHON_AST_PRODUCER = "python-ast"
PYTHON_AST_VERSION = "python-ast-1"
PYTHON_EXTENSIONS = (".py", ".pyw")


def python_ast_spec() -> ProducerSpec:
    return ProducerSpec(
        producer=PYTHON_AST_PRODUCER, version=PYTHON_AST_VERSION, kind="native-in-process", tier="syntax",
        language="python", schemas=("python-chunk-1",), suffixes=PYTHON_EXTENSIONS,
        limits=ProducerLimits(timeout_seconds=600, memory_bytes=None, output_bytes=512 * 1024 * 1024, max_files=400),
        entry="index.producer_entries:python_ast",
    )


class PythonLanguagePlugin(SourceLanguagePlugin):
    def __init__(self) -> None:
        super().__init__("python", PYTHON_EXTENSIONS, [python_ast_spec()])
