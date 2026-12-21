"""handoffs.sqlite: schema and registration with Data management (handoff spec Surface and clause 54)."""
import sqlite3

from data_admin import paths
from handoff.store import TABLES, HandoffStore


def test_store_creates_every_table_and_reports_first_creation(tmp_path):
    path = tmp_path / "handoffs.sqlite"
    store = HandoffStore(path)
    assert store.created
    with sqlite3.connect(path) as db:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(TABLES) <= names
    assert not HandoffStore(path).created


def test_every_project_table_carries_a_project_id_so_a_purge_reaches_it(tmp_path):
    path = tmp_path / "handoffs.sqlite"
    HandoffStore(path)
    with sqlite3.connect(path) as db:
        for table in TABLES:
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            # Identities are a person's own addresses and outlive any one project.
            assert ("project_id" in columns) == (table != "handoff_identities"), table


def test_the_store_lives_in_the_snapshot_root_and_is_known_to_data_management(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    assert paths.sqlite_files()["handoffs"] == tmp_path / "handoffs.sqlite"
    assert HandoffStore().path == tmp_path / "handoffs.sqlite"


def test_a_second_open_assignment_for_the_same_member_is_refused(tmp_path):
    store = HandoffStore(tmp_path / "handoffs.sqlite")
    row = ("shop", "alice", "operator", "2026-12-21T00:00:00+00:00", "membership")
    with store.connect() as db:
        db.execute("""INSERT INTO handoff_assignments(assignment_id, project_id, subject, role, started_at, opened_by)
                      VALUES('a1', ?, ?, ?, ?, ?)""", row)
    try:
        with store.connect() as db:
            db.execute("""INSERT INTO handoff_assignments(assignment_id, project_id, subject, role, started_at, opened_by)
                          VALUES('a2', ?, ?, ?, ?, ?)""", row)
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("two open assignments were stored")
