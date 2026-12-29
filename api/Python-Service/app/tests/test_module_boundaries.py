"""Imports between modules follow ``config/modules.yml`` (.archcore/modules/optional-modules.spec.md clause 19).

A module may import the core and the modules it ``requires``. It may also import the exact files it lists under
``uses``, but only inside a function, so it loads without the module that owns them. The core imports no module.
"""
from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path
import re
from typing import Callable, Iterable, Iterator

from tests.test_modules_registry import APP, CORE, app_files, load_modules, owner

# A handler resolved at run time may be named in a string: "code_quality.performance:on_runs_interrupted".
_ENTRY_POINT = re.compile(r"[a-z_]\w*(?:\.\w+)*:[A-Za-z_]\w*")


def outside_functions(tree: ast.AST) -> Iterator[ast.AST]:
    """The nodes that run when the file is imported. An entry-point string is only resolved later, so none counts."""
    for node in ast.iter_child_nodes(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Constant)):
            yield node
            yield from outside_functions(node)


def imported_names(nodes: Iterable[ast.AST], package: list[str], files: dict[str, Path]) -> Iterator[str]:
    """App files these nodes import: at the top, inside a function, or by an entry-point string."""
    for node in nodes:
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            source = ".".join([*base, *([node.module] if node.module else [])])
            # ``from package import name`` imports a file when the name is one, else the package itself.
            names = [f"{source}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and _ENTRY_POINT.fullmatch(node.value):
            names = [node.value.partition(":")[0]]
        for name in names:
            parts = name.removeprefix("app.").split(".")
            found = next((".".join(parts[:end]) for end in range(len(parts), 0, -1)
                          if ".".join(parts[:end]) in files), None)
            if found:
                yield found


def crossings(read: Callable[[ast.AST], Iterable[ast.AST]] = ast.walk) -> dict[str, list[str]]:
    """Importing file -> the files it imports from a module it does not require; ``read`` picks the nodes to look at."""
    modules, files = load_modules(), app_files()
    found: dict[str, list[str]] = {}
    for name, path in files.items():
        source = owner(name, modules)
        package = name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]
        allowed = {source, CORE, *modules[source]["requires"]}
        nodes = read(ast.parse(path.read_text(encoding="utf-8")))
        targets = sorted({target for target in imported_names(nodes, package, files)
                          if owner(target, modules) not in allowed})
        if targets:
            found[path.relative_to(APP).as_posix()] = targets
    return found


def _pairs(listed: dict[str, list[str]]) -> set[tuple[str, str]]:
    return {(source, target) for source, targets in listed.items() for target in targets}


def _links(found: dict[str, list[str]]) -> set[tuple[str, str]]:
    """(importing module, imported file) of these crossings."""
    modules, names = load_modules(), {path.relative_to(APP).as_posix(): name for name, path in app_files().items()}
    return {(owner(names[source], modules), target) for source, target in _pairs(found)}


def _uses() -> list[tuple[str, str]]:
    """(importing module, imported file) for every entry under ``uses``."""
    return [(name, target) for name, spec in load_modules().items()
            for targets in spec.get("uses", {}).values() for target in targets]


def test_imports_follow_requires_and_uses():
    assert sorted(_links(crossings()) - set(_uses())) == [], (
        "import across a module boundary: move the shared code to the core, or list the file under `uses` in "
        "config/modules.yml when this module works without the other one")


def test_uses_names_each_link_once_and_inside_a_function():
    assert sorted(set(_uses()) - _links(crossings())) == [], "nothing imports this file any more: remove it from `uses`"
    assert sorted(entry for entry, count in Counter(_uses()).items() if count > 1) == [], "listed twice"
    assert sorted(_pairs(crossings(outside_functions))) == [], (
        "a `uses` file is imported when this one loads: move the import into the function that needs it")


def test_inspection_imports_no_code_quality():
    """Change impact and the regression check read indexed revisions without the Assessment installed."""
    found = {source: targets for source, targets in crossings().items() if source.startswith("inspection/")}
    assert [pair for pair in sorted(_pairs(found)) if pair[1].startswith(("code_quality", "telemetry.runtime",
                                                                          "telemetry.analysis"))] == []


def test_indexing_calls_no_feature_module_when_a_revision_is_ready():
    """Modules register in index/revision_hooks.py, so the core indexes the same without them."""
    found = _pairs({source: targets for source, targets in crossings().items()
                    if source in ("index/indexing_service.py", "telemetry/source.py", "telemetry/http.py")})
    assert [pair for pair in sorted(found) if pair[1].startswith(("release", "api_contracts"))] == []


def test_indexing_service_and_lsp_import_no_module():
    assert {source: targets for source, targets in crossings().items()
            if source.startswith("lsp/") or source == "index/indexing_service.py"} == {}


def test_language_plugins_import_no_frontend_or_test_module():
    """Indexing parses JavaScript and grades assertions without the UI map or the test checks installed."""
    modules = load_modules()
    found = _pairs({source: targets for source, targets in crossings().items()
                    if source.startswith("agent/") or source == "projects/js_ts_index.py"})
    assert [pair for pair in sorted(found) if owner(pair[1], modules) in ("frontend", "test-checks")] == []


def test_core_uses_no_feature_helper():
    """The evidence, search and approval helpers the core calls live in the core."""
    modules, files = load_modules(), {path.relative_to(APP).as_posix(): name for name, path in app_files().items()}
    users = ("agent/", "agent_tools/", "infra/", "knowledge/", "pipelines/", "index/llamaindex_layer.py",
             "data_admin/ownership.py")
    assert [pair for pair in sorted(_pairs(crossings()))
            if pair[0].startswith(users) and owner(files[pair[0]], modules) == CORE] == []


def test_stored_spans_are_read_without_the_runtime_module():
    """Data management, benchmarks, replay and contract checks read ClickHouse through the core's client."""
    readers = ("data_admin/", "code_quality/live_performance.py", "code_quality/performance.py",
               "index/revision_removal.py", "regression/replay.py", "api_contracts/runtime_observations.py")
    modules = load_modules()
    found = _pairs({source: targets for source, targets in crossings().items() if source.startswith(readers)})
    assert [pair for pair in sorted(found) if owner(pair[1], modules) == "runtime"] == []
    assert "telemetry.runtime" not in crossings().get("telemetry/sentry/spans.py", [])


def test_telemetry_routes_import_no_module():
    """Revisions, uploads, Git sync and deployment reports are served without the Runtime, Chat or contract modules."""
    assert crossings().get("telemetry/http.py", []) == []


def test_core_imports_no_module():
    """The second half of clause 19: modules register with the core in main.py, never the other way round."""
    modules, files = load_modules(), {path.relative_to(APP).as_posix(): name for name, path in app_files().items()}
    assert {source: targets for source, targets in crossings().items() if owner(files[source], modules) == CORE} == {}


def test_the_check_reads_every_way_a_file_is_imported():
    files = dict.fromkeys(["shop", "shop.cart", "shop.tax", "shop.api", "bank", "bank.pay"], Path())
    source = '''
import bank.pay
from shop import cart
from .tax import rate
from app.bank import Account

def later():
    from shop.api import route

HANDLERS = {"order": "bank.pay:on_interrupted"}
NOT_A_FILE = "node:test"
'''
    tree = ast.parse(source)
    assert sorted(imported_names(ast.walk(tree), ["shop"], files)) == [
        "bank", "bank.pay", "bank.pay", "shop.api", "shop.cart", "shop.tax"]
    assert sorted(imported_names(outside_functions(tree), ["shop"], files)) == ["bank", "bank.pay", "shop.cart", "shop.tax"]


def test_an_import_in_a_class_or_a_guard_runs_when_the_file_loads():
    files = dict.fromkeys(["bank", "bank.pay", "bank.audit", "bank.late"], Path())
    source = '''
try:
    from bank import pay
except ImportError:
    pay = None

class Till:
    from bank.audit import log
    async def close(self):
        from bank.late import settle
'''
    assert sorted(imported_names(outside_functions(ast.parse(source)), [], files)) == ["bank.audit", "bank.pay"]


def test_model_replies_are_read_without_the_runtime_module():
    """Every feature that asks a model reads its reply and quotes source through the core."""
    assert [pair for pair in sorted(_pairs(crossings())) if pair[1] == "telemetry.analysis"] == []


def test_semgrep_runs_without_the_assessment_module():
    """The regression check and business rules scan and store rules through the core, not through Assessment."""
    assert [pair for pair in sorted(_pairs(crossings()))
            if pair[0] in ("regression/drafted_rules.py", "regression/static_rules_diff.py", "code_quality/business_rules.py",
                           "code_quality/rule_index.py", "code_quality/rule_code.py")
            and pair[1].startswith("code_quality.")] == []


def test_replay_reaches_targets_without_the_assessment_module():
    """Saved targets, their address checks and the internal route check live in the core."""
    found = _pairs(crossings())
    assert [pair for pair in sorted(found) if pair[0].startswith("regression/")
            and pair[1] in ("code_quality.http", "code_quality.performance")] == []
    assert ("handoff/http.py", "code_quality.http") not in found
    assert ("code_quality/live.py", "regression.replay") not in found


def test_frontend_checks_run_without_the_assessment_module():
    """The UI map and the regression check read front-end checks and uploaded tool reports from the core."""
    assert [pair for pair in sorted(_pairs(crossings()))
            if pair[0].startswith(("projects/frontend/", "regression/")) and "frontend_" in pair[1]] == []


def test_api_paths_are_matched_in_the_core():
    """Path matching, contract comparison and CODEOWNERS reading serve several modules, so the core holds them."""
    found = _pairs(crossings())
    assert ("projects/frontend/handlers.py", "testguard.crossapp") not in found
    assert ("handoff/context.py", "checkins.codeowners") not in found
    assert [pair for pair in sorted(found) if pair[0].startswith("regression/")
            and pair[1] in ("api_contracts.breaking", "telemetry.sentry.spans")] == []


def test_regression_imports_no_test_checks():
    """A regression check judges its own report; the test checks build on it."""
    assert [pair for pair in sorted(_pairs(crossings())) if pair[0].startswith("regression/")
            and pair[1] == "testguard.compare"] == []


def test_assessment_routes_import_no_business_rules():
    """Business rules and the Outline connection have their own router, under the same paths."""
    modules, files = load_modules(), {path.relative_to(APP).as_posix(): name for name, path in app_files().items()}
    assert [pair for pair in sorted(_pairs(crossings()))
            if pair[0] == "code_quality/http.py" and owner(pair[1], modules) == "business-rules"] == []
    assert owner(files["code_quality/business_rules_http.py"], modules) == "business-rules"
    assert owner(files["code_quality/outline.py"], modules) == "business-rules"


def test_runtime_imports_no_frontend_or_sentry():
    """Runtime shows its own spans; what a page's failed request did in the back end is the UI map's reading of them."""
    modules, files = load_modules(), {path.relative_to(APP).as_posix(): name for name, path in app_files().items()}
    assert [pair for pair in sorted(_pairs(crossings())) if owner(files[pair[0]], modules) == "runtime"
            and owner(pair[1], modules) in ("frontend", "check-ins")] == []


def test_routes_of_core_pages_belong_to_the_core():
    """The Knowledge base, the file list, Database schema and replay call these, whichever modules are on."""
    import main

    modules = load_modules()
    owners = {(method, route.path): owner(route.endpoint.__module__, modules) for route in main.app.routes
              for method in getattr(route, "methods", None) or ()}
    project, revision = "/code-quality/projects/{project_id}", "/code-quality/projects/{project_id}/revisions/{revision_id}"
    routes = [
        ("DELETE", revision), ("POST", f"{revision}/reindex"), ("POST", f"{revision}/cancel-index"),
        ("POST", f"{revision}/continue-index"),
        ("GET", f"{revision}/index-progress"),
        ("GET", f"{project}/performance/targets"), ("POST", f"{project}/performance/targets"),
        ("GET", f"{project}/performance/targets/{{target_id}}"), ("DELETE", f"{project}/performance/targets/{{target_id}}"),
        ("GET", f"{project}/external-analyzers"), ("PUT", f"{project}/external-analyzers"),
        ("POST", f"{project}/external-analyzers/worker/check"), ("POST", f"{project}/external-analyzers/worker/fingerprint"),
        ("POST", f"{project}/tool-reports"),
        ("GET", "/telemetry/runtime/projects"),
        ("POST", "/code-tools/read"), ("POST", "/code-tools/impact"),   # cited lines and change impact
    ]
    assert {route: owners.get(route) for route in routes} == dict.fromkeys(routes, CORE)


def test_main_defines_no_chat_route():
    """main.py is served whichever modules are on, so a chat route there could not be left out."""
    import main

    owners = {route.path: route.endpoint.__module__ for route in main.app.routes if hasattr(route, "endpoint")}
    chat = ["/classify", "/extract", "/answer", "/answer/stream", "/answer/conversations/{conversation_id}", "/answer/threads",
            "/answer/threads/{conversation_id}", "/answer/threads/{conversation_id}/archive", "/feedback", "/evaluate",
            "/retrieval-insights/{trace_id}"]
    assert {path: owners.get(path) for path in chat} == dict.fromkeys(chat, "rag.http")
