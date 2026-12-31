"""Coverage, mutation and JUnit reports of a repository with several applications.

A tool names files as it sees them: absolute, from the repository's root, or from the folder of the application it ran
in. The checks name every file from the root, so a report's paths are matched to the revision's files first. A path that
fits files of two applications counts for neither, unless the report's other files say which one it ran in.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

from agent.core.revision import folder_of
from bootstrap.reports import _score


def root_paths(paths: Iterable[str], names: set[str], folders: Iterable[str]) -> dict[str, str]:
    """The revision's file for each path a tool reported: absolute, from the root, or from the application's folder.
    A path that fits several applications belongs to the one the report's other paths name, or to none."""
    folders = tuple(folders)
    found: dict[str, str] = {}
    unclear: dict[str, list[str]] = {}
    for path in dict.fromkeys(paths):
        parts = path.replace("\\", "/").split("/")
        for start in range(len(parts)):
            tail = "/".join(parts[start:])
            hits = sorted({folder + tail for folder in ("", *folders) if folder + tail in names})
            if len(hits) == 1:
                found[path] = hits[0]
            elif hits:
                unclear[path] = hits
            if hits:
                break
    sure = {folder_of(file, folders) for file in found.values()}
    for path, hits in unclear.items():
        inside = [file for file in hits if folder_of(file, folders) in sure]
        if len(sure) == 1 and len(inside) == 1:
            found[path] = inside[0]
    return found


def _rooted(summary: dict[str, Any], names: set[str], folders: tuple[str, ...]) -> dict[str, Any]:
    """A coverage or mutation summary with its files named from the root. A path that fits files of several
    applications is left out, so no match by its last folders credits the wrong one."""
    survivors = summary.get("survivors") or []
    found = root_paths(reported_paths(summary), names, folders)

    def keep(path: str) -> bool:
        return path in found or not fits(path, names, folders)

    return {**summary, "files": {found.get(path, path): row for path, row in (summary.get("files") or {}).items() if keep(path)},
            **({"survivors": [{**row, "file": found.get(path, path)} for row in survivors if keep(path := str(row.get("file") or ""))]}
               if survivors else {})}


def _rooted_tests(summary: dict[str, Any], names: set[str], folders: tuple[str, ...]) -> dict[str, Any]:
    tests = summary.get("tests") or []
    found = root_paths((test["file"] for test in tests if test.get("file")), names, folders)
    return {**summary, "tests": [{**test, "file": found[test["file"]]} if test.get("file") in found else test for test in tests]}


def fits(path: str, names: set[str], folders: tuple[str, ...]) -> bool:
    parts = path.replace("\\", "/").split("/")
    return any(folder + "/".join(parts[start:]) in names for start in range(len(parts)) for folder in ("", *folders))


def unclear_note(paths: Iterable[str], names: set[str], folders: Iterable[str]) -> str | None:
    """Says that a report's paths fit files of several applications, so they were not used."""
    folders, paths = tuple(folders), list(paths)
    found = root_paths(paths, names, folders)
    unclear = [path for path in dict.fromkeys(paths) if path not in found and fits(path, names, folders)]
    return (f"A report names {unclear[0]}, which exists in several apps, so it was not used. Upload a report whose paths "
            "start at the repository's root.") if unclear else None


def reported_paths(report: dict[str, Any]) -> list[str]:
    """The source files a coverage or mutation summary names."""
    return [*(report.get("files") or {}), *(str(row.get("file") or "") for row in report.get("survivors") or [])]


def rooted_reports(reports: list[dict[str, Any]], names: set[str], folders: Iterable[str]) -> list[dict[str, Any]]:
    """Stored reports with files named from the root. Each application is run on its own, so the newest coverage and
    mutation report of each one count together, as one report."""
    folders = tuple(folders)
    if not any(folders):
        return reports
    rooted = [{**report, "summary": (_rooted_tests if report["kind"] == "junit" else _rooted)(report["summary"], names, folders)}
              for report in reports]
    latest: dict[tuple[str, str], dict[str | None, int]] = {}
    for position, report in enumerate(rooted):
        if report["kind"] != "junit":
            apps = Counter(folder_of(path, folders) for path in report["summary"].get("files") or {})
            app = max(apps, key=lambda folder: (apps[folder], folder or ""), default=None)
            kind = "mutation" if report["kind"] == "mutation" else "coverage"
            latest.setdefault((kind, report["role"]), {})[app] = position
    for (kind, _role), positions in latest.items():
        order = sorted(position for app, position in positions.items() if app is not None)
        if len(order) > 1 and order[-1] == max(positions.values()):      # a newer report without files stands alone
            join = _joined_mutation if kind == "mutation" else _joined_coverage
            rooted[order[-1]] = {**rooted[order[-1]], "summary": join([rooted[position]["summary"] for position in order])}
    return rooted


def _joined_coverage(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    lines, covered = (sum(summary.get(key) or 0 for summary in summaries) for key in ("lines", "covered"))
    return {"files": {path: row for summary in summaries for path, row in summary["files"].items()},
            "lines": lines, "covered": covered, "rate": round(covered / lines, 4) if lines else None}


def _joined_mutation(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    totals: Counter[str] = Counter()
    for summary in summaries:
        totals.update({key: value for key, value in (summary.get("totals") or {}).items() if isinstance(value, int)})
    notes = [summary["survivors_note"] for summary in summaries if summary.get("survivors_note")]
    return {"tool": ", ".join(dict.fromkeys(str(summary.get("tool")) for summary in summaries)),
            "files": {path: row for summary in summaries for path, row in (summary.get("files") or {}).items()},
            "totals": dict(totals), "score": _score(dict(totals)),
            "survivors": [row for summary in summaries for row in summary.get("survivors") or []],
            **({"survivors_note": notes[0]} if notes else {})}
