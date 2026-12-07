"""Release gate branch input (.archcore/release/release-gate-branch-input.spec.md)."""
from __future__ import annotations

import pytest

from release.branches import BranchUnknown, newest_on_branch, validate_branch_name

A, B, C, D = "a" * 40, "b" * 40, "c" * 40, "d" * 40


def _row(sha, branch, committed_at, *, state="ready", kind="git", created_at="2026-12-01 10:00:00.000000"):
    return {"commit_sha": sha, "revision_id": f"rev_{sha[:4]}", "state": state, "source_kind": kind, "created_at": created_at,
            "commit": {"branch": branch, "committed_at": committed_at} if branch else None}


class Registry:
    def __init__(self, rows):
        self.rows = rows

    def project_revisions(self, project_id):
        return list(self.rows)


def test_resolve_picks_the_newest_ready_commit_on_the_branch():
    """Clauses 1-2, 6: the newest ready commit revision of the branch, by commit time, with its branch and commit."""
    registry = Registry([
        _row(A, "main", "2026-12-01T10:00:00+00:00"),
        _row(B, "main", "2026-12-03T09:00:00+03:30"),           # 05:30 UTC on Dec 3: newest
        _row(C, "main", "2026-12-04T10:00:00+00:00", state="indexing"),
        _row(D, "feature/x", "2026-12-05T10:00:00+00:00"),
    ])
    assert newest_on_branch(registry, "shop", "main") == {
        "branch": "main", "commit_sha": B, "revision_id": "rev_bbbb", "committed_at": "2026-12-03T09:00:00+03:30"}
    assert newest_on_branch(registry, "shop", "feature/x")["commit_sha"] == D


def test_resolve_orders_by_utc_time_and_then_by_registration():
    registry = Registry([
        _row(A, "main", "2026-12-03T10:00:00+05:00"),            # 05:00 UTC
        _row(B, "main", "2026-12-03T06:00:00+00:00"),            # 06:00 UTC: newest despite the smaller clock text
        _row(C, "main", None and "", created_at="2026-12-09 10:00:00.000000"),
    ])
    assert newest_on_branch(registry, "shop", "main")["commit_sha"] == B
    tie = Registry([_row(A, "main", "2026-12-03T06:00:00Z", created_at="2026-12-03 07:00:00.000000"),
                    _row(B, "main", "2026-12-03T06:00:00Z", created_at="2026-12-03 08:00:00.000000")])
    assert newest_on_branch(tie, "shop", "main")["commit_sha"] == B


def test_resolve_never_returns_working_trees_or_uploads():
    """Constraint: only commit revisions resolve from a branch."""
    registry = Registry([_row("wt_" + "e" * 64, "main", "2026-12-09T10:00:00Z", kind="working_tree"),
                         _row("upload_" + "f" * 32, "main", "2026-12-09T10:00:00Z", kind="upload"),
                         _row(A, "main", "2026-12-01T10:00:00Z")])
    assert newest_on_branch(registry, "shop", "main")["commit_sha"] == A


def test_resolve_reports_an_unknown_branch():
    with pytest.raises(BranchUnknown):
        newest_on_branch(Registry([_row(A, "main", "2026-12-01T10:00:00Z")]), "shop", "release/9")
    assert newest_on_branch(Registry([]), "shop", "main", required=False) is None


def test_resolve_validates_branch_names():
    assert validate_branch_name("feature/x") == "feature/x"
    for bad in ["", "-x", "a..b", "a b", "x/", ".hidden", "x.lock", "a" * 300]:
        with pytest.raises(ValueError):
            validate_branch_name(bad)


# --- the gate read by branch (T2) ----------------------------------------------------------------------

from tests.test_release_gate import HEADERS, REV, SHA_BASE, SHA_CANDIDATE, GateRegistry, gate_client  # noqa: E402,F401


class BranchRegistry(GateRegistry):
    def project_revisions(self, project_id):
        return [_row(SHA_BASE, "main", "2026-12-01T10:00:00Z") | {"revision_id": REV[SHA_BASE]},
                _row(SHA_CANDIDATE, "feature/x", "2026-12-02T10:00:00Z") | {"revision_id": REV[SHA_CANDIDATE]}]


@pytest.fixture
def branch_client(gate_client, monkeypatch):
    from release import http

    monkeypatch.setattr(http, "_registry", lambda: BranchRegistry())
    return gate_client


def _gate(client, **params):
    return client.get("/projects/pizza/release-gate", params={"environment": "production", **params},
                      headers={**HEADERS, "x-release-can-start": "true"})


def test_gate_by_branch_resolves_both_sides_and_names_them(branch_client):
    """Clauses 1-2, 6: each branch resolves to its newest ready commit; the answer names branch and commit."""
    client, _, started = branch_client
    gate = _gate(client, candidate_branch="feature/x", baseline_branch="main").json()
    assert gate["candidate"] == {"commit_sha": SHA_CANDIDATE, "revision_id": REV[SHA_CANDIDATE], "branch": "feature/x"}
    assert gate["baseline"]["commit_sha"] == SHA_BASE and gate["baseline"]["branch"] == "main"
    assert gate["baseline"]["source"] == "branch"
    assert started == [("pizza", REV[SHA_BASE], REV[SHA_CANDIDATE], "u1")]
    assert SHA_CANDIDATE in gate["links"]["panel"] and "feature" not in gate["links"]["panel"], "links carry the commit"


def test_gate_by_branch_refuses_mixed_or_invalid_input(branch_client):
    """Clause 3 and F3 at the API: a side never names both, and a branch name must be valid."""
    client, _, _ = branch_client
    assert _gate(client, candidate=SHA_CANDIDATE, candidate_branch="feature/x").status_code == 422
    assert _gate(client, candidate_branch="feature/x", baseline=SHA_BASE, baseline_branch="main").status_code == 422
    assert _gate(client, candidate_branch="a..b").status_code == 422
    assert _gate(client).status_code == 422


def test_gate_by_branch_with_nothing_recorded_is_incomplete(branch_client):
    """F1 (before on-demand fetching): a branch with no ready revision is `branch_unknown`, never a pass."""
    client, _, started = branch_client
    gate = _gate(client, candidate_branch="release/9").json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "branch_unknown")
    assert gate["candidate"] == {"commit_sha": None, "revision_id": None, "branch": "release/9"} and started == []


# --- the remote head (T3) ------------------------------------------------------------------------------

E = "e" * 40


class HeadRegistry(BranchRegistry):
    """`feature/x` has commit B indexed; its remote head may be B, or a newer E that is queued or absent."""
    states: dict = {}

    def get(self, project_id, commit_sha):
        if commit_sha in self.states:
            return {"commit_sha": commit_sha, "state": self.states[commit_sha],
                    **({"revision_id": "rev_" + "5" * 32} if self.states[commit_sha] == "ready" else {})}
        return super().get(project_id, commit_sha)


@pytest.fixture
def head_client(gate_client, monkeypatch):
    from release import http

    registry = HeadRegistry()
    registry.states = {}
    monkeypatch.setattr(http, "_registry", lambda: registry)
    return gate_client, registry


def test_remote_head_that_is_indexed_is_the_commit(head_client):
    """Clause 4: when the web server reports the remote head and it is indexed, the gate compares exactly it."""
    (client, _, _), registry = head_client
    gate = _gate(client, candidate_branch="feature/x", candidate_head=SHA_CANDIDATE).json()
    assert gate["candidate"]["commit_sha"] == SHA_CANDIDATE and gate["reason"] != "branch_indexing"
    assert gate["candidate"]["branch"] == "feature/x"


def test_remote_head_not_yet_indexed_is_incomplete(head_client):
    """Clause 5: a newer remote head that is still indexing makes the gate `branch_indexing`, never an older pass."""
    (client, _, started), registry = head_client
    registry.states = {E: "indexing"}
    gate = _gate(client, candidate_branch="feature/x", candidate_head=E).json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "branch_indexing")
    assert gate["candidate"] == {"commit_sha": E, "revision_id": None, "branch": "feature/x"} and started == []
    registry.states = {E: "ready"}
    gate = _gate(client, candidate_branch="feature/x", candidate_head=E).json()
    assert gate["candidate"]["commit_sha"] == E and gate["reason"] != "branch_indexing"


def test_remote_head_unreachable_falls_back_with_the_reason(head_client):
    """F2: the newest indexed commit is used, and the answer says the remote could not be read."""
    (client, _, _), _ = head_client
    gate = _gate(client, candidate_branch="feature/x", remote_note="The remote could not be reached.").json()
    assert gate["candidate"]["commit_sha"] == SHA_CANDIDATE
    assert gate["remote_note"] == "The remote could not be reached."


def test_remote_head_route_reports_state_and_starts_one_fetch(tmp_path, monkeypatch):
    """Clauses 4-5 and F1: the head route lists the remote, and fetches an unindexed head once, in the background."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from telemetry import git_source, http as telemetry_http
    from telemetry.registry import SnapshotRegistry

    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    registry = SnapshotRegistry(tmp_path)
    registry.save_git_source("owner-1", "pizza", "acme/shop", "main", "cred-1")
    fetched, listed = [], []

    def inspector(repository, token=None):
        listed.append((repository, token))
        return {"branches": [{"name": "main", "commit": SHA_BASE}, {"name": "feature/x", "commit": E}], "truncated": False}

    class Service(git_source.GitSourceService):
        def fetch_branch(self, user_id, project_id, branch, token=None):
            fetched.append((user_id, project_id, branch, token))

    original = git_source.GitSourceService
    monkeypatch.setattr(git_source, "GitSourceService", lambda *a, **k: Service(registry, sources=object(), inspector=inspector))
    monkeypatch.setattr(telemetry_http, "_start_branch_fetch", lambda work: work())
    app = FastAPI()
    app.include_router(telemetry_http.git_router)
    client = TestClient(app)
    headers = {"x-internal-secret": "s" * 40, "x-user-id": "owner-1"}

    head = client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "feature/x", "token": "t"})
    assert head.json() == {"branch": "feature/x", "head": E, "state": "fetching", "reason": ""}
    assert fetched == [("owner-1", "pizza", "feature/x", "t")] and listed == [("acme/shop", "t")]
    gone = client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "release/9"})
    assert gone.json()["state"] == "missing"

    def unreachable(repository, token=None):
        raise git_source.GitSyncError("git_fetch_failed", "GitHub rejected the request.")

    monkeypatch.setattr(git_source, "GitSourceService", lambda *a, **k: Service(registry, sources=object(), inspector=unreachable))
    down = client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "main"}).json()
    assert down["state"] == "unreachable" and "rejected" in down["reason"]
    assert original is not None


def test_gate_by_branch_status_stays_on_commits(branch_client, tmp_path):
    """Clause 7: a read by branch queues no status of its own; statuses stay on commits, queued at indexing against
    the environment's baseline, and every link the read returns names the resolved commit."""
    from release import http

    client, _, _ = branch_client
    releases = http._release_store()
    gate = _gate(client, candidate_branch="feature/x", baseline_branch="main").json()
    assert releases.pending_statuses() == []
    assert all(SHA_CANDIDATE in link and "feature" not in link for link in [gate["links"]["panel"],
               *(finding.get("link", "") or SHA_CANDIDATE for finding in gate.get("findings") or [])])
    with pytest.raises(ValueError):
        releases.queue_status("pizza", "production", "feature/x")  # the queue itself only takes commits


# --- the branch list (T5) ------------------------------------------------------------------------------

def test_indexed_branches_list_each_branch_newest_commit():
    """Clause 9's indexed half: every branch with a ready commit revision, at its newest commit."""
    from release.branches import indexed_branches

    registry = Registry([_row(A, "main", "2026-12-01T10:00:00Z"), _row(B, "main", "2026-12-02T10:00:00Z"),
                         _row(C, "feature/x", "2026-12-03T10:00:00Z"), _row(D, "old", "2026-12-03T10:00:00Z", state="failed"),
                         _row("wt_" + "e" * 64, "wip", "2026-12-04T10:00:00Z", kind="working_tree")])
    assert indexed_branches(registry, "shop") == [
        {"name": "feature/x", "indexed_commit": C, "committed_at": "2026-12-03T10:00:00Z"},
        {"name": "main", "indexed_commit": B, "committed_at": "2026-12-02T10:00:00Z"}]


def test_indexed_branches_route_reads_with_project_access(branch_client):
    client, _, _ = branch_client
    listed = client.get("/projects/pizza/release-branches", headers=HEADERS)
    assert listed.status_code == 200
    assert [row["name"] for row in listed.json()["branches"]] == ["feature/x", "main"]
    assert client.get("/projects/pizza/release-branches").status_code == 401


# --- fetch modes (Phase 2, T7) -------------------------------------------------------------------------

def test_fetch_mode_ask_answers_branch_not_indexed(head_client):
    """Clause 14: a head the read did not fetch is `branch_not_indexed`, distinct from one being indexed (clause 19)."""
    (client, _, started), registry = head_client
    gate = _gate(client, candidate_branch="feature/x", candidate_head=E).json()
    assert (gate["outcome"], gate["reason"]) == ("incomplete", "branch_not_indexed")
    assert gate["candidate"] == {"commit_sha": E, "revision_id": None, "branch": "feature/x"} and started == []
    fetching = _gate(client, candidate_branch="feature/x", candidate_head=E, fetching="candidate").json()
    assert fetching["reason"] == "branch_indexing", "a head the web server just started fetching is indexing"
    registry.states = {E: "queued"}
    assert _gate(client, candidate_branch="feature/x", candidate_head=E).json()["reason"] == "branch_indexing"


def test_fetch_mode_names_a_missing_git_source(head_client):
    """F1 and clause 18: an unknown branch says whether a Git source exists to fetch it from."""
    (client, _, _), _ = head_client
    gate = _gate(client, candidate_branch="release/9", git_source="none").json()
    assert (gate["reason"], gate["git_source"]) == ("branch_unknown", False)
    assert "no Git source" in gate["message"]
    with_source = _gate(client, candidate_branch="release/9").json()
    assert with_source["reason"] == "branch_unknown" and "git_source" not in with_source


def test_fetch_mode_head_route_reports_without_fetching(tmp_path, monkeypatch):
    """Clause 14 at the head route: `fetch: false` reports `not_indexed` and starts nothing."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from telemetry import git_source, http as telemetry_http
    from telemetry.registry import SnapshotRegistry

    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    registry = SnapshotRegistry(tmp_path)
    registry.save_git_source("owner-1", "pizza", "acme/shop", "main", "cred-1")
    fetched = []

    class Service(git_source.GitSourceService):
        def fetch_branch(self, *args):
            fetched.append(args)

    inspector = lambda repository, token=None: {"branches": [{"name": "feature/x", "commit": E}]}
    monkeypatch.setattr(git_source, "GitSourceService", lambda *a, **k: Service(registry, sources=object(), inspector=inspector))
    monkeypatch.setattr(telemetry_http, "_start_branch_fetch", lambda work: work())
    app = FastAPI()
    app.include_router(telemetry_http.git_router)
    client = TestClient(app)
    headers = {"x-internal-secret": "s" * 40, "x-user-id": "owner-1"}
    asked = client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "feature/x", "fetch": False})
    assert asked.json() == {"branch": "feature/x", "head": E, "state": "not_indexed", "reason": ""} and fetched == []
    client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "feature/x"})
    assert len(fetched) == 1, "fetching stays the default"


def test_fetch_mode_ask_reports_a_fetch_in_flight(tmp_path, monkeypatch):
    """Clause 19: after the user chose to fetch, an ask-mode read sees the fetch in flight, not a new question."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from telemetry import git_source, http as telemetry_http
    from telemetry.registry import SnapshotRegistry

    monkeypatch.setenv("RAG_CALLBACK_SECRET", "s" * 40)
    registry = SnapshotRegistry(tmp_path)
    registry.save_git_source("owner-1", "pizza", "acme/shop", "main", "cred-1")
    inspector = lambda repository, token=None: {"branches": [{"name": "feature/x", "commit": E}]}
    service = git_source.GitSourceService.__new__(git_source.GitSourceService)
    service.registry, service.inspector = registry, inspector
    monkeypatch.setattr(git_source, "GitSourceService", lambda *a, **k: service)
    monkeypatch.setattr(telemetry_http, "_start_branch_fetch", lambda work: None)  # the fetch stays in flight
    monkeypatch.setattr(telemetry_http, "_BRANCH_FETCHES", set())
    app = FastAPI()
    app.include_router(telemetry_http.git_router)
    client = TestClient(app)
    headers = {"x-internal-secret": "s" * 40, "x-user-id": "owner-1"}
    assert client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "feature/x"}).json()["state"] == "fetching"
    asked = client.post("/telemetry/git/projects/pizza/branch-head", headers=headers, json={"branch": "feature/x", "fetch": False})
    assert asked.json()["state"] == "fetching"


# --- index progress (T10) ------------------------------------------------------------------------------

F = "f" * 40


def test_progress_of_every_pending_head_is_in_the_answer(head_client):
    """Clause 20: `branch_indexing` lists each pending head with its stage and percent; a head still being fetched
    has no index job yet and says so."""
    (client, _, _), registry = head_client
    registry.states = {E: "indexing"}
    registry.index_progress = lambda project_id, sha: (
        {"state": "indexing", "stage": "Language servers (the slowest step)", "percent": 12, "detail": None} if sha == E
        else {"state": "missing", "stage": None, "percent": 0, "detail": None})
    gate = _gate(client, candidate_branch="feature/x", candidate_head=E, baseline_branch="main", baseline_head=F,
                 fetching="baseline").json()
    assert gate["reason"] == "branch_indexing"
    assert gate["indexing"] == [
        {"side": "candidate", "branch": "feature/x", "commit_sha": E, "state": "indexing",
         "stage": "Language servers (the slowest step)", "percent": 12, "detail": None},
        {"side": "baseline", "branch": "main", "commit_sha": F, "state": "fetching",
         "stage": "Fetching from the Git source", "percent": 0, "detail": None}]


def test_progress_is_absent_once_nothing_is_pending(head_client):
    (client, _, _), registry = head_client
    registry.index_progress = lambda *a: {"state": "ready", "stage": "Indexed", "percent": 100, "detail": None}
    gate = _gate(client, candidate_branch="feature/x", candidate_head=SHA_CANDIDATE).json()
    assert "indexing" not in gate
