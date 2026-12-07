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
