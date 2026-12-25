"""The ``test_assertions`` capability: markers, assertions, mocks and body digests per test, for each language.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-4 and 14.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest


def _context(root: Path, files: dict[str, str]):
    from agent.core.revision import RevisionContext

    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return RevisionContext.from_directory(root)


def _collect(context):
    from agent import default_registry
    from agent.core.capability import Capability

    return default_registry().collect(Capability.TEST_ASSERTIONS, context).records


def _cases(records):
    from agent.core.records import TestCaseRecord

    return {record.test_id: record for record in records if isinstance(record, TestCaseRecord)}


def _assertions(case):
    return [(a.kind, a.strength, a.expected_text) for a in case.assertions]


# ── python ─────────────────────────────────────────────────────────────────────

PY_TEST = '''import unittest
from unittest import mock
import pytest
from shop.orders import total, Cart


def test_total():
    assert total([1, 2]) == 3
    assert total([]) == pytest.approx(0)
    assert 3 != total([2])
    with pytest.raises(ValueError):
        total(None)
    with pytest.raises(Exception):
        total("x")


@pytest.mark.skip(reason="flaky")
def test_skipped():
    assert Cart().items is not None


@pytest.mark.xfail
def test_expected_failure():
    assert total([1]) == 2


@mock.patch("shop.orders.tax_rate")
def test_patched(rate, monkeypatch, mocker):
    monkeypatch.setattr(Cart, "limit", 3)
    mocker.patch("shop.orders.send")
    assert_valid_cart(Cart())


def test_skips_itself():
    pytest.skip("not ready")
    assert total([]) == 0


class OrderTest(unittest.TestCase):
    def test_eq(self):
        self.assertEqual(3, total([1, 2]))
        self.assertTrue(total([1]))
        self.assertIn(1, [total([1])])
        with mock.patch.object(Cart, "save") as save:
            Cart().save()
            save.assert_called_once_with()

    def test_skip_test(self):
        self.skipTest("later")


@unittest.skip("whole class")
class SkippedTest(unittest.TestCase):
    def test_inherits(self):
        self.assertIsNone(None)
'''


def test_python_reads_assertions_markers_and_mocks(tmp_path):
    from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN

    cases = _cases(_collect(_context(tmp_path, {"pyproject.toml": "[project]\nname='shop'\n",
                                                "shop/orders.py": "def total(x):\n    return sum(x)\n",
                                                "tests/test_orders.py": PY_TEST})))
    assert _assertions(cases["test_total"]) == [("assert ==", EXACT, "3"), ("assert ==", PARTIAL, "pytest.approx(0)"),
                                                ("assert !=", PRESENCE, "3"), ("raises", EQUAL, "ValueError"),
                                                ("raises", PRESENCE, "Exception")]
    assert cases["test_total"].assertions[2].negated
    assert cases["test_total"].runner == "pytest" and cases["test_total"].marker is None
    assert cases["test_skipped"].marker == "skip" and "flaky" in cases["test_skipped"].marker_text
    assert cases["test_expected_failure"].marker == "xfail"
    assert cases["test_skips_itself"].marker == "skip"
    assert cases["test_patched"].mocks == ("shop.orders.tax_rate", "shop.orders.Cart.limit", "shop.orders.send")
    assert _assertions(cases["test_patched"]) == [("assert_valid_cart", UNKNOWN, "")]
    eq = cases["OrderTest::test_eq"]
    assert eq.runner == "unittest"
    assert [(kind, strength) for kind, strength, _ in _assertions(eq)] == [
        ("assertEqual", EXACT), ("assertTrue", PRESENCE), ("assertIn", PARTIAL), ("assert_called_once_with", EQUAL)]
    assert eq.assertions[0].expected_text == "3"  # the literal is the expected value, whichever side it is on
    assert eq.mocks == ("shop.orders.Cart.save",)
    assert cases["OrderTest::test_skip_test"].marker == "skip"
    assert cases["SkippedTest::test_inherits"].marker == "skip"


def test_python_assertion_digests_follow_values_not_positions(tmp_path):
    first = _cases(_collect(_context(tmp_path / "a", {"pyproject.toml": "", "tests/test_a.py":
                                                      "def test_x():\n    assert f(1) == 2\n"})))["test_x"]
    moved = _cases(_collect(_context(tmp_path / "b", {"pyproject.toml": "", "tests/test_b.py":
                                                      "\n\n# moved\ndef test_y():\n    assert f(1)   ==   2\n"})))["test_y"]
    changed = _cases(_collect(_context(tmp_path / "c", {"pyproject.toml": "", "tests/test_a.py":
                                                        "def test_x():\n    assert f(1) == 3\n"})))["test_x"]
    assert first.body_digest == moved.body_digest  # a moved test keeps its match
    assert first.assertions[0].subject_digest == changed.assertions[0].subject_digest
    assert first.assertions[0].expected_digest != changed.assertions[0].expected_digest
    assert first.body_digest != changed.body_digest


def test_python_gaps_and_coverage_ignores(tmp_path):
    from agent.core.records import CoverageIgnoreRecord, TestFileGapRecord

    records = _collect(_context(tmp_path, {
        "pyproject.toml": "",
        "tests/test_broken.py": "def test_x(:\n",
        "shop/cart.py": "def total():  # pragma: no cover\n    return 1\n\n# pragma: no cover in text\ns = '# pragma: no cover'\n"}))
    gaps = [record for record in records if isinstance(record, TestFileGapRecord)]
    assert [(gap.language, gap.file) for gap in gaps] == [("python", "tests/test_broken.py")]
    assert "does not parse" in gaps[0].reason
    ignores = [(r.file, r.line) for r in records if isinstance(r, CoverageIgnoreRecord)]
    assert ignores == [("shop/cart.py", 1), ("shop/cart.py", 4)]  # comments only, never a string


# ── javascript ────────────────────────────────────────────────────────────────

JS_TEST = """import { describe, it, test, expect, vi } from 'vitest';
import * as cart from '../src/cart';
import { Api } from '../src/api';
import assert from 'node:assert/strict';
vi.mock('../src/api');

describe('cart', () => {
  it('totals', async () => {
    expect(cart.total([1, 2])).toBe(3);
    expect(cart.total([])).not.toEqual(1);
    await expect(Promise.resolve(1)).resolves.toBe(1);
    expect(() => cart.total(null)).toThrow();
    expect(() => cart.total(null)).toThrow(TypeError);
    expect(cart.view()).toMatchObject({ id: 1 });
    assert.strictEqual(cart.total([1]), 1);
    expectValidCart(cart);
  });
  it.skip('skipped', () => { expect(1).toBeTruthy(); });
  xit('x skipped', () => {});
  describe.only('focused', () => {
    it('inner', () => {
      const spy = vi.spyOn(cart, 'total');
      const api = vi.spyOn(Api, 'load');
      expect(spy).toHaveBeenCalledWith([1]);
    });
  });
  it.todo('later');
  it.each([[1, 1]])('each %i', (a, b) => { expect(a).toBe(b); });
});
fit('focused alone', () => {});
test('chai', () => { expect(x).to.deep.equal({ a: 1 }); expect(y).to.be.true; expect(z).to.equal(2); });
"""

NODE_TEST = """import { test } from 'node:test';
import assert from 'node:assert';
test('skipped by option', { skip: true }, () => { assert.equal(1, 1); });
test('kept', { skip: false }, () => { assert.deepStrictEqual({ a: 1 }, { a: 1 }); assert.ok(true); });
"""

PLAYWRIGHT_TEST = """import { test, expect } from '@playwright/test';
test.describe('checkout', () => {
  test('total', async ({ page }) => {
    test.skip();
    await page.goto('/cart');
    await expect(page.getByTestId('total')).toHaveText('3');
    await expect(page).toHaveScreenshot();
  });
  test.fixme('later', async () => {});
});
"""


def test_javascript_reads_assertions_markers_and_mocks(tmp_path):
    from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN

    cases = _cases(_collect(_context(tmp_path, {
        "package.json": json.dumps({"name": "shop"}),
        "src/cart.ts": "export const total = (x: number[]) => x.length;\n",
        "src/api.ts": "export class Api { static load() {} }\n",
        "test/cart.test.ts": JS_TEST,
        "test/node.test.mjs": NODE_TEST,
        "e2e/checkout.spec.ts": PLAYWRIGHT_TEST})))
    totals = cases["cart > totals"]
    assert totals.runner == "vitest" and totals.marker is None
    assert _assertions(totals) == [("toBe", EXACT, "3"), ("not.toEqual", PRESENCE, "1"), ("resolves.toBe", EXACT, "1"),
                                   ("toThrow", PRESENCE, ""), ("toThrow", EQUAL, "TypeError"),
                                   ("toMatchObject", PARTIAL, "{ id: 1 }"), ("assert.strictEqual", EXACT, "1"),
                                   ("expectValidCart", UNKNOWN, "")]
    assert totals.assertions[1].negated
    assert totals.mocks == ("src/api.ts",)  # vi.mock at the top applies to every test of the file
    assert cases["cart > skipped"].marker == "skip"
    assert cases["cart > x skipped"].marker == "skip"
    inner = cases["cart > focused > inner"]
    assert inner.marker == "focus"
    assert inner.mocks == ("src/api.ts", "src/cart.ts#total", "src/api.ts#Api.load")
    assert cases["cart > later"].marker == "todo"
    assert _assertions(cases["cart > each %i"]) == [("toBe", EXACT, "b")]
    assert cases["focused alone"].marker == "focus"
    assert _assertions(cases["chai"]) == [("to.deep.equal", EQUAL, "{ a: 1 }"), ("to.be.true", EXACT, ""),
                                          ("to.equal", EXACT, "2")]
    assert cases["skipped by option"].marker == "skip" and cases["skipped by option"].runner == "node:test"
    assert cases["kept"].marker is None
    assert _assertions(cases["kept"]) == [("assert.deepStrictEqual", EXACT, "{ a: 1 }"), ("assert.ok", PRESENCE, "")]
    playwright = cases["checkout > total"]
    assert playwright.runner == "playwright" and playwright.marker == "skip"
    assert _assertions(playwright) == [("toHaveText", EQUAL, "'3'"), ("toHaveScreenshot", EQUAL, "")]
    assert cases["checkout > later"].marker == "skip"


def test_javascript_gaps_and_coverage_ignores(tmp_path):
    from agent.core.records import CoverageIgnoreRecord, TestCaseRecord

    records = _collect(_context(tmp_path, {
        "package.json": "{}",
        "src/cart.js": "export function total(x) {\n  /* istanbul ignore next */\n  return x;\n}\n// c8 ignore next\n",
        "test/a.test.js": "it('a', () => { expect(1).toBe(1); });\n",
        "test/b.test.js": "it('b', () => { expect(1).toBe(1); });\n"}))
    ignores = [(r.file, r.line) for r in records if isinstance(r, CoverageIgnoreRecord)]
    assert ignores == [("src/cart.js", 2), ("src/cart.js", 5)]
    a, b = (next(r for r in records if isinstance(r, TestCaseRecord) and r.test_id == name) for name in ("a", "b"))
    assert a.body_digest == b.body_digest  # same body under another title: a move candidate


# ── php ────────────────────────────────────────────────────────────────────────

def _php_cli_available() -> bool:
    from infra.settings import settings

    return shutil.which("php") is not None and Path(settings.php_cli_root, "bin", "project-inspect").is_file()


needs_php = pytest.mark.skipif(not _php_cli_available(), reason="PHP CLI tools are not installed here")

PHPUNIT_TEST = """<?php
namespace Tests\\Feature;
use App\\Cart;
use Illuminate\\Support\\Facades\\Mail;
use Tests\\TestCase;
class CartTest extends TestCase {
    public function test_total(): void {
        $cart = $this->createMock(Cart::class);
        Mail::fake();
        $this->assertSame(3, (new Cart())->total());
        $this->assertTrue(true);
        $this->expectException(\\InvalidArgumentException::class);
        $response = $this->getJson('/api/cart');
        $response->assertStatus(200)->assertJsonPath('total', 3);
        $this->get('/')->assertOk();
        $this->assertValidCart($cart);
    }
    public function test_skipped(): void {
        $this->markTestSkipped('later');
        $this->assertEquals(1, 1);
    }
    public function test_incomplete(): void {
        $this->markTestIncomplete();
    }
}
"""

PEST_TEST = """<?php
use App\\Cart;
describe('cart', function () {
    it('totals', function () {
        expect((new Cart())->total())->toBe(3)->and(2)->toEqual(2);
        expect(1)->not->toBe(2);
        Mockery::mock(Cart::class);
    });
    it('later')->todo();
    test('focused', function () { expect(true)->toBeTrue(); })->only();
})->skip();
it('outside', function () { expect([1])->toMatchArray([1]); });
"""


@needs_php
def test_php_reads_phpunit_and_pest_assertions(tmp_path):
    from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN

    cases = _cases(_collect(_context(tmp_path, {
        "composer.json": json.dumps({"name": "shop/app"}),
        "app/Cart.php": "<?php\nnamespace App;\nclass Cart { public function total(): int { return 3; } }\n",
        "tests/Feature/CartTest.php": PHPUNIT_TEST,
        "tests/Feature/PestTest.php": PEST_TEST})))
    total = cases["CartTest::test_total"]
    assert total.runner == "phpunit" and total.marker is None
    assert _assertions(total) == [("assertSame", EXACT, "3"), ("assertTrue", PRESENCE, ""),
                                  ("expectException", EQUAL, "InvalidArgumentException::class"),
                                  ("assertStatus", EQUAL, "200"), ("assertJsonPath", EQUAL, "3"),
                                  ("assertOk", EQUAL, ""), ("assertValidCart", UNKNOWN, "")]
    assert total.mocks == ("App\\Cart", "Illuminate\\Support\\Facades\\Mail")
    assert cases["CartTest::test_skipped"].marker == "skip"
    assert cases["CartTest::test_incomplete"].marker == "todo"
    totals = cases["cart > totals"]
    assert totals.runner == "pest" and totals.marker == "skip"  # describe(...)->skip() covers its tests
    assert _assertions(totals) == [("toBe", EXACT, "3"), ("toEqual", EQUAL, "2"), ("not->toBe", PRESENCE, "2")]
    assert totals.mocks == ("App\\Cart",)
    assert cases["cart > later"].marker == "todo"
    assert cases["cart > focused"].marker == "focus"
    assert _assertions(cases["outside"]) == [("toMatchArray", PARTIAL, '{"array":[{"key":null,"value":1}],"truncated":false}')]
    assert cases["outside"].marker is None


@needs_php
def test_php_gaps_and_coverage_ignore_comments(tmp_path):
    from agent.core.records import CoverageIgnoreRecord, TestFileGapRecord

    records = _collect(_context(tmp_path, {
        "composer.json": "{}",
        "app/Cart.php": ("<?php\nnamespace App;\nclass Cart {\n    // @codeCoverageIgnoreStart\n"
                         "    public function a(): int { return 1; }\n    // @codeCoverageIgnoreEnd\n"
                         "    /** @codeCoverageIgnore */\n    public function b(): int { return 2; }\n}\n"),
        "tests/BrokenTest.php": "<?php\nclass BrokenTest extends TestCase { public function test_x( }\n"}))
    assert [(r.file, r.line) for r in records if isinstance(r, CoverageIgnoreRecord)] == [
        ("app/Cart.php", 4), ("app/Cart.php", 6), ("app/Cart.php", 7)]
    gaps = [r for r in records if isinstance(r, TestFileGapRecord)]
    assert [gap.file for gap in gaps] == ["tests/BrokenTest.php"] and "does not parse" in gaps[0].reason


def test_php_reads_recorded_calls_without_the_cli():
    """The provider reads only the facts payload, so it is checked here without PHP as well."""
    from agent.core.facts import PHP_FACTS_SCHEMA, PhpFacts
    from agent.plugins.languages.php.assertions import provide_assertions
    from agent.core.assertion_strength import EQUAL, EXACT

    call = {"scope": "Tests\\CartTest::test_total", "parent": None, "kind": "method", "receiver": "this"}
    payload = {"schema": PHP_FACTS_SCHEMA, "files": [{"path": "tests/CartTest.php", "classes": [
        {"fqn": "Tests\\CartTest", "name": "CartTest", "kind": "class", "extends": "TestCase", "methods": [
            {"name": "test_total", "visibility": "public", "line": 3, "end_line": 6}]}], "calls": [
        {**call, "id": 0, "line": 4, "name": "assertSame", "args": [{"name": None, "value": 3},
                                                                    {"name": None, "value": {"expr": "$x"}}], "chain": []},
        {**call, "id": 1, "line": 5, "name": "assertEquals", "args": [{"name": None, "value": 3},
                                                                      {"name": None, "value": {"expr": "$x"}}], "chain": []}]}]}
    case = next(r for r in provide_assertions(PhpFacts(payload)) if getattr(r, "test_id", "") == "CartTest::test_total")
    assert [(a.kind, a.strength) for a in case.assertions] == [("assertSame", EXACT), ("assertEquals", EQUAL)]
    assert case.assertions[0].subject_digest == case.assertions[1].subject_digest  # same place, looser check
