"""Package namespaces and usage: @.archcore/regression/upgrade-baseline.spec.md clauses 16-17, F2."""

from __future__ import annotations

import json

import pytest

from agent.core.revision import RevisionContext
from agent.plugins.languages.php.package_usage import provide_package_usage, usage_from_facts
from agent.plugins.languages.php.packages import provide_installed_packages

LOCK = {
    "packages": [
        {"name": "guzzlehttp/guzzle", "version": "7.8.1", "autoload": {"psr-4": {"GuzzleHttp\\": "src/"},
                                                                        "files": ["src/functions_include.php"]}},
        {"name": "guzzlehttp/psr7", "version": "2.6.2", "autoload": {"psr-4": {"GuzzleHttp\\Psr7\\": "src/"}}},
        {"name": "legacy/zend", "version": "1.0.0", "autoload": {"psr-0": {"Zend_": "library/", "Zend\\Db": "db/"}}},
        {"name": "no/autoload", "version": "1.0.0"},
    ],
    "packages-dev": [{"name": "phpunit/phpunit", "version": "10.5.0", "autoload": {"classmap": ["src/"]}}],
}


def _context(tmp_path):
    (tmp_path / "composer.lock").write_text(json.dumps(LOCK))
    return RevisionContext.from_directory(tmp_path)


def test_package_namespaces_from_lockfile_autoload(tmp_path):
    by_name = {p.name: p for p in provide_installed_packages(_context(tmp_path))}
    assert by_name["guzzlehttp/guzzle"].namespaces == ("GuzzleHttp\\",)
    assert by_name["guzzlehttp/psr7"].namespaces == ("GuzzleHttp\\Psr7\\",)
    assert by_name["legacy/zend"].namespaces == ("Zend\\Db\\", "Zend_\\")
    assert by_name["no/autoload"].namespaces == () and by_name["phpunit/phpunit"].namespaces == ()


class Facts:
    def __init__(self, calls, classes):
        self._calls, self._classes = calls, classes

    def calls(self, path=None):
        yield from self._calls

    def classes(self):
        yield from self._classes


def test_package_usage_reports_project_symbols_using_package_classes(tmp_path):
    packages = provide_installed_packages(_context(tmp_path))
    file = {"path": "src/Pay/Gateway.php"}
    facts = Facts(calls=[
        ({"kind": "new", "class": "\\GuzzleHttp\\Client", "scope": "App\\Pay\\Gateway::charge", "line": 12}, file),
        ({"kind": "static", "class": "GuzzleHttp\\Psr7\\Utils", "scope": "App\\Pay\\Gateway::charge", "line": 13}, file),
        ({"kind": "new", "class": "GuzzleHttp\\Client", "scope": "App\\Pay\\Gateway::charge", "line": 20}, file),  # dup
        ({"kind": "function", "name": "GuzzleHttp\\json_encode", "scope": "App\\Pay\\Gateway::refund", "line": 30}, file),
        ({"kind": "method", "receiver": "var:client", "name": "get", "scope": "App\\Pay\\Gateway::charge", "line": 14}, file),
        ({"kind": "new", "class": "App\\Pay\\Receipt", "scope": "App\\Pay\\Gateway::charge", "line": 15}, file),
    ], classes=[({"fqn": "App\\Http\\Client", "line": 5, "extends": ["GuzzleHttp\\Client"], "implements": []},
                 {"path": "src/Http/Client.php"})])
    usage = usage_from_facts(facts, packages)
    rows = {(u.package, u.symbol, u.kind, u.target) for u in usage}
    assert rows == {
        ("guzzlehttp/guzzle", "App\\Pay\\Gateway::charge", "new", "GuzzleHttp\\Client"),
        ("guzzlehttp/psr7", "App\\Pay\\Gateway::charge", "static", "GuzzleHttp\\Psr7\\Utils"),  # longest prefix wins
        ("guzzlehttp/guzzle", "App\\Pay\\Gateway::refund", "function", "GuzzleHttp\\json_encode"),
        ("guzzlehttp/guzzle", "App\\Http\\Client", "extends", "GuzzleHttp\\Client"),
    }
    first = next(u for u in usage if u.kind == "new")
    assert (first.file, first.line) == ("src/Pay/Gateway.php", 12)  # the first use is kept


def test_package_usage_without_facts_is_a_gap(tmp_path, monkeypatch):
    from agent.interfaces.capabilities import CapabilityUnavailable

    context = _context(tmp_path)
    monkeypatch.setattr(type(context), "facts", lambda self, language: None)
    with pytest.raises(CapabilityUnavailable, match="package usage is unknown"):
        provide_package_usage(context)
    empty = tmp_path / "empty"
    empty.mkdir()
    assert provide_package_usage(RevisionContext.from_directory(empty)) == []  # no lockfile: nothing to report
