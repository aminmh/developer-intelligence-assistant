"""How often each file changed, from the Git history stored with a Git-synced revision.

The Git source sync keeps up to 500 commits of history next to each revision
(@api/Python-Service/app/telemetry/git_source.py, ``infra.git_history.HISTORY_DEPTH``). ``git log --numstat``
over that bundle counts the commits that touched each file. Author names and emails are never read or kept.
"""

from __future__ import annotations

import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MAX_COMMITS = 500
TIMEOUT_SECONDS = 120


@dataclass
class FileChurn:
    commits: int
    last_changed: str          # ISO date of the latest commit that touched the file
    lines_changed: int


@dataclass
class Churn:
    files: dict[str, FileChurn]          # repository path → churn
    commits: int                          # commits read
    shallow: bool                         # history stopped at the depth limit
    since: str | None                     # date of the oldest commit read


def parse_log(output: str) -> tuple[dict[str, FileChurn], int, str | None]:
    """Parse ``git log --format=%x1e%ct --numstat`` output."""
    files: dict[str, FileChurn] = {}
    commits = 0
    oldest: int | None = None
    for record in output.split("\x1e"):
        lines = [line for line in record.strip("\n").splitlines() if line.strip()]
        if not lines or not lines[0].strip().isdigit():
            continue
        stamp = int(lines[0].strip())
        commits += 1
        oldest = stamp if oldest is None else min(oldest, stamp)
        day = datetime.fromtimestamp(stamp, tz=timezone.utc).date().isoformat()
        for line in lines[1:]:
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            added, deleted, path = parts
            if " => " in path:  # a rename: count the new name
                path = path.replace("{", "").replace("}", "").split(" => ")[-1]
            size = (int(added) if added.isdigit() else 0) + (int(deleted) if deleted.isdigit() else 0)
            current = files.get(path)
            if current is None:
                files[path] = FileChurn(commits=1, last_changed=day, lines_changed=size)
            else:
                current.commits += 1
                current.lines_changed += size
                current.last_changed = max(current.last_changed, day)
    since = datetime.fromtimestamp(oldest, tz=timezone.utc).date().isoformat() if oldest is not None else None
    return files, commits, since


def churn_from_history(data: bytes, commit_sha: str, timeout: int = TIMEOUT_SECONDS) -> Churn:
    """Churn from a stored history artifact; raises ValueError when it cannot be read."""
    from infra.git_history import HISTORY_REF, git_environment, run_git, unpack_history

    bundle, shallow = unpack_history(data, commit_sha)
    with tempfile.TemporaryDirectory(prefix="bootstrap-churn-") as temp:
        root = Path(temp)
        home, repo = root / "home", root / "repo.git"
        home.mkdir(mode=0o700)
        env = git_environment(home)
        bundle_path = root / "history.bundle"
        bundle_path.write_bytes(bundle)
        try:
            run_git(["init", "--quiet", "--bare", str(repo)], env, root, 60)
            if shallow:
                (repo / "shallow").write_text("".join(f"{commit}\n" for commit in shallow), encoding="ascii")
            run_git(["bundle", "unbundle", str(bundle_path)], env, repo, timeout)
            run_git(["update-ref", HISTORY_REF, commit_sha], env, repo, 60)
            output = run_git(["log", "--no-merges", f"-n{MAX_COMMITS}", "--format=%x1e%ct", "--numstat", "--no-renames",
                           HISTORY_REF], env, repo, timeout)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ValueError(f"The stored Git history could not be read ({type(exc).__name__}).") from exc
    files, commits, since = parse_log(output)
    return Churn(files=files, commits=commits, shallow=bool(shallow), since=since)


def map_paths(repository_paths: dict[str, FileChurn], revision_files: set[str]) -> dict[str, FileChurn]:
    """Repository paths → revision paths. A revision can be a subfolder of the repository (a monorepo or an
    application root below the archive root), so leading folders are dropped until the path is a revision file."""
    mapped: dict[str, FileChurn] = {}
    for path, churn in repository_paths.items():
        parts = path.split("/")
        for start in range(len(parts)):
            candidate = "/".join(parts[start:])
            if candidate in revision_files:
                mapped[candidate] = churn
                break
    return mapped
