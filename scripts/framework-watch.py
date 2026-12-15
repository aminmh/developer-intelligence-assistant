#!/usr/bin/env python3
"""Release watch: check framework releases against the committed fixtures and report to a person.

Spec: .archcore/framework-version-up-to-date/framework-version-support.spec.md (rules 17-20, F4-F5).
Logic: api/Python-Service/app/tests/framework_watch.py (unit-tested on recorded responses).

Usage:
  framework-watch.py [--report-dir DIR] [--open-issues] [--recorded FILE] [--no-build]

1. Looks up the newest stable release of every package every framework knowledge.yml lists.
2. Builds a fixture at each newer release with scripts/framework-fixtures.py, outside the repository.
3. Compares it with the scenario's expected records and reads the upgrade notes, inside the API image
   (docker compose run python-api).
4. Writes framework-watch.md and framework-watch.json, and prints the GitHub issues it would open: one per
   framework and release. --open-issues opens them with `gh`; an issue with the same title is never
   opened twice.

It never changes a knowledge.yml, a range or an expected file, and checks that it did not.
--recorded FILE answers registry lookups from {url: response} instead of the network (a dry run);
a value {"error": "..."} stands for a failed lookup. Needs Python 3.9+ with PyYAML, and for building
Composer, PHP, Node, npm and Docker.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
API = REPO / "api"
APP = API / "Python-Service" / "app"
sys.path.insert(0, str(APP))

from tests import framework_watch as watch  # noqa: E402  (stdlib-only at import)


def _load_builder():
    spec = importlib.util.spec_from_file_location("framework_fixtures_builder", REPO / "scripts" / "framework-fixtures.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def network_fetch(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "framework-watch"})
    with urllib.request.urlopen(request, timeout=60) as response:   # noqa: S310 — fixed registry hosts
        return json.load(response)


def recorded_fetch(path: Path):
    responses = json.loads(path.read_text(encoding="utf-8"))

    def fetch(url: str):
        if url not in responses:
            raise LookupError(f"no recorded response for {url}")
        answer = responses[url]
        if isinstance(answer, dict) and set(answer) == {"error"}:
            raise OSError(answer["error"])
        return answer
    return fetch


def guarded_files() -> dict[str, str]:
    """Hashes of every knowledge.yml and expected file: the watch must leave them as they were (rule 20)."""
    paths = [*(APP / "agent" / "plugins").rglob("*knowledge.yml"), *watch.FIXTURES.glob("*/expected/*.json")]
    return {str(path.relative_to(REPO)): hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(paths)}


def build_candidates(builds: list[tuple[str, str]], work: Path) -> list[dict]:
    builder = _load_builder()
    candidates = []
    for framework, version in builds:
        name = f"{framework}-{version}"
        try:
            builder.build(framework, version, out=work / name)
            candidates.append({"framework": framework, "version": version, "fixture": f"/watch/{name}"})
        except Exception as exc:  # noqa: BLE001 — F5: a failed build is the release's result
            candidates.append({"framework": framework, "version": version, "error": str(exc)[-1500:]})
    return candidates


def analyze_in_image(work: Path) -> dict:
    command = ["docker", "compose", "run", "--rm", "--no-deps", "-v", f"{work}:/watch", "python-api",
               "python", "-m", "tests.framework_watch", "analyze", "/watch/manifest.json"]
    result = subprocess.run(command, cwd=API, capture_output=True, text=True)
    analysis = work / "analysis.json"
    if result.returncode != 0 or not analysis.is_file():
        reason = (result.stderr or result.stdout)[-800:]
        manifest = json.loads((work / "manifest.json").read_text())
        return {"results": [{"framework": c["framework"], "version": c["version"],
                             "build": {"status": "failed", "reason": c["error"]} if c.get("error") else {"status": "built"},
                             "comparison": {"status": "failed", "reason": f"analysis in the API image failed: {reason}"}}
                            for c in manifest["candidates"]]}
    return json.loads(analysis.read_text(encoding="utf-8"))


def existing_issue_titles() -> set[str]:
    result = subprocess.run(["gh", "issue", "list", "--state", "all", "--search", f"\"{watch.ISSUE_PREFIX}\" in:title",
                             "--json", "title", "--limit", "500"], cwd=REPO, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"gh issue list failed: {result.stderr.strip()[:300]}")
    return {row["title"] for row in json.loads(result.stdout or "[]")}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--report-dir", type=Path, help="where to write the report (default: a new temporary folder)")
    parser.add_argument("--open-issues", action="store_true", help="open the GitHub issues instead of printing them")
    parser.add_argument("--recorded", type=Path, help="answer registry lookups from this JSON file")
    parser.add_argument("--no-build", action="store_true", help="look up releases only")
    args = parser.parse_args(argv)

    before = guarded_files()
    today = datetime.date.today().isoformat()
    work = Path(tempfile.mkdtemp(prefix="framework-watch-"))
    report_dir = args.report_dir or work
    fetch = recorded_fetch(args.recorded) if args.recorded else network_fetch

    releases = watch.check_releases(fetch)
    builds = [] if args.no_build else watch.builds_needed(releases)
    analysis = {"results": []}
    if builds:
        candidates = build_candidates(builds, work)
        packages = {}
        for row in releases:
            packages.setdefault(row.framework, []).append(row.package)
        (work / "manifest.json").write_text(json.dumps({"candidates": candidates, "packages": packages}, indent=1))
        analysis = analyze_in_image(work)
    markdown, data = watch.write_report(releases, analysis, report_dir, today)
    text = markdown.read_text(encoding="utf-8")
    print(text)
    print(f"report: {markdown}\n        {data}")

    if analysis["results"]:
        titles = existing_issue_titles() if args.open_issues else set()
        commands = watch.issue_commands(releases, analysis, titles,
                                        lambda framework, version: watch.issue_body(text, framework, version))
        for command in commands:
            if args.open_issues:
                subprocess.run(command, cwd=REPO, check=True)
                print(f"opened: {command[4]}")
            else:
                print(f"would open (dry run): {command[4]}")

    changed = [path for path, digest in guarded_files().items() if before.get(path) != digest]
    if changed or set(before) != set(guarded_files()):
        print(f"error: the watch changed guarded files: {changed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
