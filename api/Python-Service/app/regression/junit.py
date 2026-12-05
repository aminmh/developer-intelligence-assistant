"""Uploaded test results as verification evidence (agent-change-verification clauses 13-16, F4).

DIA never runs project tests (@.archcore/regression/test-results-are-ingested-never-run.adr.md).
The agent or CI uploads JUnit XML, the common format of PHPUnit, Pest, Jest, Vitest and pytest.
Each case is bound to the verification, the candidate's tree signature or commit, the uploader and
the time, and matched against the tests the impact walk found reaching the changed code.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

MAX_BYTES = 5 * 1024 * 1024  # [assumption] spec failure clause 4
MAX_CASES = 20_000
MAX_LISTED = 200
_DECLARATION = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


class JUnitError(ValueError):
    """Malformed or oversized JUnit XML (HTTP 422)."""


def _key(name: str) -> str:
    """A class or test name compared across runners: PHPUnit dots, PHP backslashes, Python dots."""
    return re.sub(r"[\\./]+", "\\\\", name.strip().strip("\\")).lower()


def parse_junit(data: bytes | str) -> list[dict[str, Any]]:
    """Every ``testcase`` with its class, name, file and status (``passed``, ``failed``, ``skipped``)."""
    raw = data.encode() if isinstance(data, str) else data
    if len(raw) > MAX_BYTES:
        raise JUnitError(f"The JUnit XML is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    if _DECLARATION.search(raw):  # no DTDs: closes entity expansion and external entities
        raise JUnitError("JUnit XML with a DOCTYPE or ENTITY declaration is refused.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise JUnitError(f"The JUnit XML could not be parsed: {exc}") from exc
    if root.tag not in ("testsuites", "testsuite"):
        raise JUnitError("The upload is not JUnit XML: its root must be <testsuites> or <testsuite>.")
    cases = []
    for case in root.iter("testcase"):
        if len(cases) >= MAX_CASES:
            raise JUnitError(f"The JUnit XML holds more than {MAX_CASES} test cases.")
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        status = "failed" if failure is not None else "skipped" if case.find("skipped") is not None else "passed"
        cases.append({"class": case.get("classname") or case.get("class") or "", "name": case.get("name") or "",
                      "file": case.get("file") or "", "status": status,
                      "message": ((failure.get("message") or failure.text or "")[:300] if failure is not None else "")})
    if not cases:
        raise JUnitError("The JUnit XML holds no test cases.")
    return cases


def _matches(case: dict[str, Any], test: dict[str, Any]) -> bool:
    """A JUnit case is one of the tests that reach changed code: by class and method, else by file."""
    fqn = test.get("fqn") or ""
    owner, _, method = fqn.partition("::")
    if case["class"] and owner:  # both named: the class and method decide; a shared file never does
        return _key(case["class"]) == _key(owner) and (not method or case["name"] == method)
    path = test.get("path") or ""
    return bool(case["file"] and path and (case["file"].endswith(path) or path.endswith(case["file"].lstrip("./"))))


def summarize(cases: list[dict[str, Any]], to_run: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts, the failing cases and, per test that should run, whether a result covers it."""
    linked = []
    for test in to_run:
        statuses = [case["status"] for case in cases if _matches(case, test)]
        linked.append({**test, "status": "failed" if "failed" in statuses else "passed" if "passed" in statuses
                       else "skipped" if statuses else "missing"})
    failing = [case for case in cases if case["status"] == "failed"]
    covering = {id(case) for case in failing for test in to_run if _matches(case, test)}
    counts = {status: sum(1 for c in cases if c["status"] == status) for status in ("passed", "failed", "skipped")}
    return {"counts": counts,
            "failing": [{**case, "covers_changed_code": id(case) in covering} for case in failing][:MAX_LISTED],
            "to_run": linked[:MAX_LISTED]}
