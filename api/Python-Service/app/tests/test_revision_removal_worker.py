"""Removing a revision no longer waits for an unrelated project's long indexing job."""

import fcntl
import threading

import pytest

from code_quality import revision_deletion
from code_quality.revision_deletion import RevisionBusy, _take_worker_lock
from telemetry.registry import SnapshotRegistry


@pytest.fixture
def registry(tmp_path):
    registry = SnapshotRegistry(tmp_path / "registry")
    with registry._connect() as db:
        db.execute("INSERT INTO index_jobs(project_id,commit_sha,state) VALUES('web','ref_web','running')")
        db.execute("INSERT INTO index_jobs(project_id,commit_sha,state) VALUES('orders','ref_orders','queued')")
    return registry


@pytest.fixture
def worker(tmp_path):
    """The index worker holding the global lock."""
    holder = open(tmp_path / "worker.lock", "a")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    yield holder, tmp_path / "worker.lock"
    holder.close()


def _handle(path):
    return open(path, "a")


def test_a_free_lock_is_taken(registry, tmp_path):
    with _handle(tmp_path / "free.lock") as handle:
        assert _take_worker_lock(registry, "orders", "ref_orders", handle) is True


def test_another_projects_running_job_does_not_block_removal(registry, worker):
    _holder, path = worker
    with _handle(path) as handle:
        # The running job is web's: it never touches orders' data, so removal goes on without the lock.
        assert _take_worker_lock(registry, "orders", "ref_orders", handle, wait=0) is False
    assert registry.running_jobs() == [("web", "ref_web")], "the unrelated job is left alone"


def test_the_revisions_own_running_job_is_cancelled_and_waited_for(registry, worker):
    holder, path = worker
    with registry._connect() as db:
        db.execute("UPDATE index_jobs SET state='running' WHERE project_id='orders'")
        db.execute("UPDATE index_jobs SET state='queued' WHERE project_id='web'")
    stopped = threading.Event()

    def stop_the_job(_seconds):
        # The worker sees the cancellation between batches and releases the lock.
        with registry._connect() as db:
            assert db.execute("SELECT state FROM index_jobs WHERE project_id='orders'").fetchone()[0] == "cancelled"
        fcntl.flock(holder, fcntl.LOCK_UN)
        stopped.set()

    with _handle(path) as handle:
        assert _take_worker_lock(registry, "orders", "ref_orders", handle, wait=5, sleep=stop_the_job) is True
    assert stopped.is_set()


def test_a_job_that_does_not_stop_in_time_is_reported(registry, worker):
    _holder, path = worker
    with registry._connect() as db:
        db.execute("UPDATE index_jobs SET state='running' WHERE project_id='orders'")
    with _handle(path) as handle, pytest.raises(RevisionBusy, match="is stopping"):
        _take_worker_lock(registry, "orders", "ref_orders", handle, wait=0.05, sleep=lambda _s: None)


def test_the_wait_is_bounded():
    assert 0 < revision_deletion.WORKER_STOP_WAIT_SECONDS <= 120
