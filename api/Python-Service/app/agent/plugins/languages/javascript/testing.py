"""JavaScript ``test_conventions``: Jest, Vitest, Mocha, node:test and Playwright tests from Tree-sitter facts.

One ``TestRecord`` per test file. Tests are never run. References are route-like paths passed to HTTP calls
(``request(app).get('/x')``, ``fetch('/x')``, ``page.goto('/x')``) and the project files the test imports.
"""

from __future__ import annotations

import re

from agent.core.js_facts import JsFacts, JsModule
from agent.core.records import TestRecord
from agent.core.revision import RevisionContext
from projects.ui_source.parsing import call_arguments, call_name, string_value

_TEST_FILE = re.compile(r"(\.(test|spec|cy)\.[cm]?[jt]sx?$)|(/__tests__/)")
_ROUTE = re.compile(r"^/[A-Za-z0-9_{}:\-./]*$")
_HTTP = {"get", "post", "put", "patch", "delete", "head", "options", "goto", "fetch", "request", "visit"}
MAX_REFERENCES = 300


def is_test_file(path: str) -> bool:
    return bool(_TEST_FILE.search("/" + path))


def runner(module: JsModule) -> str:
    specifiers = {imported.specifier for imported in module.imports.values()}
    if "@playwright/test" in specifiers:
        return "playwright"
    if "vitest" in specifiers:
        return "vitest"
    if "node:test" in specifiers:
        return "node:test"
    if {"mocha", "chai"} & specifiers:
        return "mocha"
    return "jest"


def _url(value: str | None) -> str | None:
    if not value:
        return None
    value = re.sub(r"^https?://[^/]+", "", value).split("?", 1)[0]
    return value if len(value) > 1 and len(value) <= 200 and _ROUTE.match(value) else None


def provide_tests(context: RevisionContext, facts: JsFacts) -> list[TestRecord]:
    records = []
    for module in facts.files():
        if not is_test_file(module.path):
            continue
        names, references, tests = [], [], False
        for item in module.nodes():
            node, source = item.node, item.parsed.source
            if node.type != "call_expression":
                continue
            target, function = call_name(node, source)
            args = call_arguments(node)
            tests = tests or function in ("it", "test") or target in ("test", "it")
            if function in ("it", "test") and not target and args:
                title = string_value(args[0], source)
                if title:
                    names.append(title[:200])
            elif target in ("test", "it", "describe") and function in ("only", "skip", "each") and args:
                title = string_value(args[0], source)
                if title:
                    names.append(title[:200])
            elif function in _HTTP:
                for arg in args[:2]:
                    url = _url(string_value(arg, source))
                    if url:
                        references.append(url)
                        break
        imports = [imported.path for imported in module.imports.values() if imported.path]
        kept = tuple(dict.fromkeys([*references, *imports]))
        if names or references or tests:        # also a file whose test titles are all computed
            records.append(TestRecord(framework=runner(module), file=module.path, test_class=module.path,
                                      methods=tuple(names),
                                      references=kept[:MAX_REFERENCES], references_cut=len(kept) > MAX_REFERENCES))
    return records
