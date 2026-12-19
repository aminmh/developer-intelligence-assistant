"""The weakened-test check: the strength scale, thresholds, snapshots, matching and the signals.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 3-16.
"""

from __future__ import annotations

import json
from pathlib import Path


def _reader(files: dict[str, str]):
    return lambda path: files.get(path)


# ── strength ──────────────────────────────────────────────────────────────────

def test_strength_scale_orders_and_never_compares_unknown_helpers():
    from testguard.strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN, cut, digest, loosened

    assert EXACT > EQUAL > PARTIAL > PRESENCE > UNKNOWN
    assert loosened(EXACT, EQUAL) and loosened(EQUAL, PRESENCE) and not loosened(EQUAL, EXACT)
    assert not loosened(UNKNOWN, PRESENCE) and not loosened(EXACT, UNKNOWN)
    assert digest("f( 1 )") == digest("f(  1  )") and digest("") == ""
    assert len(cut("x" * 500)) == 200


def test_strength_orders_place_each_runner_on_one_scale():
    """The same loosening reads the same in every runner: strict equality → loose equality → truthiness."""
    from agent.plugins.languages.javascript.assertions import _MATCHERS
    from agent.plugins.languages.php.assertions import _ASSERTIONS, _EXPECTATIONS
    from agent.plugins.languages.python.assertions import _METHODS

    assert _ASSERTIONS["assertSame"] > _ASSERTIONS["assertEquals"] > _ASSERTIONS["assertStringContainsString"] \
        > _ASSERTIONS["assertTrue"]
    assert _EXPECTATIONS["toBe"] > _EXPECTATIONS["toEqual"] > _EXPECTATIONS["toMatchArray"] > _EXPECTATIONS["toBeTruthy"]
    assert _MATCHERS["toStrictEqual"] > _MATCHERS["toEqual"] > _MATCHERS["toMatchObject"] > _MATCHERS["toBeTruthy"]
    assert _MATCHERS["toBe"] == _MATCHERS["toStrictEqual"] and _MATCHERS["eql"] < _MATCHERS["equal"]
    assert _METHODS["assertEqual"] > _METHODS["assertCountEqual"] > _METHODS["assertIn"] > _METHODS["assertTrue"]


# ── thresholds ────────────────────────────────────────────────────────────────

def test_threshold_readers_cover_python_javascript_and_php_tools():
    from testguard.config import thresholds

    files = {
        "pyproject.toml": "[tool.coverage.report]\nfail_under = 90\n[tool.pytest.ini_options]\naddopts = \"--cov --cov-fail-under=85\"\n",
        ".coveragerc": "[report]\nfail_under = 80\n",
        "setup.cfg": "[tool:pytest]\naddopts = --cov-fail-under 70\n[coverage:report]\nfail_under = 75\n",
        "package.json": json.dumps({"jest": {"coverageThreshold": {"global": {"lines": 80, "branches": 70}}}}),
        "jest.config.ts": "export default { coverageThreshold: { global: { statements: 90 }, './src/api/': { lines: 95 } } };\n",
        "vitest.config.ts": ("import { defineConfig } from 'vitest/config';\n"
                             "export default defineConfig({ test: { coverage: { thresholds: { lines: 88, functions: 60 } } } });\n"),
        "vite.config.js": "export default { test: { coverage: { lines: 50 } } };\n",
        "stryker.conf.mjs": "export default { thresholds: { high: 90, low: 70, break: 60 } };\n",
        "stryker.config.json": json.dumps({"thresholds": {"break": 55}}),
        "infection.json5": "{\n  // mutation score\n  \"minMsi\": 70,\n  \"minCoveredMsi\": 80,\n}\n",
        "composer.json": json.dumps({"scripts": {"test": "pest --coverage --min=85",
                                                 "mutate": ["infection --min-msi=65 --min-covered-msi=75"]}}),
    }
    found = {(t.file, t.key): t.value for t in thresholds(_reader(files), files)}
    assert found == {
        ("pyproject.toml", "coverage.fail_under"): 90, ("pyproject.toml", "pytest.cov_fail_under"): 85,
        (".coveragerc", "coverage.fail_under"): 80, ("setup.cfg", "coverage.fail_under"): 75,
        ("setup.cfg", "pytest.cov_fail_under"): 70,
        ("package.json", "jest.global.lines"): 80, ("package.json", "jest.global.branches"): 70,
        ("jest.config.ts", "jest.global.statements"): 90, ("jest.config.ts", "jest../src/api/.lines"): 95,
        ("vitest.config.ts", "vitest.thresholds.lines"): 88, ("vitest.config.ts", "vitest.thresholds.functions"): 60,
        ("vite.config.js", "vitest.coverage.lines"): 50,
        ("stryker.conf.mjs", "stryker.break"): 60, ("stryker.config.json", "stryker.break"): 55,
        ("infection.json5", "infection.minMsi"): 70, ("infection.json5", "infection.minCoveredMsi"): 80,
        ("composer.json", "pest.min.test"): 85, ("composer.json", "infection.min-msi.mutate"): 65,
        ("composer.json", "infection.min-covered-msi.mutate"): 75,
    }
    line = next(t.line for t in thresholds(_reader(files), files) if t.key == "infection.minMsi")
    assert line == 3


def test_threshold_readers_ignore_unreadable_and_computed_values():
    from testguard.config import thresholds

    files = {"pyproject.toml": "not toml [", "jest.config.js": "module.exports = { coverageThreshold: computed() };",
             "infection.json": "{ broken", "package.json": "[]"}
    assert thresholds(_reader(files), files) == []


# ── snapshots ─────────────────────────────────────────────────────────────────

def test_snapshot_paths_map_to_the_tests_that_write_them():
    from testguard.config import snapshot_owner

    assert snapshot_owner("src/__snapshots__/cart.test.ts.snap") == "src/cart.test.ts"
    assert snapshot_owner("tests/__snapshots__/test_cart.ambr") == "tests/test_cart.py"
    assert snapshot_owner("tests/__snapshots__/test_cart/test_total.json") == "tests/test_cart.py"
    assert snapshot_owner("tests/snapshots/snap_test_cart.py") == "tests/test_cart.py"
    assert snapshot_owner("e2e/cart.spec.ts-snapshots/total-chromium-linux.png") == "e2e/cart.spec.ts"
    assert snapshot_owner("tests/.pest/snapshots/Feature/CartTest/it_totals.snap") == "tests/Feature/CartTest.php"
    assert snapshot_owner("tests/Unit/__snapshots__/CartTest__test_total__1.json") == "tests/Unit/CartTest.php"
    assert snapshot_owner("src/cart.ts") is None and snapshot_owner("docs/snapshots/readme.md") is None
