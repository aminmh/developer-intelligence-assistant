"""Test directories a Composer project declares, shared by the PHP framework plugins' ``code_roles``.

Read as data from ``composer.json`` (``autoload-dev``) and PHPUnit configuration (``<testsuites>``).
PHPUnit's ``<source>`` and ``<coverage>`` blocks list production code and are never read here.
Decision: @.archcore/regression/regression-verdicts-cover-production-code-only.adr.md.
"""

from __future__ import annotations

import json
import re

from agent.core.records import CodeRoleRecord
from agent.core.revision import RevisionContext

PHPUNIT_FILES = ("phpunit.xml", "phpunit.xml.dist", "phpunit.dist.xml")
_TESTSUITES = re.compile(r"<testsuites\b.*?</testsuites>", re.DOTALL | re.IGNORECASE)
_ENTRY = re.compile(r"<(directory|file)\b[^>]*>\s*([^<]+?)\s*</\1>", re.IGNORECASE)


def directory_pattern(raw: str) -> str:
    """``./tests`` → ``tests/``; empty when the value points outside the project or at its root."""
    value = raw.strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    value = value.strip("/")
    if not value or value == "." or value.startswith("../") or "%" in value or "$" in value:
        return ""
    return value + "/"


def _line_of(text: str, needle: str) -> int | None:
    index = text.find(needle)
    return text.count("\n", 0, index) + 1 if index >= 0 else None


def _autoload_dev(context: RevisionContext, framework: str) -> list[CodeRoleRecord]:
    text = context.read_text("composer.json")
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    section = data.get("autoload-dev") if isinstance(data, dict) else None
    if not isinstance(section, dict):
        return []
    paths: list[str] = []
    for key in ("psr-4", "psr-0"):
        mapping = section.get(key)
        if isinstance(mapping, dict):
            for value in mapping.values():
                paths.extend(value if isinstance(value, list) else [value])
    classmap = section.get("classmap")
    if isinstance(classmap, list):
        paths.extend(classmap)
    records = []
    for raw in paths:
        if not isinstance(raw, str):
            continue
        pattern = directory_pattern(raw) if not raw.endswith(".php") else raw.lstrip("./")
        if pattern:
            records.append(CodeRoleRecord(framework=framework, role="test", pattern=pattern, source="composer.json",
                                          line=_line_of(text, json.dumps(raw)[1:-1])))
    return records


def _phpunit(context: RevisionContext, framework: str) -> list[CodeRoleRecord]:
    records = []
    for name in PHPUNIT_FILES:
        text = context.read_text(name)
        if not text:
            continue
        for block in _TESTSUITES.finditer(text):
            for match in _ENTRY.finditer(block.group(0)):
                kind, raw = match.group(1).lower(), match.group(2)
                pattern = directory_pattern(raw) if kind == "directory" else raw.strip().lstrip("./")
                if pattern:
                    records.append(CodeRoleRecord(framework=framework, role="test", pattern=pattern, source=name,
                                                  line=text.count("\n", 0, block.start() + match.start()) + 1))
        break  # PHPUnit reads the first configuration file it finds, in this order
    return records


def composer_test_roles(context: RevisionContext, framework: str) -> list[CodeRoleRecord]:
    """``test`` records from ``autoload-dev`` and PHPUnit test suites, one per distinct pattern."""
    seen: set[str] = set()
    out = []
    for record in [*_autoload_dev(context, framework), *_phpunit(context, framework)]:
        if record.pattern not in seen:
            seen.add(record.pattern)
            out.append(record)
    return out
