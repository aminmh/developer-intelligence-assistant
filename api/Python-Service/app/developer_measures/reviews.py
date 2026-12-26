"""Comments on merged merge requests, counted only (.archcore/planning/developer-measures.spec.md clauses 14-15).

Comments by the author, by bots and by GitLab itself don't count. The text of a comment is never stored.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
import re
from typing import Any, Callable

from planning import gitlab
from developer_measures.store import MeasuresStore

MAX_PER_ROUND = 200
_BOT = re.compile(r"(^|[-_.])bot($|[-_.\d])|\[bot\]|^(project|group)_\d+_bot", re.I)


def count(discussions: list[dict[str, Any]], author: str) -> tuple[Counter[str], int]:
    """Comments by GitLab user name, without the author's own, and the threads that hold one of them."""
    given: Counter[str] = Counter()
    threads = 0
    for discussion in discussions:
        names = [str((note.get("author") or {}).get("username") or "").lower() for note in discussion.get("notes") or [] if isinstance(note, dict) and not note.get("system")]
        others = [name for name in names if name and name != author.lower() and not _BOT.search(name)]
        given.update(others)
        threads += bool(others)
    return given, threads


def read(store: MeasuresStore, repository: dict[str, Any], client: gitlab.GitLabClient, *, since: str, floor: str, person_for: Callable[[str, str, int | None], str | None]) -> str | None:
    """Store the counts of merge requests that were merged since the last round; returns the new cursor. Each is counted
    once, when DIA first sees it merged. ``floor``: older merges don't count. ``person_for(user name, full name, number)`` answers a person or None."""
    project, cursor, done = repository["project_id"], None, 0
    known = {row["iid"] for row in store.rows("measure_merges", project) if row["repository_id"] == repository["repository_id"]}
    for merge in client.merged_since(datetime.fromisoformat(since) - gitlab.OVERLAP):
        cursor = gitlab.utc(merge.get("updated_at")) or cursor
        found = gitlab.describe(merge, [])
        if found["iid"] in known or not gitlab.usable(merge, floor):
            continue
        if not store.settings(project)["enabled"]:  # switched off while this ran
            break
        given, threads = count(client.discussions(found["iid"]), found["author_username"])
        people = Counter()
        for name, comments in given.items():
            if person := person_for(name, "", None):
                people[person] += comments
        author = person_for(found["author_username"], found["author"], found["iid"])
        if author or people:
            with store.connect() as db:
                db.execute("INSERT OR IGNORE INTO measure_merges VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (project, repository["repository_id"], found["iid"], author, found["title"], found["url"], found["merged_at"],
                           client.changed_lines(found["iid"]) if author else 0, sum(given.values()), threads, json.dumps(dict(people))))
        done += 1
        if done >= MAX_PER_ROUND:  # the next round goes on from here
            break
    return cursor
