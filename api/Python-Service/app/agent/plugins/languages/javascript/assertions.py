"""JavaScript and TypeScript ``test_assertions``: what is inside each Jest, Vitest, Mocha, node:test or Playwright test.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-4 and 14. Read from the
Tree-sitter facts of the legacy test bootstrapper (@api/Python-Service/app/agent/core/js_facts.py). One
``TestCaseRecord`` per ``it``/``test`` call, named by its ``describe`` path: its skip, todo or focus
marker (``.skip``, ``xit``, ``.only``, ``fit``, ``fdescribe``, node:test options, Playwright's
``test.skip()``), its assertions (``expect`` chains, chai, ``node:assert``) on the strength scale of
@api/Python-Service/app/agent/core/assertion_strength.py, its mocks (``jest.mock``, ``vi.mock``, ``spyOn``,
``sinon.stub``), and a digest of its body. Coverage-exclusion comments (``istanbul``, ``c8``, ``v8``)
come from comment nodes. Nothing is run.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN, cut, digest
from agent.core.js_facts import JsFacts, JsModule
from agent.core.records import ApiMockRecord, AssertionRecord, CoverageIgnoreRecord, TestCaseRecord, TestFileGapRecord
from agent.plugins.languages.javascript.mocks import mocks_in, unused_fixtures
from agent.plugins.languages.javascript.testing import is_test_file, runner
from projects.ui_source.parsing import Parsed, call_arguments, field, string_value, text, walk

LANGUAGE = "javascript"
MAX_ASSERTIONS = 200
MAX_API_MOCKS = 100

_TESTS = {"it": None, "test": None, "specify": None, "xit": "skip", "xtest": "skip", "fit": "focus"}
_SUITES = {"describe": None, "context": None, "suite": None, "xdescribe": "skip", "xcontext": "skip",
           "fdescribe": "focus"}
_MODIFIERS = {"skip": "skip", "fixme": "skip", "todo": "todo", "only": "focus", "fail": "xfail", "failing": "xfail"}
_OPTION_MARKERS = {"skip": "skip", "todo": "todo", "only": "focus"}
_EXPECT_ROOTS = {"expect", "expect.soft", "expect.poll", "chai.expect"}
_IGNORE_WORDS = ("istanbul ignore", "c8 ignore", "v8 ignore")

# Jest, Vitest, Playwright, Testing Library and jest-extended matchers; chai chain terminals.
_MATCHERS = {
    **dict.fromkeys(("toBe", "toStrictEqual", "toBeNull", "toBeUndefined", "toBeNaN", "toBeTrue", "toBeFalse",
                     "equal", "equals", "eq", "strictEqual", "true", "false", "null", "undefined", "NaN"), EXACT),
    **dict.fromkeys(("toEqual", "toHaveBeenCalledWith", "toBeCalledWith", "toHaveBeenLastCalledWith",
                     "lastCalledWith", "toHaveBeenNthCalledWith", "nthCalledWith", "toHaveBeenCalledTimes",
                     "toBeCalledTimes", "toHaveReturnedWith", "toHaveLastReturnedWith", "toHaveReturnedTimes",
                     "toHaveLength", "toHaveText", "toHaveValue", "toHaveValues", "toHaveURL", "toHaveTitle",
                     "toHaveCount", "toMatchSnapshot", "toMatchInlineSnapshot", "toMatchFileSnapshot",
                     "toThrowErrorMatchingSnapshot", "toThrowErrorMatchingInlineSnapshot", "toHaveScreenshot",
                     "toMatchAriaSnapshot", "toHaveJSProperty", "toHaveAccessibleName", "toHaveDisplayValue",
                     "eql", "calledWith", "calledWithExactly", "calledOnceWith", "calledOnceWithExactly",
                     "callCount", "lengthOf"), EQUAL),
    **dict.fromkeys(("toMatchObject", "toContain", "toContainEqual", "toMatch", "toBeCloseTo", "toBeGreaterThan",
                     "toBeGreaterThanOrEqual", "toBeLessThan", "toBeLessThanOrEqual", "toBeInstanceOf",
                     "toContainText", "toHaveClass", "toHaveTextContent", "toBeOneOf", "toSatisfy", "toHaveStyle",
                     "toHaveBeenCalledOnce", "toHaveBeenCalledOnceWith", "toContainKey", "toContainKeys",
                     "toHaveKeys", "include", "includes", "contain", "contains", "members", "keys", "key", "match",
                     "matches", "string", "above", "below", "least", "most", "within", "closeTo", "instanceof",
                     "instanceOf", "an", "a", "oneOf", "satisfy", "property", "ownProperty", "calledOnce"), PARTIAL),
    **dict.fromkeys(("toBeTruthy", "toBeFalsy", "toBeDefined", "toHaveBeenCalled", "toBeCalled", "toHaveReturned",
                     "toBeVisible", "toBeHidden", "toBeEnabled", "toBeDisabled", "toBeChecked", "toBeAttached",
                     "toBeInTheDocument", "toBeEmpty", "toBeEmptyDOMElement", "toBeEditable", "toBeFocused",
                     "toBeInViewport", "toBeOK", "toBeValid", "toBeInvalid", "toBeRequired", "ok", "exist", "empty",
                     "called", "fulfilled", "rejected", "resolved"), PRESENCE),
}
# Matchers whose strength depends on an argument: with it they compare a value, without it they check presence.
_WITH_ARGUMENT = {"toThrow": (EQUAL, PRESENCE), "toThrowError": (EQUAL, PRESENCE), "throw": (EQUAL, PRESENCE),
                  "throws": (EQUAL, PRESENCE), "Throw": (EQUAL, PRESENCE), "rejectedWith": (EQUAL, PRESENCE),
                  "toHaveProperty": (EQUAL, PARTIAL), "toHaveAttribute": (EQUAL, PARTIAL),
                  "toReject": (EQUAL, PRESENCE), "toResolve": (PRESENCE, PRESENCE)}
_ARGUMENT_POSITION = {"toHaveProperty": 1, "toHaveAttribute": 1}

# node:assert and chai's assert interface: (strength, position of the expected value or None).
_ASSERT_FUNCTIONS = {
    **dict.fromkeys(("strictEqual", "deepStrictEqual", "isTrue", "isFalse", "isNull", "isUndefined", "isNaN"), EXACT),
    **dict.fromkeys(("equal", "deepEqual", "sameMembers", "sameDeepMembers", "lengthOf"), EQUAL),
    **dict.fromkeys(("match", "include", "includes", "deepInclude", "property", "nestedProperty", "typeOf",
                     "instanceOf", "isAbove", "isBelow", "isAtLeast", "isAtMost", "closeTo", "approximately",
                     "oneOf", "includeMembers", "hasAllKeys", "hasAnyKeys", "containsAllKeys"), PARTIAL),
    **dict.fromkeys(("ok", "isOk", "isNotOk", "exists", "notExists", "isDefined", "isNotNull", "notEqual",
                     "notStrictEqual", "notDeepEqual", "notDeepStrictEqual", "doesNotMatch", "notInclude",
                     "doesNotThrow", "doesNotReject", "isNotEmpty", "isEmpty", "fail"), PRESENCE),
}
_ASSERT_RAISES = {"throws": (EQUAL, PRESENCE), "rejects": (EQUAL, PRESENCE), "throw": (EQUAL, PRESENCE)}
_SUBJECT_ONLY_ASSERTS = {"isTrue", "isFalse", "isNull", "isUndefined", "isNaN", "ok", "isOk", "isNotOk", "exists",
                         "notExists", "isDefined", "isNotNull", "isEmpty", "isNotEmpty", "fail"}

_MOCK_MODULES = {("jest", "mock"), ("jest", "doMock"), ("jest", "unstable_mockModule"), ("vi", "mock"),
                 ("vi", "doMock")}
_MOCK_MEMBERS = {("jest", "spyOn"), ("vi", "spyOn"), ("sinon", "stub"), ("sinon", "spy"), ("sinon", "replace"),
                 ("sinon", "replaceGetter"), ("sinon", "replaceSetter"), ("sinon", "mock")}


def _callee_parts(node: Any, source: bytes) -> list[str] | None:
    """``test.describe.only`` → ['test', 'describe', 'only']; ``it.each(table)`` → ['it', 'each']; None otherwise."""
    if node is None:
        return None
    if node.type == "identifier":
        return [text(node, source)]
    if node.type == "member_expression":
        head = _callee_parts(field(node, "object"), source)
        prop = field(node, "property")
        return None if head is None or prop is None else [*head, text(prop, source)]
    if node.type == "call_expression":  # it.each([...])('title', fn)
        inner = _callee_parts(field(node, "function"), source)
        return inner if inner and inner[-1] == "each" else None
    return None


def _function_argument(args: list[Any]) -> Any:
    for arg in reversed(args):
        if arg.type in ("arrow_function", "function_expression", "function"):
            return arg
    return None


def _title(node: Any, source: bytes) -> str | None:
    if node is None:
        return None
    value = string_value(node, source)
    if value is None and node.type == "template_string":
        value = text(node, source)[1:-1]
    return cut(value) if value is not None else None


def _option_marker(args: list[Any], source: bytes) -> str | None:
    """node:test's ``test('t', { skip: true }, fn)`` options."""
    for arg in args[1:-1] if len(args) > 2 else args[1:2]:
        if arg.type != "object":
            continue
        for pair in arg.named_children:
            if pair.type != "pair":
                continue
            key = text(field(pair, "key"), source).strip("'\"")
            value = text(field(pair, "value"), source)
            if key in _OPTION_MARKERS and value not in ("false", "undefined", "null", "0", "''", '""'):
                return _OPTION_MARKERS[key]
    return None


def _classify(parts: list[str]) -> tuple[str | None, str | None]:
    """('test' | 'suite' | None, marker) for a callee such as ['test', 'describe', 'only']."""
    if not parts:
        return None, None
    head, rest = parts[0], parts[1:]
    if head == "test" and rest[:1] == ["describe"]:  # Playwright's test.describe
        kind, base_marker, rest = "suite", None, rest[1:]
    elif head in _TESTS:
        kind, base_marker = "test", _TESTS[head]
    elif head in _SUITES:
        kind, base_marker = "suite", _SUITES[head]
    else:
        return None, None
    if any(part not in (*_MODIFIERS, "each", "concurrent", "serial", "parallel", "sequential", "step", "shuffle")
           for part in rest):
        return None, None
    if "step" in rest:
        return None, None
    marker = base_marker
    for part in rest:
        marker = _MODIFIERS.get(part, marker)
    return kind, marker


def _outermost(node: Any) -> bool:
    parent = node.parent
    if parent is None:
        return True
    if parent.type == "member_expression" and field(parent, "object") == node:
        return False
    if parent.type == "call_expression" and field(parent, "function") == node:
        return False
    return True


def _expect_chain(node: Any, source: bytes) -> tuple[Any, list[str], Any] | None:
    """For the outer node of ``expect(x).not.toBe(y)``: (the expect call, ['not', 'toBe'], the toBe call or None)."""
    props: list[str] = []
    terminal_call = node if node.type == "call_expression" else None
    current = node
    while current is not None:
        if current.type == "call_expression":
            function = field(current, "function")
            name = text(function, source) if function is not None else ""
            if function is not None and function.type in ("identifier", "member_expression") and name in _EXPECT_ROOTS:
                return current, list(reversed(props)), terminal_call
            current = function
        elif current.type == "member_expression":
            prop = field(current, "property")
            if prop is not None:
                props.append(text(prop, source))
            current = field(current, "object")
        elif current.type in ("await_expression", "parenthesized_expression"):
            return None
        else:
            return None
    return None


def _assertion(node: Any, parsed: Parsed) -> AssertionRecord | None:
    source = parsed.source
    line = parsed.line(node)
    chain = _expect_chain(node, source)
    if chain is not None:
        root, props, terminal = chain
        if not props:
            return None
        matcher = props[-1]
        if terminal is None and matcher in ("not", "to", "be", "been", "is", "that", "which", "and", "has", "have",
                                            "with", "at", "of", "same", "but", "does", "still", "also", "deep",
                                            "resolves", "rejects"):
            return None
        negated = "not" in props[:-1]
        args = call_arguments(terminal) if terminal is not None else []
        if matcher in _WITH_ARGUMENT:
            position = _ARGUMENT_POSITION.get(matcher, 0)
            strength = _WITH_ARGUMENT[matcher][0 if len(args) > position else 1]
            expected = args[position] if len(args) > position else (args[0] if args else None)
        else:
            strength = _MATCHERS.get(matcher, UNKNOWN)
            expected = args[0] if args else None
        if "deep" in props and strength == EXACT:
            strength = EQUAL
        if negated and strength > PRESENCE:
            strength = PRESENCE
        subject = call_arguments(root)[0] if call_arguments(root) else None
        return _record(".".join(props), strength, line, subject, expected, source, negated)
    if node.type != "call_expression":
        return None
    parts = _callee_parts(field(node, "function"), source)
    if not parts:
        return None
    args = call_arguments(node)
    if parts == ["assert"]:
        return _record("assert", PRESENCE, line, args[0] if args else None, None, source)
    if len(parts) == 2 and parts[0] in ("assert", "strict"):
        name = parts[1]
        if name in _ASSERT_RAISES:
            strength = _ASSERT_RAISES[name][0 if len(args) > 1 else 1]
            return _record(f"assert.{name}", strength, line, None, args[1] if len(args) > 1 else None, source)
        if name in _ASSERT_FUNCTIONS:
            expected = None if name in _SUBJECT_ONLY_ASSERTS else (args[1] if len(args) > 1 else None)
            return _record(f"assert.{name}", _ASSERT_FUNCTIONS[name], line, args[0] if args else None, expected,
                           source, negated=name.startswith(("not", "doesNot", "isNot")))
        return _record(f"assert.{name}", UNKNOWN, line, args[0] if args else None, None, source)
    if len(parts) == 3 and parts[:2] == ["sinon", "assert"]:
        strength = EQUAL if "With" in parts[2] or parts[2] in ("callCount", "callOrder") else PRESENCE
        return _record(".".join(parts), strength, line, args[0] if args else None,
                       args[1] if len(args) > 1 else None, source)
    if len(parts) == 1 and parts[0].startswith(("expect", "assert")) and parts[0] not in ("expect", "assert"):
        return _record(parts[0], UNKNOWN, line, args[0] if args else None, args[1] if len(args) > 1 else None, source)
    return None


def _record(kind: str, strength: int, line: int, subject: Any, expected: Any, source: bytes,
            negated: bool = False) -> AssertionRecord:
    subject_text = text(subject, source) if subject is not None else ""
    expected_text = text(expected, source) if expected is not None else ""
    return AssertionRecord(kind=kind, strength=strength, line=line, subject_digest=digest(subject_text),
                           expected_digest=digest(expected_text), expected_text=cut(expected_text), negated=negated)


def _mock_target(node: Any, parsed: Parsed, module: JsModule) -> str | None:
    source = parsed.source
    parts = _callee_parts(field(node, "function"), source)
    if not parts or len(parts) != 2:
        return None
    args = call_arguments(node)
    if tuple(parts) in _MOCK_MODULES and args:
        specifier = string_value(args[0], source)
        if specifier is None:
            return None
        for imported in module.imports.values():
            if imported.specifier == specifier and imported.path:
                return imported.path
        return specifier
    if tuple(parts) in _MOCK_MEMBERS and args:
        owner = text(args[0], source)
        method = string_value(args[1], source) if len(args) > 1 else None
        imported = module.imports.get(owner.split(".", 1)[0])
        if imported is not None:  # `import * as cart` + spyOn(cart, 'total') → src/cart.ts#total
            rest = owner[len(owner.split(".", 1)[0]):].lstrip(".")
            name = rest if imported.name == "*" else ".".join(filter(None, (imported.name, rest)))
            owner = f"{imported.path or imported.specifier}#{name}" if name else (imported.path or imported.specifier)
            return f"{owner}.{method}" if method and name else (f"{owner}#{method}" if method else owner)
        return f"{owner}.{method}" if method else owner
    return None


def _body_marker(body: Any, source: bytes) -> tuple[str | None, str]:
    """Playwright's ``test.skip()``/``test.fixme()`` and Mocha's ``this.skip()`` as a statement of the test body."""
    block = field(body, "body") if body is not None else None
    for statement in getattr(block, "named_children", ()) if block is not None else ():
        if statement.type != "expression_statement" or not statement.named_children:
            continue
        call = statement.named_children[0]
        if call.type != "call_expression":
            continue
        parts = _callee_parts(field(call, "function"), source) or []
        if parts[-1:] in (["skip"], ["fixme"]) and len(parts) == 2 and not call_arguments(call):
            return "skip", cut(text(call, source))
    return None, ""


def _test_case(module: JsModule, parsed: Parsed, call: Any, path: list[str], title: str, marker: str | None,
               inherited: str | None, file_mocks: list[str], test_runner: str) -> TestCaseRecord:
    source = parsed.source
    args = call_arguments(call)
    body = _function_argument(args)
    marker = marker or _option_marker(args, source)
    marker_text = cut(text(field(call, "function"), source)) if marker else ""
    if marker is None:
        marker, marker_text = _body_marker(body, source)
    if marker is None and inherited:
        marker, marker_text = inherited, "describe"
    assertions: list[AssertionRecord] = []
    mocks = list(file_mocks)
    if body is not None:
        for node in walk(body):
            if node.type in ("call_expression", "member_expression") and _outermost(node):
                record = _assertion(node, parsed)
                if record is not None:
                    assertions.append(record)
                    continue
            if node.type == "call_expression" and (target := _mock_target(node, parsed, module)):
                mocks.append(target)
    body_text = text(field(body, "body") or body, source) if body is not None else ""
    return TestCaseRecord(language=LANGUAGE, runner=test_runner, file=module.path,
                          test_id=" > ".join([*path, title]), line=parsed.line(call),
                          end_line=int(call.end_point.row) + 1 + parsed.line_offset, marker=marker,
                          marker_text=marker_text, assertions=tuple(assertions[:MAX_ASSERTIONS]),
                          mocks=tuple(dict.fromkeys(mocks)), body_digest=digest(body_text))


def _visit(module: JsModule, parsed: Parsed, node: Any, path: list[str], inherited: str | None,
           file_mocks: list[str], test_runner: str, out: list[TestCaseRecord]) -> None:
    for child in node.named_children:
        if child.type == "call_expression":
            parts = _callee_parts(field(child, "function"), parsed.source)
            kind, marker = _classify(parts or [])
            args = call_arguments(child)
            title = _title(args[0], parsed.source) if args else None
            if kind is not None and title is not None:
                if kind == "suite":
                    body = _function_argument(args)
                    marker = marker or _option_marker(args, parsed.source)
                    if body is not None:
                        _visit(module, parsed, body, [*path, title], marker or inherited, file_mocks, test_runner, out)
                    continue
                if _function_argument(args) is not None or marker == "todo":
                    out.append(_test_case(module, parsed, child, path, title, marker, inherited, file_mocks,
                                          test_runner))
                    continue
        _visit(module, parsed, child, path, inherited, file_mocks, test_runner, out)


def _file_mocks(module: JsModule) -> list[str]:
    """``jest.mock('./api')`` and ``vi.mock(...)`` at the top of a file apply to every test in it."""
    found = []
    for parsed in module.blocks:
        for statement in parsed.root.named_children:
            if statement.type == "expression_statement" and statement.named_children:
                call = statement.named_children[0]
                if call.type == "call_expression" and (target := _mock_target(call, parsed, module)):
                    found.append(target)
    return found


def _handler_modules(facts: JsFacts, module: JsModule, read: Any) -> list[ApiMockRecord]:
    """MSW handlers in a non-test module the test file imports (``src/mocks/handlers.ts``), one level deep."""
    out: list[ApiMockRecord] = []
    for imported in module.imports.values():
        target = facts.modules.get(imported.path) if imported.path else None
        if target is None or is_test_file(target.path) or not any(
                i.specifier.split("/", 1)[0] == "msw" for i in target.imports.values()):
            continue
        for parsed in target.blocks:
            out += [replace(m, file=target.path) for m in mocks_in(facts, target, parsed, parsed.root, read)]
    return list(dict.fromkeys(out))


def _with_api_mocks(facts: JsFacts, module: JsModule, cases: list[TestCaseRecord], read: Any) -> list[TestCaseRecord]:
    """Each test's API mocks: those inside it, plus the file's own and imported handlers outside any test."""
    found = [m for parsed in module.blocks for m in mocks_in(facts, module, parsed, parsed.root, read)]
    inside = lambda m, case: case.line <= m.line <= case.end_line  # noqa: E731
    shared = [m for m in found if not any(inside(m, case) for case in cases)] + _handler_modules(facts, module, read)
    shared += unused_fixtures(module, found + shared, module.blocks[0]) if module.blocks else []
    return [replace(case, api_mocks=tuple([*shared, *(m for m in found if inside(m, case))][:MAX_API_MOCKS]))
            for case in cases]


def provide_test_cases(facts: JsFacts, read: Any = None) -> list[TestCaseRecord]:
    records: list[TestCaseRecord] = []
    for module in facts.files():
        if not is_test_file(module.path):
            continue
        test_runner = runner(module)
        mocks = _file_mocks(module)
        cases: list[TestCaseRecord] = []
        for parsed in module.blocks:
            _visit(module, parsed, parsed.root, [], None, mocks, test_runner, cases)
        records += _with_api_mocks(facts, module, cases, read)
    return records


def coverage_ignores(facts: JsFacts) -> list[CoverageIgnoreRecord]:
    records = []
    for module in facts.files():
        for parsed in module.blocks:
            if not any(word.encode() in parsed.source for word in _IGNORE_WORDS):
                continue
            for node in walk(parsed.root):
                if node.type == "comment":
                    value = text(node, parsed.source)
                    if any(word in value for word in _IGNORE_WORDS):
                        records.append(CoverageIgnoreRecord(language=LANGUAGE, file=module.path,
                                                            line=parsed.line(node), text=cut(value)))
    return records


def provide_assertions(facts: JsFacts, read: Any = None) -> list:
    """``read(path)`` gives a revision file's text, for the JSON fixtures mocks use; without it they stay unread."""
    gaps = [TestFileGapRecord(language=LANGUAGE, file=path, reason=reason)
            for path, reason in facts.errors if is_test_file(path)]
    if facts.truncated:
        gaps.append(TestFileGapRecord(language=LANGUAGE, file="", reason="Only the first JavaScript and TypeScript "
                                      "files of this revision were read; later tests are not listed."))
    return [*provide_test_cases(facts, read), *gaps, *coverage_ignores(facts)]


__all__ = ["coverage_ignores", "provide_assertions", "provide_test_cases"]
