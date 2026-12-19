"""Symfony ``probe_hints``: files that show valid request parameters and data.

Doctrine fixtures and Foundry factories show which records exist after loading fixtures, so route parameters
such as ``{id}`` can name real ids; form types and request DTOs hold validation rules for request bodies. Only
the Symfony file layout is used here; contents are read later as bounded excerpts.
"""

from __future__ import annotations

import re

from agent.core.records import ParamHintRecord
from agent.core.revision import RevisionContext

MAX_HINTS = 60
_KINDS = (("src/DataFixtures/", "seeder"), ("src/Factory/", "factory"), ("src/Form/", "validation"),
          ("src/Dto/", "validation"), ("src/DTO/", "validation"), ("tests/Fixtures/", "fixture"),
          ("fixtures/", "fixture"))


def provide_probe_hints(context: RevisionContext) -> list[ParamHintRecord]:
    hints: list[ParamHintRecord] = []
    for path in context.files:
        if not path.endswith((".php", ".yaml", ".yml")):
            continue
        kind = next((kind for prefix, kind in _KINDS if path.startswith(prefix)), None)
        if kind is None:
            continue
        name = re.sub(r"\.(php|ya?ml)$", "", path.rsplit("/", 1)[-1])
        hints.append(ParamHintRecord(framework="symfony", kind=kind, name=name, file=path))
    order = {"seeder": 0, "factory": 1, "validation": 2, "fixture": 3}
    hints.sort(key=lambda hint: (order.get(hint.kind, 9), hint.file))
    return hints[:MAX_HINTS]
