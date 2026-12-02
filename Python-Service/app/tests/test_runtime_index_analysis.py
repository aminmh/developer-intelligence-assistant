import json

import pytest

from analysis.index_baseline import resolve_baseline
from telemetry.analysis import AnalysisError
from telemetry.index_analysis import analyze_indexes
from telemetry.runtime import MAX_GROUP_SHAPES, _database_summary, query_shape, query_shape_hash


@pytest.fixture(autouse=True)
def _remote_source_allowed(monkeypatch):
    import infra.remote_consent as consent

    monkeypatch.setattr(consent, "remote_source_allowed", lambda project_id, **kwargs: True)


def test_query_shape_keeps_normalized_text_and_drops_anything_with_literals():
    assert query_shape("SELECT  *  FROM orders\nWHERE user_id = ?") == "SELECT * FROM orders WHERE user_id = ?"
    assert query_shape("SELECT * FROM users WHERE email = 'a@b.c'") is None
    assert query_shape("SELECT * FROM t WHERE id = 1234567") is None
    assert query_shape("x" * 1001) is None
    assert query_shape(None) is None and query_shape("") is None
    assert query_shape_hash("0123456789abcdef") == "0123456789abcdef"
    assert query_shape_hash("not a hash") is None


def _call(shape, ms=2.0, symbol="OrderRepository::find"):
    return {"span_id": "s", "duration_ms": ms, "db_system": "mysql", "db_namespace": "shop", "operation": "SELECT",
            "table_ids": ["shop.orders"], "shape": shape, "symbol_id": symbol, "caller_symbol_id": None}


def test_database_summary_groups_distinct_shapes_with_a_cap():
    shapes = [f"SELECT * FROM orders WHERE col{i} = ?" for i in range(MAX_GROUP_SHAPES + 3)]
    calls = [_call(shape) for shape in shapes] + [_call(shapes[0]), _call(None)]
    group = _database_summary(calls, 100)["groups"][0]
    assert len(group["shapes"]) == MAX_GROUP_SHAPES and len(set(group["shapes"])) == MAX_GROUP_SHAPES


def _schema_draft(draft_id="d1", database="shop", engine="mysql", project="pizza"):
    tables = [{"id": "t1", "name": "orders", "columns": [
        {"id": "c1", "name": "id", "type": "bigint", "nullable": False},
        {"id": "c2", "name": "user_id", "type": "bigint", "nullable": False},
        {"id": "c3", "name": "created_at", "type": "datetime", "nullable": False}],
        "keys": [{"id": "k1", "kind": "primary", "column_ids": ["c1"]}],
        "indexes": [{"id": "i1", "name": "orders_user_id", "column_ids": ["c2"], "unique": False}],
        "inspection_metadata": []}]
    provenance = {"project_id": project, "engine": engine, "engine_version": "8", "database": database,
                  "extracted_at": "2026-11-20T10:00:00Z", "coverage": {"complete": True, "warnings": []}}
    return {"id": draft_id, "provenance": provenance, "baseline": {"tables": tables}}


class FakeStore:
    def __init__(self, drafts):
        self.drafts = drafts

    def list(self):
        return [{"id": d["id"], "provenance": d["provenance"]} for d in self.drafts]

    def get(self, draft_id):
        return next(d for d in self.drafts if d["id"] == draft_id)


def test_resolve_baseline_matches_project_engine_and_database():
    store = FakeStore([_schema_draft("other", database="blog"), _schema_draft("mine")])
    result = resolve_baseline(store, "pizza", "mariadb", "shop", ["shop.orders", "shop.missing"])
    assert result["status"] == "ok" and result["draft_id"] == "mine"
    table = result["tables"][0]
    assert table["indexes"] == [{"name": "orders_user_id", "columns": ["user_id"], "unique": False}]
    assert table["keys"] == [{"kind": "primary", "columns": ["id"]}]
    assert result["missing_tables"] == ["missing"]
    assert resolve_baseline(store, "other-project", "mysql", "shop", ["orders"])["status"] == "no_baseline"
    assert resolve_baseline(store, "pizza", "postgresql", "shop", ["orders"])["status"] == "no_baseline"


def _detail(shape="SELECT * FROM orders WHERE user_id = ? ORDER BY created_at"):
    calls = [_call(shape) for _ in range(4)]
    return {"available": True, "request": {"method": "GET", "route": "/orders", "duration_ms": 50},
            "database_calls": calls, "database_summary": _database_summary(calls, 50)}


def _baseline_loader(store):
    return lambda project, system, namespace, tables: resolve_baseline(store, project, system, namespace, tables)


def test_no_shapes_and_no_baseline_return_a_status_without_calling_the_model():
    def model(*_args, **_kwargs):
        raise AssertionError("the model must not be called")

    store = FakeStore([_schema_draft()])
    no_shapes = analyze_indexes("pizza", {}, _detail(shape=None), "remote",
                                baseline_loader=_baseline_loader(store), model_call=model)
    assert no_shapes["status"] == "no_shapes" and no_shapes["findings"] == []
    no_baseline = analyze_indexes("pizza", {}, _detail(), "remote",
                                  baseline_loader=_baseline_loader(FakeStore([])), model_call=model)
    assert no_baseline["status"] == "no_baseline"


def test_analysis_sends_shapes_and_schema_only_and_drops_invented_columns():
    prompts = []

    def model(prompt, **kwargs):
        prompts.append(prompt)
        return json.dumps({"findings": [
            {"group_ids": ["g1", "g99"], "table": "orders", "status": "suboptimal_index", "columns": ["user_id", "created_at"],
             "reason": "ORDER BY created_at needs a composite index.", "confidence": "medium",
             "draft_ddl": "CREATE INDEX orders_user_created ON orders (user_id, created_at)"},
            {"group_ids": ["g1"], "table": "orders", "status": "missing_index", "columns": ["tenant_id"], "reason": "x"},
            {"group_ids": ["g1"], "table": "ghost", "status": "missing_index", "columns": [], "reason": "x"},
            {"group_ids": ["g1"], "table": "orders", "status": "redundant_index", "columns": ["user_id"], "reason": "r",
             "draft_ddl": "DROP INDEX orders_user_id ON orders"},
        ], "coverage_gaps": ["Selectivity is unknown."]}), "remote-chat", "remote"

    result = analyze_indexes("pizza", {"revision_id": "rev_x"}, _detail(), "remote",
                             baseline_loader=_baseline_loader(FakeStore([_schema_draft()])), model_call=model)
    assert "WHERE user_id = ?" in prompts[0] and "orders_user_id" in prompts[0] and "<data " in prompts[0]
    assert "db.query.text" not in prompts[0]
    assert [f["status"] for f in result["findings"]] == ["suboptimal_index", "redundant_index"]
    first = result["findings"][0]
    assert first["group_ids"] == ["g1"] and first["draft_ddl"].startswith("CREATE INDEX")
    assert result["findings"][1]["draft_ddl"] is None  # only CREATE statements are shown
    assert any("tenant_id" in gap or "not in the saved schema" in gap for gap in result["coverage_gaps"])
    assert result["baseline"]["extracted_at"] == "2026-11-20T10:00:00Z" and result["provider"] == "remote"


def test_remote_provider_requires_project_consent(monkeypatch):
    import infra.remote_consent as consent

    monkeypatch.setattr(consent, "remote_source_allowed", lambda project_id, **kwargs: False)
    with pytest.raises(AnalysisError):
        analyze_indexes("pizza", {}, _detail(), "remote",
                        baseline_loader=_baseline_loader(FakeStore([_schema_draft()])),
                        model_call=lambda *a, **k: ("{}", "m", "remote"))


def test_invalid_model_output_is_a_client_error():
    with pytest.raises(AnalysisError):
        analyze_indexes("pizza", {}, _detail(), "local",
                        baseline_loader=_baseline_loader(FakeStore([_schema_draft()])),
                        model_call=lambda *a, **k: ("not json", "m", "local"))
