"""Release watch (spec framework-version-support, rules 17-20, F4-F5), on recorded responses: no network."""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.error
from pathlib import Path

import pytest

from tests import framework_fixtures as fx
from tests import framework_watch as watch

PACKAGIST = "https://repo.packagist.org/p2/{}.json"
NPM = "https://registry.npmjs.org/{}"


def _packagist(package, versions):
    return {"packages": {package: [{"name": package, "version": v} for v in versions]}}


def _npm(versions):
    return {"name": "x", "versions": {v: {} for v in versions}, "dist-tags": {"latest": versions[0]}}


RECORDED = {
    PACKAGIST.format("laravel/framework"): _packagist("laravel/framework", ["v14.0.0-beta.2", "v13.47.0", "v13.46.0", "v12.77.0", "dev-main"]),
    PACKAGIST.format("symfony/framework-bundle"): _packagist("symfony/framework-bundle", ["v8.2.1", "v8.3.0-RC1", "v7.4.26"]),
    PACKAGIST.format("symfony/symfony"): _packagist("symfony/symfony", ["v8.2.1"]),
    NPM.format("vue"): _npm(["3.5.47", "3.6.0-beta.1", "3.4.0"]),
    NPM.format("@angular%2Fcore"): _npm(["22.3.3", "21.0.0", "15.2.10"]),
    NPM.format("react"): _npm(["19.2.3", "18.3.1"]),
}


def recorded(responses):
    def fetch(url):
        answer = responses.get(url)
        if answer is None:
            raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
        if isinstance(answer, Exception):
            raise answer
        return answer
    return fetch


def _guarded():
    paths = [*(watch.APP / "agent" / "plugins").rglob("*knowledge.yml"), *fx.FIXTURES.glob("*/expected/*.json")]
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


# -- T16, rule 17 and F4: newest stable releases ------------------------------------------------------

def test_lookup_newest_stable_release_per_listed_package():
    rows = {row.package: row for row in watch.check_releases(recorded(RECORDED))}
    assert set(rows) == {"laravel/framework", "symfony/framework-bundle", "symfony/symfony", "symfony/http-kernel",
                         "vue", "@angular/core", "react"}
    laravel = rows["laravel/framework"]
    assert (laravel.registry, laravel.newest, laravel.fixture_version) == ("packagist", "13.47.0", "13.46.0")
    assert laravel.status == "newer" and laravel.in_range is True            # pre-releases and branches are skipped
    assert (rows["symfony/framework-bundle"].newest, rows["symfony/framework-bundle"].status) == ("8.2.1", "current")
    assert (rows["vue"].registry, rows["vue"].newest, rows["vue"].status) == ("npm", "3.5.47", "current")
    angular = rows["@angular/core"]
    assert (angular.newest, angular.status, angular.in_range) == ("22.3.3", "newer", False)
    react = rows["react"]
    assert (react.newest, react.fixture_version, react.status, react.in_range) == ("19.2.3", None, "newer", None)


def test_lookup_failure_is_not_checked_never_current():
    responses = {**RECORDED, NPM.format("vue"): urllib.error.URLError("timed out")}
    rows = {row.package: row for row in watch.check_releases(recorded(responses))}
    assert rows["vue"].status == "not_checked" and "timed out" in rows["vue"].reason
    http_kernel = rows["symfony/http-kernel"]                                 # no recorded answer: a 429
    assert http_kernel.status == "not_checked" and "429" in http_kernel.reason and http_kernel.newest is None
    responses[PACKAGIST.format("symfony/symfony")] = {"packages": {"symfony/symfony": [{"version": "dev-main"}]}}
    rows = {row.package: row for row in watch.check_releases(recorded(responses))}
    assert rows["symfony/symfony"].status == "not_checked" and "no stable release" in rows["symfony/symfony"].reason


def test_lookup_builds_once_per_framework_and_only_with_a_scenario():
    releases = watch.check_releases(recorded(RECORDED))
    assert watch.builds_needed(releases) == [("angular", "22.3.3"), ("laravel", "13.47.0")]   # no React scenario
    assert watch.registry_of("@angular/core") == "npm" and watch.registry_of("laravel/framework") == "packagist"


# -- T17, rule 18 and F5: build, compare, report differences per capability ---------------------------

def _candidate(tmp_path, framework, line, change=None):
    target = tmp_path / f"{framework}-{line}"
    shutil.copytree(fx.FIXTURES / framework / line, target)
    if change:
        change(target)
    return target


def test_diff_and_build_failure(tmp_path):
    same = _candidate(tmp_path, "laravel", "13")
    broken = _candidate(tmp_path, "symfony", "8", lambda root: (root / "config" / "routes.yaml").write_text(
        "controllers:\n    resource: some.unknown.loader\n"))
    manifest = {"candidates": [
        {"framework": "laravel", "version": "13.46.0", "fixture": str(same)},
        {"framework": "symfony", "version": "8.2.1", "fixture": str(broken)},
        {"framework": "angular", "version": "22.3.3", "error": "The Angular CLI requires a minimum Node.js version of v22.22.3"},
    ], "packages": {"laravel": ["laravel/framework"], "symfony": ["symfony/framework-bundle"]}}
    no_notes = lambda archive, library, target_version: {"excerpts": [], "reasons": []}  # noqa: E731
    results = {r["framework"]: r for r in watch.analyze(manifest, lookup=no_notes)["results"]}

    assert results["laravel"]["comparison"]["status"] == "matches"
    symfony = results["symfony"]["comparison"]
    assert symfony["status"] == "differs" and set(symfony["capabilities"]) == {"route_analysis"}
    assert symfony["capabilities"]["route_analysis"]["missing"] == 6 and symfony["capabilities"]["route_analysis"]["added"] == 0
    angular = results["angular"]
    assert angular["build"] == {"status": "failed", "reason": manifest["candidates"][2]["error"]}   # F5
    assert "comparison" not in angular


# -- T18, rule 19: upgrade-guide sections that mention the plugin's knowledge ---------------------------

def test_upgrade_sections_keep_those_that_mention_list_values():
    excerpts = [
        {"section": "Middleware aliases", "line": 120, "path_or_url": "https://github.com/laravel/docs/blob/14.x/upgrade.md",
         "version_or_ref": "14.0 (laravel/docs@14.x)",
         "text": "The `Illuminate\\Auth\\Middleware\\Authenticate` middleware now lives in bootstrap/app.php."},
        {"section": "Short name", "line": 140, "path_or_url": "https://github.com/laravel/docs/blob/14.x/upgrade.md",
         "version_or_ref": "14.0", "text": "Middleware\\RedirectIfAuthenticated was renamed."},
        {"section": "Queues", "line": 200, "path_or_url": "https://github.com/laravel/docs/blob/14.x/upgrade.md",
         "version_or_ref": "14.0", "text": "Queue workers restart on deploy; auth is unchanged."},
    ]
    seen = {}

    def lookup(archive, library, target_version):
        seen.update(library=library, target=target_version, archive=len(archive))
        return {"excerpts": excerpts, "reasons": ["Only the first 4 major lines were read."]}

    found = watch.upgrade_sections("laravel", ["laravel/framework"], fx.FIXTURES / "laravel" / "13", "14.0.0", lookup)
    assert seen["library"] == "laravel/framework" and seen["target"] == "14.0.0" and seen["archive"] > 0
    assert [s["section"] for s in found["sections"]] == ["Middleware aliases", "Short name"]
    assert set(found["sections"][0]["mentions"]) == {"Illuminate\\Auth\\Middleware\\Authenticate", "bootstrap/app.php"}
    assert found["sections"][1]["mentions"] == ["Illuminate\\Auth\\Middleware\\RedirectIfAuthenticated"]
    assert found["sections"][0]["citation"] == "https://github.com/laravel/docs/blob/14.x/upgrade.md#L120"
    assert found["sections"][0]["package"] == "laravel/framework"
    assert found["excerpts_read"] == 3 and found["reasons"] == ["laravel/framework: Only the first 4 major lines were read."]


def test_upgrade_sections_lookup_failure_is_a_reason():
    def failing(archive, library, target_version):
        raise TimeoutError("raw.githubusercontent.com timed out")

    found = watch.upgrade_sections("symfony", ["symfony/framework-bundle"], fx.FIXTURES / "symfony" / "8", "9.0.0", failing)
    assert found["sections"] == [] and "timed out" in found["reasons"][0]


def test_upgrade_sections_read_the_whole_section_of_a_truncated_excerpt():
    changelog = ("CHANGELOG\n=========\n\n7.4\n---\n\n" + "\n".join(f" * Change number {i}" for i in range(400))
                 + "\n * Deprecate `Symfony\\Component\\Routing\\Annotation\\Route`, use the Attribute one\n\n7.3\n---\n\n * Older\n")
    url = "https://github.com/symfony/routing/blob/v7.4.26/CHANGELOG.md"
    excerpt = {"section": "7.4", "line": 4, "path_or_url": url, "version_or_ref": "v7.4.26",
               "text": "7.4\n\n * Change number 0\n…", "truncated": True}
    fetched = []

    def fetch_text(raw):
        fetched.append(raw)
        return changelog

    found = watch.upgrade_sections("symfony", ["symfony/routing", "symfony/security-bundle"], fx.FIXTURES / "symfony" / "8",
                                   "9.0.0", lambda archive, library, target_version: {"excerpts": [excerpt]}, fetch_text)
    assert [s["mentions"] for s in found["sections"]] == [["Symfony\\Component\\Routing\\Annotation\\Route"]] * 2
    assert fetched == ["https://raw.githubusercontent.com/symfony/routing/v7.4.26/CHANGELOG.md"]   # fetched once
    assert watch.note_packages("symfony", []) [:2] == ["symfony/framework-bundle", "symfony/routing"]
    assert watch.note_packages("vue", ["vue"]) == ["vue"]


def test_upgrade_sections_mentionable_values():
    assert not watch.mentionable("auth") and not watch.mentionable("can") and not watch.mentionable(401)
    assert not watch.mentionable("update") and not watch.mentionable("attributes") and not watch.mentionable("verified")
    assert watch.mentionable("auth.basic") and watch.mentionable("$routeMiddleware") and watch.mentionable("isGranted")
    assert watch.mentionable("PUBLIC_ACCESS") and watch.mentionable("AuthorizationException")
    assert watch.mentions("uses Annotation\\Route still", ["Symfony\\Component\\Routing\\Annotation\\Route"]) == [
        "Symfony\\Component\\Routing\\Annotation\\Route"]
    assert watch.mentions("NotAnnotation\\Router", ["Symfony\\Component\\Routing\\Annotation\\Route"]) == []


# -- T19, rule 20: report, one issue per framework and release, guarded files untouched -----------------

def test_report_issues_and_guarded_files(tmp_path):
    before = _guarded()
    releases = watch.check_releases(recorded(RECORDED))
    analysis = {"results": [
        {"framework": "laravel", "version": "13.47.0", "build": {"status": "built"},
         "comparison": {"status": "matches", "capabilities": {}},
         "upgrade": {"sections": [], "excerpts_read": 4, "reasons": []}},
        {"framework": "angular", "version": "22.3.3", "build": {"status": "failed", "reason": "Node too old"}},
    ]}
    markdown, data = watch.write_report(releases, analysis, tmp_path / "report", "2026-12-15")
    text = markdown.read_text()
    assert "| laravel | laravel/framework | 13.47.0 | 13.46.0 | >=12.0 <14.0 | newer (inside the range) |" in text
    assert "| angular | @angular/core | 22.3.3 | 15.2.10 | >=15.0 <16.0 | newer (outside the range) |" in text
    assert "| react | react | 19.2.3 | none | none | newer (no fixture scenario, not built) |" in text
    assert "## laravel 13.47.0" in text and "the scenario gives the expected records" in text
    assert "the fixture could not be built: Node too old" in text
    assert json.loads(data.read_text())["date"] == "2026-12-15"

    body = lambda framework, version: watch.issue_body(text, framework, version)  # noqa: E731
    commands = watch.issue_commands(releases, analysis, {"framework-watch: laravel 13.47.0"}, body)
    assert [command[4] for command in commands] == ["framework-watch: angular 22.3.3"]    # one per release, no repeats
    assert commands[0][:4] == ["gh", "issue", "create", "--title"]
    assert "Node too old" in commands[0][6] and "Packages: @angular/core" in commands[0][6]
    assert _guarded() == before
