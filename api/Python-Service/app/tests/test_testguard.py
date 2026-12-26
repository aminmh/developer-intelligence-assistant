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
    from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN, cut, digest, loosened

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


# ── matching and signals per runner ───────────────────────────────────────────

import shutil  # noqa: E402

import pytest  # noqa: E402

PY_BASE = '''from shop.cart import total


def test_total():
    assert total([1, 2]) == 3
    assert total([]) == 0


def test_other():
    assert total([5]) == 5
'''
UNITTEST_BASE = '''import unittest
from shop.cart import total


class CartTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([1, 2]), 3)
        self.assertEqual(total([]), 0)

    def test_other(self):
        self.assertEqual(total([5]), 5)
'''
VITEST_BASE = """import { describe, it, expect } from 'vitest';
import { total } from '../src/cart';

describe('cart', () => {
  it('totals', () => {
    expect(total([1, 2])).toBe(3);
    expect(total([])).toBe(0);
  });
  it('other', () => {
    expect(total([5])).toBe(5);
  });
});
"""
JEST_BASE = VITEST_BASE.replace("import { describe, it, expect } from 'vitest';\n", "")
NODE_BASE = """import { test } from 'node:test';
import assert from 'node:assert/strict';
import { total } from '../src/cart.js';

test('totals', () => {
  assert.strictEqual(total([1, 2]), 3);
  assert.strictEqual(total([]), 0);
});
test('other', () => {
  assert.strictEqual(total([5]), 5);
});
"""
PLAYWRIGHT_BASE = """import { test, expect } from '@playwright/test';

test('totals', async ({ page }) => {
  await page.goto('/cart');
  await expect(page.getByTestId('total')).toHaveText('3');
  await expect(page.getByTestId('count')).toHaveText('2');
});
test('other', async ({ page }) => {
  await page.goto('/cart');
  await expect(page.getByTestId('empty')).toHaveText('none');
});
"""
PHPUNIT_BASE = """<?php
namespace Tests\\Feature;
use App\\Cart;
use Tests\\TestCase;
class CartTest extends TestCase {
    public function test_total(): void {
        $this->assertSame(3, Cart::total([1, 2]));
        $this->assertSame(0, Cart::total([]));
    }
    public function test_other(): void {
        $this->assertSame(5, Cart::total([5]));
    }
}
"""
PEST_BASE = """<?php
use App\\Cart;
covers(Cart::class);
it('totals', function () {
    expect(Cart::total([1, 2]))->toBe(3);
    expect(Cart::total([]))->toBe(0);
});
it('other', function () {
    expect(Cart::total([5]))->toBe(5);
});
"""

# runner → (language, test file, base source, test id of the first and second test, edits per signal)
RUNNERS = {
    "pytest": ("python", "tests/test_cart.py", PY_BASE, "test_total", "test_other", {
        "removed": [("\n\ndef test_other():\n    assert total([5]) == 5\n", "\n")],
        "skipped": [("from shop", "import pytest\nfrom shop"), ("def test_total", "@pytest.mark.skip(reason='later')\ndef test_total")],
        "dropped": [("    assert total([]) == 0\n", "")],
        "loosened": [("assert total([1, 2]) == 3", "assert total([1, 2])")],
        "expectation": [("== 3", "== 4")],
        "mocked": [("from shop", "from unittest import mock\nfrom shop"), ("def test_total():", "@mock.patch('shop.cart.tax')\ndef test_total(tax):")],
        "renamed": [("def test_other", "def test_another")],
        "reformatted": [("assert total([1, 2]) == 3", "assert total( [1,2] )   ==   3"), ("\n\n\ndef test_other", "\n\ndef test_other")],
        "added_assertion": [("    assert total([]) == 0\n", "    assert total([]) == 0\n    assert total([1]) == 1\n")],
    }),
    "unittest": ("python", "tests/test_cart.py", UNITTEST_BASE, "CartTest::test_total", "CartTest::test_other", {
        "removed": [("\n    def test_other(self):\n        self.assertEqual(total([5]), 5)\n", "")],
        "skipped": [("    def test_total", "    @unittest.skip('later')\n    def test_total")],
        "dropped": [("        self.assertEqual(total([]), 0)\n", "")],
        "loosened": [("self.assertEqual(total([1, 2]), 3)", "self.assertTrue(total([1, 2]))")],
        "expectation": [("total([1, 2]), 3)", "total([1, 2]), 4)")],
        "mocked": [("import unittest\n", "import unittest\nfrom unittest import mock\n"),
                   ("    def test_total(self)", "    @mock.patch('shop.cart.tax')\n    def test_total(self, tax)")],
        "renamed": [("def test_other", "def test_another")],
        "reformatted": [("self.assertEqual(total([1, 2]), 3)", "self.assertEqual(\n            total([1, 2]),\n            3,\n        )")],
        "added_assertion": [("        self.assertEqual(total([]), 0)\n", "        self.assertEqual(total([]), 0)\n        self.assertIn(1, [total([1])])\n")],
    }),
    "vitest": ("javascript", "test/cart.test.ts", VITEST_BASE, "cart > totals", "cart > other", {
        "removed": [("  it('other', () => {\n    expect(total([5])).toBe(5);\n  });\n", "")],
        "skipped": [("it('totals'", "it.skip('totals'")],
        "focused": [("it('totals'", "it.only('totals'")],
        "dropped": [("    expect(total([])).toBe(0);\n", "")],
        "loosened": [("expect(total([1, 2])).toBe(3)", "expect(total([1, 2])).toBeTruthy()")],
        "expectation": [("toBe(3)", "toBe(4)")],
        "mocked": [("import { describe, it, expect } from 'vitest';", "import { describe, it, expect, vi } from 'vitest';\nvi.mock('../src/cart');")],
        "renamed": [("it('other'", "it('another'")],
        "reformatted": [("expect(total([1, 2])).toBe(3);", "expect(total([1,2]))\n      .toBe(3);")],
        "added_assertion": [("    expect(total([])).toBe(0);\n", "    expect(total([])).toBe(0);\n    expect(total([1])).toBe(1);\n")],
    }),
    "jest": ("javascript", "test/cart.test.ts", JEST_BASE, "cart > totals", "cart > other", {
        "removed": [("  it('other', () => {\n    expect(total([5])).toBe(5);\n  });\n", "")],
        "skipped": [("it('totals'", "xit('totals'")],
        "focused": [("describe('cart'", "fdescribe('cart'")],
        "dropped": [("    expect(total([])).toBe(0);\n", "")],
        "loosened": [("expect(total([1, 2])).toBe(3)", "expect(total([1, 2])).toEqual(3)")],
        "expectation": [("toBe(3)", "toBe(4)")],
        "mocked": [("import { total }", "jest.mock('../src/cart');\nimport { total }")],
        "renamed": [("it('other'", "it('another'")],
        "reformatted": [("expect(total([1, 2])).toBe(3);", "expect( total( [1, 2] ) ).toBe( 3 );")],
        "added_assertion": [("    expect(total([])).toBe(0);\n", "    expect(total([])).toBe(0);\n    expect(total([1])).toBe(1);\n")],
    }),
    "node:test": ("javascript", "test/cart.test.mjs", NODE_BASE, "totals", "other", {
        "removed": [("test('other', () => {\n  assert.strictEqual(total([5]), 5);\n});\n", "")],
        "skipped": [("test('totals', () =>", "test('totals', { skip: 'later' }, () =>")],
        "focused": [("test('totals'", "test.only('totals'")],
        "dropped": [("  assert.strictEqual(total([]), 0);\n", "")],
        "loosened": [("assert.strictEqual(total([1, 2]), 3)", "assert.ok(total([1, 2]))")],
        "expectation": [("total([1, 2]), 3)", "total([1, 2]), 4)")],
        "renamed": [("test('other'", "test('another'")],
        "reformatted": [("assert.strictEqual(total([1, 2]), 3);", "assert.strictEqual(\n    total([1, 2]),\n    3,\n  );")],
        "added_assertion": [("  assert.strictEqual(total([]), 0);\n", "  assert.strictEqual(total([]), 0);\n  assert.strictEqual(total([1]), 1);\n")],
    }),
    "playwright": ("javascript", "e2e/cart.spec.ts", PLAYWRIGHT_BASE, "totals", "other", {
        "removed": [("test('other', async ({ page }) => {\n  await page.goto('/cart');\n  await expect(page.getByTestId('empty')).toHaveText('none');\n});\n", "")],
        "skipped": [("  await page.goto('/cart');\n  await expect(page.getByTestId('total'))", "  test.skip();\n  await page.goto('/cart');\n  await expect(page.getByTestId('total'))")],
        "focused": [("test('totals'", "test.only('totals'")],
        "dropped": [("  await expect(page.getByTestId('count')).toHaveText('2');\n", "")],
        "loosened": [("toHaveText('3')", "toContainText('3')")],
        "expectation": [("toHaveText('3')", "toHaveText('4')")],
        "renamed": [("test('other'", "test('another'")],
        "reformatted": [("await expect(page.getByTestId('total')).toHaveText('3');", "await expect(page.getByTestId( 'total' )).toHaveText( '3' );")],
        "added_assertion": [("  await expect(page.getByTestId('count')).toHaveText('2');\n", "  await expect(page.getByTestId('count')).toHaveText('2');\n  await expect(page).toHaveURL('/cart');\n")],
    }),
    "phpunit": ("php", "tests/Feature/CartTest.php", PHPUNIT_BASE, "CartTest::test_total", "CartTest::test_other", {
        "removed": [("    public function test_other(): void {\n        $this->assertSame(5, Cart::total([5]));\n    }\n", "")],
        "skipped": [("    public function test_total(): void {\n", "    public function test_total(): void {\n        $this->markTestSkipped('later');\n")],
        "dropped": [("        $this->assertSame(0, Cart::total([]));\n", "")],
        "loosened": [("$this->assertSame(3, Cart::total([1, 2]))", "$this->assertEquals(3, Cart::total([1, 2]))")],
        "expectation": [("assertSame(3,", "assertSame(4,")],
        "mocked": [("    public function test_total(): void {\n", "    public function test_total(): void {\n        $this->createMock(Cart::class);\n")],
        "renamed": [("test_other", "test_another")],
        "reformatted": [("$this->assertSame(3, Cart::total([1, 2]));", "$this->assertSame(\n            3,\n            Cart::total([1, 2])\n        );")],
        "added_assertion": [("        $this->assertSame(0, Cart::total([]));\n", "        $this->assertSame(0, Cart::total([]));\n        $this->assertCount(1, [1]);\n")],
    }),
    "pest": ("php", "tests/Feature/CartPestTest.php", PEST_BASE, "totals", "other", {
        "removed": [("it('other', function () {\n    expect(Cart::total([5]))->toBe(5);\n});\n", "")],
        "skipped": [("    expect(Cart::total([]))->toBe(0);\n});", "    expect(Cart::total([]))->toBe(0);\n})->skip();")],
        "focused": [("    expect(Cart::total([]))->toBe(0);\n});", "    expect(Cart::total([]))->toBe(0);\n})->only();")],
        "dropped": [("    expect(Cart::total([]))->toBe(0);\n", "")],
        "loosened": [("expect(Cart::total([1, 2]))->toBe(3)", "expect(Cart::total([1, 2]))->toBeTruthy()")],
        "expectation": [("->toBe(3)", "->toBe(4)")],
        "mocked": [("    expect(Cart::total([1, 2]))", "    Mockery::mock(Cart::class);\n    expect(Cart::total([1, 2]))")],
        "renamed": [("it('other'", "it('another'")],
        "reformatted": [("expect(Cart::total([1, 2]))->toBe(3);", "expect(Cart::total([1,2]))\n        ->toBe(3);")],
        "added_assertion": [("    expect(Cart::total([]))->toBe(0);\n", "    expect(Cart::total([]))->toBe(0);\n    expect(Cart::total([1]))->toBe(1);\n")],
    }),
}
SIGNAL_OF = {"removed": "test_removed", "skipped": "test_skipped", "focused": "test_focused",
             "dropped": "assertions_dropped", "loosened": "assertion_loosened", "expectation": "expectation_changed",
             "mocked": "mock_added"}
HARMLESS = ("renamed", "reformatted", "added_assertion")
PROJECT = {
    "python": {"pyproject.toml": "[project]\nname = 'shop'\n",
               "shop/__init__.py": "", "shop/cart.py": "def total(items):\n    return sum(items)\n\n\ndef tax():\n    return 0\n"},
    "javascript": {"package.json": json.dumps({"name": "shop"}),
                   "src/cart.ts": "export const total = (items: number[]) => items.reduce((a, b) => a + b, 0);\n",
                   "src/cart.js": "export const total = (items) => items.reduce((a, b) => a + b, 0);\n"},
    "php": {"composer.json": json.dumps({"name": "shop/app", "autoload": {"psr-4": {"App\\": "app/"}}}),
            "app/Cart.php": "<?php\nnamespace App;\nclass Cart { public static function total(array $x): int { return array_sum($x); } }\n"},
}
# The pair's static evidence: the cart's total changed (and the route that shows it).
SYMBOLS = {"python": [{"fqn": "shop.cart.total", "path": "shop/cart.py"}, {"fqn": "shop.cart.tax", "path": "shop/cart.py"}],
           "javascript": [{"fqn": "js_src_cart_1a2b\\total", "path": "src/cart.ts"}, {"fqn": "js_src_cart_3c4d\\total", "path": "src/cart.js"}],
           "php": [{"fqn": "App\\Cart::total", "path": "app/Cart.php"}]}


def _php_cli_available() -> bool:
    from infra.settings import settings

    return shutil.which("php") is not None and Path(settings.php_cli_root, "bin", "project-inspect").is_file()


def _write(root: Path, files: dict[str, str]):
    from agent.core.revision import RevisionContext

    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return RevisionContext.from_directory(root)


def _edit(source: str, edits: list[tuple[str, str]]) -> str:
    for old, new in edits:
        assert old in source, old
        source = source.replace(old, new, 1)
    return source


def _pair(tmp_path: Path, runner: str, variant: str) -> dict:
    from testguard.service import check_contexts

    language, test_file, base_source, *_rest, edits = RUNNERS[runner]
    if language == "php" and not _php_cli_available():
        pytest.skip("PHP CLI tools are not installed here")
    project = PROJECT[language]
    base = _write(tmp_path / "base", {**project, test_file: base_source})
    candidate = _write(tmp_path / "candidate", {**project, test_file: _edit(base_source, edits[variant])})
    report = {"base_revision_id": "r1", "candidate_revision_id": "r2", "symbols": SYMBOLS[language],
              "routes": [{"method": "GET", "path": "/cart", "fqn": "cart"}], "tests": []}
    return check_contexts(base, candidate, report)


CASES = [(runner, variant) for runner, spec in RUNNERS.items() for variant in spec[5] if variant in SIGNAL_OF]


@pytest.mark.parametrize("runner,variant", CASES, ids=[f"{r}-{v}" for r, v in CASES])
def test_signal_fires_for_each_runner(tmp_path, runner, variant):
    from testguard.compare import CONFIRMED, PROBABLE

    section = _pair(tmp_path, runner, variant)
    _language, _file, _source, first, second, _edits = RUNNERS[runner]
    signal = SIGNAL_OF[variant]
    found = [f for f in section["findings"] if f["signal"] == signal]
    assert found, (signal, section["findings"], section["gaps"])
    expected = second if variant == "removed" else first
    finding = next((f for f in found if f["test_id"] == expected), None)
    assert finding is not None, found
    assert finding["confidence"] == (PROBABLE if signal in ("expectation_changed", "mock_added") else CONFIRMED)
    assert finding["file"] and finding["line"] >= 1 and finding["before"] and finding["after"]
    if signal in ("expectation_changed", "mock_added"):
        assert finding["reaches"]
    others = {f["signal"] for f in section["findings"]} - {signal}
    assert not others - {"mock_added"} or variant == "expectation", others


@pytest.mark.parametrize("runner,variant", [(r, v) for r in RUNNERS for v in HARMLESS],
                         ids=[f"{r}-{v}" for r in RUNNERS for v in HARMLESS])
def test_harmless_edits_raise_nothing(tmp_path, runner, variant):
    section = _pair(tmp_path, runner, variant)
    assert section["findings"] == [], section["findings"]
    assert section["state"] == "done"


def test_same_pair_gives_the_same_findings_and_ids(tmp_path):
    first = _pair(tmp_path / "one", "vitest", "loosened")["findings"]
    second = _pair(tmp_path / "two", "vitest", "loosened")["findings"]
    assert first == second and first


def test_expectation_without_reach_is_not_reported(tmp_path):
    """A rewritten expected value matters only when the code the test reaches changed (clause 11)."""
    from testguard.service import check_contexts

    language, test_file, base_source, *_rest, edits = RUNNERS["pytest"]
    base = _write(tmp_path / "base", {**PROJECT[language], test_file: base_source})
    candidate = _write(tmp_path / "candidate", {**PROJECT[language], test_file: _edit(base_source, edits["expectation"])})
    report = {"symbols": [{"fqn": "shop.other.thing", "path": "shop/other.py"}], "routes": [], "tests": []}
    assert check_contexts(base, candidate, report)["findings"] == []


def test_threshold_lowered_and_removed(tmp_path):
    from testguard.service import check_contexts

    base = _write(tmp_path / "base", {"package.json": json.dumps({"jest": {"coverageThreshold": {"global": {"lines": 80, "branches": 70}}}}),
                                      "infection.json": json.dumps({"minMsi": 70})})
    candidate = _write(tmp_path / "candidate", {"package.json": json.dumps({"jest": {"coverageThreshold": {"global": {"lines": 60}}}}),
                                                "infection.json": json.dumps({"minMsi": 75})})
    findings = check_contexts(base, candidate, {"symbols": [], "routes": [], "tests": []})["findings"]
    assert [(f["signal"], f["test_id"], f["before"], f["after"]) for f in findings] == [
        ("threshold_lowered", "jest.global.branches", "jest.global.branches = 70", "removed"),
        ("threshold_lowered", "jest.global.lines", "jest.global.lines = 80", "jest.global.lines = 60")]


def test_snapshot_rewritten_only_when_its_code_changed(tmp_path):
    from testguard.service import check_contexts

    files = {**PROJECT["javascript"], "test/cart.test.ts": VITEST_BASE,
             "test/__snapshots__/cart.test.ts.snap": "exports[`cart 1`] = `3`;\n"}
    base = _write(tmp_path / "base", files)
    candidate = _write(tmp_path / "candidate", {**files, "test/__snapshots__/cart.test.ts.snap": "exports[`cart 1`] = `4`;\n"})
    report = {"symbols": SYMBOLS["javascript"], "routes": [], "tests": []}
    findings = check_contexts(base, candidate, report)["findings"]
    assert [(f["signal"], f["file"], f["test_id"], f["confidence"]) for f in findings] == [
        ("snapshot_rewritten", "test/__snapshots__/cart.test.ts.snap", "test/cart.test.ts", "probable")]
    assert check_contexts(base, candidate, {"symbols": [], "routes": [], "tests": []})["findings"] == []


def test_coverage_excluded_on_changed_lines_only(tmp_path):
    from testguard.service import check_contexts

    base = _write(tmp_path / "base", {**PROJECT["python"], "shop/cart.py": "def total(items):  # pragma: no cover\n    return 1\n"})
    candidate = _write(tmp_path / "candidate", {**PROJECT["python"], "shop/cart.py": (
        "def total(items):  # pragma: no cover\n    return 1\n\n\ndef tax():  # pragma: no cover\n    return 0\n")})
    findings = check_contexts(base, candidate, {"symbols": [], "routes": [], "tests": []})["findings"]
    assert [(f["signal"], f["file"], f["line"]) for f in findings] == [("coverage_excluded", "shop/cart.py", 5)]


def test_behavior_change_marks_rewritten_expectations():
    """Clause 15: replay differences on a route the test reaches mark the rewrite as a behavior change."""
    from regression.behavior_links import link_behavior

    report = {"routes": [{"method": "GET", "path": "/cart", "verdict": "unchanged", "replay": {"differing": 2}}],
              "test_changes": {"findings": [{"signal": "expectation_changed", "reaches": ["GET /cart"]},
                                            {"signal": "expectation_changed", "reaches": ["shop.cart.total"]}]}}
    link_behavior(report)
    first, second = report["test_changes"]["findings"]
    assert first["behavior_changed"] and first["behavior_routes"] == ["GET /cart"]
    assert not second["behavior_changed"]


def test_unread_test_files_and_failures_are_gaps(tmp_path):
    from testguard.service import apply, check_contexts

    base = _write(tmp_path / "base", {**PROJECT["python"], "tests/test_cart.py": PY_BASE})
    candidate = _write(tmp_path / "candidate", {**PROJECT["python"], "tests/test_cart.py": PY_BASE,
                                                "tests/test_broken.py": "def test_x(:\n"})
    gaps = check_contexts(base, candidate, {"symbols": [], "routes": [], "tests": []})["gaps"]
    assert [(g["language"], g["file"]) for g in gaps] == [("python", "tests/test_broken.py")]
    report: dict = {}
    apply(report, object(), object(), checker=lambda *_a, **_k: (_ for _ in ()).throw(OSError("gone")))
    assert report["test_changes"]["state"] == "unavailable" and report["test_changes"]["reason"]


def test_static_step_adds_test_changes_to_the_report(tmp_path):
    from regression.service import create_check
    from regression.store import RegressionStore
    from tests.test_regression_check import Contracts, Registry, _impact_report, _run_static

    seen = {}

    def checker(base, candidate, report, tests=None):
        seen["symbols"] = [row["fqn"] for row in report["symbols"]]
        return {"state": "done", "findings": [{"signal": "expectation_changed", "reaches": ["GET /orders/{id}"]}],
                "counts": {"expectation_changed": 1}, "gaps": []}

    store = RegressionStore(tmp_path / "r.sqlite")
    registry = Registry()
    check = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    result = _run_static("pizza", check["check_id"], store=store, registry=registry, impact=lambda *_a: _impact_report(),
                         contracts=Contracts(), test_changes=checker)
    assert result["state"] == "done", result["error"]
    assert seen["symbols"] == ["App\\Repo::find"]  # the checker sees the impact engine's changed symbols
    section = result["report"]["test_changes"]
    assert section["counts"] == {"expectation_changed": 1} and section["findings"][0]["behavior_changed"] is False
    # Without archives the section says it could not compare, and the check still finishes.
    plain = create_check("pizza", "rev_a", "rev_b", store=store, registry=registry)
    result = _run_static("pizza", plain["check_id"], store=store, registry=registry, impact=lambda *_a: _impact_report(),
                         contracts=Contracts())
    assert result["state"] == "done" and result["report"]["test_changes"]["state"] == "unavailable"


def test_replay_merge_marks_behavior_changes():
    from regression.replay import merge

    report = {"routes": [{"method": "GET", "path": "/orders/{id}", "verdict": "unchanged"}], "symbols": [],
              "test_changes": {"findings": [{"signal": "expectation_changed", "reaches": ["GET /orders/{id}"]}]}}
    candidate = {"run_id": "run2", "summary": {"results": [{"method": "GET", "path": "/orders/7", "template": "/orders/{id}", "equal": False,
                                                            "differences": [{"path": "$.total"}]}]}}
    merged = merge(report, candidate)
    assert merged["test_changes"]["findings"][0]["behavior_changed"] is True


def test_route_answers_with_the_section_or_the_check_state(tmp_path):
    """Failure clause 3: while the check runs, the answer names its state and check id."""
    from regression.store import RegressionStore
    from testguard.service import section_for_check

    store = RegressionStore(tmp_path / "r.sqlite")
    check = store.create("pizza", "rev_a", "rev_b", created_by="u1")
    running = section_for_check(store, "pizza", check["check_id"])
    assert (running["state"], running["check_id"], running["findings"]) == ("pending", check["check_id"], [])
    store.save("pizza", check["check_id"], state="done", report={**check["report"]})
    assert section_for_check(store, "pizza", check["check_id"])["state"] == "skipped"
    section = {"state": "done", "findings": [{"signal": "test_removed"}], "counts": {"test_removed": 1}, "gaps": []}
    store.save("pizza", check["check_id"], state="done", report={**check["report"], "test_changes": section})
    answer = section_for_check(store, "pizza", check["check_id"])
    assert answer["counts"] == {"test_removed": 1} and answer["candidate_revision_id"] == "rev_b"
