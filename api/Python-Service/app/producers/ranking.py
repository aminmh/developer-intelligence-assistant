"""Edge preference by origin (@.archcore/code-quality/language-fact-producers.spec.md, rule 21).

Symbol lookup and flow tracing prefer ``scip``, then ``lsp``, then semantic producers, then syntax
producers, then runtime edges. Edges keep the origin names their extractors always wrote
(``php-parser`` is the PHP CLI's symbol export); this table maps each to its producer's tier.
"""
from __future__ import annotations

from typing import Any

SCIP, LSP, SEMANTIC, SYNTAX, RUNTIME = range(5)

_FIXED = {"scip": SCIP, "lsp": LSP, "runtime": RUNTIME}
# Producers that resolve names across files (semantic tier), by origin or producer name.
_SEMANTIC = frozenset({"php-parser", "php-cli", "ts-facts"})


def origin_rank(origin: Any) -> int:
    """Lower is more precise. Unknown origins rank with syntax producers."""
    name = str(origin or "").strip()
    if name in _FIXED:
        return _FIXED[name]
    return SEMANTIC if name in _SEMANTIC else SYNTAX
