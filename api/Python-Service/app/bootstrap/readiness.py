"""Do tests cover this code, and what is left to check? Before a change and after it.

Spec: @.archcore/test-bootstrapper/test-readiness.spec.md.

- ``before``: for each planned file or symbol ``tested``, ``no_tests_found`` or ``unknown``. ``unknown`` means DIA
  cannot tell; it is never reported as "no tests". Reports passed here are read and not stored.
- ``outcome``: for a finished check ``behavior_changed``, ``no_difference_found`` or ``not_verified``, what nobody
  checked, and the next steps in order, each with who does it.

Nothing here runs tests, and no answer says a change is safe.
"""

from __future__ import annotations

from typing import Any, Callable

from bootstrap.verify import BOTH_FAIL, BOTH_PASS, BROKE, FIXED, FLAKY, COVERAGE, _match

TESTED, NO_TESTS, UNKNOWN = "tested", "no_tests_found", "unknown"
BEHAVIOR_CHANGED, NO_DIFFERENCE, NOT_VERIFIED = "behavior_changed", "no_difference_found", "not_verified"
AGENT, DEVELOPER = "agent", "developer"
TODO, DONE, OPTIONAL = "todo", "done", "optional"

MAX_UNITS = 20
MAX_LINES = 50
MAX_SURVIVORS = 40
DOCS = (".md", ".mdx", ".rst", ".adoc", ".txt")
TEST_DATA = ("Fill both versions' databases from the project's own fixtures, factories or seeders, each version its own "
             "database, reset between runs. Never use real users' data: add a missing case to the fixtures with "
             "made-up values.")
QUESTION = "Do you want to write tests for this first?"

# The language plugin that reads a file's tests. A file of any other kind is ``unknown``, never "no tests".
_TEST_READERS = {".php": "php", ".py": "python",
                 **{suffix: "typescript" for suffix in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue")}}


def _suffix(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""


def is_code(path: str) -> bool:
    """Whether a changed file can change behavior: everything but tests and documents."""
    from inspection.impact import is_test_path

    return not is_test_path(path) and _suffix(path) not in DOCS


def _names(names: list[str], limit: int = 5) -> str:
    more = len(names) - limit
    return ", ".join(names[:limit]) + (f" and {more} more" if more > 0 else "")


def _count(number: int, word: str = "test") -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


# --- before a change -------------------------------------------------------------------------------------

def judge(unit: str, file: str | None, found: dict[str, set[str]], gap: str | None) -> dict[str, Any]:
    """One planned file or symbol. A found test decides; without one, any gap in what DIA can see decides."""
    row: dict[str, Any] = {"unit": unit, "file": file}
    if found:
        return {**row, "state": TESTED, "tests": [{"file": test, "why": sorted(why)} for test, why in sorted(found.items())]}
    if gap:
        return {**row, "state": UNKNOWN, "tests": [], "reason": gap}
    return {**row, "state": NO_TESTS, "tests": []}


def _test_reader_gap(file: str, tests: Any, unread: list[Any], *, by_import: bool) -> str | None:
    """Why this file's tests cannot be read, or not all of them. ``unread`` are the test files of ``test_assertions``
    that did not parse; ``by_import`` is whether a test's references count for this unit."""
    reader = _TEST_READERS.get(_suffix(file))
    if reader is None:
        return "DIA does not read the tests of this kind of file."
    failed = next((gap["reason"] for gap in tests.gaps if gap.get("framework") == reader), None)
    if failed:
        return failed
    if reader not in tests.providers:
        return "DIA did not recognize how this project tests this language."
    if gap := next((gap for gap in unread if _reader_of(gap) == reader), None):
        return f"{gap.file}: {gap.reason}. It may test this code." if gap.file else gap.reason
    cut = next((test.file for test in tests.records if test.references_cut and _TEST_READERS.get(_suffix(test.file)) == reader),
               None) if by_import else None
    return f"{cut} refers to more code than DIA keeps, so it may test this code." if cut else None


def _reader_of(gap: Any) -> str | None:
    """The plugin behind a gap: by its file, or by its language when the gap is about all files."""
    return _TEST_READERS.get(_suffix(gap.file) if gap.file else {"python": ".py", "javascript": ".js", "php": ".php"}.get(gap.language, ""))


def _routes_gap(routes: Any) -> str | None:
    """Why routes could not be read. A test that calls a route is then not matched to the route's file. A plugin that
    has no routes to give, such as a front end's, is not a gap."""
    failed = next((gap["reason"] for gap in routes.gaps if gap.get("kind") in ("failed", "wrong_type")), None)
    return f"A test that calls a route may have been missed. {failed}" if failed else None


def _reaching(names: dict[str, Any], run: Callable[[Callable[..., Any]], dict[str, Any]]) -> tuple[dict[str, set[str]], str | None]:
    """Test files the impact walk reaches from one unit, and why the walk may have missed some."""
    from regression.service import RegressionRequestError, RegressionUnavailable, _run_impact

    raw: dict[str, Any] = {}

    def impact(*args: Any) -> dict[str, Any]:
        raw.update(names["impact"](*args) if names.get("impact") else _run_impact(*args))
        return raw

    try:
        prediction = run(impact)
    except RegressionRequestError:
        return {}, "No function or class of it is in the index."
    except RegressionUnavailable as exc:
        return {}, str(exc)
    found = {row["path"]: {"a test reaches this code through its callers"} for row in prediction["tests"] if row.get("path")}
    missing = [row for row in raw.get("unresolved") or [] if row.get("reason") == "not_found"]
    if missing and len(missing) >= len(prediction["seeds"]):
        return found, "Its functions are not in the call graph."
    if prediction["coverage"] != "complete" or prediction["truncated"] or prediction["seeds_truncated"]:
        return found, "The call graph of this commit is incomplete, so a test may have been missed."
    return found, None


def _defined(symbol: str, definitions: dict[str, dict]) -> dict[str, Any] | None:
    name = symbol.strip().lstrip("\\")
    rows = [row for row in definitions.values()
            if row["name"] == name or row["name"].endswith(("\\" + name, "::" + name, "." + name, "/" + name))]
    return min(rows, key=lambda row: (len(row["name"]), row["name"]), default=None)


def before(project_id: str, revision_id: str, *, paths: list[str], symbols: list[str], reports: list[dict[str, Any]],
           loader: Callable[[str, str], Any], impact: Callable[..., Any] | None = None) -> dict[str, Any]:
    """Whether tests cover the code an agent is about to change, on the commit as it is now."""
    import io
    import zipfile

    from agent.core.capability import Capability
    from agent.core.evidence import archive_context, collect_capabilities
    from agent.core.records import TestFileGapRecord
    from bootstrap.ranking import _tested, handler_file
    from regression.predictions import _under, predict

    revision = loader(project_id, revision_id)
    archive = revision.archive_loader()
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        names = [info.filename for info in bundle.infolist() if not info.is_dir()]
    with archive_context(archive, names) as context:
        collected = collect_capabilities(context, {Capability.TEST_CONVENTIONS, Capability.TEST_ASSERTIONS,
                                                   Capability.ROUTE_ANALYSIS})
        files = set(context.files)
    tests, routes = collected[Capability.TEST_CONVENTIONS], collected[Capability.ROUTE_ANALYSIS]
    unread = [record for record in collected[Capability.TEST_ASSERTIONS].records if isinstance(record, TestFileGapRecord)]
    handled: dict[str, list[str]] = {}
    for route in routes.records:
        handled.setdefault(handler_file(route, files)[0], []).append(route.path)

    planned: list[tuple[str, str | None, dict[str, Any]]] = []      # unit, file, what to walk from
    new_files, left_out = [], []
    for path in dict.fromkeys(p.strip().removeprefix("./").strip("/") for p in paths):
        matched = [path] if path in files else sorted(file for file in files if _under(file, path))
        if not matched:
            new_files.append(path)
        for file in matched:
            if is_code(file):
                planned.append((file, file, {"paths": [file]}))
            elif len(matched) == 1:
                left_out.append(file)
    for symbol in dict.fromkeys(symbols):
        row = _defined(symbol, revision.definitions)
        planned.append((symbol, row["file"] if row else None, {"symbols": [row["name"]]} if row else {}))

    rows = []
    for unit, file, seeds in planned[:MAX_UNITS]:
        if not seeds:
            rows.append(judge(unit, None, {}, "This symbol is not in the indexed commit."))
            continue
        # One walk per unit: a walk keeps one path per test, so a shared walk would credit a test to one unit only.
        found, gap = _reaching({"impact": impact}, lambda run, seeds=seeds: predict(
            project_id, revision_id, **seeds, impact=run, load=lambda *_: revision))
        if "paths" in seeds:                  # imports and routes speak for a whole file, not for one symbol
            for test in _tested("", file, tests.records):
                found.setdefault(test, set()).add("imports this file")
            for path in handled.get(file, []):
                for test in _tested(path, "", tests.records):
                    found.setdefault(test, set()).add(f"calls {path}")
            gap = gap or _routes_gap(routes)
        rows.append(judge(unit, file, found, _test_reader_gap(file, tests, unread, by_import="paths" in seeds) or gap))
    for unit, file, _seeds in planned[MAX_UNITS:]:
        rows.append(judge(unit, file, {}, f"Not checked: ask about at most {MAX_UNITS} files or symbols at a time."))
    evidence = _evidence(rows, reports)
    return {**_answer(rows, evidence, new_files), "units": rows, **evidence, "new_files": new_files, "left_out": left_out,
            "test_data": TEST_DATA}


def _evidence(rows: list[dict[str, Any]], reports: list[dict[str, Any]]) -> dict[str, Any]:
    """What reports from the agent's own run say about the planned files. Adds ``coverage`` and ``mutation`` to each row."""
    files = {row["file"] for row in rows if row["file"]}
    lines: dict[str, dict[str, set[int]]] = {}
    survivors: list[dict[str, Any]] = []
    notes: list[str] = []
    failing: list[str] = []
    kinds = {report["kind"] for report in reports}
    mutated: set[str] = set()
    per_mutant = False
    for report in reports:
        if report["kind"] == "junit":
            failing += [test["name"] for test in report["tests"] if test["status"] in ("failed", "error")]
        elif report["kind"] == "mutation":
            if report.get("survivors_note"):
                notes.append(report["survivors_note"])
                continue
            per_mutant = True
            mutated |= {match for path in report["files"] if (match := _match(path, files))}
            survivors += [{**row, "file": match} for row in report["survivors"] if (match := _match(str(row["file"]), files))]
        else:
            for path, row in report["files"].items():
                if match := _match(path, files):
                    entry = lines.setdefault(match, {"covered": set(), "missed": set()})
                    entry["covered"].update(row["covered"])
                    entry["missed"].update(row["missed"])
    for row in rows:
        entry = lines.get(row["file"] or "")
        if entry:
            missed = sorted(entry["missed"] - entry["covered"])
            row["coverage"] = {"covered": len(entry["covered"]), "missed": len(missed), "missed_lines": missed[:MAX_LINES]}
        if row["file"] in mutated:
            row["survivors"] = [s for s in survivors if s["file"] == row["file"]][:MAX_SURVIVORS]
    return {"has_coverage": bool(kinds & set(COVERAGE)), "has_mutation": per_mutant, "failing_tests": failing[:MAX_LINES],
            "notes": notes}


def _answer(rows: list[dict[str, Any]], evidence: dict[str, Any], new_files: list[str]) -> dict[str, Any]:
    by_state = {state: [row for row in rows if row["state"] == state] for state in (TESTED, NO_TESTS, UNKNOWN)}
    answer = NO_TESTS if by_state[NO_TESTS] else UNKNOWN if by_state[UNKNOWN] or not rows else TESTED
    steps = []
    if by_state[NO_TESTS]:
        steps.append(_step("ask_developer", DEVELOPER, "Decide whether to write tests first", TODO,
                           f"No tests were found for {_names([row['unit'] for row in by_state[NO_TESTS]])}. Ask the developer: "
                           f"\"{QUESTION}\" Do not decide for them. If yes, write tests that pass on the code as it is now."))
    if by_state[UNKNOWN]:
        steps.append(_step("look_for_tests", AGENT, "Look for tests yourself", TODO,
                           f"DIA cannot tell for {_names([row['unit'] for row in by_state[UNKNOWN]])}. Search the project; if "
                           f"you find no tests, ask the developer: \"{QUESTION}\""))
    if evidence["failing_tests"]:
        steps.append(_step("failing_tests", DEVELOPER, "Tests already fail", TODO,
                           f"{_names(evidence['failing_tests'])} failed before the change, so they cannot show what the "
                           "change does. Tell the developer before you start."))
    if by_state[TESTED]:
        steps += [_before_coverage(by_state[TESTED], evidence), _before_mutation(by_state[TESTED], evidence)]
    if new_files:
        steps.append(_step("new_code", DEVELOPER, "Say what the new code must do", TODO,
                           f"{_names(new_files)} is not in this commit. New code has no old behavior to compare with, so its "
                           "tests come from what the developer wants it to do."))
    steps.append(_step("after_change", AGENT, "Check again after the change", TODO,
                       "Get a check of the change (validate_changes over MCP, regression_check in DIA's chat), then call "
                       "test_readiness with its check_id."))
    return {"answer": answer, "question": QUESTION if by_state[NO_TESTS] else None, "next_steps": steps}


def _before_coverage(rows: list[dict[str, Any]], evidence: dict[str, Any]) -> dict[str, Any]:
    title = "See which lines the tests run"
    files = sorted({test["file"] for row in rows for test in row["tests"]})
    if not evidence["has_coverage"]:
        return _step("coverage", AGENT, title, TODO,
                     f"Run {_names(files)} with coverage (Cobertura, Clover or lcov) and pass the report.")
    unread = [row["unit"] for row in rows if "coverage" not in row]
    missed = [f"{row['unit']} lines {_names([str(n) for n in row['coverage']['missed_lines']], 10)}"
              for row in rows if (row.get("coverage") or {}).get("missed")]
    if not unread and not missed:
        return _step("coverage", AGENT, title, DONE, "The tests run every executable line of the planned files.")
    detail = f"No test runs {_names(missed)}. " if missed else ""
    detail += f"The report does not name {_names(unread)}. " if unread else ""
    return _step("coverage", AGENT, title, TODO, detail + "Tell the developer if you plan to change these lines, and ask: "
                                                          f"\"{QUESTION}\"")


def _before_mutation(rows: list[dict[str, Any]], evidence: dict[str, Any]) -> dict[str, Any]:
    title = "See whether the tests notice a mistake"
    if not evidence["has_mutation"]:
        return _step("mutation", AGENT, title, TODO,
                     f"Run mutation testing on {_names([row['unit'] for row in rows])} (Stryker or Infection list each "
                     "mutant; mutmut gives totals only) and pass the report.")
    unread = [row["unit"] for row in rows if "survivors" not in row]
    alive = [f"{s['file']}:{s['line']}" for row in rows for s in row.get("survivors") or []]
    if not unread and not alive:
        return _step("mutation", AGENT, title, DONE, "No mutant survived in the planned files.")
    detail = f"The tests did not notice a changed {_names(alive)}. Add an assertion for each. " if alive else ""
    return _step("mutation", AGENT, title, TODO,
                 detail + (f"The report does not name {_names(unread)}." if unread else ""))


def _step(kind: str, who: str, title: str, state: str, detail: str) -> dict[str, Any]:
    return {"kind": kind, "who": who, "title": title, "state": state, "detail": detail.strip()}


# --- after a change --------------------------------------------------------------------------------------

def outcome(*, comparison: dict[str, Any], coverage: dict[str, Any] | None, mutation: dict[str, Any] | None,
            mutated_files: set[str], removed: list[dict[str, Any]], replay: dict[str, Any] | None, weakened: int | None,
            tests_to_run: list[str], tests_unread: bool, routes_without_test: list[str], new_files: list[str], changed_code: int | None, new_lines: bool = True,
            base_commit: str | None = None) -> dict[str, Any]:
    """The result of one check and what is left to do.

    ``changed_code`` is the number of changed code files, None when the two versions could not be read; ``new_lines``
    is False when the change only removed code. ``weakened`` is None when the tests' contents were not compared.
    ``tests_unread`` is whether some tests could not be read, so ``tests_to_run`` may miss one.
    ``coverage`` is ``change_coverage`` over code files only, ``mutation`` has ``changed_lines``.
    """
    counts = comparison["counts"]
    differing = int((replay or {}).get("differing") or 0)
    broke, fixed = counts[BROKE], counts[FIXED]
    unverified = _unverified_lines(coverage) + removed
    needs_reports = changed_code is None or (changed_code > 0 and new_lines)
    mutation_gap = _mutation_gap(coverage, mutation, mutated_files)
    alive = int(((mutation or {}).get("changed_lines") or {}).get("survivors") or 0) if not mutation_gap else 0
    one_sided = counts["base_only"] + counts["candidate_only"]
    reasons = []
    if changed_code is None:
        reasons.append("The two versions could not be read, so the changed lines are not known.")
    if not counts[BOTH_PASS]:
        reasons.append("No test passed on both versions.")
    if one_sided:
        reasons.append(f"{_count(one_sided)} ran on one version only.")
    if counts[FLAKY]:
        reasons.append(f"{_count(counts[FLAKY])} gave mixed results on one version.")
    if counts[BOTH_FAIL]:
        reasons.append(f"{_count(counts[BOTH_FAIL])} failed on both versions, which proves nothing.")
    if needs_reports and coverage is None:
        reasons.append("No coverage report of the new version.")
    if unverified:
        reasons.append(f"Changed lines in {_count(len(unverified), 'file')} were not run by a test, as far as the reports show.")
    if needs_reports and mutation_gap:
        reasons.append(mutation_gap)
    if alive:
        reasons.append(f"{_count(alive, 'mutant')} survived on changed lines, so the tests would miss a mistake there.")
    if weakened is None:
        reasons.append("The tests of the two versions were not compared, so a weakened test would not show.")
    elif weakened:
        reasons.append(f"The change weakened {_count(weakened)}.")
    if broke or fixed or differing:
        result = BEHAVIOR_CHANGED
    else:
        result = NOT_VERIFIED if reasons else NO_DIFFERENCE

    steps = []
    if weakened:
        steps.append(_step("weakened_tests", DEVELOPER, "Look at the weakened tests", TODO,
                           f"The change removed, skipped or loosened {_count(weakened)}. A person decides whether that was right."))
    steps.append(_compare_step(counts, one_sided, tests_to_run, tests_unread, base_commit))
    if result == BEHAVIOR_CHANGED:
        parts = [f"{_count(broke)} passed on the old version and failed on the new one" if broke else "",
                 f"{_count(fixed)} failed on the old version and passed on the new one: a fix, or a test rewritten to fit the change"
                 if fixed else "",
                 f"{_count(differing, 'replayed response')} differed" if differing else ""]
        steps.append(_step("decide", DEVELOPER, "Decide whether the behavior change was intended", TODO,
                           "; ".join(part for part in parts if part) + ". If it was not intended, it is a regression."))
    if needs_reports or unverified:
        steps.append(_coverage_step(coverage, unverified, needs_reports))
    if needs_reports:
        steps.append(_mutation_step(mutation_gap, mutation, alive))
    if routes_without_test:
        steps.append(_step("replay", DEVELOPER, "Replay requests against both versions", OPTIONAL,
                           f"No test ran on both versions for {_names(routes_without_test)}. If both versions run on test "
                           "data, you can replay requests on the Tests tab. An agent cannot start a replay."))
    if new_files:
        steps.append(_step("new_code", DEVELOPER, "Say what the new code must do", TODO,
                           f"{_names(new_files)} has no old version to compare with, so its tests come from what you want it to do."))
    return {"result": result, "reasons": reasons, "unverified": unverified[:MAX_LINES], "next_steps": steps}


def _unverified_lines(coverage: dict[str, Any] | None) -> list[dict[str, Any]]:
    return [{"file": row["file"], "lines": row["missed_lines"], "reason": row.get("note") or "changed lines no test ran"}
            for row in (coverage or {}).get("files") or []
            if row["executable"] is None or (row["covered"] or 0) < row["executable"]]


def _mutation_gap(coverage: dict[str, Any] | None, mutation: dict[str, Any] | None, mutated_files: set[str]) -> str | None:
    """Why the mutation report cannot speak for the changed lines; None when it can."""
    if mutation is None or mutation.get("role") != "candidate":
        return "No mutation report of the new version."
    if mutation.get("survivors_note"):
        return mutation["survivors_note"]
    if (mutation.get("totals") or {}).get("survived", 0) > len(mutation.get("survivors") or []):
        return "The mutation report has more survivors than are kept, so some on changed lines may be missing."
    absent = [row["file"] for row in (coverage or {}).get("files") or [] if row["executable"] and row["file"] not in mutated_files]
    return f"The mutation report does not name {_names(absent)}." if absent else None


def _compare_step(counts: dict[str, int], one_sided: int, tests_to_run: list[str], tests_unread: bool,
                  base_commit: str | None) -> dict[str, Any]:
    title = "Run the same tests on both versions"
    compared = sum(counts[key] for key in (BOTH_PASS, BROKE, FIXED, BOTH_FAIL))
    if compared and not one_sided and not counts[FLAKY]:
        return _step("compare_versions", AGENT, title, DONE, f"{_count(compared)} ran on both versions.")
    old = f"the old version ({base_commit[:12]})" if base_commit else "the old version"
    if compared or one_sided or counts[FLAKY]:
        detail = " ".join(part for part in (
            f"{_count(one_sided)} ran on one version only: run them on the other." if one_sided else "",
            f"{_count(counts[FLAKY])} gave mixed results: fix what makes them unstable, delete the old reports and run again."
            if counts[FLAKY] else "",
            "A test that cannot run on one version, for example after an interface change, verifies nothing.") if part)
        return _step("compare_versions", AGENT, title, TODO, detail)
    write = "write them against the old version first, so they describe what it did."
    if tests_to_run:
        first = f"Use {_names(tests_to_run)}."
    elif tests_unread:
        first = f"DIA found no tests for this change but could not read all of them. Search the project; if there are none, {write}"
    else:
        first = f"No existing tests reach this change: {write}"
    return _step("compare_versions", AGENT, title, TODO,
                 f"{first} Check out {old} in a separate git worktree, copy the same test files there and run them. Upload the "
                 "JUnit report with role 'base'. Then run them on the new version and upload with role 'candidate'. " + TEST_DATA)


def _coverage_step(coverage: dict[str, Any] | None, unverified: list[dict[str, Any]], needs_report: bool) -> dict[str, Any]:
    title = "Check that the tests run the changed lines"
    if coverage is None and needs_report:
        return _step("coverage", AGENT, title, TODO,
                     "Upload a coverage report of the new version (Cobertura, Clover or lcov) with role 'candidate'.")
    if not unverified:
        return _step("coverage", AGENT, title, DONE, "The tests ran every changed executable line.")
    return _step("coverage", AGENT, title, TODO,
                 f"Not run, as far as the reports show: {_names([row['file'] for row in unverified])}. Close each gap with a "
                 "test that passes on the old version. For removed lines, upload a coverage report of the old version.")


def _mutation_step(gap: str | None, mutation: dict[str, Any] | None, alive: int) -> dict[str, Any]:
    title = "Check that the tests notice a mistake"
    if gap:
        return _step("mutation", AGENT, title, TODO,
                     f"{gap} Run Stryker or Infection on the changed files and upload the report with "
                     "role 'candidate'. mutmut gives totals only, so a Python change stays not verified here.")
    if not alive:
        return _step("mutation", AGENT, title, DONE, "No mutant survived on the changed lines.")
    where = [f"{row['file']}:{row['line']}" for row in mutation["changed_lines"]["rows"]]
    return _step("mutation", AGENT, title, TODO, f"The tests did not notice a changed {_names(where)}. Add an assertion for each.")
