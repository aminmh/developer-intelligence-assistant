"""SCIP and language servers run after a revision is ready and add to its symbol graph
(.archcore/knowledge-base/staged-indexing.spec.md clauses 5-12, F2)."""

import io
import time
import zipfile
from types import SimpleNamespace

import pytest

import index.reference_stage as reference_stage
from inspection.service import InspectionService
from lsp import export_store, jobs
from telemetry.registry import EMBEDDINGS, REFERENCES, SnapshotRegistry
from telemetry.snapshot import Snapshot
from telemetry.source import SourceService
from tests.test_git_source import MemoryStorage

COMMITS = ["a" * 40, "b" * 40]
CALLER, CALLEE, OTHER = "App\\Order::pay", "App\\Mail::send", "App\\Mail::log"


def _zip(**extra):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as bundle:
        for name, text in {"app/Order.php": "<?php class Order {}", **extra}.items():
            bundle.writestr(name, text)
    return data.getvalue()


def _definition(fqn, origin):
    owner, name = fqn.split("::")
    return {"kind": "method", "fqn": fqn, "name": name, "owner": owner, "file": "app/Order.php", "line": 3, "origin": origin}


def _call(target, origin):
    owner, member = target.split("::")
    return {"scope": CALLER, "kind": "method_call", "to_fqn": owner, "to_member": member, "file": "app/Order.php",
            "line": 5, "origin": origin}


def _export(origin="lsp", targets=(CALLEE,), **extra):
    return {"definitions": [_definition(fqn, origin) for fqn in (CALLER, CALLEE, OTHER)],
            "references": [_call(target, origin) for target in targets], **extra}


class MemoryGraph:
    """The symbol graph's writes with Neo4j's MERGE semantics."""

    def __init__(self):
        self.nodes, self.edges, self.coverage, self.down = {}, {}, {}, False

    def upsert_nodes(self, rows, keep_known=False):
        if self.down:
            return 0
        for row in rows:
            if not (keep_known and row["id"] in self.nodes):
                self.nodes.setdefault(row["id"], {}).update(row["properties"])
        return len(rows)

    def existing_ids(self, ids):
        return set(ids) & set(self.nodes)

    def upsert_references(self, rows):
        for row in rows:
            self.edges[row["source_id"], row["target_id"], row["kind"]] = row["origin"]
        return len(rows)

    def upsert_declaration_relations(self, rows):
        return len(rows)

    def upsert_coverage(self, _collection, producers):
        self.coverage = producers

    def delete_parser_references(self, _collection):
        self.edges = {key: origin for key, origin in self.edges.items() if origin != "php-parser"}

    def calls(self):
        return {(self.nodes[target]["fqn"], origin) for (_source, target, _kind), origin in self.edges.items()}


class Servers:
    """The language-server registry; ``run`` plays one run of the driver."""

    def __init__(self):
        self.runs, self.run = [], lambda **_run: {"status": "complete", **_export(), "reuse": {
            "files": {"app/Order.php": "f" * 64}, "queried": [CALLEE], "references": []}}

    def index_languages(self):
        return ["php"]

    def adapter(self, _language):
        return SimpleNamespace(extensions=[".php"])

    def index_workspace(self, _language, _root, previous=None, **run):
        self.runs.append({"previous": previous, "spent": run["spent"]})
        return self.run(**run)


@pytest.fixture
def world(tmp_path, monkeypatch):
    registry, graph, servers = SnapshotRegistry(tmp_path / "registry"), MemoryGraph(), Servers()
    world = SimpleNamespace(registry=registry, graph=graph, servers=servers, target=None)

    def core(_workspace, snapshot, force_reindex=False):
        InspectionService(graph).index("", snapshot.key, snapshot=snapshot,
                                       exported=_export("php-parser", (CALLEE, OTHER)))
        return {"chunk_count": 1, "ingested": 1, "graph_nodes": 1, "missing": 1}

    monkeypatch.setenv("LSP_EXPORT_DIR", str(tmp_path / "exports"))
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: registry)
    monkeypatch.setattr("inspection.service.InspectionGraph", lambda: graph)
    monkeypatch.setattr(jobs, "_registry", lambda _registry=None: servers)
    monkeypatch.setattr("analyzer_worker.settings.ExternalAnalyzerSettingsStore", lambda: SimpleNamespace(get=lambda _p: {}))
    monkeypatch.setattr("analyzer_worker.settings.effective_worker_target", lambda _settings: world.target)
    monkeypatch.setattr(reference_stage, "ASK_SECONDS", 0.01)
    world.service = SourceService(registry, MemoryStorage(), indexer=core)

    def index(commit=COMMITS[0], **files):
        world.service.upload_git_snapshot("shop", commit, _zip(**{"version.txt": commit, **files}))
        assert world.service.process_one()

    def stage(commit=COMMITS[0], name=REFERENCES):
        stages = registry.index_stages()[registry.get("shop", commit)["revision_id"]]
        return next(stage for stage in stages if stage["stage"] == name)

    def find(commit=COMMITS[0]):
        assert registry.claim_stage() == ("shop", commit, REFERENCES)
        reference_stage.find_references(registry, world.service.storage, "shop", commit)
        return stage(commit)

    world.index, world.stage, world.find = index, stage, find
    return world


def _stopped_by(world, arrive, *, done=3, total=10):
    """A run that is told to stop while it works: it reports, ``arrive`` happens, and it returns what it has."""
    def run(control, **_run):
        time.sleep(0.02)
        assert control(done, total)
        arrive()
        time.sleep(0.02)
        assert control(done + 1, total) is False
        return {"status": "partial", "limits_reached": ["stopped"], **_export(), "reuse": {
            "files": {"app/Order.php": "f" * 64}, "queried": [CALLEE], "references": []}}
    return run


def _next_commit(world):
    world.service.upload_git_snapshot("shop", COMMITS[1], _zip(**{"version.txt": "next"}))


def test_ready_queues_references_then_embeddings(world):
    world.index()
    assert world.registry.get("shop", COMMITS[0])["state"] == "ready" and world.servers.runs == []
    assert world.stage()["state"] == world.stage(name=EMBEDDINGS)["state"] == "pending"
    assert world.registry.claim_stage()[2] == REFERENCES
    world.registry.end_stage("shop", COMMITS[0], REFERENCES, "complete")
    assert world.registry.claim_stage()[2] == EMBEDDINGS


def test_the_source_a_killed_run_left_behind_is_removed(world):
    left = world.registry.root / "references_killed"
    (left / "app").mkdir(parents=True)
    world.index()
    world.find()
    assert not list(world.registry.root.glob("references_*"))


def test_complete_coverage_replaces_parser_references(world):
    world.index()
    assert world.graph.calls() == {(CALLEE, "php-parser"), (OTHER, "php-parser")}
    assert world.find()["state"] == "complete"
    assert world.graph.calls() == {(CALLEE, "lsp")}, "the call the language server did not confirm is gone"
    assert world.graph.coverage == {"lsp": {"status": "complete", "languages": ["php"], "replaced_parser": ["php"]}}


def test_partial_coverage_adds_references_and_keeps_the_parsers(world):
    world.index()
    world.servers.run = lambda **_run: {"status": "partial", "limits_reached": ["run_timeout"], **_export()}
    stage = world.find()
    assert (stage["state"], stage["error"]) == ("partial", None)
    assert world.graph.calls() == {(CALLEE, "lsp"), (OTHER, "php-parser")}
    assert world.graph.coverage["lsp"] == {"status": "partial", "languages": ["php"]}
    assert world.registry.references_gap(world.registry.get("shop", COMMITS[0])["revision_id"]) is None


def test_core_stops_language_servers_and_stores_export(world):
    world.index()
    world.servers.run = _stopped_by(world, lambda: _next_commit(world))
    stage = world.find()
    assert (stage["state"], stage["done"], stage["total"]) == ("pending", 4, 10)
    assert (CALLEE, "lsp") in world.graph.calls(), "what the run found is in the graph"
    sha = world.registry.get("shop", COMMITS[0])["source_archive_sha256"]
    assert export_store.load_export(sha)["languages"]["php"]["queried"] == [CALLEE]
    assert world.registry.claim_job() == ("shop", COMMITS[1])


def test_run_timeout_spans_runs(world):
    world.index()
    world.servers.run = _stopped_by(world, lambda: _next_commit(world))
    world.find()
    world.registry.cancel_index("shop", COMMITS[1])
    world.servers.run = Servers().run
    assert world.find()["state"] == "complete"
    first, second = world.servers.runs
    assert first == {"previous": None, "spent": 0} and second["spent"] >= 0.02
    assert second["previous"]["queried"] == [CALLEE], "the second run goes on from the first one's export"


def test_references_failure_keeps_ready_and_parser_references(world):
    world.index()
    world.servers.run = lambda **_run: {"status": "unavailable", "reason": "Language server could not start"}
    stage = world.find()
    assert stage["state"] == "failed" and stage["error"] == "php: Language server could not start"
    row = world.registry.get("shop", COMMITS[0])
    assert row["state"] == "ready" and world.registry.references_gap(row["revision_id"]) == "failed"
    assert world.graph.calls() == {(CALLEE, "php-parser"), (OTHER, "php-parser")}
    assert world.registry.claim_stage()[2] == REFERENCES, "the first retries come at once"


def test_a_run_whose_result_was_lost_is_repeated_with_its_full_time(world):
    world.index()
    world.graph.down = True
    assert world.find()["state"] == "failed"
    world.graph.down = False
    assert world.find()["state"] == "complete"
    assert [run["spent"] for run in world.servers.runs] == [0, 0]


def test_cancel_keeps_what_was_found(world):
    world.index()
    world.servers.run = _stopped_by(world, lambda: world.registry.cancel_index("shop", COMMITS[0]))
    stage = world.find()
    assert (stage["state"], stage["error"]) == ("partial", "cancelled")
    assert (CALLEE, "lsp") in world.graph.calls()
    row = world.registry.get("shop", COMMITS[0])
    assert row["state"] == "ready" and world.registry.references_gap(row["revision_id"]) == "stopped"


def test_a_stopped_revision_goes_on_where_it_stopped(world):
    world.index()
    revision_id = world.registry.get("shop", COMMITS[0])["revision_id"]
    world.servers.run = _stopped_by(world, lambda: world.registry.cancel_index("shop", COMMITS[0]))
    world.find()
    assert world.registry.claim_stage() is None, "a stopped stage waits for the user"
    assert world.registry.continue_index("shop", COMMITS[0]) is True
    assert world.registry.references_gap(revision_id) == "pending"
    world.servers.run = Servers().run
    assert world.find()["state"] == "complete"
    second = world.servers.runs[1]
    assert second["spent"] > 0 and second["previous"]["queried"] == [CALLEE]
    assert world.registry.references_gap(revision_id) is None


def test_a_revision_without_a_language_server_or_scip_language_is_complete(world):
    world.servers.index_languages = lambda: []
    world.index()
    assert world.find()["state"] == "complete" and world.servers.runs == []


def test_missing_source_is_reported(world):
    world.index()
    with world.registry._connect() as db:
        db.execute("UPDATE snapshots SET archive_key=NULL")
    assert "no longer stored" in world.find()["error"]


def test_an_older_revision_is_not_the_base_for_the_next_one(world):
    world.index()
    world.index(COMMITS[1])
    world.find(COMMITS[1])
    world.registry.end_stage(*world.registry.claim_stage(), "complete")   # the newer revision's embeddings
    world.find()
    newest = world.registry.get("shop", COMMITS[1])
    assert export_store.previous_export("shop")["revision_id"] == newest["revision_id"]


# --- analyzer worker ------------------------------------------------------------------------------------

def test_a_worker_job_goes_on_while_core_runs(world, monkeypatch):
    world.index()
    calls = []

    def worker(archive, _identity, latest=True):
        calls.append(len(archive))
        if len(calls) == 1:
            _next_commit(world)
        time.sleep(0.2)
        return {"status": "complete", "languages": {"php": {"status": "complete"}}, **_export()}

    monkeypatch.setattr(jobs, "worker_export", worker)
    assert world.find()["state"] == "pending", "the stage gives way to the new commit"
    world.registry.cancel_index("shop", COMMITS[1])
    assert world.find()["state"] == "complete"
    assert len(calls) == 1 and world.graph.calls() == {(CALLEE, "lsp")} and world.servers.runs == []


def test_scip_adds_references_and_its_failure_does_not_stop_language_servers(world, monkeypatch):
    world.index(**{"web/app.ts": "export const a = 1"})
    world.target = {"source_transfer_consent": True}
    monkeypatch.setattr(jobs, "worker_export", lambda *_a, **_k: None)
    answers = [RuntimeError("worker is down"),
               {**_export("scip", (OTHER,)), "languages": {"typescript": {"status": "complete"}}}]

    def scip(*_args):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("analyzer_worker.index_jobs.run_scip_job", scip)
    failed = world.find()
    assert failed["state"] == "failed" and "SCIP: worker is down" in failed["error"]
    assert world.graph.coverage["scip"] == {"status": "unavailable", "languages": ["typescript"]}
    assert world.graph.coverage["lsp"]["status"] == "complete"

    assert world.find()["state"] == "complete"
    assert world.graph.calls() == {(CALLEE, "lsp"), (OTHER, "scip")}
    assert world.graph.coverage["scip"] == {"status": "complete", "languages": ["typescript"]}
    assert len(world.servers.runs) == 1, "only SCIP is tried again"


def test_what_the_parser_knows_of_a_definition_stays(world):
    """SCIP gives the name's own line as the end when an index has no enclosing range, and has no kind `interface`."""
    snapshot = Snapshot("shop", COMMITS[0], "d" * 64)
    method = {**_definition(CALLER, "tree-sitter"), "line": 10, "end_line": 60, "visibility": "private"}
    shape = {"kind": "interface", "fqn": "src\\Shape", "name": "Shape", "file": "src/shape.ts", "line": 1, "end_line": 9,
             "origin": "tree-sitter"}
    service = InspectionService(world.graph)
    service.index("", snapshot.key, snapshot=snapshot, exported={"definitions": [method, shape], "references": []})
    before = {key: dict(properties) for key, properties in world.graph.nodes.items()}
    use = {"scope": CALLER, "kind": "instanceof", "to_fqn": "src\\Shape", "file": "app/Order.php", "line": 12, "origin": "scip"}
    service.add_references(snapshot, {
        "definitions": [{**_definition(CALLER, "scip"), "line": 10, "end_line": 10},
                        {**shape, "kind": "class", "end_line": 1, "origin": "scip"}, _definition(CALLEE, "scip")],
        "references": [_call(CALLEE, "scip"), use]}, {})

    assert {key: world.graph.nodes[key] for key in before} == before
    added, = [properties for key, properties in world.graph.nodes.items() if key not in before]
    assert added["fqn"] == CALLEE and added["origin"] == "scip", "only what the parser missed is new"
    assert world.graph.calls() == {(CALLEE, "scip"), ("src\\Shape", "scip")}


def test_known_nodes_are_only_added_to_in_neo4j():
    from inspection.graph import InspectionGraph

    sent = []
    graph = InspectionGraph()
    graph._store = SimpleNamespace(structured_query=lambda query, param_map: sent.append(query) or [{"count": 1}])
    graph.upsert_nodes([{"id": "a", "properties": {}}], keep_known=True)
    graph.upsert_nodes([{"id": "a", "properties": {}}])
    assert "ON CREATE SET s += row.properties" in sent[0] and "ON CREATE" not in sent[1]


def _worker(world, monkeypatch, *answers):
    """The project has an analyzer worker that gives these answers in turn; an exception is one that failed."""
    asked = []

    def run(*_args, **_kwargs):
        asked.append(1)
        answer = answers[len(asked) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    world.target = {"source_transfer_consent": True}
    monkeypatch.setattr("analyzer_worker.index_jobs.run_lsp_job", run)
    return asked


WORKER_ANSWER = {"status": "complete", "languages": {"php": {"status": "complete"}}, **_export()}


def test_a_worker_that_was_down_is_asked_again(world, monkeypatch):
    world.index()
    asked = _worker(world, monkeypatch, ConnectionError("worker restarts"), WORKER_ANSWER)
    world.servers.run = lambda **_run: {"status": "unavailable", "reason": "not enough memory"}
    failed = world.find()
    assert failed["state"] == "failed" and "not enough memory" in failed["error"]
    assert len(asked) == len(world.servers.runs) == 1, "this process takes over"
    assert world.find()["state"] == "complete"
    assert len(asked) == 2 and len(world.servers.runs) == 1 and world.graph.calls() == {(CALLEE, "lsp")}


def test_a_run_begun_here_goes_on_here_after_the_worker_failed(world, monkeypatch):
    world.index()
    asked = _worker(world, monkeypatch, ConnectionError("worker restarts"), WORKER_ANSWER)
    world.servers.run = _stopped_by(world, lambda: _next_commit(world))
    assert world.find()["state"] == "pending"
    world.registry.cancel_index("shop", COMMITS[1])
    world.servers.run = Servers().run
    assert world.find()["state"] == "complete"
    assert len(asked) == 1 and world.servers.runs[1]["spent"] > 0


# --- embeddings made before the references moved ----------------------------------------------------------

def test_former_references_are_the_ones_chunk_texts_named(world):
    identity = {"project_id": "shop", "source_archive_sha256": "d" * 64}
    parsed = [_call(OTHER, "php-parser")]
    assert jobs.former_references(parsed, identity) is None
    stored = {**_call(CALLEE, "lsp"), "target": CALLEE}
    for status, expected in (("partial", [*parsed, stored]), ("complete", [stored])):
        export_store.store_export("d" * 64, identity, {"languages": {"php": {"status": status}}, "reuse": {
            "php": {"files": {}, "queried": [], "references": [stored]}}})
        assert jobs.former_references(parsed, identity) == expected
