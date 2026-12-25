"""Contracts are read when a commit's archive is stored, before it is indexed.

Spec: @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md (clauses 7-16, F1, F2).
The commits go through the real registry and upload path; only the indexer is a stand-in.
"""
from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from pathlib import Path

import pytest

from api_contracts import events as change_events
from api_contracts.service import ContractService
from api_contracts.store import ContractStore
from index import revision_hooks
from telemetry.registry import SnapshotRegistry
from telemetry.source import SourceService
from tests.test_contract_change_events import contract
from tests.test_git_source import MemoryStorage

NO_ROUTES = {"framework": None, "routes": [], "root": None}


def with_operations(*paths: str) -> dict:
    """The Pets contract plus one GET operation per path."""
    document = contract()
    for path in paths:
        document["paths"][path] = {"get": {"responses": {"200": {"description": "ok"}}}}
    return document


class Backend:
    """A back-end project whose commits are uploaded (stored) and indexed (ready) separately."""

    def __init__(self, root: Path):
        self.registry = SnapshotRegistry(root / "registry")
        self.pushed: list[dict] = []
        self.index_fails = False
        self.sources = SourceService(self.registry, MemoryStorage(), indexer=self._index)
        self.contracts = ContractService(ContractStore(root / "contracts"), registry=self.registry,
                                         storage=self.sources.storage)
        self.routes: dict[str, dict] = {}

    def _index(self, *_args, **_kwargs) -> dict:
        if self.index_fails:
            raise RuntimeError("the language server crashed")
        return {"chunk_count": 1, "ingested": 1, "graph_nodes": 1}

    def commit(self, letter: str, document: dict | str | None, branch: str = "main", *, wait: bool = True) -> str:
        """Store a commit. Returns its SHA."""
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as bundle:
            bundle.writestr("shop/README.md", f"commit {letter}")
            if document is not None:
                bundle.writestr("shop/openapi.json", document if isinstance(document, str) else json.dumps(document))
        sha = letter * 40
        self.sources.upload_git_snapshot("backend", sha, output.getvalue(), commit={"branch": branch, "author": "Amin"})
        if wait:
            self.contracts.wait_for_reads()
        return sha

    def index_next(self) -> None:
        assert self.sources.process_one()

    def revision_id(self, sha: str) -> str:
        return self.registry.get("backend", sha)["revision_id"]

    def events(self) -> list[dict]:
        """What the front end was told, oldest first."""
        return self.contracts.events_for_project("web")["events"][::-1]

    def codes(self) -> list[str]:
        return [(row["headline"] or [{"code": "safe"}])[0]["code"] for row in self.events()]

    def latest(self, lane: str = "") -> dict:
        source = self.contracts.store.list_sources(project_id="backend")[0]
        return self.contracts.store.newest_valid_version(source["source_id"], lane=lane)


@pytest.fixture
def backend(tmp_path, monkeypatch) -> Backend:
    project = Backend(tmp_path)
    for hooks in ("_stored", "_ready", "_deployed", "_deployments_changed"):
        monkeypatch.setattr(revision_hooks, hooks, {})
    revision_hooks.on_stored("api-contracts", lambda *args: project.contracts.on_revision_stored(*args))
    revision_hooks.on_ready("api-contracts", lambda *args: project.contracts.on_revision_ready(*args))
    monkeypatch.setattr(change_events, "publish_change", lambda event, _projects, _roles=None, **_options: project.pushed.append(event))
    monkeypatch.setattr("projects.backend_routes.routes_for_revision",
                        lambda _project, revision_id: project.routes.get(revision_id, NO_ROUTES))
    source = project.contracts.store.create_source("backend", "repo_path", "Pets", {"path": "openapi.json"})
    project.contracts.store.attach(source["source_id"], "web", "consumer")
    return project


def breaking() -> dict:
    """The Pets contract without its delete operation."""
    document = contract()
    del document["paths"]["/pets/{id}"]["delete"]
    return document


def test_a_change_is_pushed_before_the_commit_is_indexed(backend):
    backend.commit("a", contract())
    sha = backend.commit("b", breaking())
    assert backend.registry.get("backend", sha)["state"] == "queued"
    assert [event["max_severity"] for event in backend.pushed] == ["breaking"]
    assert backend.codes() == ["operation_removed"]
    origin = backend.pushed[0]["origin"]
    assert origin["author"] == "Amin" and origin["commit_sha"] == sha
    assert not origin["indexed_at"], "the commit is not indexed yet"

    backend.index_next()
    backend.index_next()
    assert len(backend.events()) == 1 and len(backend.pushed) == 1, "the ready hook does not read it again"


def test_two_commits_read_before_either_is_ready_give_one_event_each(backend):
    """Reproduced with the code before this change: a false operation_removed and a duplicate."""
    backend.commit("a", contract())
    backend.commit("b", with_operations("/owners"))
    backend.commit("c", with_operations("/owners", "/vets"))
    for _ in range(3):
        backend.index_next()
    events = backend.events()
    assert [event["summary"] for event in events] == [{"breaking": 0, "risky": 0, "safe": 1}] * 2
    assert backend.latest()["operation_count"] == 6


def test_an_older_commit_read_late_changes_nothing(backend, monkeypatch):
    backend.commit("a", contract())
    ingest = backend.contracts.ingest_revision
    monkeypatch.setattr(backend.contracts, "ingest_revision", lambda *_a: (_ for _ in ()).throw(OSError("storage is down")))
    middle = backend.commit("b", with_operations("/owners"))
    monkeypatch.setattr(backend.contracts, "ingest_revision", ingest)
    backend.commit("c", with_operations("/owners", "/vets"))
    latest = backend.latest()
    assert len(backend.events()) == 1

    backend.index_next()                                              # a
    backend.index_next()                                              # b: read only now, after c
    source = latest["source_id"]
    read = backend.contracts.store.version_for_revision(source, backend.revision_id(middle))
    assert read["state"] == "valid", "the commit's own contract is known"
    assert backend.contracts.store.get_version(read["version_id"])["operation_count"] == 5
    assert backend.latest() == latest
    assert len(backend.events()) == 1, "no reversed or repeated event"
    assert backend.contracts.store.list_versions(source)[0]["version_id"] == latest["version_id"]


def test_a_late_read_of_an_invalid_file_does_not_mark_the_contract_broken(backend, monkeypatch):
    backend.commit("a", contract())
    ingest = backend.contracts.ingest_revision
    monkeypatch.setattr(backend.contracts, "ingest_revision", lambda *_a: (_ for _ in ()).throw(OSError("storage is down")))
    backend.commit("b", "not a contract")
    monkeypatch.setattr(backend.contracts, "ingest_revision", ingest)
    backend.commit("c", with_operations("/owners"))
    for _ in range(3):
        backend.index_next()
    assert backend.contracts.store.list_sources(project_id="backend")[0]["status"] == "ok"
    assert backend.latest()["operation_count"] == 5


def test_a_revert_commit_is_its_own_change(backend):
    backend.commit("a", contract())
    backend.commit("b", breaking())
    backend.commit("c", contract())
    for _ in range(3):
        backend.index_next()
    assert backend.codes() == ["operation_removed", "safe"]
    assert backend.latest()["operation_count"] == 4


def test_a_branch_commit_never_moves_the_tracked_contract(backend):
    backend.commit("a", contract())
    backend.commit("b", breaking(), branch="feature/cleanup")
    backend.commit("c", with_operations("/owners"))
    for _ in range(3):
        backend.index_next()
    assert [(event["lane"], event["max_severity"]) for event in backend.events()] == [("feature/cleanup", "breaking"), (None, "safe")]
    assert backend.latest()["operation_count"] == 5
    assert backend.latest("feature/cleanup")["operation_count"] == 3
    assert backend.pushed == []


def test_a_failed_early_read_is_read_again_when_ready(backend, monkeypatch):
    backend.commit("a", contract())
    get = backend.sources.storage.get_snapshot_archive
    monkeypatch.setattr(backend.sources.storage, "get_snapshot_archive", lambda _key: (_ for _ in ()).throw(OSError("down")))
    sha = backend.commit("b", breaking())
    assert backend.registry.get("backend", sha)["state"] == "queued", "the upload went on"
    assert backend.events() == []
    monkeypatch.setattr(backend.sources.storage, "get_snapshot_archive", get)
    backend.index_next()
    backend.index_next()
    assert backend.codes() == ["operation_removed"]


def test_a_commit_that_was_never_read_early_is_read_when_ready(backend, monkeypatch):
    """The process stopped between storing the archive and reading it."""
    revision_hooks._stored.clear()
    backend.commit("a", contract())
    backend.commit("b", breaking())
    assert backend.events() == []
    backend.index_next()
    backend.index_next()
    assert backend.codes() == ["operation_removed"]


def test_the_upload_does_not_wait_and_commits_are_read_in_order(backend, monkeypatch):
    started, blocked, order = threading.Event(), threading.Event(), []
    ingest = backend.contracts.ingest_revision

    def slow(source, revision):
        started.set()
        assert blocked.wait(5)
        order.append(revision["commit_sha"][0])
        return ingest(source, revision)

    monkeypatch.setattr(backend.contracts, "ingest_revision", slow)
    backend.commit("a", contract(), wait=False)
    assert started.wait(5)
    before = time.monotonic()
    backend.commit("b", with_operations("/owners"), wait=False)
    backend.commit("c", breaking(), wait=False)
    assert time.monotonic() - before < 2 and order == [], "uploads return while the first read is still blocked"
    blocked.set()
    backend.contracts.wait_for_reads()
    assert order == ["a", "b", "c"]


def test_a_failed_index_keeps_the_event(backend):
    backend.commit("a", contract())
    backend.index_next()
    backend.index_fails = True
    sha = backend.commit("b", breaking())
    backend.index_next()
    assert backend.registry.get("backend", sha)["state"] == "failed"
    assert backend.codes() == ["operation_removed"]


def test_a_generated_document_is_ingested_once_its_archive_is_stored(backend):
    store = backend.contracts.store
    source = store.create_source("backend", "generated", "Orders", {})
    store.attach(source["source_id"], "web", "consumer")
    first, second = "a" * 40, "b" * 40
    early = backend.contracts.receive_generated("backend", "Orders", first, json.dumps(contract()).encode())
    assert early["state"] == "waiting_for_revision", "the commit is unknown so far"
    backend.commit("a", None)
    assert store.newest_valid_version(source["source_id"]) is not None, "it was waiting for the archive only"
    backend.commit("b", None)
    assert backend.registry.get("backend", second)["state"] == "queued"
    answer = backend.contracts.receive_generated("backend", "Orders", second, json.dumps(breaking()).encode())
    assert answer["state"] == "ingested" and answer["outcome"] == "created"
    assert backend.codes() == ["operation_removed"]
    backend.index_next()
    backend.index_next()
    assert backend.codes() == ["operation_removed"]


# ── code is judged against its own commit's contract ─────────────────────────

ROUTES = [("GET", "/api/pets"), ("POST", "/api/pets"), ("GET", "/api/pets/{id}"), ("DELETE", "/api/pets/{id}")]


def routes_of(*pairs: tuple[str, str]) -> dict:
    return {"framework": "laravel", "root": None, "notes": [], "routes": [
        {"method": method, "path": path, "action": f"PetController@{method.lower()}", "file": "routes/api.php", "line": 1,
         "name": None, "middleware": []} for method, path in pairs]}


@pytest.mark.parametrize("kind", ["repo_path", "generated"])
def test_code_is_judged_against_its_own_commits_contract(backend, kind):
    store = backend.contracts.store
    if kind == "generated":
        source = store.create_source("backend", "generated", "Orders", {})
        store.attach(source["source_id"], "web", "consumer")
    else:
        source = store.list_sources(project_id="backend")[0]
    provider = store.attach(source["source_id"], "backend", "provider")
    # b drops GET /owners from the code and the contract; c, read before b is ready, brings it back.
    documents = {"a": with_operations("/owners"), "b": contract(), "c": with_operations("/owners")}

    def commit(letter: str) -> str:
        sha = backend.commit(letter, documents[letter] if kind == "repo_path" else None)
        if kind == "generated":
            backend.contracts.receive_generated("backend", "Orders", sha, json.dumps(documents[letter]).encode())
        return sha

    shas = [commit(letter) for letter in "abc"]
    backend.routes[backend.revision_id(shas[0])] = routes_of(*ROUTES, ("GET", "/api/owners"))
    backend.routes[backend.revision_id(shas[1])] = routes_of(*ROUTES)
    backend.index_next()
    backend.index_next()
    assert [event["kind"] for event in backend.events()] == ["contract", "contract"], "no code finding about /owners"

    report = backend.contracts.conformance(provider["attachment_id"], backend.revision_id(shas[1]),
                                           routes_loader=lambda _p, revision_id: {**routes_of(*ROUTES), "revision_id": revision_id})
    assert report["version"]["operation_count"] == 4
    assert not any("/owners" in json.dumps(finding) for finding in report["findings"])
