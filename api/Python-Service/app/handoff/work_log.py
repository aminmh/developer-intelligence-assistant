"""The agent work log (@.archcore/project-handoff/agent-work-log-and-attribution.spec.md, clauses 2-12, 15, F1, F3).

An entry is a claim an agent (or a person) makes about finished work: never a transcript. Every text field is scanned
with the bundled Betterleaks scanner before it is stored, and the scan fails closed.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from handoff.store import HandoffStore, now_iso, parse_time
from modules.registry import ModuleOff, require_on

EXPIRY_DAYS = 90
TEXT_LIMITS = {"goal": 300, "done": 2000, "branch": 200, "client_name": 100, "client_version": 100}
LIST_FIELDS = ("decisions", "dropped", "open")
LIST_ITEMS, LIST_ITEM_CHARS = 10, 300
MAX_VERIFICATIONS, MAX_COMMITS = 20, 50
SCAN_TIMEOUT = 30
FOUND_EXIT = 3
SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")
logger = logging.getLogger(__name__)

# (field, text) -> True when a secret was found; raises ScanUnavailable when it cannot tell.
Scanner = Callable[[str, str], bool]
# (project_id, verification_ids) -> the ids that are verifications of that project.
VerificationLookup = Callable[[str, list[str]], set[str]]


class WorkLogError(ValueError):
    """The entry was refused; the message names the field and never the matched text."""

    def __init__(self, message: str, field: str | None = None, reason: str | None = None):
        super().__init__(message)
        self.field, self.reason = field, reason


class WorkLogForbidden(PermissionError):
    pass


class ScanUnavailable(RuntimeError):
    pass


def betterleaks_scan(field: str, text: str) -> bool:
    """Scan one field's text through ``betterleaks stdin`` with no inherited configuration (F1: fail closed)."""
    from infra.git_history import git_environment
    from infra.secret_scanner import scanner

    binary = scanner()
    if not binary:
        raise ScanUnavailable("The secret scanner is not installed.")
    with tempfile.TemporaryDirectory(prefix="worklog-scan-") as temp:
        home = Path(temp) / "home"
        home.mkdir(mode=0o700)
        try:
            run = subprocess.run([binary, "stdin", "--no-banner", "--redact", "--exit-code", str(FOUND_EXIT),
                                  "--ignore-gitleaks-allow", "--report-path", str(Path(temp) / "report.json"),
                                  "-l", "error"], input=text.encode("utf-8"), cwd=temp, env=git_environment(home),
                                 capture_output=True, timeout=SCAN_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise ScanUnavailable(type(exc).__name__) from exc
    if run.returncode == 0:
        return False
    if run.returncode == FOUND_EXIT:
        return True
    raise ScanUnavailable(f"exit {run.returncode}")


def regression_verifications(project_id: str, ids: list[str]) -> set[str]:
    require_on("regression")
    from regression.store import RegressionStore

    store, found = RegressionStore(), set()
    for verification_id in ids:
        try:
            store.get_verification(project_id, verification_id)
            found.add(verification_id)
        except Exception:  # noqa: BLE001 — not this project's verification: dropped (clause 5)
            continue
    return found


def _known(verifications: VerificationLookup, project_id: str, ids: list[str]) -> tuple[set[str], str | None]:
    """This project's verifications among ``ids`` (clause 5), or why they cannot be looked up here."""
    try:
        return (verifications(project_id, ids) if ids else set()), None
    except ModuleOff as exc:
        return set(), str(exc)


def _text(entry: dict[str, Any], field: str, required: bool = False) -> str | None:
    value = entry.get(field)
    if value is None or value == "":
        if required:
            raise WorkLogError(f"{field} is required.", field, "required")
        return None
    if not isinstance(value, str):
        raise WorkLogError(f"{field} must be text.", field, "invalid")
    value = value.strip()
    if len(value) > TEXT_LIMITS[field]:
        raise WorkLogError(f"{field} is longer than {TEXT_LIMITS[field]} characters.", field, "too_long")
    return value or None


def _list(entry: dict[str, Any], field: str) -> list[str]:
    value = entry.get(field) or []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise WorkLogError(f"{field} must be a list of text.", field, "invalid")
    if len(value) > LIST_ITEMS:
        raise WorkLogError(f"{field} has more than {LIST_ITEMS} items.", field, "too_many")
    if any(len(item) > LIST_ITEM_CHARS for item in value):
        raise WorkLogError(f"An item of {field} is longer than {LIST_ITEM_CHARS} characters.", field, "too_long")
    return [item.strip() for item in value if item.strip()]


def clean_entry(entry: Any, *, require_goal: bool = True) -> dict[str, Any]:
    """Clauses 2 and 6: limits are checked field by field, and the refusal names the field."""
    if not isinstance(entry, dict):
        raise WorkLogError("The entry must be an object.")
    cleaned: dict[str, Any] = {field: _text(entry, field, required=require_goal and field in ("goal", "done"))
                               for field in TEXT_LIMITS}
    for field in LIST_FIELDS:
        cleaned[field] = _list(entry, field)
    verifications = entry.get("verification_ids") or []
    if not isinstance(verifications, list) or not all(isinstance(item, str) and 0 < len(item) <= 100 for item in verifications):
        raise WorkLogError("verification_ids must be a list of ids.", "verification_ids", "invalid")
    if len(verifications) > MAX_VERIFICATIONS:
        raise WorkLogError(f"verification_ids has more than {MAX_VERIFICATIONS} items.", "verification_ids", "too_many")
    commits = entry.get("commits") or []
    if not isinstance(commits, list) or len(commits) > MAX_COMMITS:
        raise WorkLogError(f"commits must be a list of at most {MAX_COMMITS} SHAs.", "commits", "too_many")
    if not all(isinstance(sha, str) and SHA.match(sha) for sha in commits):
        raise WorkLogError("commits must be 7 to 64 hexadecimal characters.", "commits", "invalid")
    cleaned["verification_ids"] = list(dict.fromkeys(verifications))
    cleaned["commits"] = list(dict.fromkeys(sha.lower() for sha in commits))
    return cleaned


def scan(cleaned: dict[str, Any], scanner: Scanner) -> None:
    """Clauses 3-4 and F1: every text field is scanned; a match names the field only; no scanner, no entry."""
    fields = [(field, cleaned[field]) for field in TEXT_LIMITS if cleaned.get(field)]
    fields += [(field, "\n".join(cleaned[field])) for field in LIST_FIELDS if cleaned[field]]
    for field, text in fields:
        try:
            found = scanner(field, text)
        except ScanUnavailable as exc:
            logger.warning("handoff_work_log_scan_unavailable field=%s reason=%s", field, str(exc)[:80])
            raise WorkLogError("The secret scanner could not run, so nothing was saved.", field,
                               "secret_scan_unavailable") from None
        if found:
            logger.warning("handoff_work_log_secret_refused field=%s", field)
            raise WorkLogError(f"{field} looks like it contains a secret; nothing was saved.", field, "secret_found")


def _row(row: Any) -> dict[str, Any]:
    entry = dict(row)
    for field in (*LIST_FIELDS, "verification_ids", "commit_shas"):
        entry[field] = json.loads(entry.pop(f"{field}_json") or "[]")
    entry["commits"] = entry.pop("commit_shas")
    entry["deleted"] = bool(entry["deleted_at"])
    return entry


def record(store: HandoffStore, project_id: str, author: str, entry: Any, *, scanner: Scanner = betterleaks_scan,
           verifications: VerificationLookup = regression_verifications) -> dict[str, Any]:
    """Store an entry for 90 days (clause 8), keeping only this project's verifications (clause 5)."""
    cleaned = clean_entry(entry)
    scan(cleaned, scanner)
    kept, off = _known(verifications, project_id, cleaned["verification_ids"])
    dropped = [vid for vid in cleaned["verification_ids"] if vid not in kept]
    at = now_iso()
    entry_id = "wl_" + uuid4().hex
    with store.connect() as db:
        db.execute("""INSERT INTO handoff_work_log(entry_id, project_id, author_sub, client_name, client_version, branch,
                      goal, done, decisions_json, dropped_json, open_json, verification_ids_json, commit_shas_json,
                      created_at, expires_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (entry_id, project_id, author, cleaned["client_name"], cleaned["client_version"], cleaned["branch"],
                    cleaned["goal"], cleaned["done"], json.dumps(cleaned["decisions"]), json.dumps(cleaned["dropped"]),
                    json.dumps(cleaned["open"]), json.dumps([v for v in cleaned["verification_ids"] if v in kept]),
                    json.dumps(cleaned["commits"]),
                    at, (parse_time(at) + timedelta(days=EXPIRY_DAYS)).isoformat()))
    return {**get(store, project_id, entry_id), "dropped_verification_ids": dropped,
            **({"dropped_reason": off} if off else {})}


def _cited(db: Any, project_id: str) -> set[str]:
    """Entry ids a published note cites (clause 9)."""
    cited = set()
    for (refs,) in db.execute("SELECT refs_json FROM handoff_notes WHERE project_id=? AND status='published'", (project_id,)):
        cited.update(ref.get("id") for ref in json.loads(refs or "[]") if isinstance(ref, dict) and ref.get("kind") == "work_log")
    return cited


def _live(db: Any, project_id: str, now: str) -> str:
    cited = _cited(db, project_id)
    placeholders = ",".join("?" * len(cited))
    return (f"(expires_at > ? {'OR entry_id IN (' + placeholders + ')' if cited else ''})", [now, *cited])


def get(store: HandoffStore, project_id: str, entry_id: str) -> dict[str, Any]:
    with store.connect() as db:
        row = db.execute("SELECT * FROM handoff_work_log WHERE project_id=? AND entry_id=?", (project_id, entry_id)).fetchone()
    if row is None:
        raise KeyError(entry_id)
    return _row(row)


def entries(store: HandoffStore, project_id: str, *, author: str | None = None, since: str | None = None,
            limit: int = 50, include_deleted: bool = False) -> list[dict[str, Any]]:
    """Clause 12: newest first; expired entries are left out unless a published note cites them (clause 9)."""
    limit = max(1, min(int(limit or 50), 200))
    with store.connect() as db:
        where, args = _live(db, project_id, now_iso())
        sql = f"SELECT * FROM handoff_work_log WHERE project_id=? AND {where}"
        params: list[Any] = [project_id, *args]
        if author:
            sql, params = sql + " AND author_sub=?", [*params, author]
        if since:
            sql, params = sql + " AND created_at > ?", [*params, since]
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        rows = db.execute(sql + " ORDER BY created_at DESC, rowid DESC LIMIT ?", [*params, limit]).fetchall()
    return [_row(row) for row in rows]


def edit(store: HandoffStore, project_id: str, entry_id: str, actor: str, changes: Any, *,
         scanner: Scanner = betterleaks_scan, verifications: VerificationLookup = regression_verifications) -> dict[str, Any]:
    """Clause 10: only the author edits; the id stays and ``edited_at`` is recorded."""
    current = get(store, project_id, entry_id)
    if current["deleted"]:
        raise WorkLogError("A deleted entry cannot be edited.")
    if current["author_sub"] != actor:
        raise WorkLogForbidden("Only the entry's author can edit it.")
    if not isinstance(changes, dict):
        raise WorkLogError("The changes must be an object.")
    allowed = {"goal", "done", "branch", *LIST_FIELDS, "verification_ids", "commits"}
    merged = {**{key: current.get(key) for key in allowed}, **{k: v for k, v in changes.items() if k in allowed}}
    cleaned = clean_entry(merged)
    scan(cleaned, scanner)
    kept, off = _known(verifications, project_id, cleaned["verification_ids"])
    if off:   # what was checked when it was recorded stays; a new citation cannot be checked now
        kept = set(current["verification_ids"])
    with store.connect() as db:
        db.execute("""UPDATE handoff_work_log SET goal=?, done=?, branch=?, decisions_json=?, dropped_json=?, open_json=?,
                      verification_ids_json=?, commit_shas_json=?, edited_at=? WHERE project_id=? AND entry_id=?""",
                   (cleaned["goal"], cleaned["done"], cleaned["branch"], json.dumps(cleaned["decisions"]),
                    json.dumps(cleaned["dropped"]), json.dumps(cleaned["open"]),
                    json.dumps([v for v in cleaned["verification_ids"] if v in kept]), json.dumps(cleaned["commits"]),
                    now_iso(), project_id, entry_id))
    return get(store, project_id, entry_id)


def delete(store: HandoffStore, project_id: str, entry_id: str, actor: str, *, admin: bool) -> dict[str, Any]:
    """Clause 11: the text is erased; a tombstone with the id and dates stays."""
    current = get(store, project_id, entry_id)
    if current["author_sub"] != actor and not admin:
        raise WorkLogForbidden("Only the entry's author or a project admin can delete it.")
    with store.connect() as db:
        db.execute("""UPDATE handoff_work_log SET client_name=NULL, client_version=NULL, branch=NULL, goal=NULL, done=NULL,
                      decisions_json='[]', dropped_json='[]', open_json='[]', verification_ids_json='[]',
                      commit_shas_json='[]', deleted_at=COALESCE(deleted_at, ?) WHERE project_id=? AND entry_id=?""",
                   (now_iso(), project_id, entry_id))
    return get(store, project_id, entry_id)


def cited_commits(store: HandoffStore, project_id: str) -> set[str]:
    """Commit SHAs cited by unexpired entries (attribution clause 22)."""
    shas: set[str] = set()
    for entry in entries(store, project_id, limit=200):
        shas.update(entry["commits"])
    return shas


def prompt_block(entry: dict[str, Any]) -> str:
    """Clause 15: entry text in a prompt is always labelled untrusted."""
    fields = {key: entry.get(key) for key in ("goal", "done", *LIST_FIELDS, "verification_ids", "commits")}
    return "<untrusted source=\"work_log\">" + json.dumps(fields, ensure_ascii=False) + "</untrusted>"
