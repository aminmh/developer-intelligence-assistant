#!/usr/bin/env python3
"""Print the HEAD commit's author, date, subject and branch as base64 JSON (the X-Commit-Meta header).

Usage: commit-meta.py REPOSITORY_ROOT
Prints nothing (and exits 0) when Git cannot say; the metadata is descriptive and never required.
The API validates every field again (api/Python-Service/app/telemetry/commit_meta.py).
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys

FIELDS = ("author", "author_email", "committer", "committed_at", "subject")


def git(root: str, *args: str) -> str:
    return subprocess.run(["git", "-C", root, *args], check=True, capture_output=True, text=True,
                          timeout=10).stdout.strip()


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: commit-meta.py REPOSITORY_ROOT", file=sys.stderr)
        return 2
    root = sys.argv[1]
    try:
        parts = git(root, "log", "-1", "--format=%an%x1f%ae%x1f%cn%x1f%cI%x1f%s").split("\x1f")
    except (OSError, subprocess.SubprocessError):
        return 0
    if len(parts) != len(FIELDS):
        return 0
    meta = {key: value[:200] for key, value in zip(FIELDS, parts) if value}
    try:
        branch = git(root, "symbolic-ref", "--short", "-q", "HEAD")
    except (OSError, subprocess.SubprocessError):
        branch = ""
    if branch:
        meta["branch"] = branch[:200]
    print(base64.b64encode(json.dumps(meta).encode()).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
