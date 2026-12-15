"""Release watch: new framework releases against the committed fixtures, reported to a person.

Spec: @.archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 17-20, F4-F5).
Entry point: ``scripts/framework-watch.py`` (``just framework-watch``), which runs on a developer machine
or in CI. This module holds the logic so the unit suite can test it on recorded registry responses.

1. ``check_releases``: every package every framework ``knowledge.yml`` lists, its newest stable release on
   Packagist (names with ``/`` and no ``@``) or npm (the rest), and whether it is newer than the
   framework's newest committed fixture. A failed or rate-limited lookup is ``not_checked``, never current.
2. ``scripts/framework-watch.py`` builds a fixture at each newer release (``scripts/framework-fixtures.py``,
   outside the repository); a build that fails is that release's result.
3. ``analyze`` (inside the API image): the built fixture's records against ``expected/`` per capability,
   and the upgrade-guide sections between the newest fixture and the release that mention a value of the
   plugin's lists, cited through the knowledge service.
4. ``write_report`` and ``issue_commands``: a Markdown and JSON report, and one GitHub issue per framework
   and release (its packages release together), opened only when asked.

The watch never changes a ``knowledge.yml``, a range or an expected file; a person does, in a commit.
Python 3.9 and the standard library at import time: the host runs it too.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

APP = Path(__file__).resolve().parents[1]
PLUGINS = APP / "agent" / "plugins" / "frameworks"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "frameworks"
STABLE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
ISSUE_PREFIX = "framework-watch:"
MAX_SECTIONS = 8
# Lists that say where to read, not what the plugin relies on: their values are not searched for.
NOT_SEARCHED = frozenset({"upgrade_note_packages", "doc_sources"})

FetchJson = Callable[[str], Any]


# -- 1. releases (rule 17, F4) ---------------------------------------------------------------------

@dataclass
class Release:
    framework: str
    package: str
    registry: str                      # "packagist" | "npm"
    status: str                        # "current" | "newer" | "not_checked"
    newest: Optional[str] = None
    fixture_version: Optional[str] = None
    supported: Optional[str] = None
    in_range: Optional[bool] = None
    reason: Optional[str] = None


def registry_of(package: str) -> str:
    return "packagist" if "/" in package and not package.startswith("@") else "npm"


def _version(text: str) -> Optional[tuple]:
    match = STABLE.match(text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def _text(version: tuple) -> str:
    return ".".join(str(part) for part in version)


def watched_packages(plugins: Path = PLUGINS) -> list[dict[str, Any]]:
    """``{framework, package, supported}`` for every package of every framework ``knowledge.yml``."""
    import yaml

    rows = []
    for path in sorted(plugins.glob("*/*knowledge.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        framework = data.get("framework")
        if not framework:
            continue                   # language files: their packages are not registry packages
        for package in data.get("packages") or []:
            rows.append({"framework": framework, "package": package["name"], "supported": package.get("supported")})
    return rows


def newest_fixture(framework: str, fixtures: Path = FIXTURES) -> Optional[str]:
    versions = []
    for info in (fixtures / framework).glob("*/fixture.json"):
        version = _version(json.loads(info.read_text(encoding="utf-8")).get("version", ""))
        if version:
            versions.append(version)
    return _text(max(versions)) if versions else None


def newest_stable(registry: str, package: str, fetch_json: FetchJson) -> str:
    """The newest stable release; raises with the reason when the registry cannot say."""
    if registry == "packagist":
        data = fetch_json(f"https://repo.packagist.org/p2/{package}.json")
        names = [row.get("version", "") for row in (data.get("packages") or {}).get(package) or []]
    else:
        data = fetch_json(f"https://registry.npmjs.org/{package.replace('/', '%2F')}")
        names = list((data.get("versions") or {}).keys())
    versions = [version for version in map(_version, names) if version]
    if not versions:
        raise LookupError(f"{registry} lists no stable release of {package}")
    return _text(max(versions))


def _versions_module():
    """``agent/core/versions.py`` by path: it imports nothing from the app, so the host can load it alone."""
    import importlib.util
    import sys

    name = "framework_watch_versions"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, APP / "agent" / "core" / "versions.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def _contains(supported: Optional[str], version: str) -> Optional[bool]:
    """Whether the verified range allows ``version``; None without a range (``supported: null``) or when unparsable."""
    if not supported:
        return None
    try:
        return _versions_module().VersionRange.parse(str(supported)).contains(version)
    except ValueError:
        return None


def check_releases(fetch_json: FetchJson, plugins: Path = PLUGINS, fixtures: Path = FIXTURES) -> list[Release]:
    """Rule 17: one row per listed package; F4: a failed lookup is ``not_checked`` with the reason."""
    rows = []
    for item in watched_packages(plugins):
        framework, package = item["framework"], item["package"]
        registry = registry_of(package)
        fixture = newest_fixture(framework, fixtures)
        row = Release(framework=framework, package=package, registry=registry, status="not_checked",
                      fixture_version=fixture, supported=item["supported"])
        try:
            row.newest = newest_stable(registry, package, fetch_json)
        except Exception as exc:  # noqa: BLE001 — HTTP errors, rate limits, bad JSON: all "not checked"
            row.reason = f"{registry} lookup failed: {type(exc).__name__}: {str(exc)[:200]}"
            rows.append(row)
            continue
        row.in_range = _contains(row.supported, row.newest)
        newer = fixture is None or _version(row.newest) > _version(fixture)
        row.status = "newer" if newer else "current"
        rows.append(row)
    return rows


def builds_needed(releases: list[Release], fixtures: Path = FIXTURES) -> list[tuple[str, str]]:
    """``(framework, version)`` to build: the newest release a framework's packages name, once each.

    A framework without a scenario has no fixture to build (React today); its rows still show in the report.
    """
    wanted: dict[str, tuple] = {}
    for row in releases:
        if row.status == "newer" and row.newest and (fixtures / row.framework / "scenario").is_dir():
            version = _version(row.newest)
            if row.framework not in wanted or version > wanted[row.framework]:
                wanted[row.framework] = version
    return [(framework, _text(version)) for framework, version in sorted(wanted.items())]


# -- 3. analysis, inside the API image (rules 18-19) ----------------------------------------------

def mentionable(value: Any) -> bool:
    """List values that read as names: a class, file, key or identifier, not an English word.

    Plain lowercase words (``update``, ``response``, ``attributes``) match ordinary prose in upgrade guides,
    so a value counts only with punctuation (``\\ / $ . _ @ -``) or an inner capital (``isGranted``).
    """
    return isinstance(value, str) and len(value) >= 4 and bool(re.search(r"[\\/$._@-]|.[A-Z]", value))


def list_values(framework: str) -> list[str]:
    from agent.core.knowledge_data import load_plugin_knowledge

    plugin_dir = PLUGINS / ("frontend" if framework in ("vue", "react", "angular") else framework)
    name = f"{framework}.knowledge.yml" if framework in ("vue", "react", "angular") else "knowledge.yml"
    knowledge = load_plugin_knowledge(plugin_dir, name)
    skipped = NOT_SEARCHED | set(knowledge.package_names)
    values = {value for list_name in knowledge.lists if list_name not in NOT_SEARCHED
              for value in knowledge.values(list_name) if mentionable(value) and value not in skipped}
    return sorted(values)


def mentions(text: str, values: list[str]) -> list[str]:
    """Values a text names: whole names, and the last two segments of a class name (``Annotation\\Route``)."""
    found = []
    for value in values:
        needles = {value}
        if "\\" in value.strip("\\"):
            needles.add("\\".join(value.strip("\\").split("\\")[-2:]))
        if any(re.search(rf"(?<![\w\\]){re.escape(needle)}(?![\w])", text) for needle in needles):
            found.append(value)
    return found


def _zip(folder: Path) -> bytes:
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            archive.write(path, path.relative_to(folder).as_posix())
    return buffer.getvalue()


def note_packages(framework: str, fallback: list[str]) -> list[str]:
    """The plugin's ``upgrade_note_packages`` list, else its own packages."""
    from agent.core.knowledge_data import load_plugin_knowledge

    frontend = framework in ("vue", "react", "angular")
    knowledge = load_plugin_knowledge(PLUGINS / ("frontend" if frontend else framework),
                                      f"{framework}.knowledge.yml" if frontend else "knowledge.yml")
    return list(knowledge.values("upgrade_note_packages")) if "upgrade_note_packages" in knowledge.lists else fallback


_BLOB = re.compile(r"^https://github\.com/([^/]+/[^/]+)/blob/([^/]+)/(.+)$")


def _default_fetch_text(url: str) -> Optional[str]:
    from knowledge.http import Fetcher

    body = Fetcher().get(url, accept="text/plain")
    return None if body is None else body.decode("utf-8", errors="replace")


def full_text(excerpt: dict[str, Any], fetch_text: Callable[[str], Optional[str]], documents: dict[str, Any]) -> str:
    """An excerpt's whole section: the knowledge service caps excerpts for a model's context, so a mention
    late in a long changelog section is cut off. The cited document is fetched once and split the same way."""
    text = excerpt.get("text") or ""
    match = _BLOB.match(excerpt.get("path_or_url") or "")
    if not excerpt.get("truncated") or not match:
        return text
    repository, ref, path = match.groups()
    raw = f"https://raw.githubusercontent.com/{repository}/{ref}/{path}"
    if raw not in documents:
        try:
            documents[raw] = fetch_text(raw)
        except Exception:  # noqa: BLE001 — the capped excerpt still counts
            documents[raw] = None
    if not documents[raw]:
        return text
    from knowledge.providers.vendor import sections

    for section in sections(path, documents[raw]):
        if section.line == excerpt.get("line"):
            return f"{section.heading}\n\n{section.text}"
    return text


def upgrade_sections(framework: str, packages: list[str], fixture: Path, target: str,
                     lookup: Optional[Callable[..., dict]] = None,
                     fetch_text: Optional[Callable[[str], Optional[str]]] = None) -> dict[str, Any]:
    """Rule 19: upgrade notes of ``packages`` from the fixture's versions to ``target`` that mention a list value."""
    if lookup is None:
        from knowledge.service import lookup as knowledge_lookup

        def lookup(archive, library, target_version):
            return knowledge_lookup(archive, library, target_version=target_version, remote_allowed=True)
    fetch_text = fetch_text or _default_fetch_text
    values = list_values(framework)
    archive = _zip(fixture)
    sections, reasons, read, documents = [], [], 0, {}
    for package in packages:
        try:
            found = lookup(archive, package, target)
        except Exception as exc:  # noqa: BLE001 — the rest of the report stands; the gap is stated
            reasons.append(f"{package}: knowledge lookup failed: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        reasons += [f"{package}: {reason}" for reason in found.get("reasons") or []]
        for excerpt in found.get("excerpts") or []:
            read += 1
            named = mentions(full_text(excerpt, fetch_text, documents), values)
            if named:
                url, line = excerpt.get("path_or_url") or "", excerpt.get("line")
                sections.append({"package": package, "section": excerpt.get("section") or "", "mentions": named,
                                 "citation": f"{url}#L{line}" if line and url.startswith("http") else url,
                                 "version_or_ref": excerpt.get("version_or_ref") or ""})
    return {"sections": sections[:MAX_SECTIONS], "omitted": max(0, len(sections) - MAX_SECTIONS),
            "excerpts_read": read, "reasons": reasons}


def analyze(manifest: dict[str, Any], lookup: Optional[Callable[..., dict]] = None,
            fetch_text: Optional[Callable[[str], Optional[str]]] = None) -> dict[str, Any]:
    """Per built candidate: record differences per capability (rule 18) and upgrade sections (rule 19).

    ``manifest``: ``{"candidates": [{"framework", "version", "fixture": dir} or {..., "error": text}],
    "packages": {framework: [package, ...]}}``.
    """
    from tests import framework_fixtures as fx

    results = []
    for candidate in manifest.get("candidates") or []:
        framework, version = candidate["framework"], candidate["version"]
        row: dict[str, Any] = {"framework": framework, "version": version}
        if candidate.get("error"):     # F5: a build that failed is the release's result
            row["build"] = {"status": "failed", "reason": candidate["error"]}
            results.append(row)
            continue
        row["build"] = {"status": "built"}
        try:
            differences = fx.differences(framework, Path(candidate["fixture"]))
            row["comparison"] = {"status": "differs" if differences else "matches",
                                 "capabilities": {cap: {"missing": len(d["missing"]), "added": len(d["added"]),
                                                        "missing_sample": d["missing"][:3], "added_sample": d["added"][:3]}
                                                  for cap, d in differences.items()}}
        except Exception as exc:  # noqa: BLE001 — a failing comparison is reported, never fatal
            row["comparison"] = {"status": "failed", "reason": f"{type(exc).__name__}: {str(exc)[:300]}"}
        lines = fx.lines(framework)
        if lines:
            fallback = (manifest.get("packages") or {}).get(framework) or [fx.fixture_info(lines[-1])["package"]]
            row["upgrade"] = upgrade_sections(framework, note_packages(framework, fallback), lines[-1], version,
                                              lookup, fetch_text)
        results.append(row)
    return {"results": results}


# -- 4. report and issues (rule 20) ------------------------------------------------------------------

def issue_title(framework: str, version: str) -> str:
    return f"{ISSUE_PREFIX} {framework} {version}"


def _status_line(result: dict[str, Any]) -> str:
    if result.get("build", {}).get("status") == "failed":
        return f"the fixture could not be built: {result['build']['reason'][:300]}"
    comparison = result.get("comparison") or {}
    if comparison.get("status") == "matches":
        return "the scenario gives the expected records"
    if comparison.get("status") == "differs":
        return "the scenario's records differ in " + ", ".join(sorted(comparison["capabilities"]))
    return f"the comparison failed: {comparison.get('reason', 'unknown')}"


def report_markdown(releases: list[Release], analysis: dict[str, Any], date: str) -> str:
    results = {(r["framework"], r["version"]): r for r in analysis.get("results") or []}
    out = [f"# Framework release watch, {date}", "",
           "Nothing here changes a range or a knowledge file; a person decides, in a reviewed commit.", "",
           "| Framework | Package | Newest release | Newest fixture | Verified range | Status |",
           "|---|---|---|---|---|---|"]
    for row in releases:
        status = row.status if row.status != "not_checked" else f"not checked: {row.reason}"
        if row.status == "newer" and row.fixture_version is None:
            status += " (no fixture scenario, not built)"
        if row.status == "newer" and row.in_range is not None:
            status += " (inside the range)" if row.in_range else " (outside the range)"
        out.append(f"| {row.framework} | {row.package} | {row.newest or '?'} | {row.fixture_version or 'none'} | "
                   f"{row.supported or 'none'} | {status} |")
    for (framework, version), result in sorted(results.items()):
        out += ["", f"## {framework} {version}", "", f"Result: {_status_line(result)}."]
        for capability, diff in sorted(((result.get("comparison") or {}).get("capabilities") or {}).items()):
            out.append(f"- `{capability}`: {diff['missing']} expected records missing, {diff['added']} added")
            for sample in diff["missing_sample"]:
                out.append(f"  - missing: `{sample[:200]}`")
            for sample in diff["added_sample"]:
                out.append(f"  - added: `{sample[:200]}`")
        upgrade = result.get("upgrade") or {}
        if upgrade.get("sections"):
            out += ["", "Upgrade notes that mention the plugin's knowledge:"]
            for section in upgrade["sections"]:
                out.append(f"- {section.get('package', '')} {section['section'] or '(untitled)'}: "
                           f"{', '.join(f'`{m}`' for m in section['mentions'])} ({section['citation']})")
            if upgrade.get("omitted"):
                out.append(f"- and {upgrade['omitted']} more")
        elif upgrade:
            out.append(f"\nNo upgrade note mentions the plugin's knowledge ({upgrade.get('excerpts_read', 0)} sections read).")
        for reason in upgrade.get("reasons") or []:
            out.append(f"- note: {reason}")
    return "\n".join(out) + "\n"


def write_report(releases: list[Release], analysis: dict[str, Any], folder: Path, date: str) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    markdown, data = folder / "framework-watch.md", folder / "framework-watch.json"
    markdown.write_text(report_markdown(releases, analysis, date), encoding="utf-8")
    data.write_text(json.dumps({"date": date, "releases": [asdict(row) for row in releases], **analysis},
                               indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return markdown, data


def issue_commands(releases: list[Release], analysis: dict[str, Any], existing_titles: set[str],
                   report_body: Callable[[str, str], str]) -> list[list[str]]:
    """``gh issue create`` commands: one per framework and release, none when that issue already exists."""
    commands = []
    for result in analysis.get("results") or []:
        title = issue_title(result["framework"], result["version"])
        if title in existing_titles:
            continue
        packages = sorted({row.package for row in releases if row.framework == result["framework"]})
        body = report_body(result["framework"], result["version"]) + f"\nPackages: {', '.join(packages)}\n"
        commands.append(["gh", "issue", "create", "--title", title, "--body", body])
    return commands


def issue_body(markdown: str, framework: str, version: str) -> str:
    """The report's section for one release, plus what a person does next."""
    match = re.search(rf"^## {re.escape(framework)} {re.escape(version)}\n(.*?)(?=^## |\Z)", markdown, re.S | re.M)
    section = match.group(1).strip() if match else "(see the watch report)"
    return (f"The release watch found {framework} {version}.\n\n{section}\n\n"
            "To verify it: `just framework-fixtures <framework> <version>`, review the fixture test, then widen the "
            "range in the plugin's knowledge.yml in the same commit. Close this issue with that commit.\n")


if __name__ == "__main__":
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "analyze":
        manifest_path = Path(sys.argv[2])
        result = analyze(json.loads(manifest_path.read_text(encoding="utf-8")))
        (manifest_path.parent / "analysis.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
        print(f"analysis of {len(result['results'])} candidates written")
    else:
        print("usage: python -m tests.framework_watch analyze <manifest.json>")
        sys.exit(2)
