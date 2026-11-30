"""Release gate: deployed baseline resolution.

Contract: .archcore/release/release-readiness-gate.spec.md (clauses 2–4, 20, F2–F3)
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from release.baseline import BaselineUnresolved, resolve_baseline
from release.store import ReleaseStore

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
SHA_A, SHA_B, SHA_C, SHA_D = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)


class FakeRegistry:
    """Ready revisions by commit, and running containers per environment."""

    def __init__(self, ready: dict[str, str], running: list[tuple[str, str]]):
        self.ready, self.running = ready, running

    def get(self, project_id, commit_sha):
        if commit_sha in self.ready:
            return {"revision_id": self.ready[commit_sha], "state": "ready"}
        return {"commit_sha": commit_sha, "state": "awaiting_source"}

    def running_deployments(self, project_id, commit_sha=None):
        return [{"project_id": project_id, "environment": env, "commit_sha": sha, "service": "web"}
                for env, sha in self.running]


@pytest.fixture
def store(tmp_path):
    return ReleaseStore(tmp_path / "release.sqlite")


def test_baseline_precedence_and_ambiguity(store):
    registry = FakeRegistry(
        ready={SHA_A: "rev_" + "1" * 32, SHA_B: "rev_" + "2" * 32, SHA_C: "rev_" + "3" * 32},
        running=[("production", SHA_C), ("production", SHA_C), ("staging", SHA_A), ("staging", SHA_D)])

    def resolve(environment, requested=None):
        return resolve_baseline("pizza", environment, requested=requested, store=store, registry=registry)

    # Clause 4: no request, nothing recorded -> the one commit running in the environment.
    deployed = resolve("production")
    assert (deployed["commit_sha"], deployed["source"], deployed["revision_id"]) == (SHA_C, "deployment", "rev_" + "3" * 32)

    # Clause 20: an operator records a baseline with user and time.
    recorded = store.record_baseline("pizza", "production", SHA_B, user="user-1", now=NOW)
    assert recorded == {"project_id": "pizza", "environment": "production", "commit_sha": SHA_B,
                        "user": "user-1", "recorded_at": NOW.isoformat()}
    assert store.baseline("pizza", "production")["commit_sha"] == SHA_B
    assert store.baseline("pizza", "staging") is None

    # Clause 3: a recorded baseline wins over the running deployment.
    chosen = resolve("production")
    assert (chosen["commit_sha"], chosen["source"], chosen["recorded_by"]) == (SHA_B, "recorded", "user-1")

    # Clause 2: a baseline named in the request wins over both.
    named = resolve("production", requested=SHA_A)
    assert (named["commit_sha"], named["source"]) == (SHA_A, "request")

    # A baseline commit that is not indexed resolves, without a revision.
    unindexed = resolve("production", requested=SHA_D)
    assert (unindexed["commit_sha"], unindexed["revision_id"]) == (SHA_D, None)

    # F3: several commits running and nothing named or recorded.
    with pytest.raises(BaselineUnresolved) as ambiguous:
        resolve("staging")
    assert ambiguous.value.reason == "baseline_ambiguous"
    assert ambiguous.value.deployed_commits == [SHA_A, SHA_D]

    # A recorded baseline settles an ambiguous environment.
    store.record_baseline("pizza", "staging", SHA_A, user="user-2", now=NOW)
    assert resolve("staging")["source"] == "recorded"

    # F2: nothing named, recorded or running.
    with pytest.raises(BaselineUnresolved) as unknown:
        resolve("qa")
    assert unknown.value.reason == "baseline_unknown"

    # Bad input is refused, not guessed.
    for bad in ({"environment": "prod env"}, {"environment": "production", "requested": "main"}):
        with pytest.raises(ValueError):
            resolve(**bad)
    with pytest.raises(ValueError):
        store.record_baseline("pizza", "production", "HEAD", user="user-1")
    with pytest.raises(ValueError):
        store.record_baseline("pizza", "production", SHA_A, user="")
