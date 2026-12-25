"""PHP ``test_assertions``: what is inside each PHPUnit test method and Pest test, from the PHP facts export.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-4 and 14. Read only from the
calls the facts exporter records (``php-facts-5``), never from source text: ``$this->assert*`` and
response assertions (Laravel's ``assertStatus``, Symfony's ``assertResponseStatusCodeSame``) on the strength
scale of @api/Python-Service/app/agent/core/assertion_strength.py; ``expectException``; ``markTestSkipped`` and
``markTestIncomplete``; Pest ``expect()`` chains and ``->skip()``, ``->todo()``, ``->only()``; and mocks made
with ``createMock``, Laravel's ``mock``/``spy``/facade fakes, or Mockery. ``@codeCoverageIgnore`` comments
come from the exporter's ``coverage_ignores``. A test's body digest hashes its calls without positions.
"""

from __future__ import annotations

import json
from typing import Any

from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN, cut, digest
from agent.core.facts import literal_str
from agent.core.records import AssertionRecord, CoverageIgnoreRecord, TestCaseRecord, TestFileGapRecord
from agent.plugins.languages.php.testing import _TEST_DIRS, _is_test_class, _is_test_method

LANGUAGE = "php"
MAX_ASSERTIONS = 200

# PHPUnit, Laravel's TestResponse and database assertions, Symfony's WebTestCase assertions.
_ASSERTIONS = {
    **dict.fromkeys(("assertSame", "assertNull", "assertSelectorTextSame", "assertExactJson",
                     "assertJsonStringEqualsJsonString", "assertStringEqualsFile", "assertFileEquals",
                     "assertIdentical"), EXACT),
    **dict.fromkeys(("assertEquals", "assertCount", "assertSameSize", "assertStatus", "assertOk", "assertCreated",
                     "assertAccepted", "assertNoContent", "assertNotFound", "assertForbidden", "assertUnauthorized",
                     "assertUnprocessable", "assertConflict", "assertGone", "assertMethodNotAllowed", "assertFound",
                     "assertMovedPermanently", "assertBadRequest", "assertServerError", "assertTooManyRequests",
                     "assertPaymentRequired", "assertRedirect", "assertRedirectToRoute", "assertJsonPath",
                     "assertJsonCount", "assertDatabaseCount", "assertViewIs", "assertResponseStatusCodeSame",
                     "assertResponseRedirects", "assertResponseHeaderSame", "assertRouteSame",
                     "assertPageTitleSame", "assertInputValueSame", "assertDownload", "assertHeader",
                     "assertCookie", "assertPlainCookie", "assertContent", "assertStreamedContent",
                     "assertSoftDeleted", "assertModelExists", "assertJsonValidationErrors",
                     "assertJsonValidationErrorFor", "assertSessionHasInput", "assertXmlStringEqualsXmlString",
                     "assertEmailCount", "assertQueued", "assertSent", "assertDispatched", "assertPushed",
                     "assertDispatchedTimes", "assertSentTimes"), EQUAL),
    **dict.fromkeys(("assertEqualsCanonicalizing", "assertEqualsIgnoringCase", "assertEqualsWithDelta",
                     "assertContains", "assertContainsEquals", "assertContainsOnly", "assertContainsOnlyInstancesOf",
                     "assertStringContainsString", "assertStringContainsStringIgnoringCase",
                     "assertStringStartsWith", "assertStringEndsWith", "assertMatchesRegularExpression",
                     "assertRegExp", "assertStringMatchesFormat", "assertArrayHasKey", "assertObjectHasProperty",
                     "assertObjectHasAttribute", "assertInstanceOf", "assertGreaterThan",
                     "assertGreaterThanOrEqual", "assertLessThan", "assertLessThanOrEqual", "assertIsArray",
                     "assertIsString", "assertIsInt", "assertIsFloat", "assertIsBool", "assertIsNumeric",
                     "assertIsObject", "assertIsList", "assertIsIterable", "assertJson", "assertJsonFragment",
                     "assertJsonStructure", "assertExactJsonStructure", "assertSee", "assertSeeText",
                     "assertSeeInOrder", "assertSeeTextInOrder", "assertDatabaseHas", "assertViewHas",
                     "assertViewHasAll", "assertSessionHas", "assertSessionHasAll", "assertSessionHasErrors",
                     "assertInvalid", "assertValid", "assertSelectorTextContains", "assertAnySelectorTextContains",
                     "assertResponseHeaderHas", "assertResponseFormatSame", "assertSelectorCount",
                     "assertCheckboxChecked", "assertLocation", "assertRedirectContains", "assertJsonIsArray",
                     "assertJsonIsObject", "assertXmlStringEqualsXmlFile", "assertMatchesJsonSnapshot",
                     "assertMatchesSnapshot", "assertArraySubset"), PARTIAL),
    **dict.fromkeys(("assertTrue", "assertFalse", "assertNotNull", "assertNotEmpty", "assertEmpty", "assertNotSame",
                     "assertNotEquals", "assertNotContains", "assertStringNotContainsString", "assertArrayNotHasKey",
                     "assertNotInstanceOf", "assertDontSee", "assertDontSeeText", "assertJsonMissing",
                     "assertJsonMissingPath", "assertJsonMissingExact", "assertDatabaseMissing", "assertSuccessful",
                     "assertResponseIsSuccessful", "assertResponseIsUnprocessable", "assertSelectorExists",
                     "assertSelectorNotExists", "assertSelectorTextNotContains", "assertFileExists",
                     "assertDirectoryExists", "assertIsReadable", "assertIsWritable", "assertNotCount",
                     "assertSessionMissing", "assertSessionHasNoErrors", "assertSessionDoesntHaveErrors",
                     "assertNotDispatched", "assertNotSent", "assertNothingSent", "assertNothingDispatched",
                     "assertNotPushed", "assertNothingPushed", "assertNotQueued", "assertModelMissing",
                     "assertJsonMissingValidationErrors", "assertNoRedirect", "assertHeaderMissing",
                     "assertCookieMissing", "assertResponseNotHasHeader", "assertFinite", "assertNan",
                     "assertIsNotArray", "assertIsNotString", "assertFileDoesNotExist"), PRESENCE),
}
# Assertions written (expected, actual): PHPUnit's convention.
_EXPECTED_FIRST = {"assertSame", "assertEquals", "assertEqualsCanonicalizing", "assertEqualsIgnoringCase",
                   "assertEqualsWithDelta", "assertNotSame", "assertNotEquals", "assertCount", "assertNotCount",
                   "assertContains", "assertContainsEquals", "assertNotContains", "assertStringContainsString",
                   "assertStringContainsStringIgnoringCase", "assertStringNotContainsString",
                   "assertStringStartsWith", "assertStringEndsWith", "assertMatchesRegularExpression", "assertRegExp",
                   "assertArrayHasKey", "assertArrayNotHasKey", "assertInstanceOf", "assertNotInstanceOf",
                   "assertGreaterThan", "assertGreaterThanOrEqual", "assertLessThan", "assertLessThanOrEqual",
                   "assertJsonStringEqualsJsonString", "assertSameSize", "assertStringEqualsFile",
                   "assertXmlStringEqualsXmlString", "assertStringMatchesFormat", "assertObjectHasProperty"}

# Assertions written (key, expected value): the key belongs to the subject.
_KEYED = {"assertJsonPath", "assertViewHas", "assertSessionHas", "assertHeader", "assertCookie", "assertPlainCookie",
          "assertResponseHeaderSame", "assertSelectorTextSame", "assertSelectorTextContains", "assertInputValueSame",
          "assertDatabaseHas", "assertDatabaseCount", "assertDatabaseMissing"}

# Pest expectations.
_EXPECTATIONS = {
    **dict.fromkeys(("toBe", "toBeTrue", "toBeFalse", "toBeNull", "toBeNan"), EXACT),
    **dict.fromkeys(("toEqual", "toHaveCount", "toHaveLength", "toMatchSnapshot", "toBeJson", "toHaveSameSize"),
                    EQUAL),
    **dict.fromkeys(("toEqualCanonicalizing", "toEqualWithDelta", "toMatchArray", "toMatchObject", "toContain",
                     "toContainEqual", "toContainOnlyInstancesOf", "toHaveKey", "toHaveKeys", "toHaveProperty",
                     "toHaveProperties", "toBeInstanceOf", "toBeArray", "toBeString", "toBeInt", "toBeFloat",
                     "toBeBool", "toBeNumeric", "toBeObject", "toBeIterable", "toBeList", "toStartWith", "toEndWith",
                     "toMatch", "toBeGreaterThan", "toBeGreaterThanOrEqual", "toBeLessThan", "toBeLessThanOrEqual",
                     "toBeIn", "toBeBetween", "toBeUuid", "toBeUrl", "toBeDigits", "toBeLowercase", "toBeUppercase",
                     "toBeAlpha", "toBeAlphaNumeric", "toBeSnakeCase", "toBeKebabCase", "toBeCamelCase",
                     "toBeStudlyCase", "toMatchConstraint", "toBeFile", "toBeDirectory", "toHaveMethod",
                     "toHaveMethods"), PARTIAL),
    **dict.fromkeys(("toBeTruthy", "toBeFalsy", "toBeEmpty", "toBeCallable", "toBeResource", "toBeScalar",
                     "toBeInfinite", "toBeReadableFile", "toBeWritableFile", "toBeReadableDirectory",
                     "toBeWritableDirectory"), PRESENCE),
}
_THROWS = {"toThrow", "expectException"}
_BROAD_EXCEPTIONS = {"Exception", "\\Exception", "Throwable", "\\Throwable", "Error", "\\Error"}
_MARKERS = {"markTestSkipped": "skip", "markTestIncomplete": "todo"}
_PEST_MARKERS = {"skip": "skip", "todo": "todo", "only": "focus", "skipOnCi": None, "skipLocally": None}
_PEST_TESTS = {"it", "test"}
_PEST_SUITES = {"describe"}
_MOCK_METHODS = {"createMock", "createStub", "createPartialMock", "createConfiguredMock", "createConfiguredStub",
                 "getMockBuilder", "createTestProxy", "mock", "partialMock", "spy", "instance", "swap"}
_MOCK_STATICS = {("Mockery", "mock"), ("Mockery", "spy"), ("Mockery", "namedMock"), ("Mockery", "instanceMock"),
                 ("\\Mockery", "mock"), ("\\Mockery", "spy")}
_MOCK_FUNCTIONS = {"mock", "spy", "Mockery\\mock", "Mockery\\spy"}
_STRIP = {"id", "line", "parent", "scope"}


_MISSING = object()  # an argument the call does not pass


def _value_text(value: Any) -> str:
    if value is _MISSING:
        return ""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, str)):
        return json.dumps(value) if isinstance(value, str) else str(value)
    if isinstance(value, dict):
        if isinstance(value.get("class"), str) and len(value) == 1:
            return value["class"].lstrip("\\") + "::class"
        if isinstance(value.get("expr"), str):
            return value["expr"]
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _arg(args: list[dict[str, Any]], position: int) -> Any:
    positional = [arg for arg in args or [] if isinstance(arg, dict) and not arg.get("name")]
    return positional[position].get("value") if len(positional) > position else _MISSING



def _record(kind: str, strength: int, line: int, subject: Any, expected: Any, negated: bool = False) -> AssertionRecord:
    subject_text = "" if subject is _MISSING else _value_text(subject)
    expected_text = "" if expected is _MISSING else _value_text(expected)
    return AssertionRecord(kind=kind, strength=strength, line=line, subject_digest=digest(subject_text),
                           expected_digest=digest(expected_text), expected_text=cut(expected_text), negated=negated)


def _assert_call(name: str, args: list[dict[str, Any]], line: int, receiver_text: str) -> AssertionRecord | None:
    """One PHPUnit, Laravel or Symfony assertion; None when ``name`` is not an assertion."""
    if name == "expectException":
        expected = _arg(args, 0)
        strength = PRESENCE if literal_str(expected) in _BROAD_EXCEPTIONS or _value_text(expected).removesuffix(
            "::class") in {e.lstrip("\\") for e in _BROAD_EXCEPTIONS} else EQUAL
        return _record(name, strength, line, _MISSING, expected)
    if name in ("expectExceptionMessage", "expectExceptionMessageMatches"):
        return _record(name, PARTIAL, line, _MISSING, _arg(args, 0))
    if name == "expectExceptionCode":
        return _record(name, EQUAL, line, _MISSING, _arg(args, 0))
    if not name.startswith("assert"):
        return None
    strength = _ASSERTIONS.get(name, UNKNOWN)
    negated = "Not" in name or "Dont" in name or "Missing" in name or name.startswith("assertNothing")
    if name in _EXPECTED_FIRST:
        return _record(name, strength, line, _arg(args, 1), _arg(args, 0), negated)
    if name in _KEYED and _arg(args, 1) is not _MISSING:
        return _record(name, strength, line, f"{receiver_text}[{_value_text(_arg(args, 0))}]", _arg(args, 1), negated)
    if receiver_text:  # $response->assertStatus(200): the response is the subject, the argument the expectation
        return _record(name, strength, line, receiver_text, _arg(args, 0), negated)
    return _record(name, strength, line, _arg(args, 0), _arg(args, 1), negated)


def _pest_chain(call: dict[str, Any]) -> list[AssertionRecord]:
    """``expect($a)->toBe(1)->and($b)->not()->toEqual(2)``: one record per matcher, following ``and()``."""
    records = []
    subject = _arg(call.get("args") or [], 0)
    negated = False
    for step in call.get("chain") or []:
        name, args, line = str(step.get("name") or ""), step.get("args") or [], int(step.get("line") or call.get("line") or 0)
        if name == "and":
            subject, negated = _arg(args, 0), False
            continue
        if name == "not":
            negated = True
            continue
        if name in ("each", "sequence", "json", "dd", "ray", "defer", "when", "unless", "pipe", "tap"):
            continue
        if name in _THROWS:
            expected = _arg(args, 0)
            strength = EQUAL if expected is not _MISSING else PRESENCE
        elif name.startswith("to"):
            strength = _EXPECTATIONS.get(name, UNKNOWN)
            expected = _arg(args, 0)
            if name in ("toHaveKey", "toHaveProperty") and _arg(args, 1) is not _MISSING:
                strength, expected = EQUAL, _arg(args, 1)
        else:
            continue
        if negated and strength > PRESENCE:
            strength = PRESENCE
        records.append(_record(name if not negated else f"not->{name}", strength, line, subject, expected, negated))
        negated = False
    return records


def _mock_target(call: dict[str, Any]) -> str | None:
    kind, name = call.get("kind"), str(call.get("name") or "")
    args = call.get("args") or []
    first = _arg(args, 0)
    target = first["class"].lstrip("\\") if isinstance(first, dict) and isinstance(first.get("class"), str) else (
        first.lstrip("\\") if isinstance(first, str) and "\\" in first else None)
    if kind == "method" and call.get("receiver") == "this" and name in _MOCK_METHODS:
        return target
    if kind == "static" and (str(call.get("class") or ""), name) in _MOCK_STATICS:
        return target
    if kind == "function" and name in _MOCK_FUNCTIONS:
        return target
    if kind == "static" and name in ("shouldReceive", "expects", "partialMock", "spy", "fake", "swap"):
        owner = str(call.get("class") or "").lstrip("\\")
        method = literal_str(first) if name in ("shouldReceive", "expects") else None
        return f"{owner}::{method}" if method else owner
    return None


def _call_assertions(call: dict[str, Any]) -> list[AssertionRecord]:
    """Assertions in one recorded call and its fluent chain."""
    kind, name, line = call.get("kind"), str(call.get("name") or ""), int(call.get("line") or 0)
    if kind == "function" and name == "expect":
        return _pest_chain(call)
    if kind == "method" and call.get("receiver") == "expr" and name.startswith("to"):
        # expect($x)->not->toBe(1): `->not` is a property, so the matcher is recorded on its own.
        strength = min(_EXPECTATIONS.get(name, UNKNOWN), PRESENCE) if name not in _THROWS else PRESENCE
        return [_record(f"not->{name}", strength, line, _MISSING, _arg(call.get("args") or [], 0), True)]
    records = []
    receiver = call.get("receiver")
    root_text = ""
    if kind == "method" and receiver not in ("this", None):
        root_text = str(receiver)
    elif kind in ("method", "function") and (call.get("chain") or []):
        root_text = f"{name}({_value_text(_arg(call.get('args') or [], 0))})"
    if kind in ("method", "static"):
        record = _assert_call(name, call.get("args") or [], line, root_text if receiver not in ("this", None) else "")
        if record is not None:
            records.append(record)
    for step in call.get("chain") or []:
        record = _assert_call(str(step.get("name") or ""), step.get("args") or [],
                              int(step.get("line") or line), root_text or name)
        if record is not None:
            records.append(record)
    return records


def _body_digest(calls: list[dict[str, Any]]) -> str:
    shape = [{key: value for key, value in call.items() if key not in _STRIP} for call in calls]
    return digest(json.dumps(shape, sort_keys=True, separators=(",", ":"), default=str))


def _case(path: str, runner: str, test_id: str, line: int, end_line: int, calls: list[dict[str, Any]],
          marker: str | None, marker_text: str, extra_mocks: list[str] | None = None) -> TestCaseRecord:
    assertions: list[AssertionRecord] = []
    mocks: list[str] = list(extra_mocks or [])
    for call in sorted(calls, key=lambda c: (c.get("line") or 0, c.get("id") or 0)):
        name = str(call.get("name") or "")
        if marker is None and call.get("kind") == "method" and call.get("receiver") == "this" and name in _MARKERS:
            marker, marker_text = _MARKERS[name], cut(f"$this->{name}({_value_text(_arg(call.get('args') or [], 0))})")
        assertions.extend(_call_assertions(call))
        if target := _mock_target(call):
            mocks.append(target)
    return TestCaseRecord(language=LANGUAGE, runner=runner, file=path, test_id=test_id, line=line, end_line=end_line,
                          marker=marker, marker_text=marker_text, assertions=tuple(assertions[:MAX_ASSERTIONS]),
                          mocks=tuple(dict.fromkeys(mocks)), body_digest=_body_digest(calls))


def _phpunit_cases(file: dict[str, Any]) -> list[TestCaseRecord]:
    path = str(file.get("path") or "")
    by_scope: dict[str, list[dict[str, Any]]] = {}
    for call in file.get("calls") or []:
        by_scope.setdefault(str(call.get("scope") or ""), []).append(call)
    records = []
    for cls in file.get("classes") or []:
        if not _is_test_class(cls, path):
            continue
        fqn = str(cls.get("fqn") or cls.get("name") or "")
        short = fqn.rsplit("\\", 1)[-1]
        for method in cls.get("methods") or []:
            if not _is_test_method(method):
                continue
            name = str(method.get("name"))
            records.append(_case(path, "phpunit", f"{short}::{name}", int(method.get("line") or 0),
                                 int(method.get("end_line") or method.get("line") or 0),
                                 by_scope.get(f"{fqn}::{name}", []), None, ""))
    return records


def _chain_marker(call: dict[str, Any]) -> tuple[str | None, str]:
    for step in call.get("chain") or []:
        marker = _PEST_MARKERS.get(str(step.get("name") or ""))
        if marker:
            return marker, cut(f"->{step.get('name')}()")
    return None, ""


def _pest_cases(file: dict[str, Any]) -> list[TestCaseRecord]:
    path = str(file.get("path") or "")
    calls = [call for call in file.get("calls") or [] if call.get("scope") is None]
    by_id = {call.get("id"): call for call in calls}
    children: dict[Any, list[dict[str, Any]]] = {}
    for call in calls:
        children.setdefault(call.get("parent"), []).append(call)

    def descendants(call_id: Any) -> list[dict[str, Any]]:
        found, queue = [], list(children.get(call_id, []))
        while queue:
            current = queue.pop(0)
            found.append(current)
            queue.extend(children.get(current.get("id"), []))
        return found

    def suite_path(call: dict[str, Any]) -> tuple[list[str], str | None]:
        names, marker, parent = [], None, by_id.get(call.get("parent"))
        while parent is not None:
            if parent.get("kind") == "function" and parent.get("name") in _PEST_SUITES:
                names.insert(0, literal_str(_arg(parent.get("args") or [], 0)) or "?")
                marker = marker or _chain_marker(parent)[0]
            parent = by_id.get(parent.get("parent"))
        return names, marker

    records = []
    for call in calls:
        name = call.get("name")
        if call.get("kind") != "function" or name not in (*_PEST_TESTS, "todo"):
            continue
        title = literal_str(_arg(call.get("args") or [], 0))
        if not title:
            continue
        suites, inherited = suite_path(call)
        marker, marker_text = ("todo", "todo()") if name == "todo" else _chain_marker(call)
        if marker is None and inherited:
            marker, marker_text = inherited, "describe"
        body = descendants(call.get("id"))
        lines = [int(c.get("line") or 0) for c in body]
        records.append(_case(path, "pest", " > ".join([*suites, cut(title)]), int(call.get("line") or 0),
                             max([int(call.get("line") or 0), *lines]), body, marker, marker_text))
    return records


def _in_tests(path: str) -> bool:
    return path.startswith(_TEST_DIRS) or "/tests/" in f"/{path}"


def provide_assertions(facts: Any) -> list:
    records: list = []
    for file in facts.files():
        path = str(file.get("path") or "")
        for ignore in file.get("coverage_ignores") or []:
            records.append(CoverageIgnoreRecord(language=LANGUAGE, file=path, line=int(ignore.get("line") or 0),
                                                text=cut(str(ignore.get("text") or ""))))
        if not _in_tests(path) or not path.endswith(".php"):
            continue
        if file.get("parse_error"):
            reason = (file["parse_error"] or {}).get("message") or "does not parse"
            records.append(TestFileGapRecord(language=LANGUAGE, file=path, reason=f"does not parse: {reason}"))
            continue
        if file.get("calls_truncated"):
            records.append(TestFileGapRecord(language=LANGUAGE, file=path,
                                             reason="has more calls than the facts export keeps; later assertions are not read"))
        phpunit = _phpunit_cases(file)
        records.extend(phpunit or _pest_cases(file))
    return records


__all__ = ["provide_assertions"]
