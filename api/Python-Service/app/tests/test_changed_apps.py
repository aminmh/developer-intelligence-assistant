"""A repository with several applications: every check that knows which files changed reads each application that
holds one of them (@.archcore/regression/changed-apps-are-read.adr.md)."""

import json
from types import SimpleNamespace

import pytest

from agent.core.capability import Capability
from agent.core.records import CodeRoleRecord, ModuleRecord, TestRecord
from agent.core.registry import CapabilityCollection
from agent.core.revision import application_folders, folder_of, main_application
from bootstrap.app_reports import root_paths, rooted_reports
from bootstrap.service import readiness as _before
from bootstrap.verify import tests_to_run as select_tests
from regression import replay_service
from regression.changed_apps import (
    AppTests, apps_of, changed_apps, from_app, from_root, names_of, open_apps)
from regression.inferred_contract import infer
from regression.service import _checklist, _package_upgrades, _revision_evidence, finish_static
from regression.structure_diff import module_of
from tests.test_test_readiness import PRICES, REPO, TEST_PRICES, _after, _cobertura, _graph, _junit, _states, _zip
from testguard.service import check_revisions

API = {"pyproject.toml": "[project]\nname='api'\ndependencies=['fastapi', 'pytest']\n",
       "app/__init__.py": "", "app/prices.py": PRICES, "tests/test_prices.py": TEST_PRICES,
       "app/orders.py": "from fastapi import FastAPI\n\napp = FastAPI()\n\n\n@app.get('/orders')\ndef orders():\n    return []\n"}
WEB = {"package.json": json.dumps({"name": "web", "devDependencies": {"vitest": "3.0.0"}}),
       "src/cart.js": "export function total(amount) {\n  return amount > 100 ? amount * 0.9 : amount\n}\n",
       "src/cart.test.js": "import { expect, test } from 'vitest'\nimport { total } from './cart'\n\n"
                           "test('small', () => { expect(total(50)).toBe(50) })\n",
       "src/orders.test.js": "import { expect, test, vi } from 'vitest'\n\ntest('orders', async () => {\n"
                             "  vi.stubGlobal('fetch', async () => ({ json: async () => [] }))\n"
                             "  expect(await (await fetch('/orders')).json()).toEqual([])\n})\n"}
WORKER = {"pyproject.toml": "[project]\nname='worker'\ndependencies=['pytest']\n", "app/__init__.py": "", "app/prices.py": PRICES}


def _repo(wrapper="", **apps):
    return {f"{wrapper}{folder}/{name}": text for folder, files in apps.items() for name, text in files.items()}


SHOP = {**_repo(api=API, web=WEB), "README.md": "# shop\n"}


def _edit(repo, *paths, old="> 100", new=">= 100"):
    changed = {**repo, **{path: repo[path].replace(old, new) for path in paths}}
    assert all(changed[path] != repo[path] for path in paths)
    return changed


def _revision(files, definitions=None):
    return SimpleNamespace(archive_loader=lambda: _zip(files), snapshot={}, definitions=definitions or {})


def _ask(repo, paths=(), symbols=(), reports=(), definitions=None):
    return _before("shop", "rev_a", paths=list(paths), symbols=list(symbols), reports=list(reports), impact=_graph(),
                   loader=lambda *_: _revision(repo, definitions or _names(*(
                       (file.rsplit(".", 1)[0].replace("/", "\\") + "\\run", file) for file in repo if file.endswith((".py", ".js"))))))


def _names(*names):
    return {f"{file}:{name}": {"symbol_id": f"{file}:{name}", "name": name, "file": file, "line": 1, "end_line": 4} for name, file in names}


# --- which applications --------------------------------------------------------------------------------------

@pytest.mark.parametrize("names,folders,main", [
    (["composer.json", "web/package.json"], [""], ""),
    (["api/composer.json", "web/package.json", "web/packages/ui/package.json"], ["api/", "web/"], "api/"),
    (["shop/api/go.mod", "shop/web/package.json"], ["shop/api/", "shop/web/"], "shop/api/"),
    (["web/package.json", "ml/requirements.txt", "web/tools/requirements.txt"], ["ml/", "web/"], "web/"),
    (["api/composer.json", "tests/app/composer.json", "docs/package.json"], ["api/"], "api/"),
    (["run.sh"], [], ""),
])
def test_the_applications_of_a_repository(names, folders, main):
    assert (application_folders(names), main_application(names)) == (folders, main)


def test_a_file_belongs_to_the_innermost_application():
    assert folder_of("api/web/a.js", ["api/", "api/web/"]) == "api/web/" and folder_of("tools/a.py", ["api/"]) is None


def test_the_applications_with_changed_files_are_read_the_most_changed_first():
    after = {**_edit(SHOP, "api/app/prices.py", "web/src/cart.js"), "web/src/new.js": "", "tools/a.py": ""}
    apps = changed_apps(_zip(SHOP), _zip(after))
    assert (apps.folders, apps.every, apps.outside) == (("web/", "api/"), ("api/", "web/"), ("tools/a.py",))
    only = changed_apps(_zip(SHOP), _zip(_edit(SHOP, "web/src/cart.js")))
    assert (only.folders, only.unread) == (("web/",), ["api/"])
    assert changed_apps(_zip(SHOP), _zip({**SHOP, "README.md": "new"})).folders == ("api/",)       # none: the main one
    gone = {name: text for name, text in SHOP.items() if not name.startswith("web/")}
    assert changed_apps(_zip(SHOP), _zip(gone)).folders == changed_apps(_zip(gone), _zip(SHOP)).folders == ("web/",)


def test_the_folder_a_git_archive_adds_is_left_out_of_every_name():
    base = {f"shop/{name}": text for name, text in SHOP.items()}
    apps = changed_apps(_zip(base), _zip(_edit(base, "shop/api/app/prices.py")))
    assert (apps.wrapper, apps.folders, apps.changed) == ("shop/", ("api/",), ("api/app/prices.py",))
    with open_apps(_zip(base), apps) as contexts:
        assert "app/prices.py" in contexts["api/"].files and contexts["api/"].root_prefix == "shop/api/"


def test_a_name_that_leads_out_of_the_archive_is_no_application():
    bad = {**REPO, "../out/package.json": "{}", "/abs/package.json": "{}"}
    apps = changed_apps(_zip(REPO), _zip(bad))
    assert apps.every == ("",) and apps.changed == ()


def test_at_most_eight_applications_are_read_and_the_rest_is_named():
    names = [f"p{number}/package.json" for number in range(10)]
    apps = apps_of(names, names)
    assert len(apps.folders) == 8 and apps.outside == ("p8/package.json", "p9/package.json")


def test_an_application_does_not_read_the_ones_below_it():
    files = {"requirements.txt": "", "a.py": "", "web/package.json": "{}", "web/b.js": ""}
    apps = apps_of(["a.py", "web/b.js"], list(files))
    with open_apps(_zip(files), apps) as contexts:
        for folder, context in contexts.items():
            assert all(folder_of(folder + file, apps.every) == folder for file in context.files)


def test_records_are_named_from_the_root_and_back():
    role = from_root(CodeRoleRecord("x", "test", "tests/", "phpunit.xml"), "api/")
    assert (role.pattern, role.source) == ("api/tests/", "api/phpunit.xml")
    tests = [TestRecord("pytest", "tests/a.py", "tests", ("t",))]
    assert from_app([from_root(tests[0], "api/")], "api/", ["api/", "web/"]) == tests
    assert from_app([from_root(tests[0], "api/")], "web/", ["api/", "web/"]) == []


# --- before a change -----------------------------------------------------------------------------------------

def test_each_file_is_judged_by_the_tests_of_its_own_application():
    found = _ask(SHOP, ["api/app/prices.py", "web/src/cart.js", "api/app/orders.py"])
    assert _states(found) == {"api/app/prices.py": "tested", "web/src/cart.js": "tested", "api/app/orders.py": "no_tests_found"}
    assert [row["tests"][0]["file"] for row in found["units"][:2]] == ["api/tests/test_prices.py", "web/src/cart.test.js"]
    assert found["notes"] == []
    alone = _ask(SHOP, ["api/app/orders.py"])                      # the front end's fake /orders is not its test
    assert _states(alone) == {"api/app/orders.py": "no_tests_found"} and "web may have tests" in alone["notes"][0]


def test_same_named_files_of_two_applications_keep_their_own_tests_and_reports():
    repo = _repo(api=API, worker={**WORKER, "tests/test_other.py": "def test_nothing():\n    pass\n"})
    found = _ask(repo, ["worker/app/prices.py", "api/app/prices.py"])
    assert _states(found) == {"worker/app/prices.py": "no_tests_found", "api/app/prices.py": "tested"}
    ran = _ask(repo, ["worker/app/prices.py"], reports=_cobertura("/ci/worker/app/prices.py", [2]))
    assert _states(ran) == {"worker/app/prices.py": "tested"}
    unclear = _ask(repo, ["worker/app/prices.py"], reports=_cobertura("app/prices.py", [2]))
    assert _states(unclear) == {"worker/app/prices.py": "no_tests_found"}
    assert any(note.startswith("A report names app/prices.py, which exists in several apps") for note in unclear["notes"])


def test_a_symbol_leads_to_its_application():
    names = _names(("app\\prices\\total", "shop/api/app/prices.py"), ("cart\\total", "shop/web/src/cart.js"))
    repo = {f"shop/{name}": text for name, text in SHOP.items()}
    found = _ask(repo, ["shop/web/src/cart.js"], ["app.prices.total"], definitions=names)
    assert [(row["unit"], row["file"], row["state"]) for row in found["units"]] == [
        ("web/src/cart.js", "web/src/cart.js", "tested"), ("app.prices.total", "api/app/prices.py", "tested")]
    constant = {**SHOP, "web/src/limits.js": "export const LIMIT = 100\n"}
    assert _ask(constant, symbols=["limits.LIMIT"])["units"][0]["file"] == "web/src/limits.js"


def test_tests_kept_beside_the_application_are_unknown_not_missing():
    repo = {"src/pyproject.toml": API["pyproject.toml"], "src/app/prices.py": PRICES, "tests/test_prices.py": TEST_PRICES,
            "src/tests/test_other.py": "def test_nothing():\n    pass\n"}
    row = _ask(repo, ["src/app/prices.py"])["units"][0]
    assert row["state"] == "unknown" and row["reason"].startswith("tests/test_prices.py is in no app folder")
    other = {**{name: text for name, text in repo.items() if name != "tests/test_prices.py"}, "tools/tests/test_x.py": TEST_PRICES}
    assert _ask(other, ["src/app/prices.py"])["units"][0]["state"] == "no_tests_found"


# --- after a change ------------------------------------------------------------------------------------------

def _lcov(path):
    return ("candidate", f"SF:{path}\n" + "".join(f"DA:{line},1\n" for line in range(1, 5)) + "end_of_record\n")


def _mutants(path, status="Killed"):
    return ("candidate", json.dumps({"files": {path: {"mutants": [{"status": status, "location": {"start": {"line": 2}}}]}}}))


BOTH = _edit(SHOP, "api/app/prices.py", "web/src/cart.js")
PASSED = [("base", _junit(a=True)), ("candidate", _junit(a=True))]


def test_a_change_in_two_applications_needs_evidence_for_both(tmp_path):
    full = [*PASSED, _lcov("app/prices.py"), _lcov("/ci/web/src/cart.js"), _mutants("app/prices.py"), _mutants("src/cart.js")]
    found = _after(tmp_path / "full", full, base=SHOP, candidate=BOTH)
    assert (found["result"], found["reasons"]) == ("no_difference_found", [])
    assert {row["file"] for row in found["change_coverage"]["files"]} == {"api/app/prices.py", "web/src/cart.js"}
    assert {row["file"] for row in found["tests_to_run"]} == {"api/tests/test_prices.py", "web/src/cart.test.js"}
    assert any(note.startswith("The change touches 2 apps: api, web.") for note in found["notes"])
    for missing in range(2, 6):
        part = _after(tmp_path / str(missing), full[:missing] + full[missing + 1:], base=SHOP, candidate=BOTH)
        assert part["result"] == "not_verified", missing
    alive = _after(tmp_path / "alive", [*full, _mutants("src/cart.js", "Survived")], base=SHOP, candidate=BOTH)
    assert alive["result"] == "not_verified" and alive["mutation"]["changed_lines"]["rows"][0]["file"] == "web/src/cart.js"


def test_a_report_that_fits_two_applications_proves_nothing(tmp_path):
    base = _repo(api=API, worker=WORKER)
    after = _edit(base, "api/app/prices.py", "worker/app/prices.py")
    unclear = _after(tmp_path / "a", [*PASSED, _lcov("app/prices.py"), _mutants("app/prices.py")], base=base, candidate=after)
    assert unclear["result"] == "not_verified" and {row["file"] for row in unclear["unverified"]} == {"api/app/prices.py", "worker/app/prices.py"}
    one = _after(tmp_path / "c", [*PASSED, _lcov("app/prices.py"), _mutants("app/prices.py")], base=base, candidate=_edit(base, "api/app/prices.py"))
    assert one["result"] == "not_verified" and any("exists in several apps" in note for note in one["notes"])
    clear = [_lcov("api/app/prices.py"), _lcov("worker/app/prices.py"), _mutants("api/app/prices.py"), _mutants("worker/app/prices.py")]
    assert _after(tmp_path / "b", [*PASSED, *clear], base=base, candidate=after)["result"] == "no_difference_found"


def test_the_reports_other_files_tell_whose_file_it_is():
    names = {"api/app/prices.py", "worker/app/prices.py", "api/app/orders.py"}
    assert root_paths(["app/prices.py", "app/orders.py"], names, ["api/", "worker/"])["app/prices.py"] == "api/app/prices.py"
    assert root_paths(["app/prices.py"], names, ["api/", "worker/"]) == {}
    totals = {"kind": "mutation", "role": "candidate", "summary": {"files": {}, "survivors_note": "totals only", "totals": {}}}
    named = {"kind": "mutation", "role": "candidate", "summary": {"files": {"app/orders.py": {}}, "survivors": [], "totals": {}}}
    assert rooted_reports([named, totals], names, ["api/", "worker/"])[-1] == totals        # the newest one still stands


def test_a_wrapped_repository_is_named_as_the_developer_sees_it(tmp_path):
    base = {f"shop/{name}": text for name, text in SHOP.items()}
    report = {"tests": [{"fqn": "t", "path": "shop/api/tests/test_prices.py", "line": 1}]}
    found = _after(tmp_path, base=base, candidate=_edit(base, "shop/api/app/prices.py"), **report)
    assert [row["file"] for row in found["tests_to_run"]] == ["api/tests/test_prices.py"]
    assert any(note.startswith("Only apps with changed files are read. The tests of web are not") for note in found["notes"])


def test_a_route_is_compared_only_by_its_own_applications_tests():
    route = {"method": "GET", "path": "/orders", "handler_path": "api/app/orders.py"}
    fake = AppTests("web/", [TestRecord("vitest", "src/orders.test.js", "src", ("t",), ("/orders",))])
    from bootstrap.verify import routes_not_compared

    assert routes_not_compared({"routes": [route]}, [AppTests("api/"), fake], ["orders"]) == ["GET /orders"]
    own = AppTests("api/", [TestRecord("pytest", "tests/test_orders.py", "tests", ("t",), ("/orders",))])
    assert routes_not_compared({"routes": [route]}, [own, fake], ["tests.test_orders"]) == []
    assert {row["file"] for row in select_tests({"routes": [route]}, [own, fake], set())} == {"api/tests/test_orders.py", "web/src/orders.test.js"}


# --- the regression check ------------------------------------------------------------------------------------

def test_weakened_tests_are_found_in_every_changed_application():
    base = _repo(api=API, worker={**WORKER, "tests/test_prices.py": TEST_PRICES})
    after = _edit(base, "api/tests/test_prices.py", "worker/tests/test_prices.py", old="    assert total(50) == 50\n", new="    total(50)\n")
    report = {"symbols": [], "routes": [], "tests": []}
    found = check_revisions(_revision(base), _revision(after), report)
    assert {row["file"] for row in found["findings"]} == {"api/tests/test_prices.py", "worker/tests/test_prices.py"}
    assert found["tests"] == {"base": 2, "candidate": 2} and len({row["id"] for row in found["findings"]}) == len(found["findings"])
    one = check_revisions(_revision(base), _revision(_edit(base, "worker/tests/test_prices.py", old=" == 50\n", new=" > 0\n")), report)
    alone = check_revisions(_revision({**WORKER, "tests/test_prices.py": TEST_PRICES}), _revision(
        {**WORKER, "tests/test_prices.py": TEST_PRICES.replace(" == 50\n", " > 0\n")}), report)
    assert one["findings"] and [row["id"] for row in one["findings"]] == [row["id"] for row in alone["findings"]]


def test_roles_tests_and_steps_come_from_every_changed_application():
    base = {f"shop/{name}": text for name, text in SHOP.items()}
    collections, files, prefix, apps = _revision_evidence("shop", _revision(_edit(base, "shop/api/app/prices.py", "shop/web/src/cart.js")), _revision(base))
    assert (prefix, set(apps)) == ("shop/", {"api/", "web/"}) and {"api/pyproject.toml", "web/package.json"} <= set(files)
    assert {"api/tests/test_prices.py", "web/src/cart.test.js"} <= {record.file for record in collections[Capability.TEST_CONVENTIONS].records}
    steps = {(item["name"], item["file"]) for item in _checklist(files, [])}
    assert {("pyproject.toml", "api/pyproject.toml"), ("package.json", "web/package.json"), ("same data", "")} <= steps


def test_a_front_end_fake_does_not_cover_the_back_ends_route():
    from regression.model import new_report

    tests = [TestRecord("vitest", "web/src/orders.test.js", "web/src", ("t",), ("/orders",))]
    collections = {Capability.TEST_CONVENTIONS: CapabilityCollection(Capability.TEST_CONVENTIONS, records=tests)}

    def coverage(apps):
        report = {**new_report("rc", "shop", "a", "b"), "routes": [{"method": "GET", "path": "/orders", "fqn": "orders", "handler_path": "shop/api/app/orders.py"}]}
        finish_static(report, collections, {}, "shop/", apps)
        return report["routes"][0]["static_coverage"]

    assert coverage(("api/", "web/")) == [] and coverage(("web/",)) == ["test"]


def test_a_module_is_named_from_its_applications_folder():
    modules = [ModuleRecord("x", "api/src/Controller/", "src/Controller", "Controller")]
    assert module_of("shop/api/src/Controller/A.php", modules, "shop/", ("api/", "web/")) == ("src/Controller", "Controller")
    assert module_of("shop/web/src/cart/a.js", modules, "shop/", ("api/", "web/")) == ("src/cart", "")


def test_a_route_that_moves_to_another_application_is_gone_from_the_first():
    worker = {**WORKER, "app/orders.py": API["app/orders.py"].replace("/orders", "/jobs")}
    base = _repo(api=API, worker=worker)
    after = {**base, "api/app/orders.py": worker["app/orders.py"], "worker/app/orders.py": API["app/orders.py"]}
    found = infer(_revision(base), _revision(after))
    assert found["operations"] == {"base": 2, "candidate": 2} and len(found["changes"]) >= 2


def _lock(version):
    return json.dumps({"lockfileVersion": 3, "packages": {"": {}, "node_modules/axios": {"version": version}}})


def test_package_changes_come_from_every_changed_application():
    def repo(web, admin):
        return _repo(api=API, web={**WEB, "package-lock.json": _lock(web)}, admin={**WEB, "package-lock.json": _lock(admin)})

    same = _package_upgrades("shop", _revision(repo("1.0.0", "1.0.0")), _revision(repo("2.0.0", "2.0.0")), remote_allowed=False)
    assert [(row["name"], row["apps"]) for row in same] == [("axios", ["admin", "web"])]
    two = _package_upgrades("shop", _revision(repo("1.0.0", "1.5.0")), _revision(repo("2.0.0", "2.0.0")), remote_allowed=False)
    assert {(row["from"], *row["apps"]) for row in two} == {("1.0.0", "web"), ("1.5.0", "admin")}
    one = _package_upgrades("shop", _revision(repo("1.0.0", "1.0.0")), _revision(repo("2.0.0", "1.0.0")), remote_allowed=False)
    assert [row["name"] for row in one] == ["axios"] and "apps" not in one[0]
    assert "web/node_modules/axios" in one[0]["notes"]["reasons"][0]


def test_replay_material_starts_with_the_application_of_the_changed_routes(monkeypatch):
    import regression.service as service

    after = {**BOTH, "web/src/more.js": "export const a = 1\n"}
    monkeypatch.setattr(service, "_load_revision", lambda _project, revision: _revision({"a": SHOP, "b": after}[revision]))
    check = {"base_revision_id": "a", "candidate_revision_id": "b",
             "report": {"routes": [{"method": "GET", "path": "/orders", "handler_path": "api/app/orders.py"}]}}
    with replay_service._check_apps("shop", check, "b") as (_revision_b, apps, contexts):
        assert apps.folders == ("api/", "web/") and list(contexts) == ["api/", "web/"]
    templates, _bodies, _installed, _pages, notes = replay_service._base_material("shop", "a", [], check)
    assert templates and "belong to the app in api" in notes[0] and "also touches web" in notes[1]


def test_one_application_at_the_root_answers_as_before(tmp_path):
    apps = changed_apps(_zip(REPO), _zip(_edit(REPO, "app/prices.py")))
    assert (apps.folders, apps.every, apps.wrapper, apps.unread, apps.outside) == (("",), ("",), "", [], ())
    assert names_of(_zip(REPO)) == list(REPO)
    found = _after(tmp_path, base=REPO, candidate=_edit(REPO, "app/prices.py"))
    assert [row["file"] for row in found["tests_to_run"]] == ["tests/test_prices.py"]
    assert not any("app" in note.split() or "apps" in note.split() for note in found["notes"])
