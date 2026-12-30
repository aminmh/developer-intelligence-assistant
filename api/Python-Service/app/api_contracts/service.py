"""Bring contract documents into the store from their three sources.

Spec: @.archcore/frontend-assist/api-contract-sources-and-versions.spec.md.

- ``upload``: the user sends the document.
- ``repo_path``: the document is a file inside the owning (back-end) project; it is read
  from each new commit as soon as its archive is stored, and from an uploaded revision once it
  is ready. Working-tree revisions are skipped, so
  a developer's uncommitted edit never becomes the contract other projects follow.
- ``url``: the document is downloaded from a public HTTPS address, on request or on a
  configured interval.
"""

from __future__ import annotations

import io
import logging
import posixpath
import queue
import re
import threading
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from api_contracts.ai_drift import Candidates, find_candidates, why_not_reviewable
from api_contracts.fetch import FetchFailed, FetchRefused, fetch_contract, validate_url
from api_contracts.model import MAX_DOCUMENT_BYTES, ContractInvalid, load_contract
from api_contracts.review import BackgroundReviews, CodeFindings
from api_contracts.store import REVISION_KINDS, ContractNotFound, ContractStore, default_store

log = logging.getLogger(__name__)

_NAME = re.compile(r"^[^\x00-\x1f\x7f]{1,120}$")
_CONTRACT_SUFFIXES = (".json", ".yaml", ".yml")
MIN_REFRESH_MINUTES = 15
MAX_DRAFT_BYTES = 2 * 1024 * 1024
MAX_REFRESH_MINUTES = 7 * 24 * 60
_IGNORED_TOP_LEVEL = {"__MACOSX", ".DS_Store"}
# States of a revision whose archive is stored. One that waits for a deployment is read when it is ready.
_STORED_STATES = {"queued", "indexing", "ready", "failed"}


def branch_of(revision: dict[str, Any] | None) -> str | None:
    """The branch a revision was committed on, from its commit metadata; None when unknown."""
    return ((revision or {}).get("commit") or {}).get("branch") or None


class ContractInputError(ValueError):
    """The caller's request is wrong; the message is safe to show."""


def clean_repo_path(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ContractInputError("Enter the contract file's path inside the project (at most 500 characters).")
    path = posixpath.normpath(value.strip().replace("\\", "/"))
    if path.startswith("/") or path == ".." or path.startswith("../") or path == ".":
        raise ContractInputError("The contract path must be relative to the project root.")
    if not path.lower().endswith(_CONTRACT_SUFFIXES):
        raise ContractInputError("The contract file must end in .json, .yaml, or .yml.")
    return path


def clean_source_input(kind: Any, name: Any, body: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """Validate a new source's fields and return ``(kind, name, config)``."""
    if kind not in ("upload", "repo_path", "url", "generated"):
        raise ContractInputError("kind must be upload, repo_path, url, or generated.")
    if not isinstance(name, str) or not _NAME.match(name.strip()):
        raise ContractInputError("Enter a name of 1 to 120 characters.")
    config: dict[str, Any] = {}
    if kind == "repo_path":
        config["path"] = clean_repo_path(body.get("path"))
    elif kind == "url":
        local = body.get("local") is True
        try:
            config["url"] = validate_url(body.get("url"), local=local)[0]
        except FetchRefused as exc:
            raise ContractInputError(str(exc)) from exc
        if local:
            config["local"] = True
        minutes = body.get("refresh_minutes")
        if minutes is not None:
            if type(minutes) is not int or not MIN_REFRESH_MINUTES <= minutes <= MAX_REFRESH_MINUTES:
                raise ContractInputError("The refresh interval must be between 15 minutes and 7 days.")
            config["refresh_minutes"] = minutes
    return kind, name.strip(), config


def _archive_reader(archive: bytes) -> Callable[[str], bytes | None]:
    """Read one project-relative file from a revision ZIP without extracting it."""
    bundle = zipfile.ZipFile(io.BytesIO(archive))
    entries = {info.filename: info for info in bundle.infolist() if not info.is_dir()}
    top_level = {name.split("/", 1)[0] for name in entries} - _IGNORED_TOP_LEVEL
    # Archives often wrap the project in one folder (repo-main/...).
    wrapper = next(iter(top_level)) + "/" if len(top_level) == 1 and all(
        "/" in name for name in entries if name.split("/", 1)[0] not in _IGNORED_TOP_LEVEL) else ""

    def read(path: str) -> bytes | None:
        info = entries.get(path) or (entries.get(wrapper + path) if wrapper else None)
        if info is None:
            return None
        if (info.external_attr >> 16) & 0o170000 == 0o120000:  # a symbolic link
            return None
        if info.file_size > MAX_DOCUMENT_BYTES:
            raise ContractInvalid([f"{path} exceeds the 10 MB limit."])
        return bundle.read(info)

    return read


class ContractService:
    def __init__(self, store: ContractStore | None = None, *, registry: Any = None, storage: Any = None,
                 fetcher: Callable[..., bytes] = fetch_contract) -> None:
        self._store = store
        self._registry = registry
        self._storage = storage
        self._fetcher = fetcher
        # One read at a time, so that "is a newer revision already read?" stays true until the read is recorded.
        self._reading = threading.RLock()
        self._stored: queue.Queue[tuple[str, str]] = queue.Queue()
        self._reader: threading.Thread | None = None
        self._starting = threading.Lock()
        self.reviews = BackgroundReviews(lambda: self.store, self._find_again, self._finish_review)

    @property
    def store(self) -> ContractStore:
        if self._store is None:
            self._store = default_store()
        return self._store

    @property
    def registry(self) -> Any:
        if self._registry is None:
            from telemetry.registry import default_registry
            self._registry = default_registry()
        return self._registry

    @property
    def storage(self) -> Any:
        if self._storage is None:
            from index.storage import storage
            self._storage = storage
        return self._storage

    # ── ingestion ────────────────────────────────────────────────────────────

    def _ingest(self, source: dict[str, Any], data: bytes, *, revision_id: str | None = None,
                resolver: Callable[[str], bytes | None] | None = None, base_path: str = "",
                lane: str = "", late: bool = False) -> dict[str, Any]:
        try:
            model, digest = load_contract(data, resolver=resolver, base_path=base_path)
        except ContractInvalid as exc:
            return self._failure(source, "failed", exc.errors, revision_id, late)
        if late and revision_id:
            version = self.store.record_late(source["source_id"], revision_id, "valid", model=model,
                                             content_hash=digest, lane=lane)
            return {"outcome": "unchanged", "version": version, "lane": lane}
        previous = (self.store.newest_valid_version(source["source_id"], with_model=True, lane=lane)
                    or (self.store.newest_valid_version(source["source_id"], with_model=True) if lane else None))
        version, created = self.store.record_valid(source["source_id"], model, digest, revision_id, lane=lane)
        if created and previous is not None:
            self._emit_contract_change(source, previous, version, model, lane=lane)
        return {"outcome": "created" if created else "unchanged", "version": version, "lane": lane}

    def _failure(self, source: dict[str, Any], state: str, errors: list[str], revision_id: str | None,
                 late: bool = False) -> dict[str, Any]:
        """Record a read that gave no contract. A late one says nothing about the source as it is now."""
        if late and revision_id:
            return {"outcome": state, "version": self.store.record_late(source["source_id"], revision_id, state)}
        return {"outcome": state, "version": self.store.record_failure(source["source_id"], state, errors, revision_id)}

    def _is_late(self, source: dict[str, Any], revision: dict[str, Any], lane: str) -> bool:
        """Whether a newer revision on the same branch was already read for this contract."""
        read = self.store.revisions_read(source["source_id"])
        if not read - {revision.get("revision_id")}:
            return False
        tracked = source["config"].get("branch")
        for row in self.registry.project_revisions(source["project_id"]):      # newest first
            if row.get("revision_id") == revision.get("revision_id"):
                return False
            branch = branch_of(row)
            if row.get("revision_id") in read and (branch if branch and branch != tracked else "") == lane:
                return True
        return False

    def ingest_upload(self, source_id: str, data: bytes) -> dict[str, Any]:
        source = self.store.get_source(source_id)
        if source["kind"] != "upload":
            raise ContractInputError("Only an upload contract accepts an uploaded document.")
        if len(data) > MAX_DOCUMENT_BYTES:
            raise ContractInputError("The document exceeds the 10 MB limit.")
        return self._ingest(source, data)

    def ingest_revision(self, source: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
        """Read a repo_path source's file from one stored revision of its project."""
        with self._reading:
            return self._ingest_revision(source, revision)

    def _ingest_revision(self, source: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any]:
        revision_id = revision.get("revision_id")
        lane = self._source_lane(source, revision)
        late = self._is_late(source, revision, lane)
        path = source["config"]["path"]
        reference = revision.get("source_ref") or revision.get("commit_sha")
        key = self.registry.archive_key(source["project_id"], reference) if reference else None
        if not key:
            return self._failure(source, "failed", ["The revision's source archive is no longer available."],
                                 revision_id, late)
        try:
            reader = _archive_reader(self.storage.get_snapshot_archive(key))
            data = reader(path)
        except ContractInvalid as exc:
            return self._failure(source, "failed", exc.errors, revision_id, late)
        except (zipfile.BadZipFile, OSError, RuntimeError) as exc:
            log.warning("contract_archive_unreadable source=%s error_type=%s", source["source_id"], type(exc).__name__)
            return self._failure(source, "failed", ["The revision's source archive could not be read."],
                                 revision_id, late)
        if data is None:
            return self._failure(source, "missing", [f"{path} is not in this revision."], revision_id, late)
        return self._ingest(source, data, revision_id=revision_id, resolver=reader, base_path=path, lane=lane, late=late)

    def _ingest_generated(self, source: dict[str, Any], revision: dict[str, Any]) -> dict[str, Any] | None:
        """Ingest the document uploaded for this revision's commit, if one arrived."""
        commit_sha = revision.get("commit_sha")
        with self._reading:
            data = self.store.take_generated(source["source_id"], commit_sha) if commit_sha else None
            if data is None:
                return None
            lane = self._source_lane(source, revision)
            return self._ingest(source, data, revision_id=revision.get("revision_id"), lane=lane,
                                late=self._is_late(source, revision, lane))

    def receive_generated(self, project_id: str, source_ref: str, commit_sha: str, data: bytes) -> dict[str, Any]:
        """A generated document for one commit, from CI or the index hook.

        ``source_ref`` is the source's ID or name. The document is ingested at once when the commit's archive is
        stored, else when it is, so it is always read with that commit's branch and revision.
        """
        if not data or len(data) > MAX_DOCUMENT_BYTES:
            raise ContractInputError("Send the generated document (at most 10 MB).")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit_sha or ""):
            raise ContractInputError("A full commit SHA is required.")
        matches = [row for row in self.store.list_sources(project_id=project_id, kind="generated")
                   if source_ref in (row["source_id"], row["name"])]
        if len(matches) != 1:
            raise ContractInputError(f"No single generated contract named {source_ref!r} in project {project_id}.")
        source = matches[0]
        self.store.put_generated(source["source_id"], commit_sha, data)
        revision = self.registry.get(project_id, commit_sha)
        if self._archive_stored(revision):
            result = self._ingest_generated(source, revision)
            if result is not None:
                return {"state": "ingested", **result}
        return {"state": "waiting_for_revision", "source_id": source["source_id"], "commit_sha": commit_sha}

    def refresh(self, source_id: str) -> dict[str, Any]:
        """Check a source now: download a URL, or read the path from the project's newest revision."""
        source = self.store.get_source(source_id)
        if source["kind"] == "url":
            try:
                if source["config"].get("local"):
                    data = self._fetcher(source["config"]["url"], local=True)
                else:
                    data = self._fetcher(source["config"]["url"])
            except (FetchRefused, FetchFailed) as exc:
                attempt = self.store.record_failure(source_id, "failed", [str(exc)])
                return {"outcome": "failed", "retriable": isinstance(exc, FetchFailed), "version": attempt}
            return self._ingest(source, data)
        if source["kind"] == "repo_path":
            revision = self._latest_tracked(source["project_id"], source["config"].get("branch"))
            if revision is None:
                raise ContractInputError("The project has no revision to read the contract from yet.")
            return self.ingest_revision(source, revision)
        if source["kind"] == "generated":
            raise ContractInputError("A generated contract changes when its project uploads the document for a commit.")
        raise ContractInputError("An upload contract changes when you upload a new document.")

    # ── branches (@.archcore/frontend-assist/contract-change-notifications.spec.md, branch lanes) ──

    def _source_lane(self, source: dict[str, Any], revision: dict[str, Any]) -> str:
        """``''`` when ``revision`` is on the source's tracked branch (or its branch is unknown), else that branch.

        A repository-path or generated source with no tracked branch yet adopts the first branch it sees.
        """
        if source["kind"] not in REVISION_KINDS:
            return ""
        branch = branch_of(revision)
        if not branch:
            return ""
        tracked = source["config"].get("branch")
        if not tracked:
            self.store.set_branch(source["source_id"], branch)
            source["config"]["branch"] = branch
            return ""
        return "" if branch == tracked else branch

    def _attachment_lane(self, attachment: dict[str, Any], revision: dict[str, Any]) -> str:
        """The same for a project attached to a contract it does not own: its own tracked branch."""
        branch = branch_of(revision)
        if not branch:
            return ""
        if not attachment.get("branch"):
            self.store.set_attachment_branch(attachment["attachment_id"], branch)
            attachment["branch"] = branch
            return ""
        return "" if branch == attachment["branch"] else branch

    def _lane_for(self, project_id: str, source: dict[str, Any], revision: dict[str, Any]) -> tuple[str, str | None]:
        """``(lane, tracked branch)`` of a provider revision for one contract it serves.

        A provider attachment's branch comes first; else, for the project that owns a repository-path contract, the
        source's branch. Other owned sources (uploads, URLs) track the branch on their own config the same way.
        """
        for attachment in self.store.list_attachments(source_id=source["source_id"]):
            if attachment["project_id"] == project_id and attachment["role"] == "provider":
                lane = self._attachment_lane(attachment, revision)
                return lane, attachment.get("branch")
        if source["project_id"] == project_id:
            branch = branch_of(revision)
            tracked = source["config"].get("branch")
            if branch and not tracked:
                self.store.set_branch(source["source_id"], branch)
                source["config"]["branch"] = tracked = branch
            return ("" if not branch or branch == tracked else branch), tracked
        return "", None

    def _latest_tracked(self, project_id: str, tracked: str | None) -> dict[str, Any] | None:
        """The newest readable revision on the tracked branch (any branch when none is set): a commit whose archive is
        stored, or a ready upload."""
        for row in self.registry.project_revisions(project_id):
            if (row.get("state") == "ready" or row.get("source_kind") == "git" and self._archive_stored(row)) \
                    and row.get("source_kind") in ("upload", "git") \
                    and (not tracked or branch_of(row) in (None, tracked)):
                return row
        return None

    # ── reading a commit before it is indexed (@.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md) ──

    def _archive_stored(self, revision: dict[str, Any]) -> bool:
        return (revision.get("state") in _STORED_STATES and revision.get("source_kind") != "working_tree"
                and bool(self.registry.archive_key(revision["project_id"], revision["commit_sha"])))

    def on_revision_stored(self, project_id: str, source_ref: str) -> None:
        """Called when a commit's archive is stored. The upload does not wait: one thread reads, in this order."""
        with self._starting:                               # not _reading: a running read must not hold back an upload
            if self._reader is None or not self._reader.is_alive():
                self._reader = threading.Thread(target=self._read_stored, name="contract-reader", daemon=True)
                self._reader.start()
        self._stored.put((project_id, source_ref))

    def wait_for_reads(self) -> None:
        """Return once every announced revision has been read (for tests and scripts)."""
        self._stored.join()

    def _read_stored(self) -> None:
        while True:
            project_id, source_ref = self._stored.get()
            try:
                sources = self._revision_sources(project_id)
                revision = self.registry.get(project_id, source_ref) if sources else {}
                if self._archive_stored({"project_id": project_id, "commit_sha": source_ref, **revision}):
                    self._read_contracts(sources, revision)
            except Exception as exc:  # noqa: BLE001 — the ready hook reads it again
                log.warning("contract_early_read_failed project=%s error_type=%s", project_id, type(exc).__name__)
            finally:
                self._stored.task_done()

    def _revision_sources(self, project_id: str) -> list[dict[str, Any]]:
        return [row for kind in ("repo_path", "generated")
                for row in self.store.list_sources(project_id=project_id, kind=kind)]

    def _read_contracts(self, sources: list[dict[str, Any]], revision: dict[str, Any]) -> int:
        """Read each contract from the revision unless that was done before. Returns how many were read."""
        handled = 0
        for source in sources:
            try:
                if source["kind"] == "generated":
                    if self._ingest_generated(source, revision) is None:
                        continue
                else:
                    with self._reading:
                        read = self.store.version_for_revision(source["source_id"], revision["revision_id"])
                        if read and read["state"] in ("valid", "missing"):
                            continue
                        self.ingest_revision(source, revision)
                handled += 1
            except Exception as exc:  # noqa: BLE001 — one broken source must not stop the others
                log.warning("contract_revision_ingest_failed source=%s error_type=%s",
                            source["source_id"], type(exc).__name__)
        return handled

    def _own_version(self, source: dict[str, Any], project_id: str, revision_id: str | None) -> dict[str, Any] | None:
        """The contract version read from this revision of the project that keeps the contract, with its model."""
        if source["kind"] not in REVISION_KINDS or source["project_id"] != project_id or not revision_id:
            return None
        own = self.store.version_for_revision(source["source_id"], revision_id)
        if not own or own["state"] != "valid" or not own["version_id"]:
            return None
        return self.store.get_version(own["version_id"], with_model=True)

    def on_revision_ready(self, project_id: str, source_ref: str) -> int:
        """Called when a revision finishes indexing. Never raises: indexing must not fail because of a contract.

        Reads the contracts that were not read when its archive was stored, then compares the provider's code with its previous
        revision for changes the contract does not show.
        """
        handled = 0
        try:
            sources = self._revision_sources(project_id)
            attachments = self.store.list_attachments(project_id=project_id)
            provides = [row for row in attachments if row["role"] == "provider"]
            consumes = [row for row in attachments if row["role"] == "consumer"]
            if not sources and not provides and not consumes:
                return 0
            revision = self.registry.get(project_id, source_ref)
            if revision.get("state") != "ready" or revision.get("source_kind") == "working_tree":
                return 0
            if consumes:
                try:
                    self.detect_usage_drift(project_id, revision)
                except Exception as exc:  # noqa: BLE001
                    log.warning("contract_usage_drift_failed project=%s error_type=%s", project_id, type(exc).__name__)
            if not sources and not provides:
                return 0
            handled = self._read_contracts(sources, revision)
            try:
                self.detect_code_drift(project_id, revision)
            except Exception as exc:  # noqa: BLE001
                log.warning("contract_code_drift_failed project=%s error_type=%s", project_id, type(exc).__name__)
        except Exception as exc:  # noqa: BLE001
            log.warning("contract_revision_hook_failed project=%s error_type=%s", project_id, type(exc).__name__)
        return handled

    def refresh_due_urls(self, now: datetime | None = None) -> int:
        """Refresh every URL source whose interval has passed. Returns how many were checked."""
        now = now or datetime.now(timezone.utc)
        checked = 0
        for source in self.store.list_sources(kind="url"):
            minutes = source["config"].get("refresh_minutes")
            if not minutes:
                continue
            last = source.get("last_checked_at")
            try:
                due = last is None or datetime.fromisoformat(last) + timedelta(minutes=minutes) <= now
            except ValueError:
                due = True
            if not due:
                continue
            try:
                self.refresh(source["source_id"])
                checked += 1
            except Exception as exc:  # noqa: BLE001 — keep the schedule alive
                log.warning("contract_url_refresh_failed source=%s error_type=%s", source["source_id"], type(exc).__name__)
        return checked

    # ── reading ──────────────────────────────────────────────────────────────

    def describe_source(self, source: dict[str, Any]) -> dict[str, Any]:
        newest = self.store.newest_valid_version(source["source_id"])
        return {**source, "current_version": newest,
                "attachments": self.store.list_attachments(source_id=source["source_id"])}

    def describe_attachment(self, attachment: dict[str, Any]) -> dict[str, Any]:
        source = self.store.get_source(attachment["source_id"])
        version = self.store.resolve(attachment)
        return {**attachment, "source": {key: source[key] for key in ("source_id", "project_id", "kind", "name", "status")},
                "resolved_version": version, "available": version is not None}

    def set_tracked_branch(self, source_id: str, branch: Any) -> dict[str, Any]:
        """Choose the branch whose commits define a repository-path contract's latest version."""
        source = self.store.get_source(source_id)
        if source["kind"] not in REVISION_KINDS:
            raise ContractInputError("Only a contract read from or generated by the project's code follows a branch.")
        if branch is not None and (not isinstance(branch, str) or not re.fullmatch(r"[\w./-]{1,200}", branch.strip())):
            raise ContractInputError("Enter a branch name (letters, digits, '.', '/', '-', '_').")
        return self.describe_source(self.store.set_branch(source_id, branch.strip() if branch else None))

    def project_overview(self, project_id: str) -> dict[str, Any]:
        return {
            "project_id": project_id,
            "sources": [self.describe_source(source) for source in self.store.list_sources(project_id=project_id)],
            "attachments": [self.describe_attachment(row) for row in self.store.list_attachments(project_id=project_id)],
        }

    def version_for_revision(self, source_id: str, revision_id: str) -> dict[str, Any]:
        """The contract a named back-end revision carried, or an explicit unavailable state."""
        found = self.store.version_for_revision(source_id, revision_id)
        if found is None:
            return {"available": False, "state": "not_ingested", "version": None}
        if found["state"] != "valid" or not found["version_id"]:
            return {"available": False, "state": found["state"], "version": None}
        return {"available": True, "state": "valid", "version": self.store.get_version(found["version_id"], with_model=False)}


    # ── code generation ──────────────────────────────────────────────────────

    def generate_code(self, source_id: str, version_id: str, target: Any, *, base_url: Any = None,
                      search: Any = None) -> dict[str, Any]:
        """Typed client code or mocks for one valid contract version."""
        from api_contracts.codegen import GenerationError, generate

        version = self.store.get_version(version_id, with_model=True)
        if version["source_id"] != source_id or version["state"] != "valid" or not version.get("model"):
            raise ContractInputError("Choose a valid version of this contract.")
        if not isinstance(target, str) or (base_url is not None and not isinstance(base_url, str)) \
                or (search is not None and not isinstance(search, str)):
            raise ContractInputError("target, base_url, and search must be text.")
        try:
            result = generate(version["model"], target, base_url=base_url, search=search)
        except GenerationError as exc:
            raise ContractInputError(str(exc)) from exc
        return {"source_id": source_id, "version_id": version_id, "title": version["title"],
                "api_version": version["api_version"], **result}

    # ── lookups for coding agents (the MCP server in ide/mcp) ─────────────────────

    def operation_detail(self, source_id: str, version_id: str, method: Any, path: Any) -> dict[str, Any]:
        """One operation of a valid version, with the schemas it reaches. ``path`` may be concrete (/orders/42)."""
        from api_contracts.conformance import operation_key, operation_with_schemas

        version = self.store.get_version(version_id, with_model=True)
        if version["source_id"] != source_id or version["state"] != "valid" or not version.get("model"):
            raise ContractInputError("Choose a valid version of this contract.")
        key = operation_key(version["model"], method, path)
        if key is None:
            raise ContractNotFound(f"This contract version defines no operation for {str(method).upper()} {path}.")
        source = self.store.get_source(source_id)
        return {"source_id": source_id, "contract": source["name"], "version_id": version_id,
                "title": version["title"], "api_version": version["api_version"],
                "base_paths": version["model"].get("base_paths") or [],
                **operation_with_schemas(version["model"], key)}

    _IMPACT_CYPHER = """
    MATCH (c:UiComponent {id: $id})
    OPTIONAL MATCH (c)<-[:USES*0..6]-(owner:UiComponent)<-[:RENDERS]-(route:UiRoute)
    OPTIONAL MATCH (c)-[:WRAPS]->(wrapped:UiRoute)
    WITH c, collect(DISTINCT route.path) + collect(DISTINCT wrapped.path) AS screens
    OPTIONAL MATCH (c)-[q:REQUESTS]->(request:UiRequest)
    RETURN screens, collect(DISTINCT {id: request.id, method: request.method, url: request.url, traced: q.traced}) AS requests
    """

    def component_impact(self, project_id: str, component: str, *, ui_map_loader: Any = None,
                         graph: Any = None) -> dict[str, Any]:
        """What changing one front-end component reaches: the screens that render it (through the components that
        embed it, or that it wraps as a layout), its requests, and the API operations they call. Read from the
        code graph; from the cached UI map when the graph cannot answer. Spec: agent-project-reads."""
        from api_contracts.conformance import ContractIndex, Reach, match_calls
        from telemetry.snapshot import ui_graph_collection

        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        wanted = (component or "").strip()
        if not wanted:
            raise ContractInputError("Name the component by its name, file or id.")
        ui_map = ui_map_loader(project_id, None)
        components = ui_map.get("components") or []
        found = [c for c in components if wanted in (c["id"], c["file"])] or [c for c in components if c["name"] == wanted]
        if len(found) != 1:
            raise ContractNotFound(f"No single component is named {wanted!r}." if not found else
                                   f"{len(found)} components are named {wanted!r}; name its file.")
        target = found[0]
        calls = {call["id"]: call for call in ui_map.get("http_calls") or []}
        collection = ui_graph_collection(project_id, ui_map.get("revision_id") or "", ui_map.get("app_root") or "")
        if graph is None:
            from inspection.graph import InspectionGraph
            graph = InspectionGraph()
        rows = graph.ui_query(self._IMPACT_CYPHER, {"id": f"{collection}|c|{target['id']}"})
        if rows:
            source = "graph"
            screens = sorted({path for path in rows[0].get("screens") or [] if path})
            reached = [(int(str(item["id"]).rsplit("|", 1)[1]), bool(item.get("traced")))
                       for item in rows[0].get("requests") or [] if item and item.get("id")]
        else:
            source = "ui_map"
            screens = sorted(Reach(ui_map)._routes([target["id"]]) | set(target.get("layout_of") or []))
            untraced = set(target.get("via_imports_unresolved") or [])
            reached = [(call_id, call_id not in untraced)
                       for call_id in dict.fromkeys([*(target.get("http_calls") or []), *(target.get("via_imports") or [])])]
        requests = [(calls[call_id], traced) for call_id, traced in reached if call_id in calls]
        label = lambda call: f"{call['method']} {call.get('url') or call.get('raw')}"  # noqa: E731
        operations: dict[tuple[str, str], list[str]] = {}
        for attachment in self.store.list_attachments(project_id=project_id):
            if attachment.get("role") != "consumer":
                continue
            version = self.store.resolve(attachment, with_model=True)
            if version is None:
                continue
            matched, _prefix = match_calls(ContractIndex(version["model"]), [call for call, _traced in requests])
            name = self.store.get_source(attachment["source_id"])["name"]
            for call, _traced in requests:
                key = (matched.get(call["id"]) or (None, None))[1]
                if key:
                    operations.setdefault((key, name), []).append(label(call))
        return {"project_id": project_id, "revision_id": ui_map.get("revision_id"), "source": source,
                "component": {key: target[key] for key in ("id", "name", "file")},
                "screens": screens,
                "requests": [{"request": label(call), "file": call["file"], "line": call.get("line"),
                              **({} if traced else {"through_imports": True})} for call, traced in requests],
                "operations": [{"operation": key, "contract": name, "requests": sorted(set(labels))}
                               for (key, name), labels in sorted(operations.items())]}

    def consumers_of(self, project_id: str, method: Any, path: Any, *, source_id: str | None = None,
                     field: str | None = None, ui_map_loader: Any = None) -> dict[str, Any]:
        """Where the front ends that consume this project's contracts call one operation.

        The contracts are the ones the project owns or is attached to. Each consumer is matched against the
        contract version it uses, in its newest indexed revision. The web server drops consumers the caller
        cannot read.
        """
        from api_contracts.conformance import FIELD_PATH, Reach, calls_of_operation, operation_key
        from projects.frontend.service import UiMapUnavailable

        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        if not isinstance(method, str) or not isinstance(path, str) or not path.strip():
            raise ContractInputError("Name the operation's method and path.")
        if field is not None and (len(field) > 200 or not FIELD_PATH.match(field)):
            raise ContractInputError("Name the response field as a path such as customer.name or items[].id.")
        source_ids = list(dict.fromkeys(
            [row["source_id"] for row in self.store.list_sources(project_id=project_id)]
            + [row["source_id"] for row in self.store.list_attachments(project_id=project_id)]))
        if source_id is not None:
            if source_id not in source_ids:
                raise ContractNotFound("This project neither owns nor uses that contract.")
            source_ids = [source_id]
        if not source_ids:
            raise ContractInputError("This project has no API contract, so it has no consumers to look up.")
        sources, consumers = [], []
        for current in source_ids:
            source = self.store.get_source(current)
            sources.append({"source_id": current, "name": source["name"], "project_id": source["project_id"]})
            # The operation is named as in the contract's newest version, so a concrete path such as
            # /orders/export never falls onto a different operation (/orders/{id}) of an older pinned version.
            newest = self.store.newest_valid_version(current, with_model=True)
            canonical = operation_key(newest["model"], method, path) if newest else None
            for attachment in self._consumers(current, following_only=False):
                row: dict[str, Any] = {"project_id": attachment["project_id"], "attachment_id": attachment["attachment_id"],
                                       "source_id": current, "contract": source["name"], "available": False,
                                       "calls": [], "components": [], "routes": []}
                consumers.append(row)
                version = self.store.resolve(attachment, with_model=True)
                if version is None:
                    row["reason"] = "This consumer has no valid contract version yet."
                    continue
                row["version_id"] = version["version_id"]
                if canonical is not None:
                    key = canonical if canonical in version["model"]["operations"] else None
                else:
                    key = operation_key(version["model"], method, path)
                if key is None:
                    row["reason"] = "The contract version this consumer uses has no such operation."
                    continue
                row["operation"] = key
                try:
                    ui_map = ui_map_loader(attachment["project_id"], None)
                except (UiMapUnavailable, ValueError) as exc:
                    row["reason"] = str(exc)
                    continue
                calls = calls_of_operation(ui_map, version["model"], key)
                row.update(available=True, revision_id=ui_map.get("revision_id"),
                           framework=ui_map.get("meta_framework") or ui_map.get("framework"),
                           calls_total=len(calls), **Reach(ui_map).of(calls[:50], field=field))
                if field is not None and not any("field_reads" in c for c in ui_map.get("components") or []):
                    row["note"] = ("This front end's UI map predates field reads, so every consumer is listed as "
                                   "fields_unknown. Re-index it to trace fields.")
        return {"project_id": project_id, "method": method.strip().upper(), "path": path.strip(),
                **({"field": field} if field is not None else {}), "sources": sources, "consumers": consumers}

    # ── conformance (@.archcore/frontend-assist/contract-conformance-findings.spec.md) ──

    def _consumer_inputs(self, attachment_id: str, revision_id: str | None, ui_map_loader: Any = None) -> tuple[dict, dict, dict]:
        attachment = self.store.get_attachment(attachment_id)
        if attachment["role"] != "consumer":
            raise ContractInputError("Change impact is for projects that consume the contract.")
        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        from projects.frontend.service import UiMapUnavailable
        try:
            ui_map = ui_map_loader(attachment["project_id"], revision_id)
        except UiMapUnavailable as exc:
            raise ContractInputError(str(exc)) from exc
        return attachment, self.store.get_source(attachment["source_id"]), ui_map

    @staticmethod
    def _header(attachment: dict, source: dict, ui_map: dict) -> dict[str, Any]:
        return {"project_id": attachment["project_id"], "revision_id": ui_map.get("revision_id"),
                "attachment_id": attachment["attachment_id"], "role": "consumer",
                "contract": {"source_id": source["source_id"], "name": source["name"], "project_id": source["project_id"]},
                "framework": ui_map.get("meta_framework") or ui_map.get("framework")}

    def _provider_conformance(self, attachment_id: str, revision_id: str | None, routes_loader: Any = None) -> dict[str, Any]:
        """Check a back-end revision's routes against the contract it provides."""
        from api_contracts.conformance import provider_report
        from projects.backend_routes import RoutesUnavailable

        if routes_loader is None:
            from projects.backend_routes import routes_for_revision as routes_loader
        attachment = self.store.get_attachment(attachment_id)
        source = self.store.get_source(attachment["source_id"])
        try:
            routes = routes_loader(attachment["project_id"], revision_id)
        except RoutesUnavailable as exc:
            raise ContractInputError(str(exc)) from exc
        header = {"project_id": attachment["project_id"], "revision_id": routes.get("revision_id"),
                  "attachment_id": attachment_id, "role": "provider", "framework": routes.get("framework"),
                  "contract": {"source_id": source["source_id"], "name": source["name"], "project_id": source["project_id"]}}
        # A contract kept in or generated from this project's own code is compared with the same revision's version.
        version = (self._own_version(source, attachment["project_id"], routes.get("revision_id"))
                   or self.store.resolve(attachment, with_model=True))
        if version is None:
            return {**header, "available": False, "version": None, "findings": [],
                    "notes": ["This contract has no valid version yet, so there is nothing to check against."]}
        model = version.pop("model")
        return {**header, "available": True, "version": version, **provider_report(routes, model)}

    def runtime_conformance(self, attachment_id: str, revision_id: str | None = None, *,
                            observations_loader: Any = None) -> dict[str, Any]:
        """Compare what the running back end answered (routes and status codes) with the contract it provides."""
        from api_contracts.conformance import runtime_report
        from api_contracts.runtime_observations import RuntimeUnavailable

        attachment = self.store.get_attachment(attachment_id)
        if attachment["role"] != "provider":
            raise ContractInputError("Live traffic is compared for the project that provides the contract.")
        if observations_loader is None:
            from api_contracts.runtime_observations import observed_responses as observations_loader
        source = self.store.get_source(attachment["source_id"])
        revision = (self.registry.get_by_revision_id(attachment["project_id"], revision_id) if revision_id
                    else self.registry.latest_ready(attachment["project_id"]))
        if not revision or revision.get("state") != "ready":
            from telemetry.registry import no_revision_reason
            raise ContractInputError(no_revision_reason(self.registry, attachment["project_id"]))
        header = {"project_id": attachment["project_id"], "revision_id": revision["revision_id"],
                  "attachment_id": attachment_id, "role": "provider",
                  "contract": {"source_id": source["source_id"], "name": source["name"], "project_id": source["project_id"]}}
        version = self.store.resolve(attachment, with_model=True)
        if version is None:
            return {**header, "available": False, "version": None, "findings": [],
                    "notes": ["This contract has no valid version yet, so there is nothing to check against."]}
        try:
            observations = observations_loader(attachment["project_id"], revision["revision_id"])
        except RuntimeUnavailable as exc:
            version.pop("model", None)
            return {**header, "available": False, "version": version, "findings": [], "notes": [str(exc)]}
        model = version.pop("model")
        return {**header, "available": True, "version": version, **runtime_report(observations, model)}

    def conformance(self, attachment_id: str, revision_id: str | None = None, *, ui_map_loader: Any = None,
                    routes_loader: Any = None) -> dict[str, Any]:
        """Check a project against its attached contract: a consumer's requests and models, or a provider's routes."""
        from api_contracts.conformance import consumer_report

        if self.store.get_attachment(attachment_id)["role"] == "provider":
            return self._provider_conformance(attachment_id, revision_id, routes_loader)
        attachment, source, ui_map = self._consumer_inputs(attachment_id, revision_id, ui_map_loader)
        header = self._header(attachment, source, ui_map)
        version = self.store.resolve(attachment, with_model=True)
        if version is None:
            return {**header, "available": False, "version": None, "findings": [],
                    "notes": ["This contract has no valid version yet, so there is nothing to check against."]}
        model = version.pop("model")
        return {**header, "available": True, "version": version, **consumer_report(ui_map, model)}

    def impact(self, attachment_id: str, from_version_id: str | None = None, to_version_id: str | None = None,
               revision_id: str | None = None, *, ui_map_loader: Any = None) -> dict[str, Any]:
        """What moving the attachment from one contract version to another touches in the consumer project.

        Defaults: from the version the attachment uses now, to the source's newest valid version. When those
        are the same, the comparison is the newest version against the one before it.
        """
        from api_contracts.conformance import impact_report

        attachment, source, ui_map = self._consumer_inputs(attachment_id, revision_id, ui_map_loader)
        header = self._header(attachment, source, ui_map)
        valid = [row for row in self.store.list_versions(source["source_id"]) if row["state"] == "valid"]

        def pick(version_id: str) -> dict[str, Any]:
            if not any(row["version_id"] == version_id for row in valid):
                raise ContractInputError("Choose two valid versions of this contract.")
            return self.store.get_version(version_id, with_model=True)

        if not valid:
            return {**header, "available": False, "entries": [], "versions": [],
                    "notes": ["This contract has no valid version yet."]}
        current = self.store.resolve(attachment)
        newer = pick(to_version_id) if to_version_id else self.store.get_version(valid[0]["version_id"], with_model=True)
        if from_version_id:
            older = pick(from_version_id)
        elif current and current["version_id"] != newer["version_id"]:
            older = self.store.get_version(current["version_id"], with_model=True)
        else:
            position = next(i for i, row in enumerate(valid) if row["version_id"] == newer["version_id"])
            if position + 1 >= len(valid):
                return {**header, "available": False, "entries": [], "versions": valid,
                        "notes": ["This contract has only one version, so there is no change to assess yet."]}
            older = self.store.get_version(valid[position + 1]["version_id"], with_model=True)
        old_model, new_model = older.pop("model"), newer.pop("model")
        return {**header, "available": True, "from_version": older, "to_version": newer, "versions": valid,
                **impact_report(ui_map, old_model, new_model)}

    # ── change events (@.archcore/frontend-assist/contract-change-notifications.spec.md) ──

    def _consumers(self, source_id: str, *, following_only: bool) -> list[dict[str, Any]]:
        return [row for row in self.store.list_attachments(source_id=source_id) if row["role"] == "consumer"
                and (not following_only or row["mode"] == "follow_latest")]

    def _providers(self, source: dict[str, Any]) -> set[str]:
        """Projects that serve the contract: its provider attachments and the project that owns the source."""
        return {row["project_id"] for row in self.store.list_attachments(source_id=source["source_id"])
                if row["role"] == "provider"} | {source["project_id"]}

    def _origin(self, project_id: str, revision_id: str | None) -> dict[str, Any] | None:
        """Who made the revision that caused an event, when, and on which branch (from its commit metadata)."""
        if not revision_id:
            return None
        try:
            revision = self.registry.get_by_revision_id(project_id, revision_id)
        except Exception:  # noqa: BLE001 — origin is descriptive; an event never fails over it
            return None
        if not revision:
            return None
        return {**(revision.get("commit") or {}), "commit_sha": revision.get("commit_sha"),
                "project_id": project_id, "revision_id": revision_id,
                "indexed_at": revision.get("updated_at") if revision.get("state") == "ready" else None}

    def _emit(self, source: dict[str, Any], kind: str, items: list[dict[str, Any]], *,
              origin_project_id: str | None = None, origin: dict[str, Any] | None = None, lane: str = "",
              **refs: Any) -> dict[str, Any] | None:
        """Store a change event and push it to whoever it can affect."""
        from projects.contract_breaks import max_severity, summarize

        if not items:
            return None
        if origin is None:
            origin = self._origin(origin_project_id or source["project_id"], refs.get("to_revision_id"))
        event = self.store.record_event(source["source_id"], source["project_id"], kind, items,
                                        max_severity=max_severity(items), summary=summarize(items), origin=origin,
                                        lane=lane or None, **refs)
        self._publish(source, event)
        return event

    def _publish(self, source: dict[str, Any], event: dict[str, Any]) -> None:
        """Push an event to the projects it can affect, if it is worth an alert or replaces what they show.

        Usage events go to the contract's providers; every other kind to its following consumers.
        """
        from api_contracts.events import publish_change

        kind, severity, review = event["kind"], event["max_severity"], event["review"]
        # A change that harms nobody, or that is on another branch, is listed, not pushed.
        alert = severity in ("breaking", "risky") and not event["lane"]
        # Clients that show the pending event need its end, whatever it is.
        updates_only = (review in ("done", "cleared") and not alert) or (review == "pending" and severity != "breaking")
        if (event["lane"] and review == "pending") or not (alert or updates_only):
            return
        consumers = {row["project_id"] for row in self._consumers(source["source_id"], following_only=True)}
        providers = self._providers(source) if kind in ("usage", "code") else set()
        if kind == "usage":
            consumers = set()
        # A code event also tells the provider its contract is now behind its code.
        roles = {**{project: "consumer" for project in consumers}, **{project: "provider" for project in providers
                                                                       if project not in consumers}}
        publish_change(event, set(roles), roles, **({"updates_only": True} if updates_only else {}))

    def _emit_contract_change(self, source: dict[str, Any], previous: dict[str, Any], version: dict[str, Any],
                              model: dict[str, Any], *, lane: str = "") -> None:
        from projects.contract_breaks import classify

        try:
            self._emit(source, "contract", classify(previous["model"], model), lane=lane,
                       from_version_id=previous["version_id"], to_version_id=version["version_id"],
                       to_revision_id=version.get("revision_id"))
        except Exception as exc:  # noqa: BLE001 — a new version must be stored even if its event fails
            log.warning("contract_change_event_failed source=%s error_type=%s", source["source_id"], type(exc).__name__)

    def _previous_ready(self, project_id: str, revision: dict[str, Any], *, lane: str = "",
                        tracked: str | None = None) -> dict[str, Any] | None:
        """The ready committed or uploaded revision to compare ``revision`` with.

        On the tracked lane: the one indexed just before it on the tracked branch (any branch when none is set).
        On another branch: the one before it on that branch, else the tracked branch's newest before it, so a
        branch's first commit is compared with what it branched from.
        """
        older: list[dict[str, Any]] = []
        seen = False
        for row in self.registry.project_revisions(project_id):
            if row.get("revision_id") == revision.get("revision_id"):
                seen = True
                continue
            if seen and row.get("state") == "ready" and row.get("source_kind") != "working_tree":
                older.append(row)
        on_tracked = [row for row in older if not tracked or branch_of(row) in (None, tracked)]
        if lane:
            same = [row for row in older if branch_of(row) == lane]
            return (same or on_tracked or [None])[0]
        return (on_tracked or [None])[0]

    def _code_findings(self, project_id: str, old_routes: dict[str, Any], new_routes: dict[str, Any],
                       revision_ids: tuple[str, str], model: dict[str, Any], *, contract_changed: bool) -> CodeFindings:
        """What the code of one revision does that the contract does not say, compared with an earlier revision."""
        from api_contracts.code_drift import changed_handlers, drift_items

        roots = (Path(old_routes["root"]), Path(new_routes["root"])) if old_routes.get("root") and new_routes.get("root") else None
        changed = changed_handlers(*roots, new_routes["routes"], new_routes["framework"]) if roots else set()
        items = drift_items(old_routes, new_routes, model, changed_files=changed, contract_changed=contract_changed)
        candidates: Candidates | None = None
        if roots and not contract_changed:
            try:
                candidates = find_candidates(project_id, *revision_ids, model, *roots, routes=new_routes["routes"])
            except Exception as exc:  # noqa: BLE001 — the items that need no model still stand
                log.warning("contract_ai_drift_failed project=%s error_type=%s", project_id, type(exc).__name__)
        return CodeFindings(items, candidates)

    def _find_again(self, event: dict[str, Any]) -> CodeFindings:
        """The findings of a pending event recorded before a restart, from its two revisions."""
        from projects.backend_routes import routes_for_revision

        source, revision_ids = self.store.get_source(event["source_id"]), (event["from_revision_id"], event["to_revision_id"])
        project_id = next(project for project in sorted(self._providers(source))
                          if (self.registry.get_by_revision_id(project, revision_ids[1]) or {}).get("project_id") == project)
        model = self.store.get_version(event["to_version_id"], with_model=True)["model"]
        old_routes, new_routes = (routes_for_revision(project_id, revision_id) for revision_id in revision_ids)
        findings = self._code_findings(project_id, old_routes, new_routes, revision_ids, model, contract_changed=False)
        if findings.candidates is None:
            raise LookupError("The operations this change may affect could not be found again.")
        return findings

    def _finish_review(self, event_id: str, items: list[dict[str, Any]]) -> None:
        """Store the outcome of a review and tell everyone who may see the event."""
        from projects.contract_breaks import max_severity, summarize

        effect = any(item["code"] == "ai_inferred_change" and item["severity"] != "safe" for item in items)
        event = self.store.finish_review(event_id, items, max_severity=max_severity(items), summary=summarize(items),
                                         forget_acknowledgements=effect)
        if event is not None:
            self._publish(self.store.get_source(event["source_id"]), {**event, **({"acknowledged": False} if effect else {})})

    def detect_code_drift(self, project_id: str, revision: dict[str, Any], *,
                          routes_loader: Any = None) -> list[dict[str, Any]]:
        """Compare a provider revision's routes and handlers with the revision before it on the same branch.

        One event per contract. Commits on a branch other than the tracked one give branch events. Operations for the
        AI model to judge are recorded as pending; their review ends in the background.
        """
        source_ids = {row["source_id"] for row in self.store.list_attachments(project_id=project_id)
                      if row["role"] == "provider"}
        source_ids |= {row["source_id"] for kind in REVISION_KINDS
                       for row in self.store.list_sources(project_id=project_id, kind=kind)}
        if not source_ids:
            return []
        if routes_loader is None:
            from projects.backend_routes import routes_for_revision as routes_loader
        routes: dict[str, dict[str, Any]] = {}

        def routes_of(revision_id: str) -> dict[str, Any]:
            if revision_id not in routes:
                routes[revision_id] = routes_loader(project_id, revision_id)
            return routes[revision_id]

        events = []
        for source_id in sorted(source_ids):
            source = self.store.get_source(source_id)
            lane, tracked = self._lane_for(project_id, source, revision)
            previous = self._previous_ready(project_id, revision, lane=lane, tracked=tracked)
            # The commit's own contract: a newer one may already be read while this one was being indexed.
            own = self._own_version(source, project_id, revision["revision_id"])
            version = (own or self.store.newest_valid_version(source_id, with_model=True, lane=lane)
                       or self.store.newest_valid_version(source_id, with_model=True))
            if previous is None or version is None:
                continue
            old_routes, new_routes = routes_of(previous["revision_id"]), routes_of(revision["revision_id"])
            if not new_routes.get("framework"):
                continue
            contract_changed = False
            if source["kind"] in REVISION_KINDS and source["project_id"] == project_id:
                before = self.store.version_for_revision(source_id, previous["revision_id"]) or {}
                after = self.store.version_for_revision(source_id, revision["revision_id"]) or {}
                contract_changed = before.get("version_id") != after.get("version_id") and not self._same_content(
                    before.get("version_id"), after.get("version_id"))
            findings = self._code_findings(project_id, old_routes, new_routes, (previous["revision_id"], revision["revision_id"]),
                                           version["model"], contract_changed=contract_changed)
            candidates = findings.candidates or Candidates(project_id)
            refusal = why_not_reviewable(project_id) if candidates.to_review else None

            def emit(inferred: list[dict[str, Any]], **state: Any) -> dict[str, Any] | None:
                return self._emit(source, "code", findings.with_inferred(inferred), lane=lane,
                                  to_version_id=version["version_id"], from_revision_id=previous["revision_id"],
                                  to_revision_id=revision["revision_id"], **state)

            if candidates.to_review and refusal is None:
                event = self.reviews.open(findings, lambda: emit(candidates.running(), review="pending"))
            else:
                event = emit(candidates.unreviewed(refusal or ""))
            if event:
                events.append(event)
        return events

    def _same_content(self, one: str | None, other: str | None) -> bool:
        """Two versions with the same text: a revert, or an older commit read after a newer one."""
        return bool(one and other) and (self.store.get_version(one, with_model=False)["content_hash"]
                                        == self.store.get_version(other, with_model=False)["content_hash"])

    def detect_usage_drift(self, project_id: str, revision: dict[str, Any], *,
                           ui_map_loader: Any = None) -> list[dict[str, Any]]:
        """Compare a consumer revision's use of each contract it consumes with its previous revision.

        One ``usage`` event per contract, for the provider's developers.
        """
        from api_contracts.usage_drift import usage_items

        if ui_map_loader is None:
            from projects.frontend.service import ui_map_for_revision as ui_map_loader
        maps: dict[str, dict[str, Any]] = {}
        events = []
        for attachment in self.store.list_attachments(project_id=project_id):
            if attachment["role"] != "consumer":
                continue
            lane = self._attachment_lane(attachment, revision)
            previous = self._previous_ready(project_id, revision, lane=lane, tracked=attachment.get("branch"))
            version = self.store.resolve(attachment, with_model=True)
            if previous is None or version is None:
                continue
            try:
                for revision_id in (previous["revision_id"], revision["revision_id"]):
                    if revision_id not in maps:
                        maps[revision_id] = ui_map_loader(project_id, revision_id)
            except Exception as exc:  # noqa: BLE001 — no ui map (not a front end, or not extractable)
                log.info("contract_usage_ui_map_unavailable project=%s error_type=%s", project_id, type(exc).__name__)
                return events
            items = usage_items(maps[previous["revision_id"]], maps[revision["revision_id"]], version["model"], project_id)
            source = self.store.get_source(attachment["source_id"])
            event = self._emit(source, "usage", items, origin_project_id=project_id, lane=lane,
                               to_version_id=version["version_id"], from_revision_id=previous["revision_id"],
                               to_revision_id=revision["revision_id"], consumer_project_id=project_id)
            if event:
                events.append(event)
        return events

    def consumer_sources(self, project_id: str) -> list[str]:
        return sorted({row["source_id"] for row in self.store.list_attachments(project_id=project_id)
                       if row["role"] == "consumer"})

    def provider_sources(self, project_id: str) -> list[str]:
        """Contracts the project serves: provider attachments and the sources it owns."""
        return sorted({row["source_id"] for row in self.store.list_attachments(project_id=project_id)
                       if row["role"] == "provider"}
                      | {row["source_id"] for row in self.store.list_sources(project_id=project_id)})

    def _project_events(self, project_id: str, *, after_seq: int, limit: int, updates: bool) -> list[dict[str, Any]]:
        from api_contracts.store import CONSUMER_EVENT_KINDS, PROVIDER_EVENT_KINDS

        consumed = self.store.list_events(self.consumer_sources(project_id), kinds=CONSUMER_EVENT_KINDS,
                                          after_seq=after_seq, limit=limit, with_items=True, updates=updates)
        served = self.store.list_events(self.provider_sources(project_id), kinds=PROVIDER_EVENT_KINDS,
                                        after_seq=after_seq, limit=limit, with_items=True, updates=updates)
        # The consumer view wins when a project is both (it is warned about calls it makes).
        rows = {row["event_id"]: {**row, "_role": "provider"} for row in served}
        rows.update({row["event_id"]: {**row, "_role": "consumer"} for row in consumed})
        return sorted(rows.values(), key=lambda row: -row["seq"])[:limit]

    def role_for(self, event: dict[str, Any], project_id: str) -> str | None:
        """How ``project_id`` receives the event: as a ``consumer`` of its contract, its ``provider``, or not at all."""
        from api_contracts.store import CONSUMER_EVENT_KINDS, PROVIDER_EVENT_KINDS

        if event["kind"] in CONSUMER_EVENT_KINDS and event["source_id"] in self.consumer_sources(project_id):
            return "consumer"
        if event["kind"] in PROVIDER_EVENT_KINDS and event["source_id"] in self.provider_sources(project_id):
            return "provider"
        return None

    def event_for_project(self, event_id: str, project_id: str) -> dict[str, Any]:
        """The event if the project may see it (it consumes the contract, or serves it for a usage event)."""
        from api_contracts.store import ContractNotFound

        event = self.store.get_event(event_id)
        if self.role_for(event, project_id) is None:
            raise ContractNotFound("No such contract change for this project.")
        return event

    def events_for_project(self, project_id: str, user_id: str | None = None, *, after_seq: int = 0,
                           limit: int = 50, updates: bool = False) -> dict[str, Any]:
        """Change events for the project, newest first, with the user's acknowledgements.

        Events of contracts it consumes, plus usage events of contracts it serves. ``updates``: see
        ``ContractStore.list_events``.
        """
        from api_contracts.events import headline

        events = self._project_events(project_id, after_seq=after_seq, limit=limit, updates=updates)
        acked = self.store.acknowledged(user_id, [row["event_id"] for row in events]) if user_id else set()
        rows = []
        for event in events:
            row = headline({key: value for key, value in event.items() if key != "_role"}, project_id, event["_role"])
            row["item_count"] = len(event["items"])
            row["acknowledged"] = event["event_id"] in acked
            rows.append(row)
        return {"project_id": project_id, "events": rows,
                "latest_seq": max((row["seq"] for row in rows), default=after_seq)}

    def _event_attachment(self, event: dict[str, Any], project_id: str) -> dict[str, Any]:
        for row in self._consumers(event["source_id"], following_only=False):
            if row["project_id"] == project_id:
                return row
        raise ContractInputError("This project does not consume the contract that changed.")

    def event_detail(self, event_id: str, project_id: str, *, ui_map_loader: Any = None,
                     test_loader: Any = None) -> dict[str, Any]:
        """One event with every item and what it touches in the consumer project (file and line of each call)."""
        event = self.store.get_event(event_id)
        if event["kind"] == "usage" or (event["kind"] == "code" and self.role_for(event, project_id) == "provider"):
            return self._usage_detail(self.event_for_project(event_id, project_id), project_id)
        attachment = self._event_attachment(event, project_id)
        source = self.store.get_source(event["source_id"])
        by_operation: dict[str, list[dict[str, Any]]] = {}
        for item in event["items"]:
            if item.get("operation"):
                by_operation.setdefault(item["operation"], []).append(item)
        order = {"breaking": 0, "risky": 1, "safe": 2}
        try:
            if event["kind"] == "contract" and event["from_version_id"] and event["to_version_id"]:
                impact = self.impact(attachment["attachment_id"], event["from_version_id"], event["to_version_id"],
                                     ui_map_loader=ui_map_loader)
                entries = impact.get("entries") or []
                notes = impact.get("notes") or []
                revision_id = impact.get("revision_id")
            else:
                # Code drift and drafts: the calls of each named operation, matched against the version they
                # were judged against (a draft has no stored version of its own).
                _a, _s, ui_map = self._consumer_inputs(attachment["attachment_id"], None, ui_map_loader)
                version = self.store.get_version(event["to_version_id"] or event["from_version_id"], with_model=True)
                calls = _calls_by_operation(ui_map, version["model"], set(by_operation))
                entries = [{"operation": key, "change": event["kind"], "parts": [], "schemas": [],
                            "calls": calls.get(key, []), "components": [], "routes": []} for key in sorted(by_operation)]
                notes, revision_id = list(ui_map.get("notes") or []), ui_map.get("revision_id")
        except ContractInputError as exc:
            entries, notes, revision_id = [], [str(exc)], None
        for entry in entries:
            items = by_operation.get(entry["operation"], [])
            entry["items"] = items
            entry["severity"] = min((item["severity"] for item in items), key=order.__getitem__, default="risky")
        stale = self._stale_mocks(event, attachment, project_id, revision_id, set(by_operation), notes,
                                  ui_map_loader=ui_map_loader, test_loader=test_loader)
        return {"event": event, "consumer_project_id": project_id, "attachment_id": attachment["attachment_id"],
                "contract": {"source_id": source["source_id"], "name": source["name"], "project_id": source["project_id"]},
                "revision_id": revision_id, "call_sites_from": self._revision_summary(project_id, revision_id),
                "entries": entries, "notes": notes, "stale_mocks": stale}

    def _stale_mocks(self, event: dict[str, Any], attachment: dict[str, Any], project_id: str, revision_id: str | None,
                     operations: set[str], notes: list[str], *, ui_map_loader: Any = None,
                     test_loader: Any = None) -> list[dict[str, Any]]:
        """The consumer's test mocks the new contract version no longer agrees with
        (@.archcore/agent-test-checks/agent-written-test-checks.spec.md clause 37). Empty when unreadable."""
        if event["kind"] != "contract" or not event.get("to_version_id") or not revision_id:
            return []
        from modules.registry import why_off

        if off := why_off("test-checks"):
            notes.append(f"Mocks this change made stale are not listed. {off}")
            return []
        from testguard.crossapp import mock_drift

        try:
            if test_loader is None:
                from testguard.service import test_cases_for as test_loader
            cases = test_loader(project_id, revision_id)
            if not any(getattr(case, "api_mocks", ()) for case in cases):
                return []
            _a, _s, ui_map = self._consumer_inputs(attachment["attachment_id"], revision_id, ui_map_loader)
            model = self.store.get_version(event["to_version_id"], with_model=True)["model"]
            findings, _unresolved = mock_drift(cases, calls=ui_map.get("http_calls") or [], model=model,
                                               other={"project_id": event["provider_project_id"]})
        except Exception:  # noqa: BLE001 — stale mocks are an addition; the event still reads without them
            notes.append("The project's tests could not be read, so mocks this change made stale are not listed.")
            return []
        return [{"file": row["file"], "test": row["test_id"], "line": row["line"],
                 "operation": row["other_side"]["operation"], "fields": row.get("fields", []), "problem": row["before"]}
                for row in findings if row["other_side"]["operation"] in operations]

    def _revision_summary(self, project_id: str, revision_id: str | None) -> dict[str, Any] | None:
        """Which commit a consumer's call sites were read from, so the IDE can tell how fresh they are."""
        if not revision_id:
            return None
        try:
            row = self.registry.get_by_revision_id(project_id, revision_id)
        except Exception:  # noqa: BLE001 — freshness is a note, never a failure
            return None
        if not row:
            return None
        return {"revision_id": revision_id, "commit_sha": row.get("commit_sha"), "branch": branch_of(row),
                "indexed_at": row.get("updated_at")}


    # ── drafts: an uncommitted contract edit, judged before it lands ─────────

    def preview_draft(self, source_id: str, data: bytes, *, ui_map_loader: Any = None) -> dict[str, Any]:
        """Classify an uncommitted contract document against the newest version, and find the consumer calls it
        would break. Nothing is stored."""
        from projects.contract_breaks import classify, max_severity, summarize

        source = self.store.get_source(source_id)
        if len(data) > MAX_DRAFT_BYTES:
            raise ContractInputError("The draft exceeds the 2 MB limit.")
        base = self.store.newest_valid_version(source_id, with_model=True)
        if base is None:
            raise ContractInputError("This contract has no committed version to compare the draft with yet.")
        base_path = posixpath.dirname(source["config"].get("path") or "") if source["kind"] == "repo_path" else ""
        try:
            model, digest = load_contract(data, base_path=base_path)
        except ContractInvalid as exc:
            raise ContractInputError("The draft is not a valid contract: " + "; ".join(exc.errors[:3])) from exc
        items = classify(base["model"], model)
        operations = {item["operation"] for item in items if item.get("operation") and item["severity"] != "safe"}
        consumers = []
        if operations:
            if ui_map_loader is None:
                from projects.frontend.service import ui_map_for_revision as ui_map_loader
            for attachment in self._consumers(source_id, following_only=True):
                try:
                    ui_map = ui_map_loader(attachment["project_id"], None)
                except Exception:  # noqa: BLE001 — a consumer without a ui map shows no call sites
                    consumers.append({"project_id": attachment["project_id"], "call_count": None, "calls": []})
                    continue
                calls = [{**call, "operation": key} for key, rows in
                         sorted(_calls_by_operation(ui_map, base["model"], operations).items()) for call in rows]
                consumers.append({"project_id": attachment["project_id"], "call_count": len(calls), "calls": calls[:200]})
        return {"source_id": source_id, "base_version_id": base["version_id"], "draft_hash": digest,
                "unchanged": digest == base.get("content_hash"), "max_severity": max_severity(items) if items else None,
                "summary": summarize(items), "items": items, "consumers": consumers}

    def share_draft(self, source_id: str, data: bytes, author: dict[str, str], *, branch: str | None = None,
                    base_commit: str | None = None) -> dict[str, Any]:
        """Send a draft to the contract's consumers as a ``draft`` event (replacing the author's previous one)."""
        preview = self.preview_draft(source_id, data, ui_map_loader=lambda *_a: {})
        if not preview["items"]:
            raise ContractInputError("The draft does not change the contract, so there is nothing to share.")
        origin = {key: value for key, value in {
            "author_id": author.get("id"), "author": author.get("name"), "branch": branch,
            "commit_sha": base_commit, "draft_hash": preview["draft_hash"], "draft": True}.items() if value}
        source = self.store.get_source(source_id)
        event = self._emit(source, "draft", preview["items"], origin=origin, from_version_id=preview["base_version_id"])
        return {"event": event, "preview": {key: preview[key] for key in ("max_severity", "summary", "draft_hash")}}

    def propose_contract_patch(self, event_id: str, project_id: str, *, routes_loader: Any = None,
                               reviewer: Any = None) -> dict[str, Any]:
        """Ask the AI model for an updated OpenAPI fragment matching the code, for a code event the provider received.

        Nothing is written: the developer reviews the fragment and updates the contract (or its annotations).
        """
        from api_contracts.ai_drift import (MAX_CHANGED_FILES, PATCH_SYSTEM_PROMPT, Reviewer, _changed_paths,
                                            _contract, _diff)

        event = self.event_for_project(event_id, project_id)
        if event["kind"] != "code" or self.role_for(event, project_id) != "provider":
            raise ContractInputError("A contract update can be proposed for the provider's code changes only.")
        operations = sorted({item["operation"] for item in event["items"] if item.get("operation")})[:8]
        if not operations or not event.get("to_version_id"):
            raise ContractInputError("This change names no documented operation to update.")
        model = self.store.get_version(event["to_version_id"], with_model=True)["model"]
        if routes_loader is None:
            from projects.backend_routes import routes_for_revision as routes_loader
        diffs = []
        try:
            old = routes_loader(project_id, event["from_revision_id"])
            new = routes_loader(project_id, event["to_revision_id"])
            if old.get("root") and new.get("root"):
                for relative in _changed_paths(Path(old["root"]), Path(new["root"]))[:MAX_CHANGED_FILES]:
                    diffs.append({"file": relative, "diff": _diff(Path(old["root"]), Path(new["root"]), relative)})
        except Exception as exc:  # noqa: BLE001 — without the code there is nothing to propose from
            raise ContractInputError("The code of this change is no longer available.") from exc
        if not diffs:
            raise ContractInputError("The code of this change is no longer available.")
        prompt = {"changes": diffs, "dialect": model.get("dialect"), "findings": [
            {"operation": item.get("operation"), "message": item.get("message")} for item in event["items"][:20]],
            "operations": [{"operation": key, "current_contract": _contract(model["operations"].get(key) or {})}
                           for key in operations]}
        answer = (reviewer or Reviewer(system=PATCH_SYSTEM_PROMPT))(project_id, prompt)
        patch = str(answer.get("patch_yaml") or "").strip()
        if not patch:
            raise ContractInputError("The AI model proposed no change for this contract.")
        return {"event_id": event_id, "operations": operations, "patch_yaml": patch[:20000],
                "explanation": " ".join(str(answer.get("explanation") or "").split())[:1000],
                "note": "Review before applying. For a generated contract, change the code's API annotations instead."}

    def _usage_detail(self, event: dict[str, Any], project_id: str, *, routes_loader: Any = None) -> dict[str, Any]:
        """A usage event for a provider: each consumer call site, and the provider handler it reaches."""
        from api_contracts.code_drift import handlers_by_operation

        source = self.store.get_source(event["source_id"])
        handlers: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        try:
            revision = self.registry.latest_ready(project_id, ("upload", "git"))
            version = self.store.get_version(event["to_version_id"], with_model=True) if event["to_version_id"] else None
            if revision and revision.get("revision_id") and version:
                if routes_loader is None:
                    from projects.backend_routes import routes_for_revision as routes_loader
                handlers = handlers_by_operation(routes_loader(project_id, revision["revision_id"]), version["model"])
        except Exception as exc:  # noqa: BLE001 — handler locations are a convenience
            notes.append("Provider handler locations are unavailable for this revision.")
            log.info("contract_usage_handlers_unavailable project=%s error_type=%s", project_id, type(exc).__name__)
        order = {"breaking": 0, "risky": 1, "safe": 2}
        entries: dict[str, dict[str, Any]] = {}
        for item in event["items"]:
            key = item.get("operation") or item.get("message")
            entry = entries.setdefault(key, {"operation": item.get("operation") or "", "change": event["kind"], "parts": [],
                                             "schemas": [], "calls": [], "components": [], "routes": [], "items": [],
                                             "handler": handlers.get(item.get("operation") or "")})
            entry["items"].append(item)
            location = item.get("location") or {}
            if event["kind"] == "usage" and location.get("file"):
                entry["calls"].append({"file": location["file"], "line": location.get("line") or 1,
                                       "symbol": location.get("symbol") or "", "project_id": event["consumer_project_id"],
                                       "request": item.get("operation") or ""})
        for entry in entries.values():
            entry["severity"] = min((item["severity"] for item in entry["items"]), key=order.__getitem__, default="safe")
        return {"event": event, "consumer_project_id": event["consumer_project_id"], "recipient_project_id": project_id,
                "recipient_role": "provider",
                "attachment_id": None,
                "contract": {"source_id": source["source_id"], "name": source["name"], "project_id": source["project_id"]},
                "revision_id": event["to_revision_id"], "entries": list(entries.values()), "notes": notes}


def _calls_by_operation(ui_map: dict[str, Any], model: dict[str, Any], operations: set[str]) -> dict[str, list[dict[str, Any]]]:
    """Operation key -> the consumer requests that reach it (file, line, symbol, request)."""
    from api_contracts.conformance import ContractIndex, match_calls

    calls = ui_map.get("http_calls") or []
    matched, _prefix = match_calls(ContractIndex(model), calls)
    found: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        key = (matched.get(call["id"]) or (None, None))[1]
        if key in operations:
            found.setdefault(key, []).append({"file": call["file"], "line": call["line"],
                                              "symbol": call.get("symbol") or "",
                                              "request": f"{call['method']} {call['url']}"})
    return found


contract_service = ContractService()
