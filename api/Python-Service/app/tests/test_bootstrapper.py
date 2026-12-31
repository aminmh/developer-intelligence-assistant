"""Legacy test bootstrapper: where to test first, uploaded reports, verdicts and change coverage, Symfony hints.

Spec: @.archcore/test-bootstrapper/legacy-test-bootstrapper.spec.md. Nothing here runs project code or tests;
the Git history test runs Git on a repository the test creates.
"""

from __future__ import annotations

import io
import json
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent import default_registry
from agent.core.capability import Capability
from agent.core.records import PageRecord, RouteRecord, TestRecord
from agent.core.revision import RevisionContext
from bootstrap import reports
from bootstrap.churn import Churn, FileChurn, churn_from_history, map_paths, parse_log
from bootstrap.complexity import measure
from bootstrap.ranking import Evidence, errors_by_file, handler_file, rank
from bootstrap.service import BootstrapError, priorities, upload_report, verification
from bootstrap.verify import change_coverage, changed_lines, verify_tests
from bootstrap.verify import tests_to_run as select_tests
from regression.changed_apps import AppTests
from regression.store import RegressionStore

APP = {
    "composer.json": json.dumps({"require": {"laravel/framework": "^11.0"}}),
    "app/Http/Controllers/OrderController.php": """<?php
namespace App\\Http\\Controllers;
class OrderController {
    public function show($id) {
        if ($id > 10 && $id < 100) { foreach ([1, 2] as $x) { if ($x) { return 1; } } }
        return $id ? 2 : 3;
    }
    public function index() { return []; }
}
""",
    "app/Jobs/SyncInvoices.php": "<?php\nfunction sync($a) { if ($a) { while ($a) { $a--; } } elseif ($a < 0) { return; } }\n",
    "tests/Feature/OrderIndexTest.php": "<?php\n",
}


def test_complexity_counts_decision_points_per_function_in_each_language():
    php = measure("app/Http/Controllers/OrderController.php", APP["app/Http/Controllers/OrderController.php"].encode())
    assert {f.name: f.complexity for f in php.functions} == {"show": 6, "index": 1}   # 1 + if, &&, foreach, if, ?:
    python = measure("a.py", b"def f(a):\n    if a and b:\n        return [x for x in a if x]\n    return 1\n")
    assert python.of("f").complexity == 5      # if, and, for-in clause, if clause
    ts = measure("a.ts", b"const g = (a) => a ?? (a > 1 ? 2 : 3);\nfunction h() { try {} catch (e) {} }\n")
    assert {f.name: f.complexity for f in ts.functions} == {"g": 3, "h": 2}
    assert measure("README.md", b"# x") is None


def test_git_history_churn_counts_commits_per_file_and_maps_to_the_revision(tmp_path):
    from infra.git_history import HISTORY_REF, pack_history

    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *args: subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True,
                                       env={"GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "a",
                                            "GIT_COMMITTER_EMAIL": "a@x", "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}).stdout
    git("init", "-q")
    for number in range(3):
        (repo / "backend" / "app").mkdir(parents=True, exist_ok=True)
        (repo / "backend" / "app" / "hot.php").write_text(f"<?php // {number}\n")
        if number == 0:
            (repo / "backend" / "app" / "cold.php").write_text("<?php\n")
        git("add", "-A")
        git("commit", "-qm", f"c{number}")
    head = git("rev-parse", "HEAD").strip()
    git("update-ref", HISTORY_REF, head)
    bundle = subprocess.run(["git", "bundle", "create", "-", HISTORY_REF], cwd=repo, capture_output=True, check=True).stdout
    churn = churn_from_history(pack_history(bundle, []), head)
    assert churn.commits == 3 and not churn.shallow
    assert {path: c.commits for path, c in churn.files.items()} == {"backend/app/hot.php": 3, "backend/app/cold.php": 1}
    mapped = map_paths(churn.files, {"app/hot.php", "app/cold.php"})          # the revision is the backend/ folder
    assert mapped["app/hot.php"].commits == 3


def test_handler_files_follow_each_frameworks_naming():
    files = {"app/Http/Controllers/UserController.php", "src/Controller/OrderController.php", "app/views.py",
             "src/users/users.controller.ts", "app/api/orders/route.ts"}
    cases = {("App\\Http\\Controllers\\UserController@show", "routes/web.php"): ("app/Http/Controllers/UserController.php", "show"),
             ("App\\Controller\\OrderController::list", "config/routes.yaml"): ("src/Controller/OrderController.php", "list"),
             ("app\\views\\detail", "app/urls.py"): ("app/views.py", "detail"),
             ("UsersController::findOne", "src/users/users.controller.ts"): ("src/users/users.controller.ts", "findOne"),
             ("app/api/orders/route.ts::GET", "app/api/orders/route.ts"): ("app/api/orders/route.ts", "GET")}
    for (handler, file), expected in cases.items():
        assert handler_file(SimpleNamespace(handler=handler, file=file), files) == expected


def _evidence(churn=True, errors=True) -> Evidence:
    files = set(APP)
    complexity = {path: measure(path, text.encode()) for path, text in APP.items() if path.endswith(".php")}
    complexity = {k: v for k, v in complexity.items() if v}
    routes = [RouteRecord("laravel", ("GET",), "/orders/{id}", "App\\Http\\Controllers\\OrderController@show", "routes/web.php", 3),
              RouteRecord("laravel", ("GET",), "/orders", "App\\Http\\Controllers\\OrderController@index", "routes/web.php", 2)]
    tests = [TestRecord(framework="phpunit", file="tests/Feature/OrderIndexTest.php", test_class="OrderIndexTest",
                        methods=("test_index",), references=("/orders",))]
    return Evidence(files=files, routes=routes, pages=[PageRecord("vue", "/cart", "Cart", "resources/js/router.ts", 4)],
                    tests=tests, complexity=complexity,
                    churn={"app/Http/Controllers/OrderController.php": FileChurn(9, "2026-12-01", 120),
                           "app/Jobs/SyncInvoices.php": FileChurn(2, "2026-06-01", 10)} if churn else None,
                    errors=errors_by_file([{"frames": [{"path": "/var/www/app/Http/Controllers/OrderController.php"}],
                                            "count": 40}], files) if errors else None,
                    history={"commits": 500, "since": "2025-01-01", "shallow": True})


def test_ranking_puts_risky_untested_routes_first_and_says_why():
    result = rank(_evidence())
    first, second = result["routes"]
    assert (first["method"], first["path"], first["rank"]) == ("GET", "/orders/{id}", 1)
    assert first["reasons"] == ["changed in 9 of the last 500 commits (last 2026-12-01)", "complexity 6 in show",
                                "40 Sentry event(s) in 1 issue(s) point at app/Http/Controllers/OrderController.php",
                                "no test reaches it"]
    assert second["tested_by"] == ["tests/Feature/OrderIndexTest.php"]
    assert second["priority"] == round(second["risk"] / 3)           # a tested route keeps a third of its risk
    assert [row["file"] for row in result["files"]] == ["app/Jobs/SyncInvoices.php"]   # risky code no route reaches
    assert result["pages"][0]["reasons"][-1] == "a page: test it in a browser"
    assert result["counts"] == {"routes": 2, "untested_routes": 1, "pages": 1} and result["notes"] == []


def test_missing_factors_are_named_and_left_out_not_counted_as_zero():
    result = rank(_evidence(churn=False, errors=False))
    assert result["factors"] == {"churn": False, "complexity": True, "errors": False}
    assert result["routes"][0]["risk"] == 100          # complexity alone, scaled to the project's most complex handler
    assert any("Git history" in note for note in result["notes"]) and any("Sentry" in note for note in result["notes"])


def _zip(files: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(f"shop/{name}", text)
    return data.getvalue()


def _loader(archives: dict[str, bytes]):
    return lambda _project, revision_id: SimpleNamespace(
        archive_loader=lambda: archives[revision_id], snapshot={"commit_sha": "a" * 40, "revision_id": revision_id})


def test_priorities_read_a_stored_revision_with_its_history_and_sentry_issues():
    from tests.test_python_framework_plugins import FASTAPI

    churn = Churn(files={"shop/app/routers/users.py": FileChurn(5, "2026-12-10", 40)}, commits=120, shallow=False,
                  since="2025-02-01")
    result = priorities("p1", "rev_a", loader=_loader({"rev_a": _zip(FASTAPI)}),
                        sentry=lambda _p: [{"frames": [{"path": "app/routers/users.py"}], "count": 3}],
                        history=lambda _p, _s: (churn, None))
    top = result["routes"][0]
    assert (top["file"], top["commits"], top["events"]) == ("app/routers/users.py", 5, 3)
    assert {row["path"] for row in result["routes"][:3]} == {"/api/users/", "/api/users/{user_id}/ping"}
    tested = next(row for row in result["routes"] if row["path"] == "/api/users/{user_id}")
    assert tested["tested_by"] == ["tests/test_api.py"] and tested["rank"] == 4     # tests/test_api.py calls /api/users/1
    assert result["history"] == {"commits": 120, "since": "2025-02-01", "shallow": False}
    assert not result["notes"]


# --- reports -------------------------------------------------------------------------------------------

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="tests/characterization/test_RegressionCheck89Abcdef.py">
  <testcase classname="tests.characterization.test_RegressionCheck89Abcdef" name="test_get_api_orders_1" time="0.1"/>
  <testcase classname="tests.characterization.test_RegressionCheck89Abcdef" name="test_post_api_orders" time="0.1">{fail}</testcase>
  <testcase classname="tests.test_other" name="test_existing"/>
</testsuite></testsuites>"""
NODE_JUNIT = """<testsuites><testsuite name="RegressionCheck89Abcdef"><testcase name="GET /x" classname="test"/>
<testcase name="POST /y" classname="test"><failure message="1 !== 2"/></testcase></testsuite></testsuites>"""


def test_report_formats_are_detected_and_summarized():
    junit = reports.parse(JUNIT.format(fail=""))
    assert junit["kind"] == "junit" and junit["counts"]["passed"] == 3
    node = reports.parse(NODE_JUNIT)
    assert node["tests"][1]["suites"] == ["RegressionCheck89Abcdef"] and node["tests"][1]["status"] == "failed"
    cobertura = reports.parse('<coverage line-rate="0.5"><sources><source>/src/shop</source></sources><packages><package>'
                              '<classes><class filename="app/a.py"><lines><line number="1" hits="1"/><line number="2" hits="0"/>'
                              '</lines></class></classes></package></packages></coverage>')
    assert cobertura["kind"] == "cobertura" and cobertura["files"]["/src/shop/app/a.py"] == {"covered": [1], "missed": [2]}
    clover = reports.parse('<coverage generated="1"><project><file name="/x/app/A.php"><line num="3" type="stmt" count="2"/>'
                           '<line num="4" type="method" count="0"/><line num="5" type="stmt" count="0"/></file></project></coverage>')
    assert clover["kind"] == "clover" and clover["files"]["/x/app/A.php"] == {"covered": [3], "missed": [5]}
    lcov = reports.parse("TN:\nSF:/x/src/app.js\nDA:1,1\nDA:2,0\nend_of_record\n")
    assert lcov["kind"] == "lcov" and lcov["rate"] == 0.5
    stryker = reports.parse(json.dumps({"schemaVersion": "1", "files": {"src/a.js": {"mutants": [
        {"status": "Killed"}, {"status": "Survived"}, {"status": "NoCoverage"}]}}}))
    assert stryker["score"] == round(1 / 3, 4) and stryker["files"]["src/a.js"]["survived"] == 1
    infection = reports.parse(json.dumps({"stats": {}, "killed": [{"mutator": {"originalFilePath": "/x/src/A.php"}}],
                                          "escaped": [{"mutator": {"originalFilePath": "/x/src/A.php"}}]}))
    assert infection["tool"] == "infection" and infection["totals"]["killed"] == 1
    mutmut = reports.parse(json.dumps({"killed": 8, "survived": 2, "total": 10, "no_tests": 0}))
    assert mutmut["tool"] == "mutmut" and mutmut["score"] == 0.8


def test_reports_with_entities_or_unknown_formats_are_refused():
    with pytest.raises(reports.ReportError):
        reports.parse('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><testsuites>&a;</testsuites>')
    with pytest.raises(reports.ReportError):
        reports.parse("hello")
    with pytest.raises(reports.ReportError):
        reports.parse(json.dumps({"something": 1}))


def _report(kind, role, text, report_id="r"):
    summary = reports.parse(text)
    summary.pop("kind")
    return {"report_id": report_id, "kind": kind, "role": role, "summary": summary}


def test_verdicts_need_base_runs_and_flag_tests_that_fail_on_base_or_change():
    fail = '<failure message="assert 403 == 201"/>'
    uploaded = [_report("junit", "base", JUNIT.format(fail="")), _report("junit", "base", JUNIT.format(fail=fail)),
                _report("junit", "candidate", JUNIT.format(fail=fail))]
    result = verify_tests("rc_0123456789abcdef", uploaded)
    verdicts = {row["name"]: (row["verdict"], row["behavior_changed"]) for row in result["tests"]}
    assert verdicts == {"test_get_api_orders_1": ("stable", False), "test_post_api_orders": ("flaky", False)}
    assert result["other_tests"]["base"] == {"passed": 2, "failed": 0}       # the project's own test is not judged
    once = verify_tests("rc_0123456789abcdef", [_report("junit", "base", JUNIT.format(fail="")),
                                                 _report("junit", "candidate", JUNIT.format(fail=fail))])
    assert {r["name"]: (r["verdict"], r["behavior_changed"]) for r in once["tests"]}["test_post_api_orders"] == ("passed_once", True)
    node = verify_tests("rc_0123456789abcdef", [_report("junit", "base", NODE_JUNIT)])
    assert {r["name"]: r["verdict"] for r in node["tests"]} == {"GET /x": "passed_once", "POST /y": "wrong_on_base"}
    assert verify_tests("rc_0123456789abcdef", [])["tests"] == []


def test_change_coverage_counts_only_changed_executable_lines():
    assert changed_lines("a\nb\nc\n", "a\nB\nc\nd\n") == {2, 4}
    assert changed_lines(None, "x\ny\n") == {1, 2}
    coverage = _report("lcov", "candidate", "SF:/ci/work/app/a.py\nDA:2,1\nDA:4,0\nDA:9,1\nend_of_record\n")
    result = change_coverage({"app/a.py": {2, 3, 4}, "app/b.py": {1}}, [coverage])
    assert (result["executable"], result["covered"], result["rate"], result["not_in_report"]) == (2, 1, 0.5, 1)
    assert result["files"][0]["missed_lines"] == [4]
    assert change_coverage({"app/a.py": {1}}, [_report("lcov", "base", "SF:/a\nDA:1,1\nend_of_record\n")]) is None


def test_changed_files_past_the_limit_are_listed_and_reported_ones_come_first(tmp_path):
    """Clauses 19-20: a large change is cut openly, and never at a file a report names."""
    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("p1", "rev_a", "rev_b", check_id="rc_0123456789abcdef")
    store.save("p1", check["check_id"], state="done", report=check["report"])
    upload_report(store, "p1", check["check_id"],
                  {"role": "candidate", "content": "SF:/ci/work/src/f349.py\nDA:1,0\nend_of_record\n"})
    loader = _loader({"rev_a": _zip({"pyproject.toml": "", **{f"src/f{i:03}.py": "x = 1\n" for i in range(350)}}),
                      "rev_b": _zip({"pyproject.toml": "", **{f"src/f{i:03}.py": "x = 2\n" for i in range(350)}})})
    result = verification(store, "p1", check["check_id"], loader=loader)
    coverage = result["change_coverage"]
    rows = {row["file"]: row for row in coverage["files"]}
    assert result["changed_files"] == len(rows) == 350 and coverage["not_in_report"] == 349
    assert rows["src/f349.py"]["missed_lines"] == [1]
    assert rows["src/f348.py"]["changed"] is None and rows["src/f000.py"]["changed"] == 1
    assert any("counted for 300 of them" in note and "other 50" in note for note in result["notes"])


def test_tests_to_run_combine_the_impact_walk_route_reach_and_imports():
    report = {"tests": [{"path": "tests/test_orders.py"}],
              "routes": [{"method": "GET", "path": "/api/orders/{id}", "handler_path": "app/orders.py"}]}
    tests = [TestRecord("pytest", "tests/test_api.py", "x", ("t",), ("/api/orders/5",)),
             TestRecord("jest", "web/cart.test.ts", "y", ("t",), ("web/cart.ts",)),
             TestRecord("pytest", "tests/test_unrelated.py", "z", ("t",), ("/health",))]
    found = {row["file"]: row["why"] for row in select_tests(report, [AppTests("", tests)], {"web/cart.ts"})}
    assert found == {"tests/test_orders.py": ["the impact walk reaches it from a changed symbol"],
                     "tests/test_api.py": ["reaches GET /api/orders/{id}"], "web/cart.test.ts": ["imports web/cart.ts"]}


def test_uploads_are_validated_stored_as_summaries_and_verified_against_both_revisions(tmp_path):
    store = RegressionStore(tmp_path / "regression.sqlite")
    check = store.create("p1", "rev_a", "rev_b", check_id="rc_0123456789abcdef")
    with pytest.raises(BootstrapError):
        verification(store, "p1", check["check_id"], loader=_loader({}))       # the static check has not run
    report = {**check["report"], "routes": [{"method": "GET", "path": "/orders/{id}", "handler_path": "app/a.py"}]}
    store.save("p1", check["check_id"], state="done", report=report)
    with pytest.raises(BootstrapError):
        upload_report(store, "p1", check["check_id"], {"role": "staging", "content": "x"})
    saved = upload_report(store, "p1", check["check_id"], {"role": "base", "content": JUNIT.format(fail=""), "label": "run 1"})
    assert saved["kind"] == "junit" and saved["counts"]["passed"] == 3
    upload_report(store, "p1", check["check_id"], {"role": "candidate", "content": "SF:/w/app/a.py\nDA:2,1\nDA:3,0\nend_of_record\n"})
    loader = _loader({"rev_a": _zip({"app/a.py": "x = 1\n", "pyproject.toml": ""}),
                      "rev_b": _zip({"app/a.py": "x = 1\ny = 2\nz = 3\n", "pyproject.toml": "",
                                     "tests/test_a.py": "def test_a(client):\n    client.get('/orders/1')\n"})})
    result = verification(store, "p1", check["check_id"], loader=loader)
    assert result["counts"] == {"passed_once": 2, "behavior_changed": 0}
    assert result["change_coverage"]["rate"] == 0.5 and result["changed_files"] == 2
    assert [row["file"] for row in result["tests_to_run"]] == ["tests/test_a.py"]
    assert "raw" not in json.dumps(store.reports("p1", check["check_id"]))
    store.delete("p1", check["check_id"])
    assert store.reports("p1", check["check_id"]) == []


# --- Symfony gaps --------------------------------------------------------------------------------------

def test_symfony_gets_a_run_checklist_and_probe_hints_from_its_file_layout(tmp_path):
    files = {"composer.json": json.dumps({"require": {"symfony/framework-bundle": "7.1.*", "doctrine/orm": "^3"},
                                          "require-dev": {"doctrine/doctrine-fixtures-bundle": "^3"}}),
             "symfony.lock": "{}", "bin/console": "", "public/index.php": "<?php",
             ".env": "APP_ENV=dev\nAPP_SECRET=\nDATABASE_URL=postgresql://x\n",
             "migrations/Version1.php": "<?php", "src/DataFixtures/AppFixtures.php": "<?php",
             "src/Factory/OrderFactory.php": "<?php", "src/Form/OrderType.php": "<?php", "src/Kernel.php": "<?php"}
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    context = RevisionContext.from_directory(tmp_path)
    registry = default_registry()
    hints = [(h.kind, h.name) for h in registry.collect(Capability.RUN_HINTS, context).records if h.framework == "symfony"]
    assert hints == [("command", "composer install"), ("env", "APP_ENV"), ("env", "APP_SECRET"), ("env", "DATABASE_URL"),
                     ("command", "php bin/console doctrine:migrations:migrate --no-interaction"),
                     ("command", "php bin/console doctrine:fixtures:load --no-interaction"),
                     ("command", "php -S 127.0.0.1:8000 -t public"), ("port", "8000")]
    probe = [(h.kind, h.name) for h in registry.collect(Capability.PROBE_HINTS, context).records if h.framework == "symfony"]
    assert probe == [("seeder", "AppFixtures"), ("factory", "OrderFactory"), ("validation", "OrderType")]


def test_mutation_survivors_are_kept_with_line_mutator_and_replacement():
    """agent-written-test-checks spec clause 31 and Failure clause 4."""
    from bootstrap.verify import mutation_summary

    mutants = [{"status": "Survived", "mutatorName": "EqualityOperator", "replacement": "a <= b" + "x" * 200,
                "location": {"start": {"line": 7, "column": 3}}}, {"status": "Killed", "mutatorName": "BlockStatement"}]
    mutants += [{"status": "Survived", "mutatorName": "StringLiteral", "replacement": '""',
                 "location": {"start": {"line": n}}} for n in range(250)]
    stryker = reports.parse(json.dumps({"schemaVersion": "1", "files": {"src/a.js": {"mutants": mutants}}}))
    first = stryker["survivors"][0]
    assert (first["file"], first["line"], first["mutator"]) == ("src/a.js", 7, "EqualityOperator")
    assert len(first["replacement"]) == 120 and first["replacement"].startswith("a <= b")
    assert len(stryker["survivors"]) == 200 and stryker["files"]["src/a.js"]["survived"] == 251
    infection = reports.parse(json.dumps({"stats": {}, "killed": [], "escaped": [{"mutator": {
        "originalFilePath": "/x/src/A.php", "originalStartLine": 12, "mutatorName": "GreaterThan"},
        "diff": "--- Original\n+++ New\n@@ @@\n-        return $a > $b;\n+        return $a >= $b;\n"}]}))
    assert infection["survivors"] == [{"file": "/x/src/A.php", "line": 12, "mutator": "GreaterThan",
                                       "replacement": "return $a >= $b;"}]
    mutmut = reports.parse(json.dumps({"killed": 8, "survived": 2, "total": 10, "no_tests": 0}))
    assert mutmut["survivors"] == [] and "not available" in mutmut["survivors_note"]
    summary = mutation_summary([{"report_id": "r1", "role": "candidate", "kind": "mutation", "summary": stryker}])
    assert summary["survivors"][0]["line"] == 7
    old = mutation_summary([{"report_id": "r0", "role": "base", "kind": "mutation",
                             "summary": {"tool": "x", "files": {}, "totals": {}, "score": None}}])
    assert old["survivors"] == []
