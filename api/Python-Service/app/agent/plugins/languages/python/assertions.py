"""Python ``test_assertions``: what is inside each pytest and unittest test, read with the standard ``ast`` parser.

Spec: @.archcore/agent-test-checks/agent-written-test-checks.spec.md clauses 1-4 and 14. One
``TestCaseRecord`` per test function or method: its skip or xfail marker, its assertions placed on the
strength scale of @api/Python-Service/app/agent/core/assertion_strength.py, the targets it patches, and a digest of
its body. Test files that do not parse are gaps. ``# pragma: no cover`` comments come from the token
stream (``tokenize``), since ``ast`` drops comments. Nothing is imported or run.
"""

from __future__ import annotations

import ast
import io
import tokenize

from agent.core.assertion_strength import EQUAL, EXACT, PARTIAL, PRESENCE, UNKNOWN, cut, digest
from agent.core.python_facts import PythonFacts, PythonModule, argument, dotted
from agent.core.records import AssertionRecord, CoverageIgnoreRecord, TestCaseRecord, TestFileGapRecord
from agent.core.revision import RevisionContext
from agent.plugins.languages.python.testing import _is_test_case, is_test_file

LANGUAGE = "python"
MAX_ASSERTIONS = 200
MAX_COVERAGE_FILES = 2000

_COMPARE = {ast.Eq: EXACT, ast.Is: EXACT, ast.NotEq: PRESENCE, ast.IsNot: PRESENCE, ast.In: PARTIAL,
            ast.NotIn: PRESENCE, ast.Lt: PARTIAL, ast.LtE: PARTIAL, ast.Gt: PARTIAL, ast.GtE: PARTIAL}
_NEGATIVE_COMPARE = (ast.NotEq, ast.IsNot, ast.NotIn)

# unittest.TestCase and Django's SimpleTestCase/TestCase assertions, by strictness.
_METHODS = {
    **dict.fromkeys(("assertEqual", "assertEquals", "assertIs", "assertIsNone", "assertDictEqual", "assertListEqual",
                     "assertTupleEqual", "assertSetEqual", "assertSequenceEqual", "assertMultiLineEqual"), EXACT),
    **dict.fromkeys(("assertCountEqual", "assertItemsEqual", "assertJSONEqual", "assertHTMLEqual", "assertXMLEqual",
                     "assertQuerysetEqual", "assertQuerySetEqual", "assertRedirects", "assertTemplateUsed",
                     "assertNumQueries", "assertRaises", "assertRaisesRegex", "assertRaisesMessage", "assertWarns",
                     "assertWarnsRegex", "assertFormError", "assertFieldOutput"), EQUAL),
    **dict.fromkeys(("assertAlmostEqual", "assertAlmostEquals", "assertIn", "assertRegex", "assertRegexpMatches",
                     "assertIsInstance", "assertGreater", "assertGreaterEqual", "assertLess", "assertLessEqual",
                     "assertContains", "assertInHTML", "assertDictContainsSubset", "assertLogs", "assertJSONNotEqual"),
                    PARTIAL),
    **dict.fromkeys(("assertTrue", "assertFalse", "assert_", "failUnless", "assertIsNotNone", "assertNotEqual",
                     "assertNotEquals", "assertNotIn", "assertIsNot", "assertNotIsInstance", "assertNotRegex",
                     "assertNotAlmostEqual", "assertNotContains", "assertTemplateNotUsed", "assertNoLogs"), PRESENCE),
    # unittest.mock call assertions
    **dict.fromkeys(("assert_called_once_with", "assert_called_with", "assert_has_calls", "assert_awaited_once_with",
                     "assert_awaited_with", "assert_has_awaits"), EQUAL),
    **dict.fromkeys(("assert_any_call", "assert_called_once", "assert_awaited_once", "assert_any_await"), PARTIAL),
    **dict.fromkeys(("assert_called", "assert_not_called", "assert_awaited", "assert_not_awaited"), PRESENCE),
}
_NEGATIVE_METHODS = {name for name, strength in _METHODS.items() if "Not" in name or name.startswith("assert_not")}
_FIRST_ARG_EXPECTED = {"assertRaises", "assertRaisesRegex", "assertRaisesMessage", "assertWarns", "assertWarnsRegex",
                       "assertTemplateUsed", "assertNumQueries"}
_SUBJECT_ONLY = {"assertTrue", "assertFalse", "assert_", "failUnless", "assertIsNone", "assertIsNotNone",
                 "assert_called", "assert_not_called", "assert_called_once", "assert_awaited", "assert_not_awaited",
                 "assert_awaited_once"}
_BROAD_EXCEPTIONS = {"Exception", "BaseException", "builtins.Exception", "builtins.BaseException"}
_MARKERS = {"pytest.mark.skip": "skip", "pytest.mark.skipif": "skip", "pytest.mark.xfail": "xfail",
            "unittest.skip": "skip", "unittest.skipIf": "skip", "unittest.skipUnless": "skip",
            "unittest.expectedFailure": "xfail", "unittest.case.skip": "skip", "unittest.case.skipIf": "skip",
            "unittest.case.skipUnless": "skip", "unittest.case.expectedFailure": "xfail"}
_BODY_SKIPS = {"pytest.skip": "skip", "pytest.xfail": "xfail"}


def _literal(node: ast.AST | None) -> bool:
    """Values written out in the test: constants, containers of them, negative numbers, f-strings."""
    if isinstance(node, ast.Constant | ast.JoinedStr):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.operand, ast.Constant):
        return True
    if isinstance(node, ast.List | ast.Tuple | ast.Set):
        return all(_literal(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is None or _literal(key) for key in node.keys) and all(_literal(v) for v in node.values)
    return False


def _text(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # noqa: BLE001 — unparse of odd nodes
        return ast.dump(node)


def _digest(node: ast.AST | None) -> str:
    return digest(ast.dump(node)) if node is not None else ""


def _resolve(module: PythonModule, node: ast.AST | None) -> str:
    name = dotted(node) or ""
    return module.resolve(name) or name


def _record(kind: str, strength: int, line: int, subject: ast.AST | None, expected: ast.AST | None,
            negated: bool = False) -> AssertionRecord:
    return AssertionRecord(kind=kind, strength=strength, line=line, subject_digest=_digest(subject),
                           expected_digest=_digest(expected), expected_text=cut(_text(expected)), negated=negated)


def _assert_statement(node: ast.Assert) -> AssertionRecord:
    test = node.test
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return _record("assert not", PRESENCE, node.lineno, test.operand, None, negated=True)
    if isinstance(test, ast.Compare) and test.ops:
        op = test.ops[0]
        left, right = test.left, test.comparators[0]
        if _literal(left) and not _literal(right):
            left, right = right, left
        strength = _COMPARE.get(type(op), PARTIAL)
        if isinstance(right, ast.Call) and (dotted(right.func) or "").endswith("approx"):
            strength = min(strength, PARTIAL)
        symbol = {ast.Eq: "==", ast.NotEq: "!=", ast.Is: "is", ast.IsNot: "is not", ast.In: "in",
                  ast.NotIn: "not in"}.get(type(op), "compare")
        return _record(f"assert {symbol}", strength, node.lineno, left, right, negated=isinstance(op, _NEGATIVE_COMPARE))
    if isinstance(test, ast.Call) and dotted(test.func) in ("isinstance", "issubclass", "hasattr"):
        return _record(f"assert {dotted(test.func)}", PARTIAL, node.lineno, argument(test, 0), argument(test, 1))
    return _record("assert", PRESENCE, node.lineno, test, None)


def _call_assertion(call: ast.Call, module: PythonModule) -> AssertionRecord | None:
    name = dotted(call.func) or ""
    last = name.rsplit(".", 1)[-1]
    resolved = _resolve(module, call.func)
    if resolved in ("pytest.raises", "pytest.warns", "pytest.deprecated_call"):
        expected = argument(call, 0, "expected_exception")
        broad = (_resolve(module, expected) or "") in _BROAD_EXCEPTIONS
        strength = PRESENCE if broad or expected is None else EQUAL
        return _record(resolved.rsplit(".", 1)[-1], strength, call.lineno, None, expected)
    if last in _METHODS:
        strength = _METHODS[last]
        if last in _SUBJECT_ONLY:
            subject, expected = (call.func.value if last.startswith("assert_") and isinstance(call.func, ast.Attribute)
                                 else argument(call, 0)), None
        elif last in _FIRST_ARG_EXPECTED:
            subject, expected = None, argument(call, 0)
            if last.startswith(("assertRaises", "assertWarns")) and _resolve(module, expected) in _BROAD_EXCEPTIONS:
                strength = PRESENCE
        elif last.startswith("assert_") and isinstance(call.func, ast.Attribute):  # mock.assert_called_with(...)
            subject = call.func.value
            expected = ast.Tuple(elts=list(call.args), ctx=ast.Load()) if call.args or call.keywords else None
        else:
            first, second = argument(call, 0), argument(call, 1)
            subject, expected = (second, first) if _literal(first) and not _literal(second) else (first, second)
        return _record(last, strength, call.lineno, subject, expected, negated=last in _NEGATIVE_METHODS)
    if last.startswith("assert"):  # a project's own helper: one assertion of unknown strength
        return _record(last, UNKNOWN, call.lineno, argument(call, 0), argument(call, 1))
    return None


def _patch_target(call: ast.Call, module: PythonModule, facts: PythonFacts) -> str | None:
    resolved = _resolve(module, call.func)
    last_two = ".".join(resolved.rsplit(".", 2)[-2:])
    if last_two == "patch.object" or resolved.endswith(".patch.object"):
        owner = _resolve(module, argument(call, 0))
        attribute = facts.string(argument(call, 1), module)
        return f"{owner}.{attribute}" if owner and attribute else None
    if resolved.endswith("monkeypatch.setattr"):
        first = argument(call, 0)
        target = facts.string(first, module)
        if target:
            return target
        owner = _resolve(module, first)
        attribute = facts.string(argument(call, 1), module)
        return f"{owner}.{attribute}" if owner and attribute else None
    if resolved.rsplit(".", 1)[-1] == "patch" and (resolved == "patch" or "mock" in resolved or "mocker" in resolved):
        return facts.string(argument(call, 0, "target"), module)
    return None


def _markers(decorators: list[ast.expr], module: PythonModule) -> tuple[str | None, str]:
    for decorator in decorators:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        marker = _MARKERS.get(_resolve(module, target))
        if marker:
            return marker, cut(_text(decorator))
    return None, ""


def _module_marker(module: PythonModule) -> tuple[str | None, str]:
    """``pytestmark = pytest.mark.skip(...)`` (or a list of marks) at module level."""
    value = module.constants.get("pytestmark")
    if value is None:
        return None, ""
    items = value.elts if isinstance(value, ast.List | ast.Tuple) else [value]
    return _markers(list(items), module)


def _body_marker(function: ast.FunctionDef | ast.AsyncFunctionDef, module: PythonModule) -> tuple[str | None, str]:
    """An unconditional ``pytest.skip()`` or ``self.skipTest()`` among the test's own statements."""
    for statement in function.body:
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            call = statement.value
            resolved = _resolve(module, call.func)
            marker = _BODY_SKIPS.get(resolved) or ("skip" if (dotted(call.func) or "").endswith("skipTest") else None)
            if marker:
                return marker, cut(_text(call))
    return None, ""


def _walk_body(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    """Nodes of the test's body in source order, without nested function or class definitions."""
    found: list[ast.AST] = []
    stack: list[ast.AST] = list(reversed(function.body))
    while stack:
        node = stack.pop()
        found.append(node)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
    return found


def _test_case(facts: PythonFacts, module: PythonModule, function: ast.FunctionDef | ast.AsyncFunctionDef,
               runner: str, test_id: str, inherited: tuple[str | None, str], class_mocks: list[str]) -> TestCaseRecord:
    marker, marker_text = _markers(function.decorator_list, module)
    if marker is None:
        marker, marker_text = _body_marker(function, module)
    if marker is None:
        marker, marker_text = inherited
    assertions: list[AssertionRecord] = []
    mocks: list[str] = list(class_mocks)
    for decorator in function.decorator_list:
        if isinstance(decorator, ast.Call) and (target := _patch_target(decorator, module, facts)):
            mocks.append(target)
    for node in _walk_body(function):
        if isinstance(node, ast.Assert):
            assertions.append(_assert_statement(node))
        elif isinstance(node, ast.Call):
            record = _call_assertion(node, module)
            if record is not None:
                assertions.append(record)
            elif target := _patch_target(node, module, facts):
                mocks.append(target)
    body = ast.Module(body=list(function.body), type_ignores=[])
    return TestCaseRecord(language=LANGUAGE, runner=runner, file=module.path, test_id=test_id, line=function.lineno,
                          end_line=getattr(function, "end_lineno", None) or function.lineno, marker=marker,
                          marker_text=marker_text, assertions=tuple(assertions[:MAX_ASSERTIONS]),
                          mocks=tuple(dict.fromkeys(mocks)), body_digest=_digest(body))


def _is_test_function(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith("test")


def provide_test_cases(facts: PythonFacts) -> list[TestCaseRecord]:
    records: list[TestCaseRecord] = []
    for module in facts.files():
        if not is_test_file(module.path):
            continue
        file_marker = _module_marker(module)
        for node in module.tree.body:
            if _is_test_function(node):
                records.append(_test_case(facts, module, node, "pytest", node.name, file_marker, []))
            elif isinstance(node, ast.ClassDef) and (runner := _is_test_case(node, module)) is not None:
                class_marker = _markers(node.decorator_list, module)
                inherited = class_marker if class_marker[0] else file_marker
                class_mocks = [target for decorator in node.decorator_list if isinstance(decorator, ast.Call)
                               and (target := _patch_target(decorator, module, facts))]
                for member in node.body:
                    if _is_test_function(member):
                        records.append(_test_case(facts, module, member, runner, f"{node.name}::{member.name}",
                                                  inherited, class_mocks))
    return records


def coverage_ignores(context: RevisionContext, paths: list[str]) -> list[CoverageIgnoreRecord]:
    """``# pragma: no cover`` comments, from the token stream of each file that mentions one."""
    records = []
    for path in paths[:MAX_COVERAGE_FILES]:
        text = context.read_text(path)
        if not text or "no cover" not in text:
            continue
        try:
            tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
        except (tokenize.TokenError, SyntaxError, IndentationError):
            continue
        for token in tokens:
            if token.type == tokenize.COMMENT and "pragma: no cover" in " ".join(token.string.lower().split()):
                records.append(CoverageIgnoreRecord(language=LANGUAGE, file=path, line=token.start[0],
                                                    text=cut(token.string)))
    return records


def provide_assertions(context: RevisionContext, facts: PythonFacts) -> list:
    gaps = [TestFileGapRecord(language=LANGUAGE, file=path, reason=reason)
            for path, reason in facts.errors if is_test_file(path)]
    if facts.truncated:
        gaps.append(TestFileGapRecord(language=LANGUAGE, file="",
                                      reason="Only the first Python files of this revision were read; later tests are not listed."))
    return [*provide_test_cases(facts), *gaps,
            *coverage_ignores(context, [*facts.modules.keys()])]


__all__ = ["coverage_ignores", "provide_assertions", "provide_test_cases"]
