"""TypeScript and JavaScript language plugin.

Spec: @.archcore/code-quality/language-fact-producers.spec.md. Until the ``ts-facts`` Node producer
(TypeScript compiler API, semantic tier) lands, JS, TS, Vue script blocks and Angular templates are
read by the Tree-sitter adapter in @api/Python-Service/app/projects/js_ts_index.py (syntax tier).
One run covers every language below; the indexer runs a producer once even when it registers for
several languages.
"""
from __future__ import annotations

from agent.plugins.languages.base import SourceLanguagePlugin
from producers.contract import ProducerLimits, ProducerSpec

JS_TS_PRODUCER = "js-ts-index"
JS_TS_VERSION = "js-ts-index-1"
JS_TS_EXTENSIONS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".component.html")
_LANGUAGES = ("javascript", "typescript", "vue", "html")


def js_ts_specs() -> list[ProducerSpec]:
    return [ProducerSpec(
        producer=JS_TS_PRODUCER, version=JS_TS_VERSION, kind="tree-sitter", tier="syntax", language=language,
        schemas=("js-ts-chunk-1",), suffixes=JS_TS_EXTENSIONS,
        limits=ProducerLimits(timeout_seconds=600, memory_bytes=None, output_bytes=512 * 1024 * 1024, max_files=4000),
        entry="index.producer_entries:js_ts_index",
    ) for language in _LANGUAGES]


class TypeScriptLanguagePlugin(SourceLanguagePlugin):
    def __init__(self) -> None:
        super().__init__("typescript", (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue"), js_ts_specs())
