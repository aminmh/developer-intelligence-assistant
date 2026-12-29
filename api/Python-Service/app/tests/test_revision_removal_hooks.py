"""Features register what goes with a revision and what must stay (index/revision_removal.py, telemetry/retention.py)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from telemetry.registry import SnapshotRegistry
from telemetry.snapshot import Snapshot


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """Two indexed revisions, each with an assessment report, over empty vector, graph and object stores."""
    import main  # noqa: F401 — registers the features, as the running app does
    from code_quality.service import ReportStore
    from index import revision_removal

    registry, reports, deleted = SnapshotRegistry(tmp_path / "registry"), ReportStore(tmp_path / "reports.sqlite"), []
    monkeypatch.setattr(revision_removal, "default_registry", lambda: registry)
    monkeypatch.setattr("code_quality.service.ReportStore", lambda: reports)
    monkeypatch.setattr(revision_removal, "_remove_runtime", lambda *_args: None)
    monkeypatch.setattr(revision_removal, "_delete_graph_in_batches", lambda *_args: None)
    monkeypatch.setattr("index.llamaindex_layer.CodePropertyGraph", lambda: SimpleNamespace(
        _get_qdrant=lambda: SimpleNamespace(get_collections=lambda: SimpleNamespace(collections=[])),
        _get_graph_store=object))
    monkeypatch.setattr("index.storage.storage", SimpleNamespace(
        _get_client=lambda: SimpleNamespace(list_objects=lambda *_a, **_k: []), tus_bucket="b",
        delete_snapshot_archive=deleted.append))
    revisions = []
    for digit in "ab":
        snapshot = Snapshot("shop", digit * 40, digit * 64)
        registry.register(snapshot)
        revisions.append(registry.get("shop", snapshot.reference)["revision_id"])
        with reports._connect() as db:
            db.execute("INSERT INTO assessment_reports VALUES(?, 'shop', ?, '2026-12-25', '{}')", (digit, revisions[-1]))
    return SimpleNamespace(registry=registry, reports=reports, revisions=revisions)


def _reported(shop):
    with shop.reports._connect() as db:
        return {row[0] for row in db.execute("SELECT revision_id FROM assessment_reports")}


def test_each_feature_removes_its_data_and_a_failure_keeps_the_revision(shop, monkeypatch):
    from index import revision_removal

    old, kept = shop.revisions
    monkeypatch.setattr(revision_removal, "_removers", dict(revision_removal._removers))
    assert "assessment" in revision_removal._removers
    attempts = []

    def fails_once(project_id, revision_id):
        attempts.append((project_id, revision_id))
        if len(attempts) == 1:
            raise OSError("disk full")

    revision_removal.remove_with_revision("another-feature", fails_once)
    with pytest.raises(OSError, match="disk full"):
        revision_removal.remove_revision("shop", old)
    assert shop.registry.get_by_revision_id("shop", old)["state"] == "deleting"  # still listed, so it is retried

    assert revision_removal.remove_revision("shop", old) is True
    assert attempts == [("shop", old)] * 2
    assert shop.registry.get_by_revision_id("shop", old) is None
    assert _reported(shop) == {kept} and shop.registry.get_by_revision_id("shop", kept)


def test_removal_covers_the_ui_map_of_every_application_folder():
    """The core deletes the names the UI map is written under, so no module has to be on (revision-removal clause 2)."""
    from index.revision_removal import _delete_graph_in_batches
    from telemetry.snapshot import ui_graph_collection

    asked, revision = [], "rev_" + "a" * 32
    store = SimpleNamespace(structured_query=lambda query, param_map: asked.append((query, param_map)) or [{"removed": 0}])
    _delete_graph_in_batches(store, ["snapshot_x"], "shop", revision)
    [(query, params)] = asked
    assert params["collections"] == ["snapshot_x", ui_graph_collection("shop", revision)]
    assert "n.collection STARTS WITH $ui_folders" in query
    assert ui_graph_collection("shop", revision, "apps/admin").startswith(params["ui_folders"])
    assert not ui_graph_collection("shop-2", revision, "apps/admin").startswith(params["ui_folders"])


def test_retention_keeps_reported_and_held_revisions_through_their_features(shop, monkeypatch):
    import telemetry.retention as retention

    monkeypatch.setattr("handoff.store.store_path", lambda: shop.registry.root / "none.sqlite")
    reported = "Has a Code Quality assessment report."
    assert {reason for reason, _ in retention._keepers.values()} == {reported, "Held for a project handoff.",
                                                                         "The live version, chosen under Linked repositories."}
    assert retention._kept_for_modules("shop") == {revision: [reported] for revision in shop.revisions}
    assert retention._kept_for_modules("other") == {}


def test_unreadable_reports_pause_cleanup_of_the_project_but_finish_interrupted_removals(shop, monkeypatch):
    import telemetry.retention as retention

    monkeypatch.setattr("handoff.store.store_path", lambda: shop.registry.root / "none.sqlite")
    with shop.registry._connect() as db:
        db.execute("UPDATE snapshots SET state='ready'")
        db.execute("UPDATE snapshots SET state='deleting' WHERE revision_id=?", (shop.revisions[0],))
    with shop.reports._connect() as db:
        db.execute("DROP TABLE assessment_reports")
    policy = SimpleNamespace(get=lambda _key, default=None: default)

    plan = retention.plan_cleanup(registry=shop.registry, store=policy)
    assert [row["revision_id"] for row in plan["shop"]] == [shop.revisions[0]]


def test_removal_stops_background_stage(shop, monkeypatch):
    """The worker looks for this revision's references: it is told to stop, and removal goes on once it has."""
    import fcntl

    from index import revision_removal

    registry, reference = shop.registry, "a" * 40
    registry.finish_job("shop", reference, success=True, embeddings=(0, 5))
    with (registry.root / "index-worker.lock").open("a") as worker:
        fcntl.flock(worker, fcntl.LOCK_EX)
        assert registry.claim_stage() == ("shop", reference, "references")

        def worker_sees_it(_seconds):
            assert registry.advance_stage("shop", reference, "references", done=1, total=5) == "stop"
            fcntl.flock(worker, fcntl.LOCK_UN)

        monkeypatch.setattr(revision_removal._take_worker_lock, "__kwdefaults__", {"wait": 5, "sleep": worker_sees_it})
        assert revision_removal.remove_revision("shop", shop.revisions[0]) is True
    with registry._connect() as db:
        assert db.execute("SELECT count(*) FROM index_stages").fetchone()[0] == 0
