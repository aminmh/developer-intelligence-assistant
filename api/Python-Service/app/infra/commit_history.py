"""Commit ranges, changed files and co-author trailers from a revision's history artifact
(@.archcore/project-handoff/project-handoff-and-re-entry.spec.md, clause 37, F3-F4;
@.archcore/project-handoff/agent-work-log-and-attribution.spec.md, clause 20).

The artifact is the 500-commit Git bundle a Git-synchronized revision stores. It is read the way the history
secret scan reads it: a bare repository built from the bundle, no system or global Git configuration, time and
output limits. Commit messages are untrusted text.
"""
from __future__ import annotations

from contextlib import contextmanager
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterator

from infra.git_history import HISTORY_REF, git_environment, load_history, run_git, unpack_history

MAX_COMMITS = 500
MAX_FILES_PER_COMMIT = 200
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
MAX_SUBJECT = 240
MAX_CO_AUTHORS, MAX_CO_AUTHOR = 10, 200
TIMEOUT_SECONDS = 60
_SHA = re.compile(r"[0-9a-f]{7,64}")
_RECORD, _FIELD, _LIST = "\x1e", "\x1f", "\x1d"
_FORMAT = (f"--format={_RECORD}%H{_FIELD}%an{_FIELD}%ae{_FIELD}%aI{_FIELD}%s{_FIELD}"
           f"%(trailers:key=Co-authored-by,valueonly,separator=%x1d){_FIELD}")


def _result(status: str, reason: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"status": status, "reason": reason, "commits": [], "files": [], **extra}


def clean_co_authors(values: list[str]) -> list[str]:
    """At most 10 trailers of at most 200 characters, trimmed (work-log clause 19)."""
    from telemetry.commit_meta import clean_co_authors as clean

    return clean(values)


def parse_log(output: str) -> list[dict[str, Any]]:
    commits = []
    for record in output.split(_RECORD)[1:]:
        head, _, rest = record.rpartition(_FIELD)
        fields = head.split(_FIELD)
        if len(fields) != 6 or not _SHA.fullmatch(fields[0]):
            continue
        sha, name, email, at, subject, trailers = fields
        files = [line.strip() for line in rest.splitlines() if line.strip()][:MAX_FILES_PER_COMMIT]
        commits.append({"sha": sha, "author_name": name[:200], "author_email": email.strip().lower()[:254], "at": at,
                        "subject": subject[:MAX_SUBJECT],
                        "co_authors": clean_co_authors([v for v in trailers.split(_LIST) if v.strip()]),
                        "files": files})
    return commits


def read_range(data: bytes | None, head_sha: str, base_sha: str | None, *, timeout: int = TIMEOUT_SECONDS) -> dict[str, Any]:
    """Commits after ``base_sha`` up to ``head_sha``, newest first; never raises.

    ``status``: ``complete``; ``partial`` with ``beyond_history`` when the base is older than the artifact reaches
    (every commit it holds is listed); ``unavailable`` with ``no_history`` or ``history_failed``.
    """
    if not data:
        return _result("unavailable", "no_history")
    if base_sha is not None and not _SHA.fullmatch(base_sha):
        return _result("unavailable", "history_failed")
    try:
        with open_history(data, head_sha, timeout=timeout) as (repo, env, _shallow):
            return _read(repo, env, base_sha, timeout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return _result("unavailable", "history_failed")


@contextmanager
def open_history(data: bytes, head_sha: str, *, timeout: int = TIMEOUT_SECONDS) -> Iterator[tuple[Path, dict[str, str], list[str]]]:
    """A temporary bare repository of the artifact: its path, the environment for Git and the commits whose parents are
    missing. Raises OSError, SubprocessError or ValueError."""
    bundle, shallow = unpack_history(data, head_sha)
    with tempfile.TemporaryDirectory(prefix="commit-history-") as temp:
        root = Path(temp)
        home, repo, bundle_path = root / "home", root / "repo.git", root / "history.bundle"
        home.mkdir(mode=0o700)
        env = git_environment(home)
        bundle_path.write_bytes(bundle)
        run_git(["init", "--quiet", "--bare", str(repo)], env, root, 30)
        if shallow:
            (repo / "shallow").write_text("".join(f"{commit}\n" for commit in shallow), encoding="ascii")
        run_git(["bundle", "unbundle", str(bundle_path)], env, repo, timeout)
        run_git(["update-ref", HISTORY_REF, head_sha], env, repo, 30)
        yield repo, env, shallow


def _read(repo: Path, env: dict[str, str], base_sha: str | None, timeout: int) -> dict[str, Any]:
    status, reason, revision_range = "complete", None, HISTORY_REF
    if base_sha:
        try:
            base = run_git(["rev-parse", "--verify", "--quiet", f"{base_sha}^{{commit}}"], env, repo, 30)
        except subprocess.CalledProcessError:
            base = ""
        if base:
            revision_range = f"{base}..{HISTORY_REF}"
        else:
            status, reason = "partial", "beyond_history"
    run = subprocess.run(["git", "-c", "core.quotePath=false", "log", "--no-color", "--no-renames", "--name-only",
                          f"--max-count={MAX_COMMITS}", _FORMAT, revision_range, "--"],
                         cwd=repo, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, check=True)
    output = run.stdout[:MAX_OUTPUT_BYTES].decode("utf-8", "replace")
    commits = parse_log(output)
    files = sorted({path for commit in commits for path in commit["files"]})
    return {"status": status, "reason": reason, "commits": commits, "files": files}


def load_for_revision(project_id: str, revision: dict[str, Any]) -> bytes | None:
    """The stored history artifact of a Git revision, or None (uploads and working trees have none)."""
    try:
        return load_history(project_id, revision)
    except Exception:  # noqa: BLE001 — unreadable storage reads as "no history"; the brief says so
        return None
