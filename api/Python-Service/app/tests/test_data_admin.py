"""Data management: ownership, dry-run plans, project purge of local stores, jobs and internal auth."""
import itertools
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from data_admin import deletion, inventory, paths
from data_admin.journal import Journal
from data_admin.ownership import Owners, classify_collection, classify_revision_ref

SECRET = "s" * 40
REV = "rev_" + "a" * 32


def owners() -> Owners:
    return Owners(projects={"shop"}, revisions={REV: "shop"},
                  collections={"snapshot_abc": ("shop", REV)}, rule_collections={"business_rules_123": "shop"},
                  checksums={"f" * 64})


def test_collections_are_attributed_to_their_owner():
    o = owners()
    assert classify_collection("snapshot_abc", o)["owner"] == "revision"
    assert classify_collection("snapshot_abc_cohere_" + "0" * 32, o)["revision_id"] == REV
    assert classify_collection("sym_snapshot_abc", o)["project_id"] == "shop"
    assert classify_collection("business_rules_123", o)["owner"] == "project"
    assert classify_collection("domain_concepts_cohere_v5", o)["owner"] == "shared"
    assert classify_collection("snapshot_gone", o)["owner"] == "orphan"
    assert classify_collection("business_rules_999", o)["owner"] == "orphan"
    assert classify_collection("chunk_code_Archive", o)["owner"] == "legacy"
    assert classify_collection("sym_Archive", o)["owner"] == "legacy"


def test_ui_map_graphs_belong_to_the_revision_they_are_named_after():
    from telemetry.snapshot import ui_graph_collection

    o, gone = owners(), "rev_" + "b" * 32
    for folder in ("", "apps/admin", "apps/x_cohere_v5"):
        found = classify_collection(ui_graph_collection("shop", REV, folder), o)
        assert (found["owner"], found["project_id"], found["revision_id"]) == ("revision", "shop", REV)
        assert classify_collection(ui_graph_collection("shop", gone, folder), o)["owner"] == "orphan"
    assert classify_collection(ui_graph_collection("other", REV), o)["owner"] == "orphan"


def test_ui_map_graphs_are_deletable_only_once_their_revision_is_gone(local_stores, monkeypatch):
    from telemetry.snapshot import ui_graph_collection

    live, left, other = (ui_graph_collection(project, "rev_" + digit * 32, folder) for project, digit, folder in (
        ("shop", "a", ""), ("shop", "b", "apps/admin"), ("other", "c", "")))
    rows = {"RETURN n.collection": [{"collection": name, "labels": ["UiComponent"], "nodes": 3} for name in (live, left, other)]}
    monkeypatch.setitem(inventory.COLLECTORS, "neo4j", lambda _owners: inventory.collect_neo4j(
        owners(), run=lambda query, **_params: next((found for text, found in rows.items() if text in query), [])
        if query.startswith("MATCH (n)") else []))
    inventory.invalidate()
    items = {item["name"]: item["deletable"] for item in inventory.snapshot(refresh=True)["stores"]["neo4j"]["items"]}
    assert items == {live: False, left: True, other: True}
    with pytest.raises(deletion.PlanError, match="belongs to a revision"):
        deletion.plan({"kind": "items", "items": [{"store": "neo4j", "id": f"collection:{live}"}]})
    steps = deletion.plan({"kind": "project", "project_id": "shop"})["steps"]
    assert [step["args"] for step in steps if step["store"] == "neo4j"] == [{"collection": left}]


def test_tagged_data_is_orphaned_when_its_revision_or_project_is_gone():
    o = owners()
    assert classify_revision_ref("shop", REV, o)["owner"] == "revision"
    assert classify_revision_ref("shop", "rev_" + "b" * 32, o)["owner"] == "orphan"
    assert classify_revision_ref("gone", None, o)["owner"] == "orphan"
    assert classify_revision_ref(None, None, o)["owner"] == "legacy"


def test_project_inventory_includes_usage_and_preserves_unknown_on_failure(monkeypatch):
    import telemetry.registry as registry_module
    import telemetry.retention as retention

    class Registry:
        def project_revisions(self, project_id):
            return [{"revision_id": REV, "state": "ready"}]

    monkeypatch.setattr(registry_module, "default_registry", Registry)
    snapshot = {"projects": ["shop"], "stores": {}}
    expected = {"status": "unused", "reasons": ["Eligible for cleanup."]}
    monkeypatch.setattr(retention, "project_revision_usage", lambda *args, **kwargs: {REV: expected})
    rows = inventory.project_totals(snapshot)
    assert rows[0]["revisions"][0]["usage"] == expected

    def unavailable(*args, **kwargs):
        raise OSError("Assessment store is offline")

    monkeypatch.setattr(retention, "project_revision_usage", unavailable)
    rows = inventory.project_totals(snapshot)
    assert rows[0]["revisions"][0]["usage"]["status"] == "unknown"
    assert "Refresh" in rows[0]["revisions"][0]["usage"]["reasons"][0]


@pytest.fixture
def local_stores(tmp_path, monkeypatch):
    """A snapshot root and two project-scoped SQLite stores; network stores report nothing."""
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path / "snapshots"))
    files = {"snapshots": tmp_path / "snapshots" / "snapshots.sqlite", "code_quality": tmp_path / "cq.sqlite",
             "agent_runs": tmp_path / "runs.sqlite", "agent_checkpoints": tmp_path / "checkpoints.sqlite"}
    from telemetry.registry import SnapshotRegistry
    SnapshotRegistry(tmp_path / "snapshots")
    with sqlite3.connect(files["code_quality"]) as db:
        db.execute("CREATE TABLE performance_targets (id TEXT, project_id TEXT)")
        db.executemany("INSERT INTO performance_targets VALUES (?,?)", [("1", "shop"), ("2", "shop"), ("3", "other")])
        db.execute("CREATE TABLE app_settings (k TEXT)")
    with sqlite3.connect(files["agent_runs"]) as db:
        db.execute("CREATE TABLE tool_approvals (run_id TEXT, project_id TEXT)")
        db.executemany("INSERT INTO tool_approvals VALUES (?,?)", [("run-shop", "shop"), ("run-other", "other")])
    with sqlite3.connect(files["agent_checkpoints"]) as db:
        db.execute("CREATE TABLE checkpoints (thread_id TEXT)")
        db.executemany("INSERT INTO checkpoints VALUES (?)", [("run-shop",), ("run-other",)])
    maps = tmp_path / "maps"
    maps.mkdir()
    (maps / ("e" * 64 + ".json")).write_text("{}")
    monkeypatch.setattr(paths, "sqlite_files", lambda: files)
    monkeypatch.setattr(paths, "directories", lambda: {"repo_maps": maps})
    collectors = {name: (lambda o: []) for name in inventory.STORES}
    collectors["sqlite"] = inventory.collect_sqlite
    collectors["files"] = inventory.collect_files
    monkeypatch.setattr(inventory, "COLLECTORS", collectors)
    forgotten = []
    monkeypatch.setitem(deletion.EXECUTORS, "settings_forget_project", lambda project_id: forgotten.append(project_id))
    inventory.invalidate()
    yield {"files": files, "maps": maps, "forgotten": forgotten, "journal": Journal(tmp_path / "journal.sqlite")}
    inventory.invalidate()


def _count(path, sql):
    with sqlite3.connect(path) as db:
        return db.execute(sql).fetchone()[0]


def test_project_purge_removes_only_that_projects_rows(local_stores):
    files, journal = local_stores["files"], local_stores["journal"]
    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    actions = [step["action"] for step in planned["steps"]]
    assert actions.index("sqlite_delete_checkpoints") < next(
        i for i, s in enumerate(planned["steps"]) if s["args"].get("table") == "tool_approvals")
    job = deletion.start(planned["target"], planned["hash"], {"sub": "admin"}, journal=journal, background=False)
    assert journal.job(job["job_id"])["state"] == "succeeded"
    assert _count(files["code_quality"], "SELECT count(*) FROM performance_targets WHERE project_id='shop'") == 0
    assert _count(files["code_quality"], "SELECT count(*) FROM performance_targets WHERE project_id='other'") == 1
    assert _count(files["agent_runs"], "SELECT count(*) FROM tool_approvals") == 1
    assert _count(files["agent_checkpoints"], "SELECT thread_id FROM checkpoints") == "run-other"
    assert local_stores["forgotten"] == ["shop"]
    results = [entry["result"] for entry in journal.audit_entries(project_ids=["shop"])]
    assert results[:2] == ["succeeded", "started"]
    assert journal.audit_entries(project_ids=["nobody"]) == []


_placeholders = itertools.count()


def _insert(db, table, **values):
    """One row with the given values and a unique placeholder in every other required column."""
    for _, name, kind, notnull, default, pk in db.execute(f'PRAGMA table_info("{table}")').fetchall():
        if name not in values and (notnull or pk) and default is None and kind.upper() != "INTEGER":
            values[name] = f"{name}-{next(_placeholders)}"
        elif name not in values and notnull and default is None:
            values[name] = 0
    marks = ",".join("?" * len(values))
    db.execute(f'INSERT INTO "{table}" ({",".join(values)}) VALUES ({marks})', tuple(values.values()))


def _seed_dependents(db_check_ins, db_contracts, project, other):
    """A check-in, plan, roadmap and contract of `project`, each with dependent rows that carry no project id."""
    p = project
    _insert(db_check_ins, "check_ins", id=f"ci-{p}", project_id=p)
    _insert(db_check_ins, "check_in_activity", check_in_id=f"ci-{p}")
    _insert(db_check_ins, "check_in_analyses", check_in_id=f"ci-{p}")
    _insert(db_check_ins, "improvement_plans", plan_id=f"plan-{p}", project_id=p)
    for table in ("improvement_plan_tasks", "improvement_plan_evidence", "improvement_plan_snapshots",
                  "improvement_plan_activity"):
        _insert(db_check_ins, table, plan_id=f"plan-{p}", **({"lineage_id": f"lin-{p}"} if table.endswith("tasks") else {}))
    _insert(db_check_ins, "improvement_plan_links", lineage_id=f"lin-{p}", system="jira")
    _insert(db_check_ins, "improvement_roadmaps", roadmap_id=f"road-{p}", project_id=p)
    for table in ("improvement_roadmap_cards", "improvement_roadmap_evidence", "improvement_roadmap_activity"):
        _insert(db_check_ins, table, roadmap_id=f"road-{p}")
    _insert(db_contracts, "contract_sources", source_id=f"src-{p}", project_id=p)
    _insert(db_contracts, "contract_versions", source_id=f"src-{p}")
    _insert(db_contracts, "contract_revisions", source_id=f"src-{p}")
    _insert(db_contracts, "contract_generated", source_id=f"src-{p}")
    _insert(db_contracts, "contract_change_events", event_id=f"ev-{p}", source_id=f"src-{p}", provider_project_id=p)
    _insert(db_contracts, "contract_change_acks", event_id=f"ev-{p}", user_id="u1")
    # The other project attached to this project's contract, and linked to it.
    _insert(db_contracts, "contract_attachments", source_id=f"src-{p}", project_id=other)
    _insert(db_contracts, "project_links", consumer_project_id=other, provider_project_id=p, kind="consumes")


def test_project_purge_removes_rows_that_belong_to_the_project_through_a_parent(local_stores, tmp_path):
    from api_contracts.store import ContractStore
    from checkins.plan_store import PlanStore
    from checkins.roadmap import RoadmapStore
    from checkins.store import CheckInStore
    from telemetry.alert_store import AlertStore

    files = local_stores["files"]
    files["checkins"] = tmp_path / "snapshots" / "checkins.sqlite"
    files["contracts"] = tmp_path / "snapshots" / "contracts.sqlite"
    CheckInStore(files["checkins"]), PlanStore(files["checkins"]), RoadmapStore(files["checkins"])
    ContractStore(tmp_path / "snapshots")
    with sqlite3.connect(files["checkins"]) as checkins, sqlite3.connect(files["contracts"]) as contracts:
        _seed_dependents(checkins, contracts, "shop", "other")
        _seed_dependents(checkins, contracts, "other", "third")
    files["runtime_alerts"] = tmp_path / "snapshots" / "runtime_alerts.sqlite"
    alerts = AlertStore(files["runtime_alerts"])
    for project in ("shop", "other"):
        alerts.take_unless_quiet(project, ["slow_request /orders"], 60)
        alerts.add([{"project_id": project, "revision_id": "r", "kind": "slow_request", "title": "t", "body": "b"}])
        assert alerts.claim(alerts.after(0)[-1]["id"], "user:ann")
    inventory.invalidate()

    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    steps = planned["steps"]
    for database in ("checkins", "contracts", "runtime_alerts"):
        child = next(i for i, s in enumerate(steps)
                     if s["action"] == "sqlite_delete_project_children" and s["args"]["database"] == database)
        parents = [i for i, s in enumerate(steps)
                   if s["action"] == "sqlite_delete_project" and s["args"]["database"] == database]
        assert parents and child < min(parents)
    job = deletion.start(planned["target"], planned["hash"], {"sub": "admin"}, journal=local_stores["journal"],
                         background=False)
    assert local_stores["journal"].job(job["job_id"])["state"] == "succeeded"

    for database, tables in deletion.CHILD_ROWS.items():
        for table, _ in tables:
            # Every dependent table keeps only the other project's row (and that project's link to "third").
            assert _count(files[database], f'SELECT count(*) FROM "{table}"') == 1, table
    assert _count(files["checkins"], "SELECT count(*) FROM check_ins WHERE project_id='shop'") == 0
    assert _count(files["checkins"], "SELECT count(*) FROM check_in_activity WHERE check_in_id='ci-other'") == 1
    assert _count(files["contracts"], "SELECT count(*) FROM contract_sources") == 1
    assert _count(files["contracts"], "SELECT count(*) FROM contract_attachments WHERE source_id='src-other'") == 1
    assert [row["project_id"] for row in alerts.after(0)] == ["other"]
    assert _count(files["runtime_alerts"], "SELECT count(*) FROM alert_quiet") == 1


def test_every_sqlite_store_the_api_opens_is_known_to_data_management(monkeypatch, tmp_path):
    """A store missing here is invisible in the inventory and keeps a purged project's rows."""
    import re
    from pathlib import Path

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    known = {path.name for path in paths.sqlite_files().values()}
    app = Path(deletion.__file__).resolve().parents[1]
    used = set()
    for source in app.rglob("*.py"):
        if "tests" in source.parts:
            continue
        used |= set(re.findall(r"[\"']([a-z_-]+\.(?:sqlite|db))[\"']", source.read_text(encoding="utf-8")))
    not_stores = {"thumbs.db"}  # file names the overview skips as junk
    assert used - not_stores - known == set()


def test_execution_refuses_a_plan_that_changed_since_the_dry_run(local_stores):
    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    with pytest.raises(deletion.PlanChanged):
        deletion.start(planned["target"], "0" * 64, {"sub": "admin"}, journal=local_stores["journal"], background=False)
    assert _count(local_stores["files"]["code_quality"], "SELECT count(*) FROM performance_targets") == 3


def test_orphan_files_are_deletable_and_owned_data_is_not(local_stores):
    item = next(i for i in inventory.snapshot(refresh=True)["stores"]["files"]["items"])
    assert item["owner"] == "orphan" and item["deletable"]
    planned = deletion.plan({"kind": "items", "items": [{"store": "files", "id": item["id"]}]})
    deletion.start(planned["target"], planned["hash"], {"sub": "admin"}, journal=local_stores["journal"], background=False)
    assert not any(local_stores["maps"].iterdir())
    table = next(i for i in inventory.snapshot(refresh=True)["stores"]["sqlite"]["items"] if i["id"] == "code_quality:performance_targets")
    with pytest.raises(deletion.PlanError):
        deletion.plan({"kind": "items", "items": [{"store": "sqlite", "id": table["id"]}]})


def test_file_removal_stays_inside_the_managed_directory(local_stores):
    for name in ("..", "../x", "a/b"):
        with pytest.raises(deletion.PlanError):
            deletion.EXECUTORS["files_remove"](directory="repo_maps", name=name)


@pytest.fixture
def client(local_stores, monkeypatch):
    import data_admin.http as http

    monkeypatch.setenv("RAG_CALLBACK_SECRET", SECRET)
    monkeypatch.setattr(http, "_journal", local_stores["journal"])
    app = FastAPI()
    app.include_router(http.router)
    return TestClient(app)


def test_every_endpoint_requires_the_internal_secret(client):
    for method, path in (("get", "/data-admin/summary"), ("get", "/data-admin/orphans"), ("get", "/data-admin/audit"),
                         ("post", "/data-admin/deletions/plan"), ("post", "/data-admin/deletions/execute")):
        assert getattr(client, method)(path).status_code == 401
    assert client.get("/data-admin/summary", headers={"X-Internal-Secret": SECRET}).status_code == 200


def test_a_running_job_blocks_another_deletion(client, local_stores):
    headers = {"X-Internal-Secret": SECRET, "X-User-Id": "admin"}
    planned = client.post("/data-admin/deletions/plan", headers=headers,
                          json={"target": {"kind": "project", "project_id": "shop"}}).json()
    local_stores["journal"].create_job(actor_sub="someone", target={}, steps=[])
    response = client.post("/data-admin/deletions/execute", headers=headers,
                           json={"target": planned["target"], "hash": planned["hash"]})
    assert response.status_code == 409
    assert _count(local_stores["files"]["code_quality"], "SELECT count(*) FROM performance_targets") == 3


# Saved-analysis knowledge collections follow their revision
# (.archcore/knowledge-base/project-scoped-graph-identity.spec.md clause 12).
def test_knowledge_ownership_follows_its_revision():
    from data_admin.ownership import Owners, classify_collection

    rev = "rev_" + "1" * 32
    owners = Owners(projects={"shop"}, revisions={rev: "shop"}, collections={"snapshot_abc": ("shop", rev)})
    assert classify_collection("knowledge_snapshot_abc", owners) == classify_collection("snapshot_abc", owners)
    assert classify_collection("knowledge_snapshot_abc", owners)["revision_id"] == rev
    assert classify_collection("knowledge_snapshot_gone", owners)["owner"] == "orphan"
    assert classify_collection("proj_knowledge_Archive", owners)["owner"] == "legacy"


def test_project_purge_removes_handoff_rows_and_keeps_member_identities(local_stores, tmp_path):
    from handoff.store import TABLES, HandoffStore

    files = local_stores["files"]
    files["handoffs"] = tmp_path / "handoffs.sqlite"
    HandoffStore(files["handoffs"])
    with sqlite3.connect(files["handoffs"]) as db:
        for table in TABLES:
            if table == "handoff_identities":
                _insert(db, table, subject="alice", email="alice@example.com")
                continue
            for project in ("shop", "other"):
                _insert(db, table, project_id=project)
    inventory.invalidate()
    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    job = deletion.start(planned["target"], planned["hash"], {"sub": "admin"},
                         journal=local_stores["journal"], background=False)
    assert local_stores["journal"].job(job["job_id"])["state"] == "succeeded"
    for table in TABLES:
        if table == "handoff_identities":
            assert _count(files["handoffs"], f"SELECT count(*) FROM {table}") == 1
        else:
            assert _count(files["handoffs"], f"SELECT count(*) FROM {table} WHERE project_id='shop'") == 0, table
            assert _count(files["handoffs"], f"SELECT count(*) FROM {table} WHERE project_id='other'") == 1, table


def test_project_purge_removes_data_checks_their_runs_and_environments(local_stores, tmp_path):
    from data_checks.store import TABLES, DataCheckStore

    files = local_stores["files"]
    files["data_checks"] = tmp_path / "data_checks.sqlite"
    DataCheckStore(files["data_checks"])
    with sqlite3.connect(files["data_checks"]) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == set(TABLES)
        for table in TABLES:
            for project in ("shop", "other"):
                _insert(db, table, project_id=project)
    inventory.invalidate()
    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    job = deletion.start(planned["target"], planned["hash"], {"sub": "admin"},
                         journal=local_stores["journal"], background=False)
    assert local_stores["journal"].job(job["job_id"])["state"] == "succeeded"
    for table in TABLES:
        assert _count(files["data_checks"], f"SELECT count(*) FROM {table} WHERE project_id='shop'") == 0, table
        assert _count(files["data_checks"], f"SELECT count(*) FROM {table} WHERE project_id='other'") == 1, table


def test_the_data_check_store_is_the_file_data_management_lists(tmp_path, monkeypatch):
    from data_checks.store import DataCheckStore

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    assert DataCheckStore().path == paths.sqlite_files()["data_checks"] == tmp_path / "data_checks.sqlite"


def test_project_purge_removes_planning(local_stores, tmp_path):
    from planning.store import TABLES, PlanningStore

    files = local_stores["files"]
    files["planning"] = tmp_path / "planning.sqlite"
    PlanningStore(files["planning"])
    with sqlite3.connect(files["planning"]) as db:
        for table in TABLES:
            for project in ("shop", "other"):
                _insert(db, table, project_id=project)
    inventory.invalidate()
    planned = deletion.plan({"kind": "project", "project_id": "shop"})
    job = deletion.start(planned["target"], planned["hash"], {"sub": "admin"}, journal=local_stores["journal"], background=False)
    assert local_stores["journal"].job(job["job_id"])["state"] == "succeeded"
    for table in TABLES:
        assert [_count(files["planning"], f"SELECT count(*) FROM {table} WHERE project_id='{project}'") for project in ("shop", "other")] == [0, 1], table
