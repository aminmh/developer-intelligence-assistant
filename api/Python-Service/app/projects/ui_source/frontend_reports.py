"""Front-end tool reports a project's CI uploads per commit: parsed into rows, stored, and compared.

Spec: @.archcore/frontend-assist/frontend-tool-reports.spec.md
Decision: @.archcore/frontend-assist/frontend-tool-results-come-from-ci-uploads.adr.md

Developer Assistant never runs these tools. It keeps the normalized rows of each report, never the uploaded
report itself, so source lines a tool quotes are not stored.
"""

from __future__ import annotations

import json
import posixpath
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KINDS = ("eslint", "tsc", "axe", "npm-audit", "npm-outdated", "bundle", "coverage")
MAX_ROWS = 20_000
_SOURCE_DIRS = {"src", "app", "lib", "libs", "apps", "packages", "components", "pages", "resources", "js"}
_TSC_LINE = re.compile(r"^(?P<file>[^\s(][^(:]*?)(?:\((?P<l1>\d+),\d+\)|:(?P<l2>\d+):\d+)\s*[:-]\s*error\s+(?P<rule>TS\d+):\s*(?P<message>.+)$")
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")


def _relative(paths: list[str]) -> dict[str, str]:
    """Absolute CI paths -> paths from the repository root: the common directory is removed, then source folders
    (`src`, `app`) at its end are put back, since the repository root is not part of the report."""
    absolute = [path for path in paths if path.startswith("/")]
    if not absolute:
        return {path: path.lstrip("./") for path in paths}
    common = posixpath.commonpath([posixpath.dirname(path) for path in absolute])
    while posixpath.basename(common) in _SOURCE_DIRS and common not in ("", "/"):
        common = posixpath.dirname(common)
    return {path: (posixpath.relpath(path, common) if path.startswith("/") else path.lstrip("./")) for path in paths}


def _eslint(report: Any) -> list[dict[str, Any]]:
    if not isinstance(report, list) or not all(isinstance(item, dict) and isinstance(item.get("messages"), list) for item in report):
        raise ValueError("An eslint report must be ESLint's JSON output: a list of {filePath, messages}.")
    names = _relative([str(item.get("filePath") or "") for item in report])
    rows = []
    for item in report:
        for message in item["messages"]:
            if isinstance(message, dict) and message.get("severity") in (1, 2):
                rows.append({"file": names[str(item.get("filePath") or "")], "line": int(message.get("line") or 0),
                             "rule": str(message.get("ruleId") or "parse-error")[:120], "severity": message["severity"],
                             "message": str(message.get("message") or "")[:300]})
    return rows


def _tsc(report: Any) -> list[dict[str, Any]]:
    if not isinstance(report, str):
        raise ValueError("A tsc report must be the text tsc prints.")
    rows = []
    for line in report.splitlines():
        match = _TSC_LINE.match(line.strip())
        if match:
            rows.append({"file": match["file"].strip().lstrip("./"), "line": int(match["l1"] or match["l2"]),
                         "rule": match["rule"], "message": match["message"].strip()[:300]})
    files = _relative([row["file"] for row in rows])
    for row in rows:
        row["file"] = files[row["file"]]
    return rows


def _axe(report: Any) -> list[dict[str, Any]]:
    pages = report if isinstance(report, list) else [report] if isinstance(report, dict) else None
    if pages is None or not all(isinstance(page, dict) and isinstance(page.get("violations", []), list) for page in pages):
        raise ValueError("An axe report must be axe-core results: an object or a list of objects with violations.")
    rows = []
    for page in pages:
        for violation in page.get("violations") or []:
            nodes = violation.get("nodes") or []
            target = (nodes[0].get("target") or [""])[0] if nodes and isinstance(nodes[0], dict) else ""
            rows.append({"rule": str(violation.get("id") or "")[:120], "impact": str(violation.get("impact") or "minor"),
                         "message": str(violation.get("help") or violation.get("description") or "")[:300],
                         "target": str(target)[:200], "count": len(nodes), "url": str(page.get("url") or "")[:300]})
    return rows


def _npm_audit(report: Any) -> list[dict[str, Any]]:
    if not isinstance(report, dict) or not isinstance(report.get("vulnerabilities", report.get("advisories")), dict):
        raise ValueError("An npm-audit report must be `npm audit --json` output.")
    rows = []
    if "vulnerabilities" in report:                            # npm 7 and later
        for name, item in sorted(report["vulnerabilities"].items()):
            via = [v for v in item.get("via") or []]
            title = next((v.get("title") for v in via if isinstance(v, dict) and v.get("title")), None) \
                or ("via " + ", ".join(str(v) for v in via if isinstance(v, str)))
            rows.append({"package": name, "severity": str(item.get("severity") or "info"), "title": str(title)[:200],
                         "range": str(item.get("range") or "")[:120], "fix_available": bool(item.get("fixAvailable"))})
    else:                                                      # npm 6 advisories
        for item in report["advisories"].values():
            rows.append({"package": str(item.get("module_name")), "severity": str(item.get("severity") or "info"),
                         "title": str(item.get("title") or "")[:200], "range": str(item.get("vulnerable_versions") or ""),
                         "fix_available": bool(item.get("patched_versions"))})
    return rows


def _behind(current: str, latest: str) -> str:
    now, last = _VERSION.search(current or ""), _VERSION.search(latest or "")
    if not now or not last:
        return "unknown"
    for index, level in enumerate(("major", "minor", "patch")):
        if int(last.group(index + 1)) > int(now.group(index + 1)):
            return level
    return "none"


def _npm_outdated(report: Any) -> list[dict[str, Any]]:
    if not isinstance(report, dict) or not all(isinstance(item, dict) for item in report.values()):
        raise ValueError("An npm-outdated report must be `npm outdated --json` output.")
    return [{"package": name, "current": str(item.get("current") or ""), "wanted": str(item.get("wanted") or ""),
             "latest": str(item.get("latest") or ""), "behind": _behind(str(item.get("current") or ""), str(item.get("latest") or ""))}
            for name, item in sorted(report.items())]


def _bundle(report: Any) -> list[dict[str, Any]]:
    """Webpack `stats.json` (also multi-compiler `children`), or `{assets: [{name, size}]}`; source maps left out."""
    if not isinstance(report, dict):
        raise ValueError("A bundle report must be webpack stats.json or {assets: [{name, size}]}.")
    stats = [report, *(child for child in report.get("children") or [] if isinstance(child, dict))]
    rows = []
    for item in stats:
        assets = item.get("assets", [])
        if not isinstance(assets, list):
            raise ValueError("A bundle report's assets must be a list of {name, size}.")
        for asset in assets:
            if isinstance(asset, dict) and isinstance(asset.get("name"), str) and isinstance(asset.get("size"), (int, float)) \
                    and not asset["name"].endswith(".map"):
                rows.append({"name": asset["name"][:200], "size": int(asset["size"])})
    if not rows and not any("assets" in item for item in stats):
        raise ValueError("A bundle report must list its assets.")
    return rows


def _coverage_rows(lines: dict[str, list[int]]) -> list[dict[str, Any]]:
    names = _relative(list(lines))
    merged: dict[str, list[int]] = {}
    for path, (total, covered) in lines.items():
        row = merged.setdefault(names[path], [0, 0])
        row[0] += total
        row[1] += min(covered, total) if total else covered
    return [{"file": file, "lines_total": total, "lines_covered": covered} for file, (total, covered) in merged.items()]


def _lcov(text: str) -> list[dict[str, Any]]:
    lines: dict[str, list[int]] = {}
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("SF:"):
            current = line[3:]
            lines.setdefault(current, [0, 0])
        elif current and line.startswith(("LF:", "LH:")):
            lines[current][0 if line.startswith("LF:") else 1] = int(line[3:] or 0)
        elif line == "end_of_record":
            current = None
    if not lines:
        raise ValueError("An lcov report must list source files (SF: lines).")
    return _coverage_rows(lines)


def _cobertura(text: str) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ElementTree
    if re.search(r"<!(DOCTYPE|ENTITY)", text[:4096], re.IGNORECASE):
        raise ValueError("A Cobertura report must not declare a DOCTYPE or entities.")
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError("A Cobertura report must be well-formed XML.") from exc
    if root.tag != "coverage":
        raise ValueError("A Cobertura report's root element must be <coverage>.")
    lines: dict[str, list[int]] = {}
    for item in root.iter("class"):
        file = item.get("filename")
        if not file:
            continue
        row = lines.setdefault(file, [0, 0])
        for line in item.iter("line"):
            row[0] += 1
            row[1] += 1 if int(line.get("hits") or 0) > 0 else 0
    return _coverage_rows(lines)


def _coverage(report: Any) -> list[dict[str, Any]]:
    """lcov text, Istanbul `coverage-summary.json`, or Cobertura XML -> {file, lines_total, lines_covered}."""
    if isinstance(report, dict):
        lines = {path: [int(item["lines"]["total"]), int(item["lines"]["covered"])] for path, item in report.items()
                 if path != "total" and isinstance(item, dict) and isinstance(item.get("lines"), dict)}
        if not lines:
            raise ValueError("An Istanbul summary must map files to {lines: {total, covered}}.")
        return _coverage_rows(lines)
    if not isinstance(report, str):
        raise ValueError("A coverage report must be lcov text, Istanbul coverage-summary.json, or Cobertura XML.")
    if report.lstrip().startswith("<"):
        return _cobertura(report)
    return _lcov(report)


_PARSERS = {"eslint": _eslint, "tsc": _tsc, "axe": _axe, "npm-audit": _npm_audit, "npm-outdated": _npm_outdated,
            "bundle": _bundle, "coverage": _coverage}


def parse_report(kind: str, report: Any) -> list[dict[str, Any]]:
    """Normalized rows of one tool report. Raises ValueError naming the kind when it does not parse."""
    if kind not in _PARSERS:
        raise ValueError(f"Unknown report kind {kind!r}; expected one of {', '.join(KINDS)}.")
    try:
        rows = _PARSERS[kind](report)
    except ValueError as exc:
        raise ValueError(f"{kind}: {exc}") from exc
    except (TypeError, AttributeError, KeyError) as exc:
        raise ValueError(f"{kind}: the report does not have the expected shape.") from exc
    return rows[:MAX_ROWS]


class ToolReportStore:
    """The newest report of each kind per project and commit."""

    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            from data_admin.paths import code_quality_store
            path = code_quality_store().with_name("frontend_tool_reports.sqlite")
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS tool_reports (
                project_id TEXT NOT NULL, commit_sha TEXT NOT NULL, kind TEXT NOT NULL, uploaded_at TEXT NOT NULL,
                uploaded_by TEXT NOT NULL, rows_json TEXT NOT NULL, PRIMARY KEY (project_id, commit_sha, kind))""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def put(self, project_id: str, commit_sha: str, kind: str, rows: list[dict[str, Any]], uploaded_by: str) -> None:
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO tool_reports VALUES (?,?,?,?,?,?)",
                       (project_id, commit_sha, kind, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        uploaded_by[:200], json.dumps(rows, separators=(",", ":"))))

    def get(self, project_id: str, commit_sha: str) -> dict[str, dict[str, Any]]:
        """{kind: {uploaded_at, rows}} for one commit; empty when nothing was uploaded."""
        with self._connect() as db:
            found = db.execute("SELECT kind, uploaded_at, rows_json FROM tool_reports WHERE project_id=? AND commit_sha=?",
                               (project_id, commit_sha)).fetchall()
        return {row["kind"]: {"uploaded_at": row["uploaded_at"], "rows": json.loads(row["rows_json"])}
                for row in sorted(found, key=lambda r: KINDS.index(r["kind"]) if r["kind"] in KINDS else 99)}


# ── bundle growth ────────────────────────────────────────────────────────────

_HASHED = re.compile(r"[.-](?P<hash>[A-Za-z0-9_]{6,24})(?=(\.[A-Za-z0-9]+)+$)")
MAX_GROWTH_ROWS = 50


def stable_asset_name(name: str) -> str:
    """An asset name without its content hash, so one chunk matches across builds: `main.3f2a1b9c.js` -> `main.js`,
    Vite `index-BkX9z2aQ.js` -> `index.js`. A segment counts as a hash when it holds a digit, or is 8+ hex letters."""
    def strip(match: re.Match) -> str:
        value = match["hash"]
        hashed = any(char.isdigit() for char in value) or (len(value) >= 8 and re.fullmatch(r"[0-9a-f]+", value))
        return "" if hashed else match.group(0)
    return _HASHED.sub(strip, name, count=1)


def _sizes(rows: list[dict[str, Any]]) -> dict[str, int]:
    sizes: dict[str, int] = {}
    for row in rows:
        name = stable_asset_name(row["name"])
        sizes[name] = sizes.get(name, 0) + int(row["size"])     # chunks that share a name after hashing add up
    return sizes


def bundle_growth(project_id: str, base_commit: str, head_commit: str, *, store: ToolReportStore | None = None) -> dict[str, Any]:
    """Bundle bytes of two commits, the change, and the assets added, removed and changed (largest change first).
    A commit without a bundle report reads `measured: false`, never a size of zero."""
    store = store or ToolReportStore()
    sides = {}
    for label, commit in (("base", base_commit), ("head", head_commit)):
        report = store.get(project_id, commit).get("bundle")
        sides[label] = (commit, _sizes(report["rows"]) if report else None)
    result: dict[str, Any] = {
        label: ({"commit": commit, "measured": True, "total": sum(sizes.values())} if sizes is not None
                else {"commit": commit, "measured": False}) for label, (commit, sizes) in sides.items()}
    base, head = sides["base"][1], sides["head"][1]
    if base is None or head is None:
        return result
    return {**result, **_growth(base, head)}


def growth_between(base_rows: list[dict[str, Any]], head_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Bundle growth between two bundle reports' rows."""
    base, head = _sizes(base_rows), _sizes(head_rows)
    return {"measured": True, "base_total": sum(base.values()), "head_total": sum(head.values()), **_growth(base, head)}


def _growth(base: dict[str, int], head: dict[str, int]) -> dict[str, Any]:
    change = sum(head.values()) - sum(base.values())
    changed = [{"name": name, "base": base[name], "head": head[name], "change": head[name] - base[name]}
               for name in base.keys() & head.keys() if head[name] != base[name]]
    changed.sort(key=lambda row: (-abs(row["change"]), row["name"]))
    return {"change": change,
            "change_percent": round(100 * change / sum(base.values()), 1) if sum(base.values()) else None,
            "added": sorted(({"name": n, "size": head[n]} for n in head.keys() - base.keys()), key=lambda r: (-r["size"], r["name"]))[:MAX_GROWTH_ROWS],
            "removed": sorted(({"name": n, "size": base[n]} for n in base.keys() - head.keys()), key=lambda r: (-r["size"], r["name"]))[:MAX_GROWTH_ROWS],
            "changed": changed[:MAX_GROWTH_ROWS]}
