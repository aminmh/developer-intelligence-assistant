"""Phase 5 of revision sync: keep the latest N revisions per project and remove the rest."""

import pytest

import telemetry.retention as retention
from telemetry.retention import InvalidRetention, get_policy, removable_revisions, run_cleanup, set_policy


class Store:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def rev(n, kind="upload", state="ready"):
    ref = {"upload": "upload_", "working_tree": "wt_"}.get(kind, "")
    return {"revision_id": f"rev_{n:032x}", "state": state, "source_kind": kind,
            "commit_sha": None if kind != "git" else f"{n:040x}",
            "source_archive_sha256": f"{n:064x}", "project_id": "shop", "dirty": kind == "working_tree",
            **({"source_ref": ref + f"{n:064x}"} if ref else {})}


class Registry:
    def __init__(self, rows, deployed=()):
        self.rows, self.deployed = rows, set(deployed)

    def project_revisions(self, project_id):
        return self.rows  # newest first

    def has_deployment(self, project_id, reference):
        return reference in self.deployed


def ids(rows):
    return [int(r["revision_id"][4:], 16) for r in rows]


POLICY = {"keep_latest": 2, "pinned": []}


def test_keeps_the_latest_n_ready_revisions_and_removes_the_rest():
    rows = [rev(6), rev(5, state="indexing"), rev(4), rev(3), rev(2, state="failed"), rev(1)]
    # 2 failed and a newer revision is ready, so its failure is only clutter; 5 is still indexing and is left alone.
    assert ids(removable_revisions("shop", registry=Registry(rows), policy=POLICY, git_revisions=set())) == [3, 2, 1]


def test_a_failed_revision_is_kept_until_a_newer_one_is_ready_and_protections_still_apply():
    newest_failed = [rev(3, "git", "failed"), rev(2, "git"), rev(1, "git", "failed")]
    removable = removable_revisions("shop", registry=Registry(newest_failed), policy={"keep_latest": 3, "pinned": []},
                                    git_revisions=set())
    assert ids(removable) == [1]   # 3 is the newest push and its failure stays visible; 1 is older than ready 2

    protected = removable_revisions("shop", registry=Registry(newest_failed, deployed={f"{1:040x}"}),
                                    policy={"keep_latest": 3, "pinned": []}, git_revisions=set())
    assert protected == []         # a failed revision with a running deployment is never removed


def test_usage_explains_retention_and_agrees_with_cleanup_candidates():
    rows = [rev(9), rev(8), rev(7, "git"), rev(6), rev(5), rev(4), rev(3), rev(2, state="failed")]
    registry = Registry(rows, deployed={f"{7:040x}"})
    kwargs = {"registry": registry, "project_id": "shop", "policy": {"keep_latest": 2, "pinned": [rev(6)["revision_id"]]},
              "kept_for": {rev(5)["revision_id"]: ["Has a Code Quality assessment report."]},
              "git_revisions": {rev(4)["revision_id"]}}
    usage = retention.revision_usage(rows, **kwargs)
    expected_reasons = {9: "Latest ready", 8: "kept by retention", 7: "running deployment",
                        6: "Pinned", 5: "assessment report", 4: "Git source"}
    for n, reason in expected_reasons.items():
        assert usage[rev(n)["revision_id"]]["status"] == "kept"
        assert reason in " ".join(usage[rev(n)["revision_id"]]["reasons"])
    assert usage[rev(3)["revision_id"]]["status"] == "unused"
    assert usage[rev(2)["revision_id"]]["status"] == "unused"   # failed, and a newer revision is ready
    assert ids(removable_revisions(**kwargs)) == [3, 2]


def test_usage_protects_the_newest_working_tree_separately():
    rows = [rev(5), rev(4, "working_tree"), rev(3, "working_tree"), rev(2)]
    usage = retention.revision_usage(rows, registry=Registry(rows), project_id="shop",
                                     policy=POLICY, git_revisions=set())
    assert usage[rev(4)["revision_id"]]["status"] == "kept"
    assert usage[rev(3)["revision_id"]]["status"] == "unused"
    assert usage[rev(2)["revision_id"]]["status"] == "kept"


def test_reports_pins_git_sync_and_deployments_protect_old_revisions():
    rows = [rev(5), rev(4), rev(3, "git"), rev(2), rev(1), rev(0)]
    protected = removable_revisions("shop", registry=Registry(rows, deployed={f"{3:040x}"}),
                                    policy={"keep_latest": 2, "pinned": [rev(2)["revision_id"]]},
                                    kept_for={rev(1)["revision_id"]: ["Has a Code Quality assessment report."]},
                                    git_revisions={rev(0)["revision_id"]})
    assert protected == []


def test_working_trees_roll_outside_n_and_the_latest_is_never_removed():
    rows = [rev(9, "working_tree"), rev(8, "working_tree"), rev(7), rev(6, "working_tree"), rev(5), rev(4)]
    removable = removable_revisions("shop", registry=Registry(rows), policy={"keep_latest": 1, "pinned": []},
                                    git_revisions=set())
    assert ids(removable) == [8, 6, 5, 4]
    only_old = removable_revisions("shop", registry=Registry([rev(3, "working_tree")]), policy=POLICY,
                                   git_revisions=set())
    assert only_old == []


def test_policy_defaults_validates_and_saves():
    store = Store()
    assert get_policy("shop", store=store) == {"project_id": "shop", "keep_latest": 3, "pinned": [], "updated_at": None}
    saved = set_policy("shop", {"keep_latest": 5, "pinned": [rev(2)["revision_id"], rev(2)["revision_id"]]}, store=store)
    assert saved["keep_latest"] == 5 and saved["pinned"] == [rev(2)["revision_id"]]
    assert set_policy("shop", {"keep_latest": 1}, store=store)["pinned"] == [rev(2)["revision_id"]]
    for change in ({"keep_latest": 0}, {"keep_latest": True}, {"keep_latest": "3"}, {"pinned": ["../x"]}, {}):
        with pytest.raises(InvalidRetention):
            set_policy("shop", change, store=store)


def test_cleanup_removes_planned_revisions_and_retries_busy_ones_later(monkeypatch):
    monkeypatch.setattr(retention, "plan_cleanup", lambda **_: {"shop": [rev(2), rev(1)]})
    calls = []

    def remove(project_id, revision_id):
        calls.append(revision_id)
        if revision_id == rev(2)["revision_id"]:
            raise RuntimeError("An indexing job is running.")
        return True

    assert run_cleanup(remove=remove) == [("shop", rev(1)["revision_id"])]
    assert len(calls) == 2


def test_removing_the_last_revision_of_an_archive_drops_its_repo_map_and_code_cache(tmp_path, monkeypatch):
    import agent_tools.repo_map as repo_map
    import agent_tools.source as source
    from index.revision_removal import _remove_archive_caches

    checksum = "a" * 64
    monkeypatch.setenv("REPO_MAP_DIR", str(tmp_path / "maps"))
    monkeypatch.setattr(source, "CACHE_ROOT", tmp_path / "cache")
    repo_map.store_repo_map(checksum, {"version": repo_map.MAP_VERSION, "files": []})
    (tmp_path / "cache" / checksum / "src").mkdir(parents=True)
    (tmp_path / "cache" / checksum / "src" / "a.py").write_text("x")
    source._make_read_only(tmp_path / "cache" / checksum)

    _remove_archive_caches(checksum)

    assert repo_map.load_repo_map(checksum) is None and not (tmp_path / "cache" / checksum).exists()
    _remove_archive_caches(checksum)  # already gone is fine


def test_a_working_tree_row_resolves_to_its_own_reference_and_collection():
    from telemetry.snapshot import Snapshot, source_reference

    row = rev(4, "working_tree")
    assert source_reference(row) == "wt_" + "0" * 63 + "4"
    assert Snapshot.from_row("shop", row).collection != Snapshot.from_row("shop", {**row, "dirty": False}).collection


def test_an_interrupted_removal_is_retried_whatever_the_policy(monkeypatch):
    class Live(Registry):
        def _connect(self):
            import sqlite3
            db = sqlite3.connect(":memory:")
            db.execute("CREATE TABLE snapshots(project_id TEXT)")
            db.execute("INSERT INTO snapshots VALUES ('shop')")
            return db

        def list_git_sources(self):
            return []

    monkeypatch.setattr(retention, "_keepers", {})
    stuck = rev(1, state="deleting")
    plan = retention.plan_cleanup(registry=Live([rev(2), stuck]), store=Store())
    assert ids(plan["shop"]) == [1]


def test_a_revision_held_for_a_project_handoff_is_kept():
    rows = [rev(n) for n in range(6, 0, -1)]
    held = {rev(2)["revision_id"]: ["Held for a project handoff."]}
    removable = removable_revisions("shop", registry=Registry(rows), policy=POLICY, git_revisions=set(), kept_for=held)
    assert ids(removable) == [4, 3, 1]
    usage = retention.revision_usage(rows, registry=Registry(rows), project_id="shop", policy=POLICY,
                                     git_revisions=set(), kept_for=held)
    assert usage[rev(2)["revision_id"]] == {"status": "kept", "reasons": ["Held for a project handoff."]}


def _hold(store, revision, expires_at="2999-01-01"):
    with store.connect() as db:
        db.execute("""INSERT INTO handoff_holds(hold_id, project_id, revision_id, reason, ref_id, created_at, expires_at)
                      VALUES(?, 'shop', ?, 'assignment_end', 'a1', '2026-01-01', ?)""",
                   (revision["revision_id"], revision["revision_id"], expires_at))


def test_active_holds_are_read_and_a_store_that_was_never_created_holds_nothing(tmp_path):
    from handoff.holds import held_revisions
    from handoff.store import HandoffStore

    path = tmp_path / "handoffs.sqlite"
    assert held_revisions("shop", path) == set()
    assert not path.exists()
    store = HandoffStore(path)
    _hold(store, rev(2))
    _hold(store, rev(3), expires_at="2000-01-01")
    assert held_revisions("shop", path) == {rev(2)["revision_id"]}


class LiveRegistry(Registry):
    """The registry calls ``plan_cleanup`` makes, for projects that share one list of revisions."""

    def __init__(self, rows, projects=("shop",)):
        super().__init__(rows)
        self.projects = projects

    def _connect(self):
        import sqlite3
        db = sqlite3.connect(":memory:")
        db.execute("CREATE TABLE snapshots(project_id TEXT)")
        db.executemany("INSERT INTO snapshots VALUES (?)", [(name,) for name in self.projects])
        return db

    def list_git_sources(self):
        return []

    def get(self, project_id, commit_sha):
        return next((row for row in self.rows if row["commit_sha"] == commit_sha), {"state": "awaiting_source"})


def test_a_recorded_release_baseline_is_kept_until_another_commit_replaces_it(tmp_path, monkeypatch):
    import main  # noqa: F401 — registers what the release gate needs kept, as the running app does
    import release.baseline
    from release.store import ReleaseStore

    registry, store = LiveRegistry([rev(n, "git") for n in range(6, 0, -1)]), ReleaseStore(tmp_path / "release.sqlite")
    monkeypatch.setattr(release.baseline, "default_store", lambda: store)
    monkeypatch.setattr(release.baseline, "_registry", lambda: registry)
    monkeypatch.setattr(retention, "_keepers", {"release-gate": retention._keepers["release-gate"]})
    monkeypatch.setattr(retention, "get_policy", lambda project_id, store=None: POLICY)

    def removed():
        return ids(retention.plan_cleanup(registry=registry, store=Store()).get("shop", []))

    store.record_baseline("shop", "staging", f"{1:040x}", user="ada")
    store.record_baseline("other", "staging", f"{3:040x}", user="ada")  # another project's baseline keeps nothing here
    assert removed() == [4, 3, 2]
    usage = retention.project_revision_usage("shop", registry.rows, registry=registry)
    assert usage[rev(1)["revision_id"]] == {"status": "kept", "reasons": ["Recorded release baseline of an environment."]}

    store.record_baseline("shop", "staging", f"{2:040x}", user="ada")
    assert removed() == [4, 3, 1]
    store.record_baseline("shop", "production", "f" * 40, user="ada")  # never indexed: nothing to keep
    assert removed() == [4, 3, 1]


def test_cleanup_chooses_nothing_for_a_project_whose_kept_revisions_cannot_be_read(monkeypatch, caplog):
    def kept(project_id):
        if project_id == "shop":
            raise OSError("database is locked")
        return set()

    monkeypatch.setattr(retention, "_keepers", {})
    retention.keep_revisions("release-gate", "Recorded release baseline of an environment.", kept)
    monkeypatch.setattr(retention, "get_policy", lambda project_id, store=None: POLICY)
    rows = [rev(4), rev(3), rev(2), rev(1, state="deleting")]
    plan = retention.plan_cleanup(registry=LiveRegistry(rows, ("other", "shop")), store=Store())
    assert ids(plan["other"]) == [1, 2]
    assert ids(plan["shop"]) == [1]  # an interrupted removal is still finished
    assert "retention_kept_revisions_unavailable project=shop" in caplog.text


@pytest.mark.parametrize("damage", ["not a database", "no holds table"])
def test_cleanup_waits_while_handoff_holds_cannot_be_read(tmp_path, monkeypatch, caplog, damage):
    import main  # noqa: F401 — registers the handoff's holds, as the running app does
    from handoff.store import HandoffStore

    store = HandoffStore(tmp_path / "handoffs.sqlite")
    monkeypatch.setattr("handoff.store.store_path", lambda: store.path)
    monkeypatch.setattr(retention, "_keepers", {"handoff": retention._keepers["handoff"]})
    monkeypatch.setattr(retention, "get_policy", lambda project_id, store=None: POLICY)
    registry = LiveRegistry([rev(5), rev(4), rev(3), rev(2), rev(1, state="deleting")])

    def removed():
        return ids(retention.plan_cleanup(registry=registry, store=Store()).get("shop", []))

    _hold(store, rev(2))
    assert removed() == [1, 3]
    intact = store.path.read_bytes()
    if damage == "not a database":
        store.path.write_bytes(b"not a database" * 100)
    else:
        with store.connect() as db:
            db.execute("DROP TABLE handoff_holds")
    assert removed() == [1]  # only the interrupted removal is finished
    assert "retention_kept_revisions_unavailable project=shop" in caplog.text

    store.path.write_bytes(intact)
    assert removed() == [1, 3]  # readable again: cleanup continues, and the held revision stays
