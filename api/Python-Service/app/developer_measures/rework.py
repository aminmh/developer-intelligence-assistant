"""Whose lines a commit changed (.archcore/planning/developer-measures.spec.md clauses 8-10).

For each commit Git says which earlier commit last wrote the lines it removed or replaced. Changed white space, moved
lines, lines without a letter or digit, generated files, files that are not source code, merges and very large commits
are left out. The history is untrusted: Git runs without the repository's own drivers, with time and output limits.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
from typing import Any, Iterator

from infra.commit_history import open_history
from infra.source_archive import LANGUAGE_BY_SUFFIX, is_excluded_source_path
from planning.values import JIRA_KEY

REWORK_DAYS = 30
MAX_COMMITS, MAX_LINES, MAX_FILES, MAX_ORIGINS, MAX_RANGES = 500, 3_000, 100, 50, 400
MAX_OUTPUT, GIT_SECONDS, RUN_SECONDS = 32 * 1024 * 1024, 60, 1_200
_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_BLAME = re.compile(r"([0-9a-f]{40}|[0-9a-f]{64}) \d+ (\d+)(?: \d+)?")
_MEANT = re.compile(r"\w")
_FORMAT = "--format=%x1e%H%x1f%P%x1f%an%x1f%ae%x1f%aI%x1f%s%x1f%(trailers:key=Co-authored-by,valueonly,separator=%x1d)%x1f%b"


def _git(args: list[str], repo: Path, env: dict[str, str]) -> str:
    run = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=GIT_SECONDS, check=True)
    if len(run.stdout) > MAX_OUTPUT:
        raise ValueError("The change is too large to read.")
    return run.stdout.decode("utf-8", "replace")


def is_code(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in LANGUAGE_BY_SUFFIX and not is_excluded_source_path(path)


def _commits(repo: Path, env: dict[str, str], shallow: set[str], since: str) -> Iterator[dict[str, Any]]:
    output = _git(["log", "--no-color", "--no-merges", f"--max-count={MAX_COMMITS}", f"--since={since}", _FORMAT, "refs/heads/history", "--"], repo, env)
    for record in output.split("\x1e")[1:]:
        fields = record.split("\x1f", 7)
        if len(fields) != 8 or fields[0] in shallow:  # without its parent, Git would credit it with the whole tree
            continue
        sha, parents, name, email, at, subject, trailers, body = fields
        named = f"{subject}\n{body}".upper()
        yield {"sha": sha, "parent": parents.split()[0] if parents else None, "name": name[:200], "email": email.strip().lower()[:254],
               "at": datetime.fromisoformat(at).astimezone(timezone.utc).isoformat(timespec="seconds"), "subject": subject[:240],
               "keys": list(dict.fromkeys(JIRA_KEY.findall(named)))[:20], "co_authors": [value.strip() for value in trailers.split("\x1d") if value.strip()][:10]}


def _changes(repo: Path, env: dict[str, str], commit: dict[str, Any]) -> tuple[int, dict[str, list[int]], bool]:
    """Added lines that count, removed lines that count by old path, and whether the commit is too large to count."""
    base = [commit["parent"], commit["sha"]] if commit["parent"] else ["--root", commit["sha"]]
    output = _git(["diff-tree", "--no-commit-id", "-r", "-p", "-U0", "-M", "-w", "--ignore-blank-lines", "--no-color", "--no-ext-diff", "--no-textconv", *base, "--"], repo, env)
    added: list[str] = []
    removed: list[tuple[str, int, str]] = []
    files, path, new, line, left = 0, None, None, 0, [0, 0]
    for text in output.split("\n"):
        if left[0] and text.startswith("-"):
            if path and is_code(path):
                removed.append((path, line, text[1:].strip()))
            line, left[0] = line + 1, left[0] - 1
        elif left[1] and text.startswith("+"):
            if new and is_code(new):
                added.append(text[1:].strip())
            left[1] -= 1
        elif text.startswith("diff --git "):
            files, path, new, left = files + 1, None, None, [0, 0]
        elif text.startswith("--- "):
            path = text[6:].rstrip("\t") if text.startswith("--- a/") else None
        elif text.startswith("+++ "):
            new = text[6:].rstrip("\t") if text.startswith("+++ b/") else None
        elif match := _HUNK.match(text):
            line, left = int(match[1]), [int(match[2] if match[2] is not None else 1), int(match[4] if match[4] is not None else 1)]
    if files > MAX_FILES or len(added) + len(removed) > MAX_LINES:
        return 0, {}, True
    moved = Counter(added) & Counter(text for _path, _line, text in removed)
    rest, places = dict(moved), {}
    for old, number, text in removed:
        if rest.get(text):
            rest[text] -= 1
        elif _MEANT.search(text):
            places.setdefault(old, []).append(number)
    return sum(count for text, count in (Counter(added) - moved).items() if _MEANT.search(text)), places, False


def _origins(repo: Path, env: dict[str, str], parent: str, places: dict[str, list[int]]) -> dict[str, int]:
    """Which commits last wrote these lines, and how many of them."""
    found: Counter[str] = Counter()
    for path, numbers in places.items():
        wanted, ranges = set(numbers), []
        for number in sorted(wanted):
            if ranges and ranges[-1][1] == number - 1:
                ranges[-1][1] = number
            else:
                ranges.append([number, number])
        limits = [part for start, end in ranges for part in ("-L", f"{start},{end}")] if len(ranges) <= MAX_RANGES else []
        for text in _git(["blame", "--porcelain", "-w", "-M", *limits, parent, "--", path], repo, env).split("\n"):
            if (match := _BLAME.fullmatch(text)) and int(match[2]) in wanted:
                found[match[1]] += 1
    return dict(found.most_common(MAX_ORIGINS))


def read_facts(data: bytes, head_sha: str, *, since: str, wanted, seen: set[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(commits, facts)``: every commit since ``since``, and the facts of those that ``wanted(commit)`` accepts and that
    are not in ``seen``. Raises OSError, SubprocessError or ValueError when the history cannot be read."""
    deadline = datetime.now(timezone.utc) + timedelta(seconds=RUN_SECONDS)
    with open_history(data, head_sha) as (repo, env, shallow):
        commits, facts, edge = list(_commits(repo, env, set(shallow), since)), [], set(shallow)
        for commit in commits:
            if commit["sha"] in seen or not wanted(commit):
                continue
            if datetime.now(timezone.utc) > deadline:
                raise ValueError("Reading the history took too long.")
            try:
                added, places, bulk = _changes(repo, env, commit)
                origins = _origins(repo, env, commit["parent"], places) if commit["parent"] and places else {}
            except (subprocess.SubprocessError, ValueError):  # one commit that Git can't show doesn't stop the others
                added, bulk, origins = 0, True, {}
            facts.append({**commit, "added": added, "bulk": bulk, "origins": {sha: lines for sha, lines in origins.items() if sha not in edge}})
    return commits, facts


def rework(commits: list[dict[str, Any]]) -> dict[str, Any]:
    """One person's own lines that they changed again within 30 days, of all lines they added. ``commits``: their rows."""
    mine = {(row["repository"], row["sha"]): row for row in commits}
    again: Counter[tuple[str, str]] = Counter()
    for row in commits:
        for sha, lines in json.loads(row["origins_json"]).items():
            first = mine.get((row["repository"], sha))
            if first and timedelta(0) <= datetime.fromisoformat(row["at"]) - datetime.fromisoformat(first["at"]) <= timedelta(days=REWORK_DAYS):
                again[(row["repository"], sha)] += lines
    lines = {key: min(count, mine[key]["added"]) for key, count in again.items()}
    added, rewritten = sum(row["added"] for row in commits), sum(lines.values())
    return {"added": added, "rewritten": rewritten, "share": round(100 * rewritten / added) if added else None, "by_commit": {f"{repository}:{sha}": count for (repository, sha), count in lines.items()}}
