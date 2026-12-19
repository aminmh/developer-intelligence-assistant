"""Read the reports a developer's own test run writes: test results, coverage and mutation testing.

Decision: @.archcore/test-bootstrapper/generated-tests-are-checked-from-reports-the-developer-uploads.adr.md.
Reports are untrusted input: size-limited, parsed as data, XML without document types or entities. Only
summaries are kept (test names and outcomes, line numbers, mutant counts); failure messages are cut short.

Formats, detected from the content:

- ``junit``: JUnit XML from PHPUnit/Pest (``--log-junit``), pytest (``--junitxml``), Jest (jest-junit), Vitest
  (``--reporter=junit``), node:test (``--test-reporter=junit``) and Playwright (``--reporter=junit``).
- ``cobertura``: Cobertura XML from coverage.py (``coverage xml``), PHPUnit (``--coverage-cobertura``),
  Jest/Vitest/c8 (``cobertura`` reporter).
- ``clover``: Clover XML from PHPUnit (``--coverage-clover``) and Istanbul.
- ``lcov``: ``lcov.info`` from Jest, Vitest, c8 and nyc.
- ``mutation``: the mutation-testing-report-schema JSON (Stryker; Infection with ``--logger-json``-style
  ``killed``/``escaped`` lists; mutmut's ``export-cicd-stats`` totals).
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ElementTree
from typing import Any

MAX_REPORT_BYTES = 10 * 1024 * 1024
MAX_TESTS = 20_000
MAX_FILES = 5_000
MAX_MESSAGE = 300
KINDS = ("junit", "cobertura", "clover", "lcov", "mutation")


class ReportError(ValueError):
    pass


def _xml(text: str) -> ElementTree.Element:
    head = text[:4096]
    if re.search(r"<!DOCTYPE|<!ENTITY", head, re.IGNORECASE) or "<!ENTITY" in text:
        raise ReportError("Reports with a DOCTYPE or entities are not accepted.")
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ReportError(f"The XML could not be read ({exc}).") from exc


def detect(text: str) -> str:
    head = text.lstrip()[:2000]
    if head.startswith(("TN:", "SF:")) or re.search(r"^SF:", head, re.MULTILINE):
        return "lcov"
    if head.startswith("{"):
        return "mutation"
    if "<testsuite" in head or "<testsuites" in head:
        return "junit"
    if "<coverage" in head and ("<packages" in text[:200_000] or "line-rate" in head):
        return "cobertura"
    if "<coverage" in head and "<project" in text[:20_000]:
        return "clover"
    raise ReportError("The report format was not recognized. Upload JUnit XML, Cobertura or Clover XML, lcov.info, "
                      "or a mutation report in JSON.")


def parse(text: str, kind: str | None = None) -> dict[str, Any]:
    """``{"kind", ...summary}`` for one report; raises ReportError."""
    if len(text.encode("utf-8", errors="replace")) > MAX_REPORT_BYTES:
        raise ReportError("Reports are limited to 10 MB.")
    kind = kind or detect(text)
    if kind not in KINDS:
        raise ReportError(f"Unknown report kind {kind!r}.")
    return {"kind": kind, **{"junit": parse_junit, "cobertura": parse_cobertura, "clover": parse_clover,
                             "lcov": parse_lcov, "mutation": parse_mutation}[kind](text)}


# --- test results ---------------------------------------------------------------------------------------

def parse_junit(text: str) -> dict[str, Any]:
    """Every test case with its outcome and the names of the suites around it (node:test reports a
    ``describe`` block only as a suite, so the suite names are what ties a case to its file)."""
    root = _xml(text)
    tests: list[dict[str, Any]] = []

    def visit(element: ElementTree.Element, suites: tuple[str, ...]) -> None:
        for child in element:
            if len(tests) >= MAX_TESTS:
                return
            if child.tag == "testsuite" or child.tag == "testsuites":
                name = child.get("name") or child.get("file") or ""
                visit(child, (*suites, name[:300]) if name else suites)
            elif child.tag == "testcase":
                status, message = "passed", None
                for tag, outcome in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
                    found = child.find(tag)
                    if found is not None:
                        status = outcome
                        message = (found.get("message") or (found.text or "")).strip()[:MAX_MESSAGE] or None
                        break
                tests.append({"name": (child.get("name") or "")[:300], "classname": (child.get("classname") or "")[:300],
                              "file": (child.get("file") or "")[:500], "suites": list(suites[-3:]), "status": status,
                              "message": message, "time": _float(child.get("time"))})

    wrapper = ElementTree.Element("report")
    wrapper.append(root)   # the root itself may be a <testsuite> whose name matters
    visit(wrapper, ())
    counts = {status: sum(1 for t in tests if t["status"] == status) for status in ("passed", "failed", "error", "skipped")}
    return {"tests": tests, "counts": counts}


def _float(value: Any) -> float | None:
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


# --- coverage -------------------------------------------------------------------------------------------

def _coverage(files: dict[str, dict[str, set[int]]]) -> dict[str, Any]:
    rows = {}
    for path, lines in list(files.items())[:MAX_FILES]:
        covered, missed = sorted(lines["covered"]), sorted(lines["missed"] - lines["covered"])
        rows[path] = {"covered": covered, "missed": missed}
    total = sum(len(r["covered"]) + len(r["missed"]) for r in rows.values())
    hit = sum(len(r["covered"]) for r in rows.values())
    return {"files": rows, "lines": total, "covered": hit, "rate": round(hit / total, 4) if total else None}


def parse_cobertura(text: str) -> dict[str, Any]:
    root = _xml(text)
    sources = [s.text.strip().rstrip("/") for s in root.iter("source") if s.text and s.text.strip()]
    files: dict[str, dict[str, set[int]]] = {}
    for cls in root.iter("class"):
        name = cls.get("filename") or ""
        if not name:
            continue
        if not name.startswith("/") and sources:
            name = f"{sources[0]}/{name}"
        entry = files.setdefault(name, {"covered": set(), "missed": set()})
        for line in cls.iter("line"):
            number = line.get("number")
            if number and number.isdigit():
                (entry["covered"] if int(line.get("hits") or 0) > 0 else entry["missed"]).add(int(number))
    return _coverage(files)


def parse_clover(text: str) -> dict[str, Any]:
    root = _xml(text)
    files: dict[str, dict[str, set[int]]] = {}
    for file in root.iter("file"):
        name = file.get("path") or file.get("name") or ""
        entry = files.setdefault(name, {"covered": set(), "missed": set()})
        for line in file.iter("line"):
            if line.get("type") not in (None, "stmt", "cond"):
                continue
            number = line.get("num")
            if number and number.isdigit():
                (entry["covered"] if int(line.get("count") or 0) > 0 else entry["missed"]).add(int(number))
    return _coverage(files)


def parse_lcov(text: str) -> dict[str, Any]:
    files: dict[str, dict[str, set[int]]] = {}
    entry: dict[str, set[int]] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            entry = files.setdefault(line[3:], {"covered": set(), "missed": set()})
        elif line.startswith("DA:") and entry is not None:
            parts = line[3:].split(",")
            if len(parts) >= 2 and parts[0].isdigit():
                hits = int(parts[1]) if parts[1].lstrip("-").isdigit() else 0
                (entry["covered"] if hits > 0 else entry["missed"]).add(int(parts[0]))
        elif line == "end_of_record":
            entry = None
    if not files:
        raise ReportError("The lcov report has no source files.")
    return _coverage(files)


# --- mutation testing -----------------------------------------------------------------------------------

_KILLED = {"killed", "timeout", "compileerror", "runtimeerror"}
_SURVIVED = {"survived", "escaped"}
_UNCOVERED = {"nocoverage", "uncovered", "not_covered"}
MAX_SURVIVORS = 200      # agent-written-test-checks spec clause 31
MAX_REPLACEMENT = 120


def _infection_replacement(diff: Any) -> str:
    """The added lines of an Infection mutant's diff: what the mutant changed the code to."""
    if not isinstance(diff, str):
        return ""
    added = [line[1:].strip() for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    return " ".join(part for part in added if part)


def _survivor(path: str, line: Any, mutator: Any, replacement: Any) -> dict[str, Any]:
    return {"file": path, "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
            "mutator": str(mutator or ""), "replacement": str(replacement or "")[:MAX_REPLACEMENT]}


def parse_mutation(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ReportError("The mutation report is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ReportError("The mutation report is not a JSON object.")
    files: dict[str, dict[str, int]] = {}
    survivors: list[dict[str, Any]] = []

    def survived(row: dict[str, Any]) -> None:
        if len(survivors) < MAX_SURVIVORS:
            survivors.append(row)

    def add(path: str, status: str) -> None:
        row = files.setdefault(path, {"killed": 0, "survived": 0, "no_coverage": 0, "other": 0})
        status = status.lower().replace(" ", "")
        key = "killed" if status in _KILLED else "survived" if status in _SURVIVED else \
            "no_coverage" if status in _UNCOVERED else "other"
        row[key] += 1

    tool = "unknown"
    if isinstance(data.get("files"), dict):                       # mutation-testing-report-schema (Stryker)
        tool = "mutation-testing-report-schema"
        for path, entry in list(data["files"].items())[:MAX_FILES]:
            for mutant in (entry or {}).get("mutants") or []:
                mutant = mutant if isinstance(mutant, dict) else {}
                status = str(mutant.get("status") or "other")
                add(path, status)
                if status.lower().replace(" ", "") in _SURVIVED:
                    start = (mutant.get("location") or {}).get("start") or {}
                    survived(_survivor(path, start.get("line"), mutant.get("mutatorName"), mutant.get("replacement")))
    elif any(key in data for key in ("escaped", "killed", "uncovered")) and isinstance(data.get("stats"), dict):  # Infection
        tool = "infection"
        for key in ("killed", "escaped", "timeouted", "uncovered", "errored"):
            for mutant in data.get(key) or []:
                mutant = mutant if isinstance(mutant, dict) else {}
                mutator = mutant.get("mutator") or {}
                path = str(mutator.get("originalFilePath") or "")
                if path:
                    add(path, {"timeouted": "timeout", "errored": "runtimeerror"}.get(key, key))
                    if key == "escaped":
                        survived(_survivor(path, mutator.get("originalStartLine"), mutator.get("mutatorName"),
                                           _infection_replacement(mutant.get("diff"))))
    elif {"killed", "survived"} <= set(data):                     # mutmut export-cicd-stats: totals only
        tool = "mutmut"
        totals = {"killed": int(data.get("killed") or 0) + int(data.get("timeout") or 0),
                  "survived": int(data.get("survived") or 0),
                  "no_coverage": int(data.get("no_tests") or 0), "other": int(data.get("suspicious") or 0)}
        return {"tool": tool, "files": {}, "totals": totals, "score": _score(totals), "survivors": [],
                "survivors_note": "mutmut's statistics hold totals only, so survivors are not available from this tool."}
    else:
        raise ReportError("The JSON is not a mutation report this app reads (Stryker's mutation-testing-report-schema, "
                          "Infection's JSON log or mutmut's export-cicd-stats).")
    totals = {key: sum(row[key] for row in files.values()) for key in ("killed", "survived", "no_coverage", "other")}
    for row in files.values():
        row["score"] = _score(row)
    return {"tool": tool, "files": files, "totals": totals, "score": _score(totals), "survivors": survivors}


def _score(row: dict[str, int]) -> float | None:
    """Killed mutants over mutants the tests ran against (uncovered ones count as not killed)."""
    total = row["killed"] + row["survived"] + row["no_coverage"]
    return round(row["killed"] / total, 4) if total else None
