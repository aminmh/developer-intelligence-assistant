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


# --- Phase 2: probes, recording, reuse by checks, tests (clauses 10-15, F5) ---------------------------------

import json  # noqa: E402

from regression import replay, replay_service  # noqa: E402
from regression.probes import ProbeError  # noqa: E402
from regression.recordings import Recordings  # noqa: E402
from regression.replay import ReplayError  # noqa: E402

TARGET = {"target_id": "t-base", "origin": "http://host.docker.internal:8000", "auth_mode": "public"}


@pytest.fixture(autouse=True)
def _local_targets(monkeypatch):
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "developer")  # replay targets on host.docker.internal


class Targets:
    def get_target(self, user_id, project_id, target_id):
        return dict(TARGET, target_id=target_id) if (user_id, project_id) == ("u1", "pizza") else None


class Sender:
    def __init__(self, answers=None, unreachable=False):
        self.calls, self.answers, self.unreachable = [], answers or {}, unreachable

    def __call__(self, origin, pinned, method, path, headers, body):
        self.calls.append((method, path))
        if self.unreachable:
            return {"status": None, "headers": {}, "body": None, "error": "ConnectionRefusedError: refused"}
        raw = json.dumps(self.answers.get((method, path), {"ok": True})).encode()
        return {"status": 200, "headers": {"content-type": "application/json"}, "body": raw, "truncated": False,
                "size": len(raw), "error": None}


def _offline(*_args, **_kwargs):
    raise RuntimeError("no model in tests")


def _probes(paths):
    return [{"method": "GET", "path": p, "template": p, "headers": {}, "source": "route"} for p in paths]


def _recorded(env, tmp_path, answers=None):
    store = env[0]
    baseline = _create(env)
    baselines.save_probes("pizza", baseline["baseline_id"], _probes(["/r0", "/r1"]), store=store)
    baselines.save_settings("pizza", baseline["baseline_id"], {"baseline_target_id": "t-base", "ignore": ["$.at"]},
                            store=store)
    recordings = Recordings(tmp_path / "rec")
    run = baselines.record("u1", "pizza", baseline["baseline_id"], {}, store=store, targets=Targets(),
                           recordings=recordings, background=False, sender=Sender(answers))
    return baseline["baseline_id"], run, recordings


def test_probes_are_proposed_for_the_selected_routes_only(env):
    store = env[0]
    baseline = _create(env)  # /r0 and /r1 are preselected, /r2 is not
    proposed = baselines.propose_probes("pizza", baseline["baseline_id"], store=store, hints=lambda *a: [],
                                        docs=lambda *a: None, model_call=_offline)
    assert [p["path"] for p in proposed["probes"]] == ["/r0", "/r1"] and proposed["unfilled"] == []
    saved = baselines.save_probes("pizza", baseline["baseline_id"], proposed["probes"], store=store)
    assert baselines.read("pizza", baseline["baseline_id"], store=store)["probes"] == saved
    baselines.select("pizza", baseline["baseline_id"], [], store=store)
    with pytest.raises(ProbeError, match="Select routes"):
        baselines.propose_probes("pizza", baseline["baseline_id"], store=store, hints=lambda *a: [], docs=lambda *a: None)
    with pytest.raises(ProbeError, match="at most 200"):
        baselines.save_probes("pizza", baseline["baseline_id"], _probes([f"/p{i}" for i in range(201)]), store=store)
    from regression.store import CheckNotFound

    with pytest.raises(CheckNotFound):
        baselines.save_probes("pizza", "bl_missing", _probes(["/r0"]), store=store)


def test_record_sends_every_probe_twice_and_keeps_only_the_newest_recording(env, tmp_path):
    store = env[0]
    baseline_id, first, recordings = _recorded(env, tmp_path)
    assert first["state"] == "completed" and first["check_id"] == baseline_id
    assert first["summary"]["passes"] == 2 and first["summary"]["sent"] == 2
    probe_id = store.get_probes("pizza", baseline_id)[0]["probe_id"]
    assert recordings.load("pizza", baseline_id, first["run_id"], probe_id, 2) is not None
    sender = Sender()
    second = baselines.record("u1", "pizza", baseline_id, {}, store=store, targets=Targets(), recordings=recordings,
                              background=False, sender=sender)
    assert len(sender.calls) == 4  # two probes, two passes
    assert [r["run_id"] for r in store.runs("pizza", baseline_id)] == [second["run_id"]]  # clause 12
    assert recordings.load("pizza", baseline_id, first["run_id"], probe_id, 1) is None
    # F5: an unreachable target stops the run and keeps the previous recording.
    failed = baselines.record("u1", "pizza", baseline_id, {}, store=store, targets=Targets(), recordings=recordings,
                              background=False, sender=Sender(unreachable=True))
    assert failed["state"] == "failed" and "unreachable" in failed["error"]
    assert store.latest_run("pizza", baseline_id, "baseline")["run_id"] == second["run_id"]
    assert recordings.load("pizza", baseline_id, second["run_id"], probe_id, 1) is not None
    with pytest.raises(LookupError):
        baselines.record("u2", "pizza", baseline_id, {"target_id": "t-base"}, store=store, targets=Targets(),
                         recordings=recordings, background=False)


def test_reuse_saved_baseline_for_a_check_of_the_same_base_unless_it_has_its_own(env, tmp_path):
    store = env[0]
    baseline_id, recorded, recordings = _recorded(env, tmp_path, {("GET", "/r0"): {"total": 1, "at": 1}})
    check = store.create("pizza", "rev_new", "rev_upgraded")
    other = store.create("pizza", "rev_old", "rev_upgraded")
    state = replay_service.state(store, "pizza", check["check_id"])
    assert state["saved_baseline"]["baseline_id"] == baseline_id and state["saved_baseline"]["probes"] == 2
    assert replay_service.state(store, "pizza", other["check_id"])["saved_baseline"] is None
    with pytest.raises(ReplayError, match="Add probes"):  # a different base has no saved baseline
        replay.start(store, "pizza", other["check_id"], "candidate", TARGET, recordings=recordings, background=False)

    sender = Sender({("GET", "/r0"): {"total": 2, "at": 2}})  # /r0 changed; the ignored $.at does not count
    run = replay.start(store, "pizza", check["check_id"], "candidate", TARGET, recordings=recordings, sender=sender,
                       background=False)
    summary = run["summary"]
    assert summary["baseline_run_id"] == recorded["run_id"] and summary["saved_baseline_id"] == baseline_id
    assert {r["path"]: r["equal"] for r in summary["results"]} == {"/r0": False, "/r1": True}
    assert [d["path"] for d in summary["results"][0]["differences"]] == ["$.total"]
    assert sender.calls == [("GET", "/r0"), ("GET", "/r1")]  # the base was not recorded again

    # Clause 14: once the check records its own baseline, it is preferred.
    from regression.probes import validate_probes

    store.set_probes("pizza", check["check_id"], validate_probes(_probes(["/r1"])))
    own = replay.start(store, "pizza", check["check_id"], "baseline", TARGET, recordings=recordings, sender=Sender(),
                       background=False)
    again = replay.start(store, "pizza", check["check_id"], "candidate", TARGET, recordings=recordings, sender=Sender(),
                         background=False)
    assert again["summary"]["baseline_run_id"] == own["run_id"] and "saved_baseline_id" not in again["summary"]
    assert replay_service.state(store, "pizza", check["check_id"])["saved_baseline"] is None


def test_tests_from_baseline_without_a_check(env, tmp_path):
    store = env[0]
    baseline = _create(env)
    with pytest.raises(ProbeError, match="Record the baseline"):
        baselines.test_bundle("pizza", baseline["baseline_id"], store=store, material=lambda *a: ([], {}, {}))
    baseline_id, _run, recordings = _recorded(env, tmp_path, {("GET", "/r0"): {"total": 1}})
    bundle = baselines.test_bundle("pizza", baseline_id, store=store, recordings=recordings,
                                   material=lambda *a: ([], {}, {}))
    files = {f["path"]: f["content"] for f in bundle["files"]}
    assert bundle["baseline_id"] == baseline_id and "check_id" not in bundle
    assert files["README-regression-tests.md"].startswith(f"# Characterization tests for upgrade baseline {baseline_id}")
    assert "Candidate revision" not in files["README-regression-tests.md"]
    request_file = next(content for path, content in files.items() if path != "README-regression-tests.md")
    assert "/r0" in request_file and "/r1" in request_file


def test_routes_for_probes_record_and_tests_from_baseline(env, tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from regression import http

    store = env[0]
    recordings = Recordings(tmp_path / "rec")
    monkeypatch.setattr(http, "_store", lambda: store)
    monkeypatch.setattr(http, "_recordings", lambda: recordings)
    monkeypatch.setattr(http, "_authorize", lambda request, project_id: "u1")
    monkeypatch.setattr(replay_service, "_targets", lambda: Targets())
    monkeypatch.setattr(replay_service, "_base_material", lambda *a: ([], {}, {}))
    real_start = replay.start
    monkeypatch.setattr(replay, "start", lambda *a, **k: real_start(*a, **{**k, "background": False, "sender": Sender()}))
    app = FastAPI()
    app.include_router(http.router)
    client = TestClient(app)
    baseline_id = _create(env)["baseline_id"]
    base = f"/projects/pizza/baselines/{baseline_id}"
    assert client.post(f"{base}/runs", json={"target_id": "t-base"}).status_code == 409  # no probes yet
    assert client.put(f"{base}/probes", json={"probes": _probes(["/r0"])}).status_code == 200
    assert client.put(f"{base}/replay-settings", json={"baseline_target_id": "t-base"}).json()["settings"][
        "baseline_target_id"] == "t-base"
    assert client.post(f"{base}/tests").status_code == 422  # not recorded yet
    started = client.post(f"{base}/runs", json={})
    assert started.status_code == 202 and started.json()["state"] == "completed"
    assert client.get(f"{base}/runs/{started.json()['run_id']}").status_code == 200
    listed = client.get("/projects/pizza/baselines").json()["baselines"]
    assert [(b["baseline_id"], b["probes"], b["total"]) for b in listed] == [(baseline_id, 1, 3)]
    assert listed[0]["recorded_at"] and "routes" not in listed[0]
    assert client.get(f"/projects/pizza/baselines/bl_other/runs/{started.json()['run_id']}").status_code == 404
    assert client.get(base).json()["runs"][0]["run_id"] == started.json()["run_id"]
    zipped = client.post(f"{base}/tests?format=zip")
    assert zipped.status_code == 200 and zipped.headers["content-type"] == "application/zip"
    assert client.put("/projects/pizza/baselines/bl_missing/probes", json={"probes": []}).status_code == 404
