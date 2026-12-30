"""Phase 3 of the LSP-first plan: where LSP indexing runs and how its export is merged.

Contract: external-analyzer spec clauses 32a-32c (worker when consented, else the
API process, else the parser export stands).
"""

from __future__ import annotations

import io
import zipfile

import pytest

from lsp import jobs


def _zip(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


class FakeRegistry:
    def __init__(self, result=None, languages=("php",)):
        self.result = result or {"status": "complete", "definitions": [{"kind": "class", "fqn": "A"}],
                                 "references": [{"scope": "A::f", "kind": "method_call", "to_fqn": "A",
                                                 "to_member": "g", "file": "a.php", "line": 3, "origin": "lsp"}]}
        self.languages = list(languages)
        self.roots: list[tuple[str, str]] = []
        self.seen_files: list[list[str]] = []

    def index_languages(self):
        return self.languages

    def adapter(self, language):
        return type("A", (), {"extensions": [".php"]})()

    def index_workspace(self, language, root, **_run):
        import os

        self.roots.append((language, root))
        self.seen_files.append(sorted(
            os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs))
        return dict(self.result)


def test_index_directory_reports_per_language_coverage():
    registry = FakeRegistry({"status": "partial", "limits_reached": ["request_timeout"], "definitions": [{}],
                             "references": [{}, {}]})
    out = jobs.index_directory("/src", registry=registry)
    assert out["status"] == "partial"
    assert out["languages"]["php"] == {"status": "partial", "limits_reached": ["request_timeout"],
                                       "definitions": 1, "references": 2}
    assert registry.roots == [("php", "/src")]


def test_index_directory_with_failing_language_is_unavailable():
    class Broken(FakeRegistry):
        def index_workspace(self, language, root):
            raise RuntimeError("boom")

    out = jobs.index_directory("/src", registry=Broken())
    assert out["status"] == "unavailable" and "boom" in out["languages"]["php"]["reason"]


def test_run_lsp_extracts_only_selected_files():
    registry = FakeRegistry()
    archive = _zip({"app/A.php": "<?php class A {}", "app/B.php": "<?php", "notes.txt": "x"})
    out = jobs.run_lsp(archive, ["app/A.php"], {"php": 1}, registry=registry)
    assert out["status"] == "complete"
    assert registry.seen_files == [["app/A.php"]]


def test_run_lsp_without_enabled_language_is_unavailable():
    out = jobs.run_lsp(_zip({"a.go": "package a"}), ["a.go"], {"go": 1}, registry=FakeRegistry())
    assert out["status"] == "unavailable" and out["definitions"] == []


def test_lsp_inventory_skips_vendor_and_other_languages():
    from analyzer_worker.index_jobs import lsp_inventory

    archive = _zip({"p/app/A.php": "<?php", "p/vendor/x/Y.php": "<?php", "p/web/app.ts": "x"})
    files, languages = lsp_inventory(archive, {"php": [".php"]})
    assert files == ["p/app/A.php"] and languages == {"php": 1}


def test_worker_lsp_output_is_validated_as_untrusted(monkeypatch):
    from analyzer_worker import client, index_jobs

    def fake_request(target, method, path, payload, timeout, max_bytes):
        assert payload["analyzers"] == ["lsp"] and timeout >= 900
        return {"job_id": payload["job_id"], "revision_id": payload["revision_id"],
                "bundle_sha256": payload["bundle_sha256"], "analyzers": {"lsp": {
                    "definitions": [
                        {"kind": "class", "fqn": "App\\A", "name": "A", "file": "app/A.php", "line": 3,
                         "relations": [{"kind": "uses_trait", "target": "App\\T"}], "extra": "dropped"},
                        {"kind": "class", "fqn": "Evil", "name": "Evil", "file": "/etc/passwd", "line": 1},
                        {"kind": "class", "fqn": "Bad", "name": "Bad", "file": "app/A.php", "line": 1,
                         "relations": [{"kind": "rm -rf", "target": "x"}]}],
                    "references": [{"scope": "App\\A::f", "kind": "property_fetch", "to_fqn": "App\\A",
                                    "to_member": "$x", "file": "app/A.php", "line": 5, "origin": "scip"},
                                   {"scope": "s", "kind": "exec", "to_fqn": "x", "file": "app/A.php", "line": 1}],
                    "languages": {"php": {"status": "complete"}}, "truncated": False}}}

    monkeypatch.setattr(client, "request_worker", fake_request)
    monkeypatch.setattr(client, "source_bundle", lambda data, files: (b"zip", {"app/A.php": 9}))
    out = index_jobs.run_lsp_job({"source_transfer_consent": True}, b"zip", ["app/A.php"], {"php": 1},
                                    "rev_" + "0" * 32, None)
    assert out["status"] == "complete"
    assert out["definitions"] == [{"kind": "class", "fqn": "App\\A", "name": "A", "file": "app/A.php", "line": 3,
                                   "origin": "lsp", "relations": [{"kind": "uses_trait", "target": "App\\T"}]}]
    assert [(r["kind"], r["origin"]) for r in out["references"]] == [("property_fetch", "lsp")]
    with pytest.raises(client.RemoteWorkerError):
        index_jobs.run_lsp_job({}, b"zip", ["app/A.php"], {"php": 1}, "rev_" + "0" * 32, None)


# ─── Where a revision is indexed: the analyzer worker, else this process ─────

@pytest.fixture
def lsp_env(monkeypatch):
    import analyzer_worker.settings as external
    import analyzer_worker.index_jobs as index_jobs

    calls = {"worker": 0, "api": 0}
    state = {"target": {"source_transfer_consent": True}, "worker": None, "api": None}

    monkeypatch.setattr(jobs, "language_extensions", lambda registry=None: {"php": [".php"]})

    class Store:
        def get(self, project_id):
            return {}

    monkeypatch.setattr(external, "ExternalAnalyzerSettingsStore", Store)
    monkeypatch.setattr(external, "effective_worker_target", lambda settings: state["target"])

    def worker(*args, **kwargs):
        calls["worker"] += 1
        if isinstance(state["worker"], Exception):
            raise state["worker"]
        return dict(state["worker"])

    def api(root, languages=None, registry=None, previous=None, **_run):
        calls["api"] += 1
        return dict(state["api"])

    monkeypatch.setattr(index_jobs, "run_lsp_job", worker)
    monkeypatch.setattr(jobs, "index_directory", api)
    return calls, state


IDENTITY = {"project_id": "pizza", "revision_id": "rev_" + "0" * 32, "commit_sha": None}
LSP_OK = {"status": "complete", "definitions": [{"kind": "class", "fqn": "A", "origin": "lsp"}],
          "references": [{"scope": "A::f", "kind": "method_call", "to_fqn": "A", "origin": "lsp"}]}


@pytest.fixture
def workdir(tmp_path):
    root = tmp_path / "work"
    (root / "app").mkdir(parents=True)
    (root / "app/A.php").write_text("<?php")
    return str(root)


ARCHIVE = _zip({"app/A.php": "<?php"})


def _references(workdir, identity=IDENTITY):
    """What the references stage does for one language."""
    try:
        export = jobs.worker_export(ARCHIVE, identity)
    except jobs.WorkerFailed:
        export = None
    return export or jobs.api_export(workdir, "php", identity)


def test_consented_worker_is_used_first(lsp_env, workdir):
    calls, state = lsp_env
    state["worker"] = LSP_OK
    assert _references(workdir)["references"] == LSP_OK["references"] and calls == {"worker": 1, "api": 0}


@pytest.mark.parametrize("target,worker,tried", [
    (None, None, 0), ({"source_transfer_consent": True}, RuntimeError("worker down"), 1),
    ({"source_transfer_consent": True}, {"status": "unavailable", "definitions": [], "references": []}, 1)])
def test_without_a_working_worker_the_api_process_is_used(lsp_env, workdir, target, worker, tried):
    calls, state = lsp_env
    state.update(target=target, worker=worker, api=LSP_OK)
    assert _references(workdir)["status"] == "complete" and calls == {"worker": tried, "api": 1}


def test_a_worker_that_failed_differs_from_no_worker(lsp_env):
    _calls, state = lsp_env
    state["target"] = None
    assert jobs.worker_export(ARCHIVE, IDENTITY) is None
    state["target"] = {"source_transfer_consent": True}
    for answer in (RuntimeError("worker down"), {"status": "unavailable", "reason": "worker down"}):
        state["worker"] = answer
        with pytest.raises(jobs.WorkerFailed, match="worker down"):
            jobs.worker_export(ARCHIVE, IDENTITY)


def test_languages_in_a_tree_ignore_dependencies(lsp_env, workdir, tmp_path):
    assert jobs.languages_in(workdir) == ["php"]
    other = tmp_path / "go-only"
    (other / "vendor").mkdir(parents=True)
    (other / "main.go").write_text("package main")
    (other / "vendor" / "X.php").write_text("<?php")
    assert jobs.languages_in(str(other)) == []


# --- stored exports (speed-up plan T3-T5; spec clauses 37c-37d) ------------------------------------------

SHA = "a" * 64
REUSE = {"files": {"app/A.php": "f" * 64}, "queried": ["class A"], "slow": ["class B"], "server": "phrost 0.1.6",
         "references": [{"scope": "A::f", "kind": "method_call", "to_fqn": "A", "to_member": "g", "file": "app/A.php",
                         "line": 3, "origin": "lsp", "target": "method A::g"}]}


@pytest.fixture
def export_dir(tmp_path, monkeypatch):
    directory = tmp_path / "lsp_exports"
    monkeypatch.setenv("LSP_EXPORT_DIR", str(directory))
    return directory


def test_index_directory_carries_each_language_reuse_state(export_dir):
    registry = FakeRegistry({"status": "complete", "definitions": [], "references": [], "reuse": REUSE})
    out = jobs.index_directory("/nowhere", ["php"], registry)
    assert out["reuse"] == {"php": REUSE}


def test_api_run_is_stored_by_archive_checksum(lsp_env, workdir, export_dir):
    from lsp import export_store

    calls, state = lsp_env
    state["target"] = None
    state["api"] = {**LSP_OK, "languages": {"php": {"status": "partial"}}, "reuse": {"php": REUSE}}
    _references(workdir, identity={**IDENTITY, "source_archive_sha256": SHA})
    stored = export_store.load_export(SHA)
    assert stored["project_id"] == "pizza" and stored["revision_id"] == IDENTITY["revision_id"]
    assert stored["languages"]["php"] == {"status": "partial", **REUSE}
    assert export_store.previous_export("pizza")["languages"]["php"]["queried"] == ["class A"]
    assert export_store.previous_export("other") is None


def test_run_without_archive_checksum_is_not_stored(lsp_env, workdir, export_dir):
    calls, state = lsp_env
    state["target"] = None
    state["api"] = {**LSP_OK, "reuse": {"php": REUSE}}
    _references(workdir)
    assert not export_dir.exists() or not list(export_dir.iterdir())


def test_stored_export_is_read_back_only_in_its_version(export_dir):
    from lsp import export_store

    export_dir.mkdir()
    (export_dir / f"{SHA}.json").write_text('{"version": 0, "project_id": "pizza"}')
    assert export_store.load_export(SHA) is None
    assert export_store.load_export("../etc/passwd") is None


def test_stored_export_is_removed_with_the_last_revision_of_its_archive(export_dir):
    from index.revision_removal import _remove_archive_caches
    from lsp import export_store

    assert export_store.store_export(SHA, IDENTITY, {"reuse": {"php": REUSE}})
    _remove_archive_caches(SHA)
    assert export_store.load_export(SHA) is None and export_store.previous_export("pizza") is None
    _remove_archive_caches(SHA)  # already gone is fine


def test_changed_files_are_new_edited_or_removed_since_the_stored_export(tmp_path):
    from lsp.export_store import changed_files, file_hashes

    (tmp_path / "app").mkdir()
    for name, text in {"Same.php": "<?php same", "Edited.php": "<?php new", "Added.php": "<?php added"}.items():
        (tmp_path / "app" / name).write_text(text)
    current = file_hashes(tmp_path, sorted((tmp_path / "app").iterdir()))
    before = file_hashes(tmp_path, [tmp_path / "app/Same.php"])
    before.update({"app/Edited.php": "0" * 64, "app/Gone.php": "1" * 64})
    changed, removed = changed_files(before, current)
    assert changed == {"app/Edited.php", "app/Added.php"} and removed == {"app/Gone.php"}
    assert changed_files({}, current) == (set(current), set())


# ─── Reuse on the analyzer worker (plan T10, clauses 37c-37d) ─────────────────

class ReuseRegistry(FakeRegistry):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.previous: list = []

    def index_workspace(self, language, root, previous=None):
        self.previous.append(previous)
        return super().index_workspace(language, root)


def test_worker_reuse_run_lsp_builds_on_the_state_it_was_sent():
    registry = ReuseRegistry({"status": "complete", "definitions": [], "references": [], "reuse": REUSE})
    archive = _zip({"app/A.php": "<?php class A {}"})
    out = jobs.run_lsp(archive, ["app/A.php"], {"php": 1}, registry=registry, previous={"php": REUSE})
    assert registry.previous == [REUSE] and out["reuse"] == {"php": REUSE}
    jobs.run_lsp(archive, ["app/A.php"], {"php": 1}, registry=registry)
    assert registry.previous[-1] is None


def test_worker_reuse_state_is_sent_and_the_returned_state_is_validated(monkeypatch):
    from analyzer_worker import client, index_jobs

    sent = {}
    returned = {"files": {"app/A.php": "f" * 64, "/etc/passwd": "f" * 64, "app/B.php": "not a hash"},
                "queried": ["class A", 7], "slow": ["class B", None], "server": "phrost 0.1.6",
                "references": [*REUSE["references"],
                               {**REUSE["references"][0], "file": "elsewhere.php"},
                               {**REUSE["references"][0], "target": None},
                               {**REUSE["references"][0], "kind": "exec"}]}

    def fake_request(target, method, path, payload, timeout, max_bytes):
        sent.clear()
        sent.update(payload)
        return {"job_id": payload["job_id"], "revision_id": payload["revision_id"],
                "bundle_sha256": payload["bundle_sha256"], "analyzers": {"lsp": {
                    "definitions": [], "references": [], "languages": {"php": {"status": "partial"}},
                    "truncated": False, "reuse": {"php": returned, "x" * 50: returned}}}}

    monkeypatch.setattr(client, "request_worker", fake_request)
    monkeypatch.setattr(client, "source_bundle", lambda data, files: (b"zip", {"app/A.php": 9}))
    out = index_jobs.run_lsp_job({"source_transfer_consent": True}, b"zip", ["app/A.php"], {"php": 1},
                                    "rev_" + "0" * 32, None, previous={"php": REUSE})
    assert sent["lsp_previous"] == {"php": REUSE}
    assert out["reuse"] == {"php": {"files": {"app/A.php": "f" * 64}, "queried": ["class A"], "slow": ["class B"],
                                    "server": "phrost 0.1.6",
                                    "references": REUSE["references"]}}
    index_jobs.run_lsp_job({"source_transfer_consent": True}, b"zip", ["app/A.php"], {"php": 1},
                              "rev_" + "0" * 32, None)
    assert "lsp_previous" not in sent, "no stored state: nothing extra is sent"


def test_worker_reuse_stored_state_goes_to_the_worker_and_its_result_is_stored(lsp_env, workdir, export_dir,
                                                                               monkeypatch):
    from lsp import export_store
    import analyzer_worker.index_jobs as index_jobs

    calls, state = lsp_env
    seen = []

    def worker(*args, previous=None, **kwargs):
        calls["worker"] += 1
        seen.append(previous)
        return {**LSP_OK, "status": "partial", "languages": {"php": {"status": "partial"}}, "reuse": {"php": REUSE}}

    monkeypatch.setattr(index_jobs, "run_lsp_job", worker)
    identity = {**IDENTITY, "source_archive_sha256": SHA}
    _references(workdir, identity=identity)
    assert seen == [None] and calls["api"] == 0
    assert export_store.load_export(SHA)["languages"]["php"] == {"status": "partial", **REUSE}
    _references(workdir, identity={**identity, "source_archive_sha256": "b" * 64})
    assert seen[-1] == {"php": REUSE}, "the next revision's worker run builds on the stored state"
    assert export_store.load_export("b" * 64) is not None


def _worker_module(monkeypatch):
    from pathlib import Path

    app_path = str(Path(__file__).parents[3] / "analyzer-worker")
    if not Path(app_path, "worker.py").is_file():
        pytest.skip("analyzer-worker is not mounted here")
    monkeypatch.syspath_prepend(app_path)
    import worker

    return worker


def test_worker_reuse_job_accepts_previous_state_only_for_lsp(monkeypatch):
    import base64
    import hashlib
    from uuid import uuid4

    from fastapi import HTTPException

    worker = _worker_module(monkeypatch)
    archive = _zip({"app/A.php": "<?php\n"})
    payload = {"schema_version": 1, "job_id": str(uuid4()), "revision_id": "rev_" + "a" * 32, "commit_sha": None,
               "archive_base64": base64.b64encode(archive).decode("ascii"),
               "bundle_sha256": hashlib.sha256(archive).hexdigest(), "files": ["app/A.php"],
               "file_line_counts": {"app/A.php": 2}, "languages": {"php": 1}, "analyzers": ["lsp"],
               "settings": {"sonarqube": {}}, "sonarqube_token": None, "lsp_previous": {"php": REUSE}}
    seen = {}
    monkeypatch.setattr(worker, "run_lsp", lambda _a, files, languages, previous=None: seen.update(previous=previous)
                        or {"status": "complete", "definitions": [], "references": []})
    worker._run_job(payload)
    assert seen["previous"] == {"php": REUSE}
    with pytest.raises(HTTPException, match="LSP reuse state"):
        worker._run_job({**payload, "lsp_previous": {"php": "nope"}})
    with pytest.raises(HTTPException, match="LSP reuse state"):
        worker._run_job({**payload, "analyzers": ["scip"]})
