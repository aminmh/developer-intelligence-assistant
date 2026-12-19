"""Next.js ``route_analysis``: API routes from the file system and Tree-sitter facts.

App Router route handlers (``app/**/route.ts`` exporting ``GET``, ``POST``…) and Pages Router API routes
(``pages/api/**``, one default export answering any method), with or without ``src/``. Route groups ``(name)``
add no segment; ``[id]`` becomes ``{id}`` and ``[...slug]``/``[[...slug]]`` become ``{slug}``. Page files are
front-end pages and come from ``page_routes`` instead.
"""

from __future__ import annotations

import re

from agent.core.js_facts import JsFacts
from agent.core.records import RouteRecord
from agent.core.revision import RevisionContext

FRAMEWORK = "nextjs"
_HTTP = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
_APP_ROUTE = re.compile(r"^(?:src/)?app/(?:(.*)/)?route\.(?:js|jsx|ts|tsx|mjs)$")
_PAGES_API = re.compile(r"^(?:src/)?pages/(api(?:/.*)?)\.(?:js|jsx|ts|tsx|mjs)$")


def segments(rest: str) -> str:
    parts = []
    for segment in rest.split("/"):
        if not segment or segment == "index" or (segment.startswith("(") and segment.endswith(")")) or segment.startswith("@"):
            continue
        segment = re.sub(r"^\[\[?\.\.\.(\w+)\]?\]$", r"{\1}", segment)
        parts.append(re.sub(r"^\[(\w+)\]$", r"{\1}", segment))
    return "/" + "/".join(parts)


def provide_routes(context: RevisionContext, facts: JsFacts) -> list[RouteRecord]:
    records = []
    for module in facts.files():
        app_route = _APP_ROUTE.match(module.path)
        pages_api = _PAGES_API.match(module.path)
        if app_route:
            path = segments(app_route.group(1) or "")
            methods = [name for name in _HTTP if name in module.exports]
            for method in methods:
                line = module.exports[method].line
                records.append(RouteRecord(framework=FRAMEWORK, methods=(method,), path=path,
                                           handler=f"{module.path}::{method}", file=module.path, line=line))
        elif pages_api and "default" in module.exports:
            records.append(RouteRecord(framework=FRAMEWORK, methods=("ANY",), path=segments(pages_api.group(1)),
                                       handler=f"{module.path}::default", file=module.path,
                                       line=module.exports["default"].line))
    return records
