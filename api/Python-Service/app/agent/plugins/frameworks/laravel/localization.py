"""Laravel translation catalogues and Blade views (capabilities ``translations``, ``templates``).

Catalogues are ``lang/<locale>.json`` and ``lang/<locale>/<domain>.php`` (``resources/lang`` before
Laravel 9; Localization docs). PHP catalogues are read from PHP facts (the returned array),
never by parsing PHP here; nested keys are joined with dots, as ``__('domain.key')`` reads them.
Views are ``resources/views/**/*.blade.php``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from functools import lru_cache

from agent.core.facts import literal_items, literal_str
from agent.core.knowledge_data import KnowledgeView
from agent.core.records import TemplateRecord, TranslationRecord
from agent.core.revision import RevisionContext
from agent.plugins.frameworks.laravel.knowledge import lists

FRAMEWORK = "laravel"
_LOCALE = r"[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*"
MAX_MESSAGES = 5_000


@lru_cache(maxsize=8)
def _catalogue_patterns(roots: tuple[str, ...]) -> tuple[re.Pattern, re.Pattern]:
    """``(json, php)`` catalogue path patterns under the translation roots knowledge.yml lists."""
    under = "|".join(re.escape(root) for root in roots)
    return (re.compile(rf"^(?:{under})(?P<locale>{_LOCALE})\.json$"),
            re.compile(rf"^(?:{under})(?P<locale>{_LOCALE})/(?P<domain>[^/]+)\.php$"))


def _flatten_literal(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    items = literal_items(value)
    if items:
        rows: list[tuple[str, str]] = []
        for key, item in items:
            name = literal_str(key)
            if name is not None:
                rows.extend(_flatten_literal(item, f"{prefix}.{name}" if prefix else name))
        return rows
    text = literal_str(value)
    return [(prefix, text)] if prefix and text is not None else []


def _flatten_json(value: Any) -> list[tuple[str, str]]:
    return [(str(k), str(v)) for k, v in value.items() if isinstance(v, (str, int, float))] if isinstance(value, dict) else []


def provide_translations(context: RevisionContext, facts: Any | None,
                         knowledge: KnowledgeView | None = None) -> list[TranslationRecord]:
    roots = tuple((knowledge or lists(context)).values("translation_roots"))
    json_catalogue, php_catalogue = _catalogue_patterns(roots)
    records = []
    for path in sorted(context.files):
        if not path.startswith(roots):
            continue
        if match := json_catalogue.match(path):
            try:
                messages = _flatten_json(json.loads(context.read_text(path, 2_000_000) or "{}"))
            except ValueError:
                messages = []
            records.append(TranslationRecord(framework=FRAMEWORK, domain="json", locale=match["locale"].replace("-", "_"),
                                             file=path, messages=tuple(messages[:MAX_MESSAGES])))
        elif (match := php_catalogue.match(path)) and facts is not None:
            returned = (facts.file(path) or {}).get("returns")
            records.append(TranslationRecord(framework=FRAMEWORK, domain=match["domain"], locale=match["locale"].replace("-", "_"),
                                             file=path, messages=tuple(_flatten_literal(returned)[:MAX_MESSAGES])))
    return records


def provide_templates(context: RevisionContext) -> list[TemplateRecord]:
    return [TemplateRecord(framework=FRAMEWORK, engine="blade", file=path,
                           kind="email" if re.search(r"(^|/)(e?mails?)/", path) else "view")
            for path in sorted(context.files) if path.startswith("resources/views/") and path.endswith(".blade.php")]
