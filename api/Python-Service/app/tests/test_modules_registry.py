"""The module manifest, ``config/modules.yml``, and what ``DIA_MODULES`` makes of it.

Every Python file belongs to exactly one module. ``test_module_boundaries.py`` checks the imports between those modules.
"""
from __future__ import annotations

import ast
import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys

from fastapi import FastAPI
import pytest
import yaml

from modules import registry, startup

APP = Path(__file__).resolve().parents[1]
MANIFEST = APP / "config" / "modules.yml"
CORE = "core"


def load_modules() -> dict[str, dict]:
    return yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))["modules"]


def app_files() -> dict[str, Path]:
    """Dotted name -> file for the app's packages. ``main.py`` wires every module together, so it belongs to none."""
    files = {}
    for path in sorted(APP.rglob("*.py")):
        parts = path.relative_to(APP).with_suffix("").parts
        if len(parts) == 1 or parts[0] == "tests" or not (APP / parts[0] / "__init__.py").exists():
            continue
        files[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return files


def owner(name: str, modules: dict[str, dict]) -> str | None:
    """The module that owns a dotted name: the longest listed package or file that contains it."""
    listed = {entry: module for module, spec in modules.items() for entry in spec["packages"]}
    parts = name.split(".")
    return next((listed[prefix] for end in range(len(parts), 0, -1)
                 if (prefix := ".".join(parts[:end])) in listed), None)


def test_every_package_has_one_module():
    modules, files = load_modules(), app_files()
    entries = [entry for spec in modules.values() for entry in spec["packages"]]

    assert [entry for entry, count in Counter(entries).items() if count > 1] == [], "listed under two modules"
    assert [entry for entry in entries if entry not in files] == [], "listed, but no such package or file"
    assert [name for name in files if owner(name, modules) is None] == [], "add it to config/modules.yml"


def test_requires_name_known_modules_without_a_cycle():
    modules = load_modules()
    assert modules[CORE]["requires"] == [], "the core requires no module"
    for name, spec in modules.items():
        assert spec["audience"] in {"developer", "team", "both"}, name
        assert set(spec["requires"]) <= set(modules) - {CORE, name}, name

    done: set[str] = set()
    while ready := [name for name, spec in modules.items() if name not in done and set(spec["requires"]) <= done]:
        done.update(ready)
    assert sorted(set(modules) - done) == [], "these modules require each other in a cycle"


def test_uses_names_files_of_other_optional_modules():
    """A module it requires, or the core, needs no entry; an entry is one exact file, listed under its own module."""
    modules, files = load_modules(), app_files()
    assert "uses" not in modules[CORE], "the core reads no module"
    for name, spec in modules.items():
        uses = spec.get("uses", {})
        assert set(uses) <= set(modules) - {CORE, name, *spec["requires"]}, name
        for other, targets in uses.items():
            assert targets, f"{name} lists {other} without a file"
            assert [target for target in targets if target not in files or owner(target, modules) != other] == [], (
                f"{name} lists a file that is not in {other}")


def test_resolve_and_refuse(monkeypatch):
    modules = load_modules()
    everything = tuple(modules)
    monkeypatch.delenv("DIA_MODULES", raising=False)
    assert registry.enabled() == everything
    for selection in ("", " , ", "all", "developer, team, runtime"):
        assert registry.resolve(selection, modules) == everything, selection

    monkeypatch.setenv("DIA_MODULES", "chat")
    assert registry.enabled() == ("core", "chat"), "reading business rules does not switch them on"
    assert registry.is_enabled("chat") and not registry.is_enabled("business-rules")
    assert registry.resolve("core", modules) == ("core",)
    assert registry.resolve("release-gate", modules) == ("core", "regression", "release-gate"), "with what it requires"
    assert registry.resolve("developer", modules) == (
        "core", "chat", "frontend", "schema", "data-checks", "check-ins", "handoff", "regression", "test-checks",
        "business-rules")
    assert registry.resolve("team", modules) == (
        "core", "check-ins", "handoff", "regression", "release-gate", "code-quality", "business-rules")
    assert "runtime" in registry.resolve("team, runtime", modules)

    with pytest.raises(registry.ModuleSelectionError, match="no module or bundle: chatt, devloper"):
        registry.resolve("chatt,frontend,devloper", modules)

    def requiring(**requires):
        return {"core": modules["core"], **{name: {"audience": "both", "requires": list(names)} for name, names in requires.items()}}
    with pytest.raises(registry.ModuleSelectionError, match="cycle: b -> c -> b"):
        registry.resolve("", requiring(a="b", b="c", c="b"))
    with pytest.raises(registry.ModuleSelectionError, match="a requires z"):
        registry.resolve("a", requiring(a="z"))


@pytest.fixture
def unregistered(monkeypatch):
    """The core as if no module had started; returns what modules can register, by name."""
    from agent_tools import builtins
    from index import revision_hooks, revision_removal
    from inspection import impact_service
    from runs import store as runs_store
    from telemetry import http as telemetry_http, retention

    places = {"tools": (builtins, "_module_tools"), "ready": (revision_hooks, "_ready"), "deployed": (revision_hooks, "_deployed"),
              "deployments_changed": (revision_hooks, "_deployments_changed"), "removers": (revision_removal, "_removers"),
              "keepers": (retention, "_keepers"), "recovery": (runs_store, "_HANDLERS")}
    for target, name in places.values():
        monkeypatch.setattr(target, name, {})
    monkeypatch.setattr(impact_service, "_symbol_errors", None)
    monkeypatch.setattr(telemetry_http, "_revision_activity", None)
    monkeypatch.setattr(registry, "_failed_to_load", set())
    return lambda: {name: sorted(getattr(target, attribute)) for name, (target, attribute) in places.items()} | {
        "impact": impact_service._symbol_errors is not None, "activity": telemetry_http._revision_activity is not None}


KEPT_WHEN_OFF = {"removers": ["assessment"], "keepers": ["assessment", "handoff", "release-gate"],
                 "recovery": ["performance", "regression_check", "regression_replay"]}


def _route_owners(app: FastAPI, modules: dict) -> set[str]:
    return {owner(route.endpoint.__module__, modules) for route in app.routes
            if hasattr(route, "endpoint") and not route.endpoint.__module__.startswith("fastapi.")}


def _labels(host: startup.ModuleHost) -> set[str]:
    return {item[0] for item in host._startup} | {item.label for item in host._timed}


def test_only_enabled_modules_start(monkeypatch, unregistered):
    modules = load_modules()
    monkeypatch.setenv("DIA_MODULES", "release-gate")
    host = startup.start_modules(app := FastAPI())
    assert _route_owners(app, modules) == {"release-gate", "regression"} and _labels(host) == set()
    assert unregistered() == {"tools": ["regression"], "ready": ["release-gate"], "deployed": ["release-gate"],
                              "deployments_changed": [], "impact": False, "activity": False, **KEPT_WHEN_OFF}


def test_every_module_starts_when_none_is_selected(monkeypatch, unregistered):
    modules = load_modules()
    monkeypatch.delenv("DIA_MODULES", raising=False)
    host = startup.start_modules(app := FastAPI())
    assert _route_owners(app, modules) == set(modules) - {CORE}
    assert unregistered() == {"tools": ["code-quality", "frontend", "regression", "test-checks"],
                              "ready": ["api-contracts", "release-gate"], "deployed": ["release-gate"],
                              "deployments_changed": ["runtime"], "impact": True, "activity": True, **KEPT_WHEN_OFF}
    from index import revision_hooks
    assert list(revision_hooks._ready) == ["api-contracts", "release-gate"], "contracts are read before the gate checks them"
    assert _labels(host) == {"Chat conversation cleanup", "Benchmark script cleanup", "Runtime Collector target configuration",
                             "Contract URL refresh", "Check-in digest round", "Improvement plan round",
                             "Runtime span schema check", "Runtime sampling policy refresh", "Runtime aggregation cycle"}


def test_the_api_serves_no_route_of_a_module_that_is_off():
    """The real main.py, in its own process, because this one has already loaded every module."""
    script = ("import json, sys, main; from agent_tools.builtins import builtin_tools; print('RESULT' + json.dumps({"
              "'routes': sorted({(r.path, r.endpoint.__module__) for r in main.app.routes if hasattr(r, 'endpoint')}),"
              "'loaded': sorted(sys.modules), 'tools': [t.name for t in builtin_tools()]}))")
    run = subprocess.run([sys.executable, "-c", script], cwd=APP, env={**os.environ, "DIA_MODULES": "release-gate"},
                         capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    result = json.loads(next(line for line in run.stdout.splitlines() if line.startswith("RESULT"))[6:])
    modules, files = load_modules(), app_files()
    owners = {owner(module, modules) for _path, module in result["routes"] if module in files}
    assert owners == {CORE, "regression", "release-gate"}
    paths = {path for path, _module in result["routes"]}
    assert "/answer" not in paths and {"/api/rag/upload", "/code-quality/projects/{project_id}/performance/targets"} <= paths
    assert "regression_check" in result["tools"] and "ui_map" not in result["tools"]
    entries = {spec["entry"] for name, spec in modules.items() if name != CORE}
    loaded = {name for name in result["loaded"] if name in files and files[name].name != "__init__.py"} - entries
    assert sorted(name for name in loaded if owner(name, modules) not in owners) == []


def test_an_unknown_module_stops_the_api():
    run = subprocess.run([sys.executable, "-c", "import main"], cwd=APP, env={**os.environ, "DIA_MODULES": "relese-gate"},
                         capture_output=True, text=True, timeout=120)
    assert run.returncode != 0 and "DIA_MODULES names no module or bundle: relese-gate" in run.stderr


def test_a_module_that_cannot_be_loaded_leaves_the_others_running(monkeypatch, unregistered):
    modules = load_modules()
    monkeypatch.setenv("DIA_MODULES", "")
    monkeypatch.setitem(sys.modules, "release.auto", None)   # importing it now fails
    startup.start_modules(app := FastAPI())
    assert _route_owners(app, modules) == set(modules) - {CORE, "release-gate"}
    assert [name for name in modules if registry.failed_to_load(name)] == ["release-gate"]
    state = unregistered()
    assert state["ready"] == ["api-contracts"] and state["deployed"] == []
    assert state["keepers"] == KEPT_WHEN_OFF["keepers"], "its baselines still keep their revisions"


def test_cleanup_removes_nothing_while_a_module_cannot_say_what_it_needs(monkeypatch, unregistered):
    from telemetry import retention

    monkeypatch.setenv("DIA_MODULES", "chat")
    startup.start_modules(FastAPI())
    monkeypatch.setattr("handoff.holds.held_revisions", lambda _project: set())
    monkeypatch.setattr("code_quality.service.reported_revisions", lambda _project: {"rev_1"})
    monkeypatch.setattr("release.baseline.recorded_revisions", lambda _project: {"rev_1"})
    assert retention._kept_for_modules("shop") == {
        "rev_1": ["Recorded release baseline of an environment.", "Has a Code Quality assessment report."]}
    monkeypatch.setitem(sys.modules, "release.baseline", None)
    with pytest.raises(ImportError):
        retention._kept_for_modules("shop")


def test_entry_files_import_nothing_of_the_app_when_loaded():
    modules, files = load_modules(), app_files()
    for name, spec in modules.items():
        if name == CORE:
            continue
        assert owner(spec["entry"], modules) == name
        top = [node for node in ast.parse(files[spec["entry"]].read_text(encoding="utf-8")).body
               if isinstance(node, (ast.Import, ast.ImportFrom))]
        assert [ast.unparse(node) for node in top] == ["from __future__ import annotations"], spec["entry"]


def test_timed_work_waits_its_turn_and_a_failure_stops_nothing_else(caplog):
    host, ran = startup.ModuleHost(FastAPI()), []

    def broken():
        ran.append("broken")
        raise OSError("https://user:secret@example.com")

    host.every(300, "Broken work", broken, retry_seconds=60)
    host.every(300, "Good work", lambda: ran.append("good"))
    host.every(300, "Work with its own wait", lambda: ran.append("own") or 10.0)
    host.on_startup("Broken cleanup", broken)
    host.run_startup()
    for now in (1000, 1005, 1011, 1061, 1301):
        ran.append(now)
        asyncio.run(host.run_due(now))
    assert ran == ["broken", 1000, "broken", "good", "own", 1005, 1011, "own", 1061, "broken", "own", 1301, "broken", "good", "own"]
    assert "Broken work failed: OSError" in caplog.text and "secret" not in caplog.text


def test_runtime_waits_for_its_span_table(monkeypatch):
    from telemetry.runtime_module import _StorageWork

    calls, ready = [], iter([False, True])
    monkeypatch.setattr("telemetry.span_schema.ensure_active_span_schema", lambda: next(ready))
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: "registry")
    monkeypatch.setattr("telemetry.runtime.runtime_sampling_policy", lambda _registry: {"refresh_minutes": 5})
    monkeypatch.setattr("telemetry.policy.refresh_sampling_policy", lambda _registry: calls.append("policy"))
    monkeypatch.setattr("telemetry.aggregation.aggregate_runtime", lambda: calls.append("aggregate") or {"processed": 1})
    monkeypatch.setattr("telemetry.events.publish_runtime_update", lambda: calls.append("publish"))
    work = _StorageWork()
    work.check_schema()
    assert (work.refresh_policy(), work.aggregate(), calls) == (0, 0, [])
    work.check_schema()
    assert (work.refresh_policy(), work.aggregate(), calls) == (300, None, ["policy", "aggregate", "publish"])
