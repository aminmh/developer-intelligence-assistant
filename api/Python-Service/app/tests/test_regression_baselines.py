"""Upgrade baselines: @.archcore/regression/upgrade-baseline.spec.md clauses 1, 9, F1, F3-F4."""

from __future__ import annotations

import pytest

from regression import baselines
from regression.service import RegressionRequestError, RegressionUnavailable
from regression.store import RegressionStore


class Registry:
    rows = {
        "rev_old": {"revision_id": "rev_old", "state": "ready", "commit_sha": "a" * 40, "source_kind": "git"},
        "rev_new": {"revision_id": "rev_new", "state": "ready", "commit_sha": "b" * 40, "source_kind": "git"},
        "rev_wt": {"revision_id": "rev_wt", "state": "ready", "commit_sha": "b" * 40, "source_kind": "working_tree"},
        "rev_busy": {"revision_id": "rev_busy", "state": "indexing", "commit_sha": "c" * 40, "source_kind": "git"},
    }

    def latest_ready(self, project_id, kinds):
        return dict(self.rows["rev_new"]) if project_id == "pizza" and "git" in kinds else None

    def get_by_revision_id(self, project_id, revision_id):
        row = self.rows.get(revision_id) if project_id == "pizza" else None
        return dict(row) if row else None

    def get(self, project_id, commit_sha):
        return next((dict(r) for r in self.rows.values() if r["commit_sha"] == commit_sha and r["source_kind"] == "git"),
                    {"state": "awaiting_source"})


def _ranked(count=3):
    return {"routes": [{"method": "GET", "path": f"/r{i}", "score": 3 - i, "reasons": [], "selected": i < 2}
                       for i in range(count)], "signals": {"traffic": "available"}}


@pytest.fixture
def env(tmp_path):
    asked = []

    def collect(project_id, revision_id, packages):
        asked.append((revision_id, packages))
        return _ranked()

    return RegressionStore(tmp_path / "r.sqlite"), Registry(), collect, asked


def _create(env, revision=None, packages=None):
    store, registry, collect, _ = env
    return baselines.create("pizza", revision, packages=packages, created_by="u1", store=store, registry=registry,
                            collect=collect)


def test_create_defaults_to_newest_commit_and_keeps_one_baseline_per_revision(env):
    first = _create(env, packages=["guzzlehttp/guzzle", "guzzlehttp/guzzle"])
    assert first["revision_id"] == "rev_new" and first["packages"] == ["guzzlehttp/guzzle"]
    assert (first["total"], first["selected"]) == (3, 2) and first["signals"] == {"traffic": "available"}
    assert env[3] == [("rev_new", ["guzzlehttp/guzzle"])]
    again = _create(env, revision="b" * 40)  # the same revision by commit SHA: re-ranked under the same id
    assert again["baseline_id"] == first["baseline_id"] and again["packages"] == []
    other = _create(env, revision="rev_old")
    assert other["baseline_id"] != first["baseline_id"]


def test_create_refuses_working_trees_unready_revisions_and_bad_packages(env):
    for revision, error, message in (("rev_wt", RegressionRequestError, "working tree cannot be a baseline"),
                                     ("working_tree", RegressionRequestError, "working tree cannot be a baseline"),
                                     ("rev_busy", RegressionUnavailable, "not ready"),
                                     ("rev_gone", RegressionUnavailable, "does not exist")):
        with pytest.raises(error, match=message):
            _create(env, revision=revision)
    for packages in ("guzzle", ["guzzle"], [f"p/{i}" for i in range(21)]):
        with pytest.raises(RegressionRequestError, match="packages|at most"):
            _create(env, packages=packages)
    assert env[3] == []  # nothing was ranked
    with pytest.raises(RegressionUnavailable, match="no ready committed revision"):
        baselines.create("other", store=env[0], registry=env[1], collect=env[2])


def test_selection_stores_the_chosen_routes(env):
    created = _create(env)
    chosen = baselines.select("pizza", created["baseline_id"], [{"method": "get", "path": "/r2"}], store=env[0])
    assert [r["path"] for r in chosen["routes"] if r["selected"]] == ["/r2"] and chosen["selected"] == 1
    assert baselines.read("pizza", created["baseline_id"], store=env[0])["selected"] == 1
    with pytest.raises(RegressionRequestError, match="Not a route of this revision: GET /nope"):
        baselines.select("pizza", created["baseline_id"], [{"method": "GET", "path": "/nope"}], store=env[0])
    with pytest.raises(RegressionRequestError, match="at most 200"):
        baselines.select("pizza", created["baseline_id"], [{"method": "GET", "path": "/r0"}] * 201, store=env[0])
    with pytest.raises(RegressionRequestError, match="selection must be a list"):
        baselines.select("pizza", created["baseline_id"], "all", store=env[0])


def test_create_and_selection_routes(env, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http, service

    store, registry, collect, _ = env
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(http, "_authorize", lambda request, project_id: "u1")
    monkeypatch.setattr(service, "_registry", lambda: registry)
    monkeypatch.setattr(baselines.ranking, "collect", collect)
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    made = client.post("/projects/pizza/baselines", json={"packages": ["guzzlehttp/guzzle"]})
    assert made.status_code == 201, made.text
    baseline_id = made.json()["baseline_id"]
    assert client.get(f"/projects/pizza/baselines/{baseline_id}").json()["total"] == 3
    picked = client.put(f"/projects/pizza/baselines/{baseline_id}/selection", json={"selection": [{"method": "GET", "path": "/r0"}]})
    assert picked.status_code == 200 and picked.json()["selected"] == 1
    assert client.post("/projects/pizza/baselines", json={"revision": "rev_wt"}).status_code == 422
    assert client.post("/projects/pizza/baselines", json={"revision": "rev_busy"}).status_code == 409
    assert client.get("/projects/pizza/baselines/bl_missing").status_code == 404
    assert client.put(f"/projects/pizza/baselines/{baseline_id}/selection", json={"selection": 1}).status_code == 422
