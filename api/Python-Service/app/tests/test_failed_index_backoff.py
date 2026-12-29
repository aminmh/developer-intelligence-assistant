"""A revision whose indexing keeps failing is not re-queued at every sync (skiplanner-web failed 82 times)."""

import tempfile
from pathlib import Path

import pytest

from telemetry.registry import RETRY_MAX_MINUTES, SnapshotRegistry, retry_delay_minutes
from telemetry.source import SourceService
from tests.test_git_source import MemoryStorage, archive


def test_the_pause_grows_and_is_capped():
    assert [retry_delay_minutes(n) for n in (1, 2)] == [0, 0]
    assert [retry_delay_minutes(n) for n in (3, 4, 5, 6)] == [10, 20, 40, 80]
    assert retry_delay_minutes(8) == 320
    assert retry_delay_minutes(9) == RETRY_MAX_MINUTES == retry_delay_minutes(82) == 360


@pytest.fixture
def world():
    with tempfile.TemporaryDirectory() as temp:
        registry = SnapshotRegistry(Path(temp) / "registry")
        service = SourceService(registry, MemoryStorage(), indexer=lambda *_a, **_k: {})
        yield registry, service


def _fail_again(registry, commit, times):
    for _ in range(times):
        assert registry.claim_job() == ("shop", commit)
        registry.finish_job("shop", commit, success=False)
        registry.queue_source_index("shop", commit)


def _age(registry, commit, minutes):
    with registry._connect() as db:
        db.execute("UPDATE index_jobs SET updated_at=datetime('now', ?) WHERE project_id='shop' AND commit_sha=?",
                   (f"-{minutes} minutes", commit))


def test_a_repeated_failure_waits_before_the_next_sync_queues_it(world):
    registry, service = world
    commit = "a" * 40
    service.upload_git_snapshot("shop", commit, archive())
    _fail_again(registry, commit, 2)            # the first two failures retry at once
    assert registry.claim_job() == ("shop", commit)
    registry.finish_job("shop", commit, success=False)   # third failure: attempts == 3

    assert registry.queue_source_index("shop", commit) is False, "paused for 10 minutes"
    assert registry.get("shop", commit)["state"] == "failed"
    assert registry.claim_job() is None

    _age(registry, commit, 11)
    assert registry.queue_source_index("shop", commit) is True
    assert registry.claim_job() == ("shop", commit)


def test_a_person_can_still_re_index_at_once(world):
    registry, service = world
    commit = "b" * 40
    service.upload_git_snapshot("shop", commit, archive())
    _fail_again(registry, commit, 2)
    registry.claim_job()
    registry.finish_job("shop", commit, success=False)
    assert registry.queue_source_index("shop", commit) is False

    assert registry.queue_reindex("shop", commit) == "queued"


def test_a_cancelled_revision_is_not_paused(world):
    registry, service = world
    commit = "c" * 40
    service.upload_git_snapshot("shop", commit, archive())
    for _ in range(4):
        registry.claim_job()
        registry.cancel_index("shop", commit)
        registry.finish_job("shop", commit, success=False)
        assert registry.queue_source_index("shop", commit) is True


def _run_stage(registry, commit, state, **kwargs):
    assert registry.claim_stage() == ("shop", commit, "embeddings")
    registry.end_stage("shop", commit, "embeddings", state, **kwargs)


def test_embeddings_stage_backs_off(world):
    registry, service = world
    commit = "d" * 40
    service.upload_git_snapshot("shop", commit, archive())
    registry.claim_job()
    registry.finish_job("shop", commit, success=True, embeddings=(0, 5))
    registry.end_stage(*registry.claim_stage(), "complete")   # references come first
    for _ in range(3):
        _run_stage(registry, commit, "failed", error="model stopped")
    assert registry.claim_stage() is None, "paused for 10 minutes, and the revision stays usable"
    assert registry.get("shop", commit)["state"] == "ready"

    with registry._connect() as db:
        db.execute("UPDATE index_stages SET updated_at=datetime('now', '-11 minutes')")
    _run_stage(registry, commit, "failed", error="daily limit", progressed=True)
    _run_stage(registry, commit, "complete")       # a run that made embeddings starts the pauses again
    assert registry.claim_stage() is None
