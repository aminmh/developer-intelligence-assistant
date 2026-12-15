"""Framework version support (spec: framework-version-support)."""

from __future__ import annotations

import pytest

from agent.core.versions import VersionRange, lowest_allowed, parse_version, resolve_installed


# -- rules 2-5, F3: installed version resolution ------------------------------------------------

def test_installed_version_resolution_prefers_lockfile_of_first_listed_package():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/http-kernel"],
                                  locked={"symfony/http-kernel": "v7.1.0", "symfony/framework-bundle": "v7.2.3"},
                                  constraints={"symfony/framework-bundle": "^6.4"})
    assert (installed.package, installed.version, installed.source) == ("symfony/framework-bundle", "7.2.3", "lockfile")
    assert installed.label == "7.2.3 (lockfile)"


def test_installed_version_resolution_uses_any_listed_package_in_the_lockfile():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/http-kernel"],
                                  locked={"symfony/http-kernel": "v7.1.0"}, constraints={})
    assert (installed.package, installed.version, installed.source) == ("symfony/http-kernel", "7.1.0", "lockfile")


@pytest.mark.parametrize("constraint, lowest", [
    ("^11.2", "11.2.0"), ("~6.4", "6.4.0"), (">=10.0 <13.0", "10.0.0"), ("11.*", "11.0.0"),
    ("^10.0|^11.0", "10.0.0"), ("^11 || ^10.48", "10.48.0"), ("v7.4.18", "7.4.18"), ("7.4.*@dev", "7.4.0"),
    ("1.2 - 2.3", "1.2.0"), ("~3.4.0", "3.4.0"), ("=19.0.1", "19.0.1"),
])
def test_installed_version_resolution_from_constraint(constraint, lowest):
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": constraint})
    assert (installed.version, installed.source) == (lowest, "constraint")


@pytest.mark.parametrize("constraint", ["*", "<13.0", "dev-main", "workspace:*", "latest", ">10.0", "^10 || *", ""])
def test_installed_version_resolution_unknown_without_bounded_constraint(constraint):
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": constraint})
    assert (installed.version, installed.source) == (None, "unknown")
    assert installed.label == "unknown"


def test_installed_version_resolution_never_uses_a_related_package():
    installed = resolve_installed(["symfony/framework-bundle", "symfony/symfony"],
                                  locked={"doctrine/orm": "3.2.0"}, constraints={"doctrine/orm": "^3.2"})
    assert (installed.package, installed.version, installed.source) == (None, None, "unknown")


def test_installed_version_resolution_skips_branch_aliases_in_the_lockfile():
    installed = resolve_installed(["laravel/framework"], locked={"laravel/framework": "dev-main"},
                                  constraints={"laravel/framework": "^12.0"})
    assert (installed.version, installed.source) == ("12.0.0", "constraint")


def test_installed_version_resolution_keeps_the_lockfile_reason():
    installed = resolve_installed(["laravel/framework"], locked={}, constraints={"laravel/framework": "^12.0"},
                                  lockfile_problem="composer.lock is unreadable")
    assert installed.source == "constraint"
    assert installed.reason == "composer.lock is unreadable"


# -- VersionRange --------------------------------------------------------------------------------

def test_installed_version_resolution_range_parse_and_contains():
    supported = VersionRange.parse(">=10.0 <13.0")
    assert str(supported) == ">=10.0 <13.0"
    assert supported.contains("10.0.0") and supported.contains("12.48.1") and supported.contains("v11.0")
    assert not supported.contains("13.0.0") and not supported.contains("9.52.16")
    assert not supported.contains("13.0.0-beta1")          # a pre-release counts as its release
    assert not supported.contains("dev-main") and not supported.contains(None)
    assert VersionRange.parse("6.4.3").contains("6.4.3") and not VersionRange.parse("6.4.3").contains("6.4.4")


@pytest.mark.parametrize("bad", ["", "  ", ">=ten", "~>1.0", "^"])
def test_installed_version_resolution_range_rejects_bad_text(bad):
    with pytest.raises(ValueError):
        VersionRange.parse(bad)


def test_installed_version_resolution_parse_version():
    assert parse_version("v7.4.18") == (7, 4, 18)
    assert parse_version("11") == (11, 0, 0)
    assert parse_version("19.0.0-rc.1") == (19, 0, 0)
    assert parse_version("1.2.3.4") == (1, 2, 3)
    assert parse_version("dev-main") is None
    assert lowest_allowed(None) is None


# -- rule 5 and detection: plugins resolve their version through resolve_installed ----------------

import json as _json

from agent.core.types import Project
from agent.plugins.frameworks.laravel.plugin import LaravelFrameworkPlugin
from agent.plugins.frameworks.symfony.plugin import SymfonyFrameworkPlugin


def _composer(root, require, locked=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "composer.json").write_text(_json.dumps({"require": require}))
    if locked is not None:
        (root / "composer.lock").write_text(_json.dumps(
            {"packages": [{"name": name, "version": version} for name, version in locked.items()]}))


def test_installed_version_resolution_laravel_detection_reads_the_lockfile(tmp_path):
    _composer(tmp_path, {"laravel/framework": "^12.0"}, {"laravel/framework": "v12.69.1"})
    detection = LaravelFrameworkPlugin().detect(Project.from_path(tmp_path))
    assert detection.version == "12.69.1"
    installed = LaravelFrameworkPlugin().installed_version(tmp_path)
    assert (installed.package, installed.source) == ("laravel/framework", "lockfile")


def test_installed_version_resolution_laravel_detection_in_a_wrapped_archive(tmp_path):
    _composer(tmp_path / "Archive", {"laravel/framework": "^11.2"})
    assert LaravelFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "11.2.0"


def test_installed_version_resolution_unreadable_lockfile_falls_back_to_constraint(tmp_path):
    _composer(tmp_path, {"laravel/framework": "^12.3"})
    (tmp_path / "composer.lock").write_text("{not json")
    installed = LaravelFrameworkPlugin().installed_version(tmp_path)
    assert (installed.version, installed.source) == ("12.3.0", "constraint")
    assert "composer.lock is unreadable" in installed.reason


def test_installed_version_resolution_symfony_uses_its_own_packages_never_doctrine(tmp_path):
    _composer(tmp_path, {"symfony/framework-bundle": "6.3.*", "doctrine/orm": "^2.16"},
              {"symfony/framework-bundle": "v6.3.5", "symfony/http-kernel": "v6.3.12", "doctrine/orm": "2.16.2"})
    assert SymfonyFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "6.3.5"

    only_doctrine = tmp_path / "doctrine-only"
    _composer(only_doctrine, {"doctrine/orm": "^2.16", "symfony/console": "^6.3"}, {"doctrine/orm": "2.16.2"})
    detection = SymfonyFrameworkPlugin().detect(Project.from_path(only_doctrine))
    assert detection.confidence > 0 and detection.version is None


def test_installed_version_resolution_symfony_lockfile_without_framework_bundle(tmp_path):
    _composer(tmp_path, {"symfony/http-kernel": "^7.1"}, {"symfony/http-kernel": "v7.1.4"})
    installed = SymfonyFrameworkPlugin().installed_version(tmp_path)
    assert (installed.package, installed.version, installed.source) == ("symfony/http-kernel", "7.1.4", "lockfile")


# -- T4: npm, pnpm and Yarn lockfiles ----------------------------------------------------------------

from agent.core.revision import RevisionContext
from agent.plugins.frameworks.frontend.plugin import AngularFrameworkPlugin, ReactFrameworkPlugin, VueFrameworkPlugin
from agent.plugins.languages.typescript.packages import provide_installed_packages


def _package_json(root, dependencies=None, dev=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "package.json").write_text(_json.dumps({"dependencies": dependencies or {}, "devDependencies": dev or {}}))


def test_lockfile_npm_v3_gives_the_installed_vue(tmp_path):
    _package_json(tmp_path, {"vue": "^3.4.21"}, {"vite": "^5.0.0"})
    (tmp_path / "package-lock.json").write_text(_json.dumps({"lockfileVersion": 3, "packages": {
        "": {"dependencies": {"vue": "^3.4.21"}},
        "node_modules/vue": {"version": "3.4.38"},
        "node_modules/vite": {"version": "5.4.1", "dev": True},
        "node_modules/vite/node_modules/esbuild": {"version": "0.21.5"}}}))
    detection = VueFrameworkPlugin().detect(Project.from_path(tmp_path))
    assert detection.version == "3.4.38"
    installed = VueFrameworkPlugin().installed_version(tmp_path)
    assert (installed.package, installed.source) == ("vue", "lockfile")

    records = provide_installed_packages(RevisionContext(root=tmp_path, files=("package.json", "package-lock.json")))
    assert [(r.ecosystem, r.name, r.version, r.dev, r.lockfile) for r in records] == [
        ("npm", "vite", "5.4.1", True, "package-lock.json"), ("npm", "vue", "3.4.38", False, "package-lock.json")]


def test_lockfile_npm_v1(tmp_path):
    _package_json(tmp_path, {"@angular/core": "15.0.4"})
    (tmp_path / "package-lock.json").write_text(_json.dumps({"lockfileVersion": 1, "dependencies": {
        "@angular/core": {"version": "15.0.4"}}}))
    assert AngularFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "15.0.4"


def test_lockfile_monorepo_app_uses_the_root_lockfile_and_its_own_entry(tmp_path):
    (tmp_path / "package.json").write_text(_json.dumps({"workspaces": ["apps/*"]}))
    _package_json(tmp_path / "apps" / "web", {"react": "^18.2.0"})
    (tmp_path / "package-lock.json").write_text(_json.dumps({"lockfileVersion": 3, "packages": {
        "node_modules/react": {"version": "19.0.0"},
        "apps/web/node_modules/react": {"version": "18.3.1"}}}))
    assert ReactFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "18.3.1"


def test_lockfile_pnpm_importers(tmp_path):
    _package_json(tmp_path / "web", {"vue": "^3.4.0"})
    (tmp_path / "pnpm-lock.yaml").write_text(
        "lockfileVersion: '9.0'\n"
        "importers:\n"
        "  .: {}\n"
        "  web:\n"
        "    dependencies:\n"
        "      vue:\n"
        "        specifier: ^3.4.0\n"
        "        version: 3.5.13(typescript@5.6.3)\n")
    assert VueFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "3.5.13"


def test_lockfile_pnpm_v5_flat(tmp_path):
    _package_json(tmp_path, {"react": "^18.2.0"})
    (tmp_path / "pnpm-lock.yaml").write_text("lockfileVersion: 5.4\ndependencies:\n  react: 18.2.0\n")
    assert ReactFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "18.2.0"


def test_lockfile_yarn_classic_picks_the_entry_matching_the_constraint(tmp_path):
    _package_json(tmp_path, {"react": "^18.2.0"})
    (tmp_path / "yarn.lock").write_text(
        "# yarn lockfile v1\n\n"
        'react@^17.0.0:\n  version "17.0.2"\n\n'
        'react@^18.0.0, react@^18.2.0:\n  version "18.3.1"\n  resolved "https://registry.yarnpkg.com/react/-/react-18.3.1.tgz"\n')
    assert ReactFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "18.3.1"


def test_lockfile_yarn_berry(tmp_path):
    _package_json(tmp_path, {"@angular/core": "^17.3.0"})
    (tmp_path / "yarn.lock").write_text(
        '__metadata:\n  version: 8\n\n'
        '"@angular/core@npm:^17.3.0":\n  version: 17.3.12\n  resolution: "@angular/core@npm:17.3.12"\n')
    assert AngularFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "17.3.12"


def test_lockfile_unreadable_falls_back_to_constraint_with_reason(tmp_path):
    _package_json(tmp_path, {"vue": "^3.4.21"})
    (tmp_path / "package-lock.json").write_text("{broken")
    installed = VueFrameworkPlugin().installed_version(tmp_path)
    assert (installed.version, installed.source) == ("3.4.21", "constraint")
    assert "package-lock.json is unreadable" in installed.reason
    from agent.interfaces.capabilities import CapabilityUnavailable
    with pytest.raises(CapabilityUnavailable):
        provide_installed_packages(RevisionContext(root=tmp_path, files=("package.json", "package-lock.json")))


def test_lockfile_absent_gives_no_installed_packages(tmp_path):
    _package_json(tmp_path, {"vue": "^3.4.21"})
    assert provide_installed_packages(RevisionContext(root=tmp_path, files=("package.json",))) == []
    assert VueFrameworkPlugin().detect(Project.from_path(tmp_path)).version == "3.4.21"


# -- rules 6-9: collect keeps records of unverified versions and marks them ------------------------

from agent.core.capability import Capability
from agent.core.records import GuardRecord
from agent.core.registry import PluginRegistry
from agent.core.versions import InstalledVersion


class _VersionedPlugin:
    language = "php"
    capabilities = (Capability.ROUTE_AUTHORIZATION,)

    def __init__(self, name, knowledge_file, installed, records=()):
        self.name = name
        self.knowledge_file = knowledge_file
        self._installed = installed
        self._records = list(records)

    def detect(self, project):
        from agent.core.types import DetectionResult
        return DetectionResult(name=self.name, confidence=0.9, version=self._installed.version)

    def installed_version(self, root):
        return self._installed

    def analyze(self, workspace):
        raise NotImplementedError

    def inspect_runtime(self, runtime):
        from agent.core.types import RuntimeInspection
        return RuntimeInspection(name=self.name, version=None, capabilities=self.capabilities, detail="")

    def get_tools(self):
        return []

    def get_validators(self):
        return []

    def provide(self, capability, context):
        return list(self._records)


def _knowledge(tmp_path, supported='">=10.0 <13.0"'):
    path = tmp_path / f"k{abs(hash(supported))}.yml"
    path.write_text(f"schema: plugin-knowledge-1\nframework: laravel\npackages:\n"
                    f"  - name: laravel/framework\n    supported: {supported}\n")
    return str(path)


def _guard():
    return GuardRecord(framework="laravel", handler="App\\Http\\Controllers\\X::y", route=None, kind="middleware",
                       requirement="auth", public=False, file="routes/web.php", line=3)


def _collect(tmp_path, installed, supported='">=10.0 <13.0"', records=None):
    registry = PluginRegistry()
    registry.register_framework(_VersionedPlugin("laravel", _knowledge(tmp_path, supported), installed,
                                                 [_guard()] if records is None else records))
    return registry.collect(Capability.ROUTE_AUTHORIZATION, RevisionContext(root=tmp_path, files=()))


def test_collect_marks_unverified_and_unknown_inside_range_is_unchanged(tmp_path):
    collection = _collect(tmp_path, InstalledVersion("laravel/framework", "12.69.1", "lockfile"))
    assert collection.status == "complete" and collection.gaps == [] and collection.unverified == {}
    assert len(collection.records) == 1
    assert collection.coverage()["framework_versions"] == [{
        "framework": "laravel", "package": "laravel/framework", "installed": "12.69.1", "source": "lockfile",
        "supported": ">=10.0 <13.0", "verified": True}]


def test_collect_marks_unverified_and_unknown_outside_range_keeps_records(tmp_path):
    collection = _collect(tmp_path, InstalledVersion("laravel/framework", "13.0.2", "lockfile"))
    assert len(collection.records) == 1 and collection.providers == ["laravel"]
    assert collection.status == "partial"
    assert collection.unverified == {"laravel": {"installed": "13.0.2", "source": "lockfile", "supported": ">=10.0 <13.0"}}
    [gap] = collection.gaps
    assert gap["kind"] == "version_unverified"
    assert "13.0.2 (lockfile)" in gap["reason"] and ">=10.0 <13.0" in gap["reason"]
    assert collection.coverage()["framework_versions"][0]["verified"] is False


def test_collect_marks_unverified_and_unknown_unknown_version(tmp_path):
    collection = _collect(tmp_path, InstalledVersion(None, None, "unknown", "composer.lock is unreadable"))
    [gap] = collection.gaps
    assert gap["kind"] == "version_unknown" and "composer.lock is unreadable" in gap["reason"]
    assert collection.unverified["laravel"]["installed"] is None
    assert collection.status == "partial" and len(collection.records) == 1


def test_collect_marks_unverified_and_unknown_even_without_records(tmp_path):
    collection = _collect(tmp_path, InstalledVersion("laravel/framework", "13.0.0", "lockfile"), records=[])
    assert [gap["kind"] for gap in collection.gaps] == ["version_unverified"]
    assert collection.status == "partial"          # a provider ran, its version is unverified


def test_collect_marks_unverified_and_unknown_no_verified_line_and_bad_range(tmp_path):
    collection = _collect(tmp_path, InstalledVersion("laravel/framework", "12.0.0", "lockfile"), supported="null")
    assert collection.gaps[0]["kind"] == "version_unverified" and "no laravel version is verified yet" in collection.gaps[0]["reason"]
    collection = _collect(tmp_path, InstalledVersion("laravel/framework", "12.0.0", "lockfile"), supported='">=twelve"')
    assert collection.gaps[0]["kind"] == "version_unverified"
    assert "unparsable supported range '>=twelve'" in collection.gaps[0]["reason"]          # F2 names the bad range


def test_collect_marks_unverified_and_unknown_gap_kinds_on_other_gaps(tmp_path):
    from tests.test_plugin_knowledge import _Plugin as _Bare

    class _Failing(_Bare):
        def provide(self, capability, context):
            raise RuntimeError("boom")

    registry = PluginRegistry()
    registry.register_framework(_Bare("quiet", capabilities=()))
    registry.register_framework(_Failing("loud"))
    collection = registry.collect(Capability.ROUTE_AUTHORIZATION, RevisionContext(root=tmp_path, files=()))
    assert sorted(gap["kind"] for gap in collection.gaps) == ["failed", "not_provided"]
    assert collection.coverage()["framework_versions"] == []      # neither declares knowledge data


# -- rule 10: findings from unverified records are never errors ---------------------------------------

from agent.core.records import ConfigRiskRecord, RouteRecord
from code_quality import config_risks, route_authorization
from code_quality.framework_evidence import lower_unverified, run_framework_checks


class _CheckPlugin(_VersionedPlugin):
    capabilities = (Capability.ROUTE_ANALYSIS, Capability.ROUTE_AUTHORIZATION, Capability.CONFIG_RISKS)

    def provide(self, capability, context):
        if capability == Capability.ROUTE_ANALYSIS:
            return [RouteRecord(framework=self.name, methods=("GET", "POST"), path="/orders",
                                handler="App\\Http\\Controllers\\OrderController::store", file="routes/web.php", line=7)]
        if capability == Capability.CONFIG_RISKS:
            return [ConfigRiskRecord(framework=self.name, rule="debug-enabled", category="security", severity="error",
                                     message="APP_DEBUG is on in production config.", file="config/app.php", line=3)]
        return []


def _run_checks(tmp_path, installed):
    registry = PluginRegistry()
    registry.register_framework(_CheckPlugin("laravel", _knowledge(tmp_path), installed))
    return run_framework_checks(RevisionContext(root=tmp_path, files=()),
                                [route_authorization.check(), config_risks.check()], registry)


def test_unverified_findings_lowered_to_warning_outside_the_range(tmp_path):
    findings, coverage = _run_checks(tmp_path, InstalledVersion("laravel/framework", "13.0.2", "lockfile"))
    by_rule = {(f["rule"], f["message"].split(" ")[0]): f for f in findings}
    assert {f["severity"] for f in findings} == {"warning"}
    post = by_rule[(route_authorization.RULE_ID, "POST")]
    assert "Lowered from error: laravel 13.0.2 (lockfile) is outside the verified range >=10.0 <13.0" in post["message"]
    get = by_rule[(route_authorization.RULE_ID, "GET")]
    assert "Lowered" not in get["message"]                       # was a warning already
    assert "Lowered from error" in by_rule[("debug-enabled", "APP_DEBUG")]["message"]
    assert all("framework" not in f for f in findings)            # the tag never leaves the check runner
    rows = {row["name"]: row for row in coverage["checks"]}
    assert rows[route_authorization.NAME]["unverified_frameworks"] == ["laravel"]
    assert rows[route_authorization.NAME]["lowered_to_warning"] == 1
    assert rows[route_authorization.NAME]["status"] == "partial"


def test_unverified_findings_lowered_to_warning_not_inside_the_range(tmp_path):
    findings, coverage = _run_checks(tmp_path, InstalledVersion("laravel/framework", "12.69.1", "lockfile"))
    assert sorted(f["severity"] for f in findings) == ["error", "error", "warning"]
    assert all("Lowered" not in f["message"] and "framework" not in f for f in findings)
    assert all("unverified_frameworks" not in row for row in coverage["checks"])


def test_unverified_findings_lowered_to_warning_unknown_version(tmp_path):
    findings, _ = _run_checks(tmp_path, InstalledVersion(None, None, "unknown"))
    assert {f["severity"] for f in findings} == {"warning"}
    assert all("[Lowered from error: the installed laravel version is unknown, so this finding may be wrong.]" in f["message"]
               for f in findings if "Lowered" in f["message"])
    assert sum("Lowered" in f["message"] for f in findings) == 2


def test_unverified_findings_lowered_to_warning_untagged_findings_need_every_provider_unverified():
    unverified = {"laravel": {"installed": "13.0.0", "source": "lockfile", "supported": ">=10.0 <13.0"}}
    mixed = {"severity": "error", "message": "x"}
    assert lower_unverified(mixed, None, unverified, {"laravel", "symfony"}) is False and mixed["severity"] == "error"
    alone = {"severity": "error", "message": "x"}
    assert lower_unverified(alone, None, unverified, {"laravel"}) is True and alone["severity"] == "warning"
    other = {"severity": "error", "message": "x"}
    assert lower_unverified(other, "symfony", unverified, {"laravel", "symfony"}) is False


# -- rule 11: coverage names each detected framework's installed version and range -------------------

def test_coverage_shows_framework_versions_in_code_quality_checks(tmp_path):
    _, coverage = _run_checks(tmp_path, InstalledVersion("laravel/framework", "13.0.2", "lockfile"))
    assert coverage["framework_versions"] == [{
        "framework": "laravel", "package": "laravel/framework", "installed": "13.0.2", "source": "lockfile",
        "supported": ">=10.0 <13.0", "verified": False}]
    for row in coverage["capabilities"]:
        assert row["framework_versions"] == coverage["framework_versions"]


def test_coverage_shows_framework_versions_in_the_regression_report(tmp_path):
    from regression.service import finish_static

    registry = PluginRegistry()
    registry.register_framework(_CheckPlugin("laravel", _knowledge(tmp_path), InstalledVersion("laravel/framework", "12.1.0", "constraint")))
    context = RevisionContext(root=tmp_path, files=())
    collections = {capability: registry.collect(capability, context)
                   for capability in (Capability.ROUTE_ANALYSIS, Capability.TEST_CONVENTIONS, Capability.RUN_HINTS)}
    report = {"symbols": [], "routes": [], "impacted": []}
    finish_static(report, collections, {})
    assert report["framework_versions"] == [{
        "framework": "laravel", "package": "laravel/framework", "installed": "12.1.0", "source": "constraint",
        "supported": ">=10.0 <13.0", "verified": True}]


def test_coverage_shows_framework_versions_for_the_reference_lines():
    """Ranges cover the reference projects (Laravel 12, Symfony 6.3, Vue 3, Angular 15) and the fixture lines."""
    from agent.plugins import register_builtins

    registry = PluginRegistry()
    register_builtins(registry)
    cases = {"laravel": ("laravel/framework", "12.69.1"), "symfony": ("symfony/framework-bundle", "6.3.5"),
             "vue": ("vue", "3.5.42"), "angular": ("@angular/core", "15.0.4")}
    for name, (package, version) in cases.items():
        assert registry.knowledge(name).supported(package).contains(version), name
    assert registry.knowledge("laravel").supported("laravel/framework").contains("13.46.0")
    assert not registry.knowledge("laravel").supported("laravel/framework").contains("14.0.0")
    assert registry.knowledge("symfony").supported("symfony/framework-bundle").contains("8.2.1")
    assert not registry.knowledge("symfony").supported("symfony/framework-bundle").contains("9.0.0")
    assert registry.knowledge("react").supported("react") is None


# -- rule 21: PHP facts are partial when the project requires a PHP newer than the parser reads ---------

from agent.plugins.languages.php.packages import parser_range_gap, required_php


def _php_manifest(root, require_php=None, platform=None):
    data = {"require": {"php": require_php} if require_php else {}}
    if platform:
        data["config"] = {"platform": {"php": platform}}
    (root / "composer.json").write_text(_json.dumps(data))


def test_php_parser_range_required_version(tmp_path):
    _php_manifest(tmp_path, "^8.3", platform="8.4.1")
    assert required_php(tmp_path) == ("8.4.1", "config.platform.php")
    _php_manifest(tmp_path, ">=8.2")
    assert required_php(tmp_path) == ("8.2.0", "require.php")
    _php_manifest(tmp_path)
    assert required_php(tmp_path) is None


@pytest.mark.parametrize("require_php, platform, partial", [
    ("^8.3", None, False), (">=8.2", None, False), ("~8.5.0", None, False), ("^7.4", None, False),
    ("^8.6", None, True), (">=9.0", None, True), ("^8.3", "8.6.0", True), ("^5.6", None, False),
])
def test_php_parser_range_marks_newer_php_partial(tmp_path, require_php, platform, partial):
    _php_manifest(tmp_path, require_php, platform)
    reason = parser_range_gap(tmp_path)
    assert (reason is not None) == partial
    if partial:
        assert "newer than the parser reads (>=7.0 <8.6)" in reason


def test_php_parser_range_in_the_producer_output(tmp_path, monkeypatch):
    import infra.php_cli as php_cli_module
    from index import producer_entries

    class _Cli:
        def code_parse(self, workdir):
            return []

        def inspect_index(self, workdir):
            return {"definitions": [], "references": []}

    monkeypatch.setattr(php_cli_module, "PhpCli", _Cli)
    wrapped = tmp_path / "Archive"
    wrapped.mkdir()
    _php_manifest(wrapped, "^8.6")
    output = producer_entries.php_cli(str(tmp_path))
    assert output["coverage"] == "partial" and "PHP 8.6.0 (require.php)" in output["coverage_reason"]
    _php_manifest(wrapped, "^8.4")
    output = producer_entries.php_cli(str(tmp_path))
    assert output["coverage"] == "complete" and "coverage_reason" not in output


def test_php_parser_range_below():
    supported = VersionRange.parse(">=7.0 <8.6")
    assert supported.below("8.6.0") and supported.below("9.1") and not supported.below("8.5.9")
    assert not supported.below("5.6.0") and not supported.below("dev-main")
    assert VersionRange.parse("<=8.5").below("8.5.1") and not VersionRange.parse(">=7.0").below("99.0")
