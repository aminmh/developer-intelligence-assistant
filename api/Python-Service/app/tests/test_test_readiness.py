"""Do tests cover this code, before and after a change (@.archcore/test-bootstrapper/test-readiness.spec.md).

Real parsers read the sample repositories; the call graph, which needs a database, is given by each test.
"""

from __future__ import annotations

import io
import json
import zipfile
from types import SimpleNamespace

import pytest

from agent_tools import testing as tools
from agent_tools.types import ToolCallRejected, ToolContext
from bootstrap.ranking import names_file
from bootstrap.service import readiness, upload_report, verification
from bootstrap.verify import compare_tests, removed_lines, removed_unverified
from regression.service import RegressionUnavailable
from regression.store import RegressionStore

CONTEXT = ToolContext(workflow="chat", project_id="shop", revision_id="rev_a", commit_sha="a" * 40)
PRICES = "def total(amount):\n    if amount > 100:\n        return amount * 0.9\n    return amount\n"
TEST_PRICES = "from app.prices import total\n\n\ndef test_small():\n    assert total(50) == 50\n"
REPO = {"pyproject.toml": "[project]\nname='shop'\ndependencies=['pytest']\n", "app/__init__.py": "", "app/prices.py": PRICES,
        "app/mail.py": "def send(to):\n    return to\n", "tests/test_prices.py": TEST_PRICES,
        "README.md": "# shop\n", "deploy/run.sh": "echo\n"}


def _zip(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    return out.getvalue()


def _definitions(*names):
    return {name: {"symbol_id": name, "name": name, "file": file, "line": 1, "end_line": 4} for name, file in names}


def _loader(**archives):
    definitions = _definitions(("app.prices.total", "app/prices.py"), ("app.mail.send", "app/mail.py"))
    return lambda _project, revision: SimpleNamespace(
        archive_loader=lambda: _zip(archives[revision]), snapshot={"commit_sha": "b" * 40}, definitions=definitions)


def _graph(tests=None, **extra):
    """The impact engine's answer: ``tests`` maps a symbol to the test files that reach it."""
    def impact(_project, _revision, args):
        found = [path for symbol in args["symbols"] for path in (tests or {}).get(symbol, [])]
        return {"coverage": "complete", "tests": [{"fqn": "t", "path": path, "line": 1} for path in found], **extra}
    return impact


def _ask(paths=(), symbols=(), reports=(), impact=None, repo=REPO):
    return readiness("shop", "rev_a", paths=list(paths), symbols=list(symbols), reports=list(reports),
                     loader=_loader(rev_a=repo), impact=impact or _graph())


def _states(found):
    return {row["unit"]: row["state"] for row in found["units"]}


@pytest.mark.parametrize("reference,file,named", [
    ("app.prices", "app/prices.py", True), ("app.prices.total", "app/prices.py", True),
    ("app.prices.Cart.total", "app/prices.py", True), ("prices.total", "src/prices.py", True),
    ("shop.app.prices", "app/prices.py", True), ("app.prices.total", "backend/app/prices.py", True),
    ("app.pricing", "app/prices.py", False), ("app.prices.total", "other/app.py", False), ("schema", "a.py", False),
    ("app.prices", "app/__init__.py", False), ("app", "app/__init__.py", True), ("myapp.prices", "app/prices.py", False),
    ("App\\Services\\Cart", "app/Services/Cart.php", True), ("App\\Services\\Cart", "src/Services/Cart.php", True),
    ("App\\Cart", "src/Services/Cart.php", False), ("App\\Cart", "app/Cart.php", True), ("Cart", "app/Cart.php", False),
    ("src/cart.ts", "src/cart.ts", True), ("src/cart.ts", "web/src/cart.ts", False), ("/cart", "cart.py", False)])
def test_what_a_test_refers_to_is_matched_to_the_file_that_defines_it(reference, file, named):
    assert names_file(reference, file) is named


# --- before a change --------------------------------------------------------------------------------------

def test_each_planned_file_is_tested_or_has_no_tests_and_the_developer_is_asked():
    found = _ask(["app/prices.py", "app/mail.py"])
    assert _states(found) == {"app/prices.py": "tested", "app/mail.py": "no_tests_found"}
    assert found["units"][0]["tests"] == [{"file": "tests/test_prices.py", "why": ["imports this file"]}]
    assert found["answer"] == "no_tests_found" and found["question"] == "Do you want to write tests for this first?"
    ask = found["next_steps"][0]
    assert (ask["kind"], ask["who"]) == ("ask_developer", "developer") and "app/mail.py" in ask["detail"]
    assert "real users' data" in found["test_data"]


def test_a_test_that_reaches_two_planned_files_counts_for_both():
    calls = []

    def impact(project, revision, args):
        calls.append(args["symbols"])
        return _graph({"app.prices.total": ["tests/test_cart.py"], "app.mail.send": ["tests/test_cart.py"]})(project, revision, args)

    assert _ask(["app/prices.py", "app/mail.py"], impact=impact)["answer"] == "tested"
    assert calls == [["app.prices.total"], ["app.mail.send"]]


def test_what_dia_cannot_see_is_unknown_and_never_no_tests():
    reasons = {}
    for name, impact in {"partial": _graph(coverage="partial"), "truncated": _graph(truncated=True),
                         "unresolved": _graph(unresolved=[{"input": "app.mail.send", "reason": "not_found"}])}.items():
        row = _ask(["app/mail.py"], impact=impact)["units"][0]
        assert row["state"] == "unknown", name
        reasons[name] = row["reason"]
    assert "incomplete" in reasons["partial"] and "call graph" in reasons["unresolved"]

    def unavailable(*_args):
        raise RegressionUnavailable("The graph is down.")
    assert _ask(["app/mail.py"], impact=unavailable)["units"][0]["reason"] == "The graph is down."
    shell = _ask(["deploy/run.sh"])                       # a language DIA reads no tests of
    assert _states(shell) == {"deploy/run.sh": "unknown"} and shell["answer"] == "unknown" and shell["question"] is None
    assert shell["next_steps"][0]["kind"] == "look_for_tests"
    assert _states(_ask(symbols=["Nowhere::at_all"])) == {"Nowhere::at_all": "unknown"}


BROKEN = "from app.mail import send\n\n\ndef test_send(:\n    assert send(1) == 1\n"


def _facts_of(monkeypatch, files):
    """PHP facts as the PHP command-line tool exports them; the tool itself is not installed everywhere."""
    from agent.core import revision
    from agent.core.facts import PHP_FACTS_SCHEMA, PhpFacts

    monkeypatch.setattr(revision, "_default_loader", lambda _context: lambda language: PhpFacts(
        {"schema": PHP_FACTS_SCHEMA, "files": files}) if language == "php" else None)


def test_a_test_file_dia_could_not_read_is_unknown_and_named():
    row = _ask(["app/mail.py"], repo={**REPO, "tests/test_mail.py": BROKEN})["units"][0]
    assert row["state"] == "unknown" and "tests/test_mail.py: does not parse" in row["reason"]
    # The same for a symbol: the broken file is not in the call graph either.
    assert _states(_ask(symbols=["app.mail.send"], repo={**REPO, "tests/test_mail.py": BROKEN})) == {"app.mail.send": "unknown"}
    # A test that was found decides, and a broken file that is not a test hides none.
    assert _states(_ask(["app/prices.py"], repo={**REPO, "tests/test_mail.py": BROKEN})) == {"app/prices.py": "tested"}
    assert _states(_ask(["app/mail.py"], repo={**REPO, "app/old.py": "def x(:\n"})) == {"app/mail.py": "no_tests_found"}


def test_an_unread_javascript_test_speaks_for_javascript_only():
    repo = {**REPO, "package.json": '{"name": "shop", "devDependencies": {"jest": "29.0.0"}}', "web/cart.js": "export const a = 1;\n",
            "web/mail.test.js": "test('sends', () => { expect(( });\n"}
    script, python = _ask(["web/cart.js", "app/mail.py"], repo=repo)["units"]
    assert script["state"] == "unknown" and script["reason"].startswith("web/mail.test.js: has syntax")
    assert python["state"] == "no_tests_found"


def test_a_test_with_more_references_than_dia_keeps_is_unknown():
    many = {f"app/m{n}.py": f"def f{n}():\n    pass\n" for n in range(301)}
    wide = "".join(f"from app.m{n} import f{n}\n" for n in range(301)) + "\n\ndef test_all():\n    pass\n"
    row = _ask(["app/mail.py"], repo={**REPO, **many, "tests/test_wide.py": wide})["units"][0]
    assert row["state"] == "unknown" and row["reason"].startswith("tests/test_wide.py refers to more code")
    fits = wide.replace("from app.m300 import f300\n", "")
    assert _states(_ask(["app/mail.py"], repo={**REPO, **many, "tests/test_wide.py": fits})) == {"app/mail.py": "no_tests_found"}


def _pest(path, *classes):
    call = {"kind": "function", "name": "it", "args": [{"value": "works"}], "line": 1, "id": 1}
    named = {"kind": "function", "name": "expect", "args": [{"value": {"class": name}} for name in classes], "line": 2, "id": 2}
    return {"path": path, "classes": [], "calls": [call, named]}


def test_php_tests_are_read_past_400_files_and_a_broken_or_cut_one_is_unknown(monkeypatch):
    repo = {"composer.json": '{"require": {"php": "^8.2"}}', "app/Mail.php": "<?php\nnamespace App;\nclass Mail {}\n"}
    files = [_pest(f"tests/Feature/T{n:03}Test.php", "App\\Cart") for n in range(400)]
    ask = lambda rows: (_facts_of(monkeypatch, rows), _ask(["app/Mail.php"], repo=repo, impact=_graph()))[1]["units"][0]  # noqa: E731
    seen = ask([*files, _pest("tests/Feature/ZMailTest.php", "App\\Mail")])
    assert seen["state"] == "tested" and seen["tests"][0]["file"] == "tests/Feature/ZMailTest.php"
    broken = ask([{"path": "tests/MailTest.php", "parse_error": {"message": "Syntax error, line 3"}}])
    assert broken["state"] == "unknown" and "tests/MailTest.php: does not parse: Syntax error" in broken["reason"]
    cut = ask([_pest("tests/WideTest.php", *(f"App\\C{n}" for n in range(301)))])
    assert cut["state"] == "unknown" and "tests/WideTest.php refers to more code" in cut["reason"]


def test_routes_that_could_not_be_read_are_a_gap_and_a_plugin_without_routes_is_not(monkeypatch):
    from agent.core import evidence
    from agent.core.capability import Capability

    collect = evidence.collect_capabilities
    for kind, state in (("failed", "unknown"), ("not_provided", "no_tests_found")):
        def with_gap(*args, kind=kind):
            found = collect(*args)
            found[Capability.ROUTE_ANALYSIS].gaps.append({"framework": "flask", "kind": kind, "reason": "Flask failed."})
            return found
        monkeypatch.setattr(evidence, "collect_capabilities", with_gap)
        assert _ask(["app/mail.py"])["units"][0]["state"] == state, kind


def test_symbols_folders_new_files_and_documents():
    assert _states(_ask(symbols=["total"], impact=_graph({"app.prices.total": ["tests/test_prices.py"]}))) == {"total": "tested"}
    # Without the call graph, the test's own code names the function.
    assert _states(_ask(symbols=["total"])) == {"total": "tested"}
    folder = _ask(["./app/"])
    assert {"app/prices.py", "app/mail.py"} <= set(_states(folder))
    new = _ask(["app/coupons.py", "README.md"])
    assert new["new_files"] == ["app/coupons.py"] and new["left_out"] == ["README.md"] and new["units"] == []
    assert [step["kind"] for step in new["next_steps"]] == ["new_code", "after_change"]


def test_reports_show_missed_lines_and_surviving_mutants_of_the_planned_files():
    asked = _ask(["app/prices.py"])
    assert [(s["kind"], s["state"]) for s in asked["next_steps"]] == [("coverage", "todo"), ("mutation", "todo"), ("after_change", "todo")]
    lcov = "SF:/ci/shop/app/prices.py\nDA:1,1\nDA:2,1\nDA:3,0\nDA:4,1\nend_of_record\nSF:/ci/shop/app/mail.py\nDA:2,0\nend_of_record\n"
    stryker = json.dumps({"files": {"app/prices.py": {"mutants": [
        {"status": "Survived", "mutatorName": "EqualityOperator", "replacement": ">=", "location": {"start": {"line": 2}}}]}}})
    found = _ask(["app/prices.py"], reports=[{"content": lcov}, {"content": stryker}])
    row = found["units"][0]
    assert row["coverage"] == {"covered": 3, "missed": 1, "missed_lines": [3]}
    assert [(s["line"], s["mutator"]) for s in row["survivors"]] == [(2, "EqualityOperator")]
    steps = {step["kind"]: step for step in found["next_steps"]}
    assert "lines 3" in steps["coverage"]["detail"] and "app/prices.py:2" in steps["mutation"]["detail"]
    clean = _ask(["app/prices.py"], reports=[{"content": lcov.replace("DA:3,0", "DA:3,2")},
                                             {"content": stryker.replace("Survived", "Killed")}])
    assert {s["kind"]: s["state"] for s in clean["next_steps"]} == {"coverage": "done", "mutation": "done", "after_change": "todo"}
    totals = _ask(["app/prices.py"], reports=[{"content": json.dumps({"killed": 3, "survived": 0})}])
    assert {s["kind"]: s["state"] for s in totals["next_steps"]}["mutation"] == "todo" and totals["notes"]
    failing = _ask(["app/prices.py"], reports=[{"content": _junit(test_small=False)}])
    assert failing["failing_tests"] == ["test_small"]


# --- the same tests on both versions -----------------------------------------------------------------------

def _junit(owner="tests.test_prices", **tests):
    cases = "".join(f'<testcase classname="{owner}" name="{name}">{"" if ok else "<failure/>"}</testcase>' for name, ok in tests.items())
    return f"<testsuite>{cases}</testsuite>"


def _runs(*uploads):
    from bootstrap import reports

    out = []
    for role, text in uploads:
        summary = reports.parse(text)
        out.append({"report_id": "r", "kind": summary.pop("kind"), "role": role, "summary": summary})
    return out


def test_every_test_is_compared_across_the_two_versions():
    result = compare_tests(_runs(("base", _junit(same=True, broke=True, fixed=False, useless=False, gone=True, shaky=True)),
                                 ("candidate", _junit(same=True, broke=False, fixed=True, useless=False, new=True, shaky=True)),
                                 ("candidate", _junit(shaky=False))))
    assert {row["name"]: row["outcome"] for row in result["tests"]} == {
        "same": "pass_pass", "broke": "pass_fail", "fixed": "fail_pass", "useless": "fail_fail", "gone": "base_only",
        "new": "candidate_only", "shaky": "flaky"}
    assert result["tests"][0]["name"] == "broke" and result["counts"]["pass_fail"] == 1
    two = compare_tests(_runs(("base", _junit("A", test_x=True)), ("base", _junit("B", test_x=True)),
                              ("candidate", _junit("A", test_x=True)), ("candidate", _junit("B", test_x=False))))
    assert {row["owner"]: row["outcome"] for row in two["tests"]} == {"A": "pass_pass", "B": "pass_fail"}


def test_a_file_is_the_same_file_in_both_folders():
    case = '<testsuite><testcase classname="test" name="adds" file="{root}/web/cart.test.js"/></testsuite>'
    uploads = _runs(("base", case.format(root="/tmp/old")), ("candidate", case.format(root="/home/me/shop")))
    assert compare_tests(uploads, {"web/cart.test.js"})["counts"]["pass_pass"] == 1
    assert compare_tests(uploads)["counts"]["pass_pass"] == 0          # unknown files are not guessed to be the same


def test_removed_lines_need_coverage_of_the_old_version():
    assert removed_lines("a\nguard\n\nb\n", "a\nb\n") == {2}
    assert removed_lines("a\nb\n", "a\nB\n") == set() and removed_lines("a\n", None) == {1}
    covered = _runs(("base", "SF:/w/app/a.py\nDA:2,1\nend_of_record\n"))
    missed = _runs(("base", "SF:/w/app/a.py\nDA:2,0\nend_of_record\n"))
    assert removed_unverified({"app/a.py": {2}}, covered) == []
    assert removed_unverified({"app/a.py": {2}}, missed)[0]["lines"] == [2]
    assert "no coverage report of the old version" in removed_unverified({"app/a.py": {2}}, [])[0]["reason"]


# --- after a change ---------------------------------------------------------------------------------------

CHANGED = {**REPO, "app/prices.py": PRICES.replace("> 100", ">= 100")}
COVERED = "SF:/ci/app/prices.py\nDA:1,1\nDA:2,1\nDA:3,1\nDA:4,1\nend_of_record\n"
KILLED = json.dumps({"files": {"app/prices.py": {"mutants": [{"status": "Killed", "location": {"start": {"line": 2}}}]}}})


def _check(tmp_path, uploads=(), candidate=CHANGED, findings=(), section=True, base=REPO, **report):
    store = RegressionStore(tmp_path / "r.sqlite")
    check = store.create("shop", "rev_a", "rev_b")
    changes = {"test_changes": {"state": "done", "findings": list(findings)}} if section else {}
    store.save("shop", check["check_id"], state="done", report={**check["report"], **changes, **report})
    for role, content in uploads:
        upload_report(store, "shop", check["check_id"], {"role": role, "content": content})
    return store, check["check_id"], lambda s, p, c: verification(s, p, c, loader=_loader(rev_a=base, rev_b=candidate))


def _after(tmp_path, uploads=(), **options):
    """What the check of ``candidate`` against ``base`` answers."""
    store, check_id, verify = _check(tmp_path, uploads, **options)
    return verify(store, "shop", check_id)


GOOD = [("base", _junit(test_small=True, test_100=True)), ("candidate", _junit(test_small=True, test_100=True)),
        ("candidate", COVERED), ("candidate", KILLED)]


def test_no_difference_needs_every_piece_of_evidence(tmp_path):
    full = _after(tmp_path / "full", GOOD)
    assert (full["result"], full["reasons"]) == ("no_difference_found", [])
    assert {step["state"] for step in full["next_steps"]} == {"done"}
    survived = KILLED.replace("Killed", "Survived")
    without = {
        "no reports": [], "only the new version": GOOD[1:], "only the old version": [GOOD[0]],
        "no coverage": [*GOOD[:2], GOOD[3]], "no mutation": GOOD[:3],
        "a line not run": [*GOOD[:2], ("candidate", COVERED.replace("DA:2,1", "DA:2,0")), GOOD[3]],
        "a survivor": [*GOOD[:3], ("candidate", survived)],
        "a survivor elsewhere is fine, another file is not": [*GOOD[:3], ("candidate", KILLED.replace("prices", "mail"))],
        "totals only": [*GOOD[:3], ("candidate", json.dumps({"killed": 3, "survived": 0}))],
        "mutation of the old version": [*GOOD[:3], ("base", KILLED)],
        "a test on one version": [*GOOD, ("candidate", _junit(test_new=True))],
        "a flaky test": [*GOOD, ("base", _junit(test_small=False))],
        "a useless test": [*GOOD, ("base", _junit(bad=False)), ("candidate", _junit(bad=False))],
    }
    for name, uploads in without.items():
        found = _after(tmp_path / name.replace(" ", "_"), uploads)
        assert found["result"] == "not_verified" and found["reasons"], name
    weak = [{"signal": "test_removed", "confidence": "confirmed"}]
    assert _after(tmp_path / "weak", GOOD, findings=weak)["next_steps"][0]["kind"] == "weakened_tests"
    assert _after(tmp_path / "weak2", GOOD, findings=weak)["result"] == "not_verified"
    assert _after(tmp_path / "old_check", GOOD, section=False)["result"] == "not_verified"


def test_a_removed_guard_is_not_verified_until_the_old_version_ran_it(tmp_path):
    shorter = {**REPO, "app/prices.py": "def total(amount):\n    return amount\n"}
    found = _after(tmp_path / "a", GOOD, candidate=shorter)
    assert found["result"] == "not_verified" and found["unverified"][0]["lines"] == [2, 3]
    assert _after(tmp_path / "b", [*GOOD[:2], ("base", COVERED)], candidate=shorter)["result"] == "no_difference_found"


def test_a_changed_document_or_test_needs_no_coverage(tmp_path):
    candidate = {**CHANGED, "README.md": "# new\n", "tests/test_prices.py": TEST_PRICES + "\n# more\n"}
    assert _after(tmp_path / "a", GOOD, candidate=candidate)["result"] == "no_difference_found"
    assert _after(tmp_path / "b", GOOD, candidate={**CHANGED, "config.yml": "a: 1\n"})["result"] == "not_verified"


@pytest.mark.parametrize("old,new", [(True, False), (False, True)])
def test_a_changed_outcome_is_a_behavior_change_for_the_developer(tmp_path, old, new):
    found = _after(tmp_path, [("base", _junit(test_100=old)), ("candidate", _junit(test_100=new)), *GOOD[2:]])
    assert found["result"] == "behavior_changed"
    decide = next(step for step in found["next_steps"] if step["kind"] == "decide")
    assert decide["who"] == "developer" and ("rewritten" in decide["detail"]) == new


def test_a_differing_replay_is_a_behavior_change_and_replay_is_only_suggested(tmp_path):
    routes = [{"method": "GET", "path": "/cart", "handler_path": "app/prices.py"}]
    assert _after(tmp_path / "a", GOOD, replay={"differing": 1})["result"] == "behavior_changed"
    kinds = lambda found: {step["kind"]: step for step in found["next_steps"]}      # noqa: E731
    replay = kinds(_after(tmp_path / "b", [], routes=routes))["replay"]
    assert (replay["who"], replay["state"]) == ("developer", "optional") and "GET /cart" in replay["detail"]
    covered = _after(tmp_path / "c", GOOD, routes=routes)          # test_prices imports the handler and ran on both
    assert "replay" not in kinds(covered) and covered["result"] == "no_difference_found"


def test_without_tests_the_first_step_is_to_write_them_against_the_old_version(tmp_path):
    bare = {key: value for key, value in CHANGED.items() if not key.startswith("tests/")}
    step = _after(tmp_path / "a", candidate=bare)["next_steps"][0]
    assert step["kind"] == "compare_versions" and "write them against the old version first" in step["detail"]
    assert "bbbbbbbbbbbb" in step["detail"] and "git worktree" in step["detail"]
    gap = {"state": "done", "findings": [], "gaps": [{"language": "python", "file": "tests/test_x.py", "reason": "does not parse"}]}
    unread = _after(tmp_path / "d", candidate=bare, section=False, test_changes=gap)["next_steps"][0]["detail"]
    assert "could not read all of them" in unread and "write them against the old version first" in unread
    assert "No existing tests" not in unread
    existing = _after(tmp_path / "b")["next_steps"][0]
    assert "tests/test_prices.py" in existing["detail"]
    new = _after(tmp_path / "c", candidate={**CHANGED, "app/coupons.py": "def apply():\n    return 1\n"})
    assert "app/coupons.py" in next(s for s in new["next_steps"] if s["kind"] == "new_code")["detail"]


# --- following imports -----------------------------------------------------------------------------------

CART = ("from app.prices import total\n\nLIMIT = 100\n\n\nclass Cart:\n    def __init__(self, items):\n        self.items = items\n\n"
        "    def size(self):\n        return len(self.items)\n\n    def checkout(self):\n        return total(sum(self.items))\n")
TEST_CART = "from app.cart import Cart\n\n\ndef test_checkout():\n    assert Cart([50]).checkout() == 50\n"
SHOP = {**{key: value for key, value in REPO.items() if key != "tests/test_prices.py"}, "app/cart.py": CART, "tests/test_cart.py": TEST_CART}
NAMES = _definitions(("app\\prices\\total", "app/prices.py"), ("app\\mail\\send", "app/mail.py"), ("app\\cart\\Cart::__init__", "app/cart.py"),
                     ("app\\cart\\Cart::size", "app/cart.py"), ("app\\cart\\Cart::checkout", "app/cart.py"))
SPANS = {"__init__": (7, 8), "size": (10, 11), "checkout": (13, 14)}


def _follow(repo, paths=(), symbols=(), reports=(), definitions=NAMES):
    """The question as DIA gets it for Python and JavaScript: the call graph says it is complete and names no test."""
    rows = {name: {**row, **dict(zip(("line", "end_line"), SPANS.get(name.rsplit("::", 1)[-1], (row["line"], row["end_line"]))))}
            for name, row in definitions.items()}
    return readiness("shop", "rev_a", paths=list(paths), symbols=list(symbols), reports=list(reports), impact=_graph(),
                     loader=lambda *_: SimpleNamespace(archive_loader=lambda: _zip(repo), snapshot={}, definitions=rows))


def _row(*args, **kwargs):
    return _follow(*args, **kwargs)["units"][0]


def test_a_test_is_found_through_the_files_it_imports():
    prices = _row(SHOP, ["app/prices.py"])
    assert prices["state"] == "tested"
    assert prices["tests"] == [{"file": "tests/test_cart.py", "why": ["reaches this code through app/cart.py"]}]
    assert _states(_follow(SHOP, ["app/mail.py"])) == {"app/mail.py": "no_tests_found"}      # nothing imports it


@pytest.mark.parametrize("symbol,state", [
    ("total", "tested"), ("app.prices.total", "tested"), ("Cart.checkout", "tested"), ("Cart::checkout", "tested"),
    ("app.cart.Cart.checkout", "tested"), ("app\\cart\\Cart::checkout", "tested"), ("app/cart.Cart.checkout()", "tested"),
    ("Cart", "tested"), ("app.cart.Cart", "tested"), ("Cart.size", "unknown"), ("app.cart.LIMIT", "unknown"),
    ("app.mail.send", "no_tests_found"), ("Cart.refund", "unknown"), ("art.checkout", "unknown")])
def test_a_symbol_is_found_however_its_name_is_written(symbol, state):
    row = _row(SHOP, symbols=[symbol])
    assert row["state"] == state
    assert (row["file"] is None) == (symbol in ("Cart.refund", "art.checkout"))


def test_a_test_that_only_loads_the_code_is_named_and_not_counted():
    built = {**SHOP, "tests/test_cart.py": TEST_CART.replace("Cart([50]).checkout() == 50", "Cart([50]).size() == 1")}
    found = _follow(built, ["app/prices.py"])
    row = found["units"][0]
    assert row["state"] == "unknown" and row["may_test"] == ["tests/test_cart.py"] and row["tests"] == []
    assert row["reason"].startswith("tests/test_cart.py loads this code, but DIA cannot tell")
    assert found["question"] is None and "Run tests/test_cart.py with coverage" in found["next_steps"][0]["detail"]


@pytest.mark.parametrize("mock", [
    "from unittest.mock import patch\n@patch('app.cart.total')\n", "import app.cart\nfrom unittest.mock import patch\n@patch.object(app.cart, 'total')\n",
    "from unittest.mock import patch\n@patch('app.prices.total')\n"])
def test_code_a_test_replaces_with_a_mock_is_not_tested_by_it(mock):
    head, body = TEST_CART.split("\n\n\n")
    repo = {**SHOP, "tests/test_cart.py": f"{head}\n{mock}{body}"}
    assert _states(_follow(repo, ["app/prices.py"], ["Cart.checkout"])) == {"app/prices.py": "unknown", "Cart.checkout": "tested"}


@pytest.mark.parametrize("cart,why", [
    ("import importlib\n\n\ndef load(name):\n    return importlib.import_module(name)\n\n\nclass Cart:\n    def checkout(self):\n        return 50\n",
     "app/cart.py imports a module by a computed name (line 5)"),
    ("class Cart:\n    def checkout(self:\n", "app/cart.py does not parse")])
def test_an_import_dia_cannot_follow_is_unknown_and_never_no_tests(cart, why):
    row = _row({**SHOP, "app/cart.py": cart}, ["app/mail.py"])
    assert row["state"] == "unknown" and row["reason"].startswith(why)
    # Outside the code the tests load, it hides nothing.
    assert _states(_follow({**SHOP, "app/other.py": cart}, ["app/mail.py"])) == {"app/mail.py": "no_tests_found"}


def test_fixtures_star_imports_and_package_names_are_followed():
    repo = {**SHOP, "app/__init__.py": "from .cart import *\n",
            "tests/conftest.py": "import pytest\nfrom app import Cart\n\n\n@pytest.fixture\ndef cart():\n    return Cart([50])\n",
            "tests/test_cart.py": "def test_checkout(cart):\n    assert cart.checkout() == 50\n"}
    row = _row(repo, ["app/prices.py"])
    assert row["tests"] == [{"file": "tests/test_cart.py", "why": ["reaches this code through tests/conftest.py → app/cart.py"]}]


def test_a_test_that_calls_a_route_leads_to_the_code_behind_it():
    repo = {**SHOP, "pyproject.toml": "[project]\nname='shop'\ndependencies=['fastapi', 'pytest']\n",
            "app/main.py": "from fastapi import FastAPI\nfrom app.cart import Cart\n\napp = FastAPI()\n\n\n@app.get('/checkout')\ndef checkout():\n    return Cart([1]).checkout()\n",
            "tests/test_api.py": "import httpx\n\n\ndef test_api():\n    assert httpx.get('/checkout').status_code == 200\n"}
    del repo["tests/test_cart.py"]
    row = _row(repo, ["app/prices.py"])
    assert row["tests"] == [{"file": "tests/test_api.py", "why": ["reaches this code through app/main.py → app/cart.py"]}]


SCRIPTS = {"package.json": '{"name": "shop", "devDependencies": {"vitest": "2.0.0"}}', "src/prices.ts": "export function total(amount: number) {\n  return amount;\n}\n",
           "src/cart.ts": "import { total } from '@/index';\nexport class Cart {\n  constructor(private items: number[]) {}\n  size() { return this.items.length; }\n"
                          "  checkout() {\n    return total(this.items[0]);\n  }\n}\n",
           "src/index.ts": "export { total } from './prices';\n", "src/mail.ts": "export const send = () => 1;\n",
           "src/Basket.vue": "<script setup lang=\"ts\">\nimport { Cart } from './cart';\nconst sum = new Cart([1]).checkout();\n</script>\n<template><b>{{ sum }}</b></template>\n",
           "tests/cart.test.ts": "import { expect, test } from 'vitest';\nimport { Cart } from '../src/cart';\ntest('pays', () => { expect(new Cart([1]).checkout()).toBe(1); });\n"}


@pytest.mark.parametrize("test_file,state,why", [
    (None, "tested", "reaches this code through src/cart.ts"),
    ("import Basket from '../src/Basket.vue';\nimport { mount } from '@vue/test-utils';\ntest('shows', () => { mount(Basket); });\n", "tested",
     "reaches this code through src/Basket.vue → src/cart.ts"),
    ("import { Cart } from '../src/cart';\ntest('counts', () => { new Cart([1]).size(); });\n", "unknown", None),
    ("import { Cart } from '../src/cart';\nvi.mock('../src/prices');\ntest('pays', () => { new Cart([1]).checkout(); });\n", "unknown", None),
    ("test('pays', async () => { const { Cart } = await import(`../src/cart.ts?${Date.now()}`); new Cart([1]).checkout(); });\n", "unknown", None),
    ("test('pays', async () => { await import(process.env.FILE); });\n", "unknown", None),
    ("test('adds', () => { 1 + 1; });\n", "no_tests_found", None)])
def test_javascript_tests_are_found_through_the_files_they_import(test_file, state, why):
    row = _row({**SCRIPTS, **({"tests/cart.test.ts": test_file} if test_file else {})}, ["src/prices.ts"],
               definitions=_definitions(("src/prices.total", "src/prices.ts")))
    assert row["state"] == state, row
    assert [reason for test in row["tests"] for reason in test["why"]] == ([why] if why else [])


def test_a_javascript_file_no_test_loads_has_no_tests_and_a_symbol_is_found():
    names = _definitions(("src/prices.total", "src/prices.ts"), ("src/cart.Cart::checkout", "src/cart.ts"), ("src/cart.Cart::size", "src/cart.ts"))
    found = _follow(SCRIPTS, ["src/mail.ts"], ["total", "Cart.checkout", "Cart.size", "send"], definitions=names)
    assert _states(found)["total"] == _states(found)["Cart.checkout"] == "tested"
    assert _states(found)["Cart.size"] == "unknown" and _states(found)["send"] == "unknown"      # not in the call graph


def test_a_script_with_syntax_dia_cannot_read_may_hide_an_import():
    names = _definitions(("src/mail.send", "src/mail.ts"))
    row = _row({**SCRIPTS, "src/cart.ts": SCRIPTS["src/cart.ts"] + "const = ;\n"}, ["src/mail.ts"], definitions=names)
    assert row["state"] == "unknown" and row["reason"].startswith("src/cart.ts has syntax")
    assert _states(_follow(SCRIPTS, ["src/mail.ts"], definitions=names)) == {"src/mail.ts": "no_tests_found"}


def _cobertura(file, hit, missed=()):
    lines = "".join(f'<line number="{n}" hits="1"/>' for n in hit) + "".join(f'<line number="{n}" hits="0"/>' for n in missed)
    return [{"content": f'<?xml version="1.0"?><coverage line-rate="1"><packages><package name="p"><classes><class name="c" filename="{file}">'
                        f'<lines>{lines}</lines></class></classes></package></packages></coverage>'}]


def test_a_coverage_report_that_shows_the_code_ran_makes_it_tested():
    alone = {**SHOP, "tests/test_cart.py": "def test_nothing():\n    pass\n"}
    row = _row(alone, ["app/prices.py"], reports=_cobertura("app/prices.py", [1, 2, 4], [3]))
    assert row["state"] == "tested" and row["reason"] == "Your coverage report shows that tests run this code."
    # Importing a file runs its ``def`` lines; that is no test of it.
    assert _row(alone, ["app/prices.py"], reports=_cobertura("app/prices.py", [1], [2, 3, 4]))["state"] == "no_tests_found"
    report = _cobertura("/work/shop/app/cart.py", [1, 3, 6, 7, 8, 10, 11, 13], [14])
    assert _states(_follow(alone, symbols=["Cart.size", "Cart.checkout", "Cart"], reports=report)) == {
        "Cart.size": "tested", "Cart.checkout": "no_tests_found", "Cart": "tested"}


def test_an_empty_file_is_left_out():
    found = _follow(SHOP, ["app"])
    assert [row["unit"] for row in found["units"]] == ["app/cart.py", "app/mail.py", "app/prices.py"]
    assert _follow(SHOP, ["app/__init__.py"])["left_out"] == ["app/__init__.py"]


def test_the_nearest_tests_come_first_and_the_list_is_cut():
    many = {f"tests/test_a{n:02}.py": TEST_CART for n in range(30)}
    row = _row({**SHOP, **many, "tests/test_z.py": TEST_PRICES}, ["app/prices.py"])
    assert row["tests"][0]["file"] == "tests/test_z.py" and len(row["tests"]) == 25 and row["more_tests"] == 7


def test_an_app_in_a_folder_is_named_from_the_root_and_the_rest_is_unknown():
    repo = {**{f"api/{name}": text for name, text in SHOP.items()}, "tools/build.py": "def build():\n    return 1\n"}
    names = {name: {**row, "file": "api/" + row["file"]} for name, row in NAMES.items()}
    found = _follow(repo, ["api/app/prices.py", "api/app/mail.py", "tools/build.py", "api/app/nowhere.py"], ["Cart.checkout"], definitions=names)
    assert _states(found) == {"api/app/prices.py": "tested", "api/app/mail.py": "no_tests_found", "tools/build.py": "unknown", "Cart.checkout": "tested"}
    assert found["units"][0]["tests"] == [{"file": "api/tests/test_cart.py", "why": ["reaches this code through api/app/cart.py"]}]
    assert "here api. This file is outside it" in found["units"][2]["reason"] and found["new_files"] == ["api/app/nowhere.py"]
    ran = _follow(repo, ["api/app/mail.py"], definitions=names, reports=_cobertura("app/mail.py", [2]))
    assert _states(ran) == {"api/app/mail.py": "tested"}                      # a report names files from the app's folder


def _compare(tmp_path, base, **options):
    changed = {path: text.replace("> 100", ">= 100") for path, text in base.items()}
    found = _after(tmp_path, base=base, candidate=options.pop("candidate", changed), **options)
    return found, next(step["detail"] for step in found["next_steps"] if step["kind"] == "compare_versions")


def test_after_a_change_tests_are_found_through_the_files_they_import(tmp_path):
    found, step = _compare(tmp_path / "a", SHOP)
    assert found["tests_to_run"] == [{"file": "tests/test_cart.py", "why": ["reaches app/prices.py through app/cart.py"]}]
    assert step.startswith("Use tests/test_cart.py.")
    found, step = _compare(tmp_path / "b", {**SHOP, "tests/test_cart.py": TEST_CART.replace("checkout() == 50", "size() == 1")})
    assert found["tests_to_run"] == [] and "No existing tests" not in step
    assert step.startswith("tests/test_cart.py loads the changed code, but DIA cannot tell whether it runs it.")
    loads = "import importlib, os\n\n\ndef test_any():\n    importlib.import_module(os.environ['CASE'])\n"
    _found, step = _compare(tmp_path / "c", {**SHOP, "tests/test_cart.py": loads})
    assert step.startswith("DIA found no tests for this change but could not read all of them.")
    _found, step = _compare(tmp_path / "d", {**SHOP, "tests/test_cart.py": "def test_nothing():\n    pass\n"})
    assert step.startswith("No existing tests reach this change")


def test_a_change_outside_the_app_dia_reads_is_never_no_difference(tmp_path):
    base = {**{f"api/{name}": text for name, text in REPO.items()}, "tools/build.py": "def build():\n    return 1\n", "notes.md": "a"}
    after = {**base, "tools/build.py": "def build():\n    return 2\n", "notes.md": "b"}
    found, step = _compare(tmp_path, base, candidate=after, uploads=GOOD)
    assert found["result"] == "not_verified" and [row["file"] for row in found["unverified"]] == ["tools/build.py"]
    assert any("here api. " in note and note.endswith("outside it: tools/build.py.") for note in found["notes"])
    steps = {step["kind"]: step for step in found["next_steps"]}
    assert "new_code" not in steps and steps["mutation"]["state"] == "todo" and "tools/build.py" in steps["mutation"]["detail"]


# --- the tool --------------------------------------------------------------------------------------------

def test_the_tool_answers_before_and_after_and_stores_nothing_before(tmp_path):
    store, check_id, verify = _check(tmp_path, GOOD)
    count = len(store.reports("shop", check_id))
    ready = lambda project, revision, **what: readiness(project, revision, **what, loader=_loader(rev_a=REPO), impact=_graph())  # noqa: E731
    before = tools.test_readiness({"paths": ["app/prices.py"], "reports": [{"content": COVERED}]}, CONTEXT, store=store, ready=ready)
    assert (before["state"], before["when"], before["answer"], before["revision_id"]) == ("done", "before", "tested", "rev_a")
    assert len(store.reports("shop", check_id)) == count
    after = tools.test_readiness({"check_id": check_id}, CONTEXT, store=store, verify=verify)
    assert (after["when"], after["result"], after["check_id"]) == ("after", "no_difference_found", check_id)
    assert after["comparison"]["counts"]["pass_pass"] == 2 and "does not prove" in after["meaning"]
    json.dumps([before, after])


def test_the_tool_refuses_unclear_questions_and_never_says_no_tests_for_an_unindexed_commit(tmp_path):
    store = RegressionStore(tmp_path / "r.sqlite")
    for args in ({}, {"paths": ["a.py"], "check_id": "rc_1"}, {"check_id": "rc_1", "reports": [{"content": "x"}]}):
        with pytest.raises(ToolCallRejected):
            tools.test_readiness(args, CONTEXT, store=store)
    with pytest.raises(ToolCallRejected):
        tools.test_readiness({"paths": ["app/prices.py"], "reports": [{"content": "nonsense"}]}, CONTEXT,
                             ready=lambda p, r, **w: readiness(p, r, **w, loader=_loader(rev_a=REPO), impact=_graph()))
    lost = tools.test_readiness({"paths": ["a.py"]}, ToolContext(workflow="chat", project_id="shop", revision_id=None, commit_sha="c"))
    assert (lost["state"], lost["answer"]) == ("not_indexed", "unknown")
    pending = store.create("shop", "rev_a", "rev_b")["check_id"]
    assert tools.test_readiness({"check_id": pending}, CONTEXT, store=store)["result"] == "not_verified"
