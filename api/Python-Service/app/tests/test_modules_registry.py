"""The module manifest, ``config/modules.yml``, and what ``DIA_MODULES`` makes of it.

Every Python file belongs to exactly one module. ``test_module_boundaries.py`` checks the imports between those modules.
"""
from __future__ import annotations

import ast
import asyncio
from collections import Counter
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
import yaml

from modules import http as modules_http, registry, startup
from modules.http import modules_router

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
    for selection in ("", " , ", "all", "developer, team, runtime, developer-measures"):
        assert registry.resolve(selection, modules) == everything, selection
    assert registry.resolve("developer-measures", modules) == ("core", "planning", "developer-measures")

    monkeypatch.setenv("DIA_MODULES", "chat")
    assert registry.enabled() == ("core", "chat"), "reading business rules does not switch them on"
    assert registry.is_enabled("chat") and not registry.is_enabled("business-rules")
    assert registry.resolve("core", modules) == ("core",)
    assert registry.resolve("release-gate", modules) == ("core", "regression", "release-gate"), "with what it requires"
    assert registry.resolve("developer", modules) == (
        "core", "chat", "frontend", "schema", "data-checks", "check-ins", "handoff", "planning", "regression",
        "test-checks", "business-rules")
    assert registry.resolve("team", modules) == (
        "core", "check-ins", "handoff", "planning", "regression", "release-gate", "code-quality", "business-rules")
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

    places = {"tools": (builtins, "_module_tools"), "stored": (revision_hooks, "_stored"), "ready": (revision_hooks, "_ready"),
              "deployed": (revision_hooks, "_deployed"), "deployments_changed": (revision_hooks, "_deployments_changed"), "removers": (revision_removal, "_removers"),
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
    assert unregistered() == {"tools": ["regression"], "stored": [], "ready": ["release-gate"], "deployed": ["release-gate"],
                              "deployments_changed": [], "impact": False, "activity": False, **KEPT_WHEN_OFF}


def test_every_module_starts_when_none_is_selected(monkeypatch, unregistered):
    modules = load_modules()
    monkeypatch.delenv("DIA_MODULES", raising=False)
    host = startup.start_modules(app := FastAPI())
    assert _route_owners(app, modules) == set(modules) - {CORE}
    assert unregistered() == {"tools": ["code-quality", "frontend", "regression", "test-checks"],
                              "stored": ["api-contracts"], "ready": ["api-contracts", "release-gate"], "deployed": ["release-gate"],
                              "deployments_changed": ["runtime"], "impact": True, "activity": True, **KEPT_WHEN_OFF}
    from index import revision_hooks
    assert list(revision_hooks._ready) == ["api-contracts", "release-gate"], "contracts are read before the gate checks them"
    assert _labels(host) == {"Chat conversation cleanup", "Benchmark script cleanup", "Runtime Collector target configuration",
                             "Continuing interrupted contract reviews", "Contract URL refresh", "Check-in digest round", "Improvement plan round",
                             "Runtime span schema check", "Runtime sampling policy refresh", "Runtime aggregation cycle", "Jira sync round",
                             "Merge request round", "Developer measures round"}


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


# --- reading a module that is off (T44) ---------------------------------------------------------------------------------

# Helpers that import a `uses` file without asking: every caller asks first (consumer_checks, provider_checks,
# consumer_views and _stale_mocks).
ASKED_BY_THE_CALLER = {("testguard.crossapp", name) for name in ("mock_drift", "_against_schema", "schema_type", "_has_field",
                                                               "escalate", "route_usage")}


def _asks(function: ast.AST, module: str) -> bool:
    return any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("why_off", "require_on")
               and [ast.literal_eval(arg) for arg in node.args if isinstance(arg, ast.Constant)] == [module]
               for node in ast.walk(function))


def test_uses_of_a_disabled_module_is_reported_off_by_every_reader():
    """Whoever imports a file listed under `uses` asks the registry about its module in the same outer function."""
    modules, files = load_modules(), app_files()
    silent = set()
    for name, path in files.items():
        listed = {target: other for other, targets in modules[owner(name, modules)].get("uses", {}).items() for target in targets}
        tree = ast.parse(path.read_text(encoding="utf-8")) if listed else ast.Module([], [])
        outer = [node for top in tree.body for node in (top.body if isinstance(top, ast.ClassDef) else [top])
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
        for function in outer:
            for node in ast.walk(function):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imported = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
                elif isinstance(node, ast.Import):
                    imported = [alias.name for alias in node.names]
                else:
                    continue
                silent |= {(name, function.name) for target in imported if target in listed
                           and not _asks(function, listed[target])}
    assert silent == ASKED_BY_THE_CALLER


@pytest.fixture
def core_only(monkeypatch):
    """Every optional module off, and none of the files a link would read can be imported."""
    monkeypatch.setenv("DIA_MODULES", "core")

    def block(reader: str) -> None:
        for targets in load_modules()[reader].get("uses", {}).values():
            for target in targets:
                monkeypatch.setitem(sys.modules, target, None)
    return block


def _off(name: str) -> str:
    return f"The module {load_modules()[name]['title']} is switched off."


def test_uses_of_a_disabled_module_is_reported_off_in_a_release_check(core_only, tmp_path, monkeypatch):
    from inspection import impact_service
    from regression import service
    from regression.findings import checks_for, findings_from_report
    from regression.store import RegressionStore
    from release import gate

    core_only("regression")
    monkeypatch.setattr(impact_service, "_symbol_errors", None)   # what a start without Check-ins leaves

    def impact(*_):
        report = {"coverage": "complete", "changed": [], "impacted": [], "routes": [], "tests": []}
        impact_service._add_sentry_errors(report, impact_service._sentry_errors("shop", []))
        return report

    revision = {"state": "ready", "commit_sha": "c" * 40}
    registry = SimpleNamespace(get_by_revision_id=lambda _project, revision_id: {**revision, "revision_id": revision_id})
    store = RegressionStore(tmp_path / "regression.sqlite")
    monkeypatch.setattr("regression.static_rules_diff.rule_changes", lambda *_: {"state": "done", "introduced": [], "rule_packs": [{"pack_id": "x"}]})

    def check(routes):
        started = service.create_check("shop", "rev_a", "rev_b", store=store, registry=registry)
        done = service.run_static(
            "shop", started["check_id"], store=store, registry=registry, revisions=lambda _project, revision_id: revision_id,
            impact=impact, reviewer=lambda *_: {"reviewed": 0}, evidence=lambda *_: ({}, {}), upgrades=lambda *_: [],
            routes=routes,
            structure=lambda *_a, **_k: {"state": "done", "boundary_findings": [], "module_edges": {}})
        assert done["state"] == "done", done["error"]
        report = done["report"]
        return done, {row["name"]: row for row in checks_for(report, findings_from_report(report))}

    route = SimpleNamespace(path="/orders", methods=("GET",))
    done, rows = check(lambda _revision: [route])
    assert rows["contracts"] == {"name": "contracts", "status": "unavailable", "reason": f"No contract file was read. {_off('frontend')}"}
    assert (rows["frontend"]["status"], rows["frontend"]["reason"]) == ("skipped", _off("frontend"))
    assert (rows["tests"]["status"], rows["tests"]["reason"]) == ("unavailable", _off("test-checks"))
    assert rows["runtime"] == {"name": "runtime", "status": "unavailable", "reason": f"No Sentry evidence was read. {_off('check-ins')}"}
    assert f"No contract file was read. {_off('frontend')}" in done["report"]["notes"]
    assert gate.evaluate(done, store=SimpleNamespace())["outcome"] == "pass", "a module that is off does not hold the gate"

    done, rows = check(lambda revision_id: [route] if revision_id == "rev_a" else [])
    assert rows["contracts"]["status"] == "failed" and _off("frontend") in rows["contracts"]["reason"]
    assert "the project has no contract file" not in rows["contracts"]["reason"]


def test_uses_of_a_disabled_module_is_reported_off_in_plans_and_priorities(core_only, tmp_path, monkeypatch):
    from bootstrap import service as bootstrap
    from checkins import http as checkins_http, plan_evidence, plan_outcomes
    from checkins.store import CheckInStore
    from regression import ranking
    from telemetry.sentry import spans
    from testguard import crossapp, fixtures

    for reader in ("check-ins", "regression", "test-checks"):
        core_only(reader)
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: SimpleNamespace(
        project_revisions=lambda _project: [{"state": "ready", "revision_id": "rev_1"}]))
    sources = plan_evidence.Sources(CheckInStore(tmp_path / "checkins.sqlite"))
    period = plan_evidence.parse_period(None, None)
    coverage = plan_evidence.collect_pack("shop", period, sources)["coverage"]
    assert {name: row["reason"] for name, row in coverage.items() if row["status"] == "unavailable" and name != "sentry"} == {
        "gate": _off("regression"), "code_quality": _off("code-quality"), "routes": _off("runtime"), "contracts": _off("frontend")}
    metrics = plan_outcomes.source_metrics(sources, "shop", period)
    assert metrics["cq_overall_score"]["reason"] == _off("code-quality") and metrics["slow_routes"]["reason"] == _off("runtime")
    with pytest.raises(registry.ModuleOff, match="Release gate is switched off"):
        sources.gate_findings({})
    with pytest.raises(HTTPException) as refused:
        checkins_http._dry_run_routes("shop", {"when": {}}, sources.store)
    assert refused.value.status_code == 503 and _off("runtime") in refused.value.detail
    with pytest.raises(registry.ModuleOff, match="Runtime is switched off"):
        spans.SpanWriter()

    assert ranking._traffic("shop", "rev_1") == {"available": False, "reason": _off("runtime")}
    assert bootstrap._sentry_issues("shop") is None
    notes: list[str] = []
    assert crossapp.consumer_views("shop", notes=notes) == [] and notes == [f"The front ends that call this project are left out. {_off('frontend')}"]
    findings, cross = crossapp.consumer_checks("shop", "rev_1")([])
    assert findings == [] and cross["state"] == "skipped" and _off("frontend") in cross["reason"]
    report = {"test_changes": {"state": "done", "findings": [{"signal": "expectation_changed"}]}}
    crossapp.provider_checks("shop")(report)
    assert _off("frontend") in report["test_changes"]["cross_app"]["consumers_reason"]
    with pytest.raises(fixtures.FixturesUnavailable, match="UI map and API contracts is switched off"):
        fixtures.api_fixtures("shop", "rev_1")


def test_uses_of_a_disabled_module_is_reported_off_in_a_handoff(core_only, tmp_path):
    from handoff import activity, brief, context, http as handoff_http, notes, transfers, work_log
    from handoff.items import Stores
    from handoff.store import HandoffStore

    core_only("handoff")
    store = HandoffStore(tmp_path / "handoff.sqlite")
    context.clear_cache()
    sections = context.project_context("shop", head={"revision_id": "rev_1"}, sections={
        name: context.SECTIONS[name] for name in ("busiest_routes", "rules", "contracts", "plan_tasks", "release_gate")})["sections"]
    context.clear_cache()
    assert {name: (row["status"], row["reason"]) for name, row in sections.items()} == {
        "busiest_routes": ("unavailable", _off("runtime")), "rules": ("unavailable", _off("business-rules")),
        "contracts": ("unavailable", _off("frontend")), "plan_tasks": ("unavailable", _off("check-ins")),
        "release_gate": ("unavailable", _off("release-gate"))}

    sources = brief.BriefSources(head=lambda _project: None, context=lambda _project: {})
    sources.sections = {**brief.BriefSources().change_sections(), "agent_activity": activity.brief_section}
    composed = brief.compose(store, "shop", "alice", sources=sources, record=False)
    assert composed["coverage"]["modules_off"] == {
        "your_open_items": _off("check-ins"), "check_ins": _off("check-ins"), "roadmap": _off("check-ins"),
        "contracts": _off("frontend"), "rules": _off("business-rules"), "release_gate": _off("release-gate"),
        "agent_activity": _off("regression")}
    assert set(composed["coverage"]["sections"].values()) == {"unavailable"}
    assert notes.start_draft(store, "shop", "alice")["refs_off"] == [_off("check-ins"), _off("regression")]
    with pytest.raises(HTTPException) as refused:
        handoff_http._guard(transfers.candidates, Stores(), "shop", "alice")
    assert refused.value.status_code == 503 and _off("check-ins") in refused.value.detail

    entry = {"goal": "g", "done": "d", "verification_ids": ["av_1"]}
    clean = {"scanner": lambda _field, _text: False}
    refused_entry = work_log.record(store, "shop", "alice", entry, **clean)
    assert (refused_entry["dropped_verification_ids"], refused_entry["dropped_reason"]) == (["av_1"], _off("regression"))
    kept = work_log.record(store, "shop", "alice", entry, verifications=lambda _project, ids: set(ids), **clean)
    edited = work_log.edit(store, "shop", kept["entry_id"], "alice", {"done": "more", "verification_ids": ["av_1", "av_2"]}, **clean)
    assert edited["verification_ids"] == ["av_1"], "an edit loses no verification that was checked before"
    assert activity.with_verdicts("shop", [edited])[0]["verifications"] == [
        {"verification_id": "av_1", "verdict": "unknown", "tests": "not_run", "reason": _off("regression")}]


def test_uses_of_a_disabled_module_is_reported_off_in_answers_and_reports(core_only, monkeypatch):
    from agent_tools.testing import api_fixtures
    from agent_tools.types import ToolContext
    from api_contracts.service import contract_service
    from code_quality import business_rules_http, http as code_quality_http, rule_assist, service as code_quality
    from data_checks import draft
    from projects.frontend.request_evidence import evidence_of
    from rag import answer_service, http as rag_http
    from telemetry import runtime_http

    for reader in ("chat", "frontend", "data-checks", "runtime", "test-checks", "code-quality"):
        core_only(reader)
    body = {"project_id": "shop", "business_rules": True, "selected_component": {"name": "Cart"}}
    assert rag_http._maybe_business_rule_context(body, "why?") == (None, [])
    assert answer_service.AnswerService._rules_off(body) == {"business_rules_off": _off("business-rules")}
    assert answer_service.AnswerService._rules_off({}) == {}, "only an answer that asked for the rules says it"
    with pytest.raises(answer_service.InvalidAnswerRequest, match="UI map and API contracts is switched off"):
        answer_service.AnswerService._focus(body)

    missing = evidence_of("shop", {"handler": "h", "route": "GET /orders"}, status=500, at=0, ms=0)["missing"]
    assert [text for name in ("runtime", "check-ins") for text in missing if _off(name) in text] == missing and len(missing) == 2
    stale_notes: list[str] = []
    assert contract_service._stale_mocks({"kind": "contract", "to_version_id": "v2"}, {}, "shop", "rev_1", set(), stale_notes) == []
    assert stale_notes == [f"Mocks this change made stale are not listed. {_off('test-checks')}"]
    assert draft._rules("shop", [], {}) == ({}, [f"Linked business rules were left out. {_off('business-rules')}"])
    tool = api_fixtures({}, ToolContext(workflow="chat", project_id="shop", revision_id="rev_1", commit_sha="c"))
    assert (tool["state"], tool["detail"]) == ("unavailable", _off("frontend"))
    assert code_quality._browser_context("shop", "rev_1") == {"ui_map_routes": [], "screen_views": [],
                                                              "page_sources_off": [_off("frontend"), _off("runtime")]}

    stored = SimpleNamespace(get_by_revision_id=lambda *_: {"revision_id": "rev_1", "commit_sha": "c"})
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: stored)
    monkeypatch.setattr(runtime_http, "get_registry", lambda: stored)
    for module, name in ((code_quality_http, "authorize_user"), (business_rules_http, "authorize_user"), (runtime_http, "authorize_internal")):
        monkeypatch.setattr(module, name, lambda _request: None)
    for module in (code_quality_http, business_rules_http, runtime_http):
        monkeypatch.setattr(module, "validate_revision_id", lambda _revision: None)
    assert code_quality_http.performance_routes("shop", "rev_1", None) == {
        "available": False, "reason": _off("runtime"), "window_hours": None, "routes": []}
    analysis = asyncio.run(runtime_http.runtime_request_index_analysis("shop", "rev_1", "a" * 32, None, {"provider": "local"}))
    assert analysis["findings"] == [] and _off("schema") in analysis["coverage_gaps"][0]
    monkeypatch.setattr(rule_assist, "RuleIndex", lambda: SimpleNamespace(links=lambda *_a, **_k: [], documents=lambda _project: []))
    health = asyncio.run(business_rules_http.get_rule_runtime("shop", None, "rev_1"))
    assert (health["available"], health["reason"], health["errors_reported_reason"]) == (False, _off("runtime"), _off("check-ins"))


def test_uses_of_a_disabled_module_is_reported_off_when_it_could_not_be_loaded(monkeypatch):
    monkeypatch.delenv("DIA_MODULES", raising=False)
    monkeypatch.setattr(registry, "_failed_to_load", {"runtime"})
    assert registry.why_off("chat") is None
    assert registry.why_off("runtime") == "The module Runtime could not be loaded."


def _listed(host: startup.ModuleHost) -> dict[str, dict]:
    client = TestClient(app := FastAPI())
    app.include_router(modules_router(host))
    answer = client.get("/modules")
    assert answer.status_code == 200
    return {item["name"]: item for item in answer.json()["modules"]}


def test_status_reasons_and_degraded(monkeypatch, unregistered):
    """Every module is listed with a reason unless it works; what lacks a setting is named, the rest works."""
    modules = load_modules()
    monkeypatch.setenv("DIA_MODULES", "runtime,code-quality,release-gate,handoff,chat")
    monkeypatch.setitem(sys.modules, "handoff.http", None)   # importing it now fails
    host = startup.start_modules(FastAPI())
    checks = {"embedding-provider": None, "external-chat-model": "No external chat model is set.", "chat-model": "No model."}
    monkeypatch.setattr(modules_http, "CORE_SETTINGS", {name: lambda reason=reason: reason for name, reason in checks.items()})
    monkeypatch.setattr("telemetry.runtime_storage.storage_status", lambda _registry: {"mode": "local", "health": "unavailable"})
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: None)
    monkeypatch.setenv("LIVE_EGRESS_CONTROL_TOKEN", "")

    listed = _listed(host)
    assert list(listed) == list(modules)
    assert {name: (item["status"], item["reason"]) for name, item in listed.items() if item["status"] != "disabled"} == {
        "core": ("enabled", None), "chat": ("degraded", "setting_missing"), "runtime": ("degraded", "unhealthy"),
        "handoff": ("degraded", "failed_to_load"), "regression": ("enabled", None), "release-gate": ("enabled", None),
        "code-quality": ("enabled", None)}
    assert listed["schema"]["reason"] == "not_selected"
    assert listed["schema"]["detail"] == "The module Database schema is switched off. DIA_MODULES does not select it."
    assert "telemetry-clickhouse" in listed["runtime"]["detail"]
    assert listed["chat"]["detail"] == "No model."
    for name, item in listed.items():
        assert (item["title"], item["purpose"], item["audience"], item["requires"], item["views"]) == tuple(
            modules[name][key] for key in ("title", "purpose", "audience", "requires", "views")) and item["views"]
        assert bool(item["detail"]) == (item["status"] != "enabled")

    settings = {setting["name"]: setting for setting in listed["code-quality"]["settings"]}
    assert (settings["chat-model"]["configured"], settings["chat-model"]["reason"]) == (False, "No model.")
    assert "AI review" in settings["chat-model"]["features"]
    assert settings["live-scanner"]["reason"] == "LIVE_EGRESS_CONTROL_TOKEN is not set."
    assert (settings["sonarqube-worker"]["configured"], settings["sonarqube-worker"]["set_in"]) == (None, "project")
    assert {setting["configured"] for name in ("schema", "handoff") for setting in listed[name]["settings"]} == {None}


def test_status_reasons_and_degraded_when_a_required_module_or_a_check_fails(monkeypatch, unregistered):
    monkeypatch.setenv("DIA_MODULES", "release-gate")
    registry.mark_failed_to_load("regression")
    host = startup.ModuleHost(FastAPI())

    def broken():
        raise ValueError("http://user:secret@host")

    monkeypatch.setattr(modules_http, "CORE_SETTINGS", dict.fromkeys(modules_http.CORE_SETTINGS, broken))
    listed = _listed(host)
    assert (listed["release-gate"]["reason"], listed["release-gate"]["detail"]) == (
        "requires_failed", "The module Regression check could not be loaded.")
    assert listed["core"]["detail"] == "Its state could not be checked (ValueError)."


@pytest.mark.parametrize(("storage", "collector", "expected"), [
    ({"mode": "disabled", "health": "disabled"}, True, "switched off in the Runtime settings"),
    ({"mode": "local", "health": "unavailable"}, True, "container telemetry-clickhouse does"),
    ({"mode": "remote", "health": "unavailable"}, True, "container telemetry-clickhouse-router,"),
    ({"mode": "local", "health": "verified"}, False, "container telemetry-collector-runtime does"),
    ({"mode": "local", "health": "verified"}, True, None)])
def test_status_reasons_and_degraded_name_the_runtime_container(monkeypatch, storage, collector, expected):
    from telemetry import runtime_module

    def connect(address, timeout):
        assert address == ("telemetry-collector-runtime", 4318)
        if not collector:
            raise ConnectionRefusedError
        return SimpleNamespace(close=lambda: None)

    monkeypatch.setattr("telemetry.registry.default_registry", lambda: None)
    monkeypatch.setattr("telemetry.runtime_storage.storage_status", lambda _registry: storage)
    monkeypatch.setattr("socket.create_connection", connect)
    reason = runtime_module._why_unhealthy()
    assert reason is None if expected is None else expected in reason


def test_status_reasons_and_degraded_name_missing_runtime_credentials(monkeypatch, tmp_path):
    from telemetry import runtime_module
    from telemetry.registry import SnapshotRegistry

    monkeypatch.delenv("TELEMETRY_CLICKHOUSE_PASSWORD", raising=False)
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: SnapshotRegistry(tmp_path))
    assert "TELEMETRY_CLICKHOUSE_PASSWORD" in runtime_module._why_unhealthy()


def test_status_reasons_and_degraded_read_the_saved_settings(monkeypatch):
    values = {"embedding_provider": "cloudflareWorkersAI", "cloudflare_account_id": "id", "cloudflare_api_token": "",
              "local_llm_url": "http://local.test/", "ollama_base_url": ""}
    monkeypatch.setattr(modules_http, "settings", SimpleNamespace(**values))
    assert modules_http._embedding_provider() == "The embedding provider needs the Cloudflare API token."
    monkeypatch.setattr(modules_http.settings, "embedding_provider", "ollama")
    assert modules_http._embedding_provider() is None

    monkeypatch.setattr(modules_http.llm, "remote_configured", lambda: False)
    asked, answers = [], {"body": b'{"data": [{"id": "m"}]}'}

    def urlopen(url, timeout):
        asked.append(url)
        if answers["body"] is None:
            raise OSError
        return io.BytesIO(answers["body"])

    monkeypatch.setattr(modules_http.urllib.request, "urlopen", urlopen)
    assert modules_http._chat_model() is None and asked == ["http://local.test/v1/models"]
    answers["body"] = b'{"data": []}'
    assert "has no model" in modules_http._chat_model()
    answers["body"] = None
    assert "does not answer" in modules_http._chat_model()
    monkeypatch.setattr(modules_http.llm, "remote_configured", lambda: True)
    assert modules_http._chat_model() is None and modules_http._external_chat_model() is None and len(asked) == 3


def test_status_reasons_and_degraded_can_check_every_setting(monkeypatch, unregistered):
    """A setting without ``set_in`` has a check, so a missing one is never shown as fine."""
    monkeypatch.setenv("DIA_MODULES", "all")
    host = startup.start_modules(FastAPI())
    checked = {*modules_http.CORE_SETTINGS, *host.setting_checks}
    for name, spec in load_modules().items():
        for setting in spec.get("settings", ()):
            assert setting["features"], (name, setting["name"])
            assert setting.get("set_in") in modules_http.SET_ELSEWHERE or setting["name"] in checked, (name, setting["name"])
