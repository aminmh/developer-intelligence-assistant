"""Python design metrics from ``ast`` (metric profile python-1), hand-computed on a small fixture.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 25-28.
"""
from __future__ import annotations

from code_quality.design_metrics import build_units, exceeds, load_rubric, unavailable_rules, vocabulary_from_records
from projects.lang_index import produce_chunks

SOURCE = '''\
import requests
from app.store import Repository


class OrderService:
    def __init__(self, repo: Repository, limit: int):
        self.repo = repo
        self.limit = limit

    def place(self, order, retries=3):
        if not order:
            raise ValueError("empty")
        for item in order.items:
            if isinstance(item, dict) and item.get("qty") or retries:
                self.total = self.total + 1
        session = requests.Session()
        return [x for x in order.items if x]

    def _helper(self):
        try:
            with open("f") as handle:
                return handle.read()
        except OSError:
            raise NotImplementedError("later")
'''


def _chunks(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "orders.py").write_text(SOURCE)
    return {chunk["name"]: chunk for chunk in produce_chunks(str(tmp_path), "python")["chunks"]}


def test_python_chunks_carry_code_metrics_1(tmp_path):
    chunks = _chunks(tmp_path)
    cls, place, helper = chunks["OrderService"], chunks["place"], chunks["_helper"]
    assert cls["node_type"] == "class" and cls["fq_symbol_name"] == "app\\orders\\OrderService"
    assert cls["metric_schema"] == "code-metrics-1"
    assert cls["constructor_dependencies"] == [{"name": "repo", "type": "app.store.Repository"},
                                               {"name": "limit", "type": "int"}]
    assert place["parent_symbol"] == cls["fq_symbol_name"] and place["method_name"] == "place"
    assert place["fq_symbol_name"] == "app\\orders\\OrderService::place" and place["visibility"] == "public"
    # 1 + if + for + if + `and` + `or` + comprehension if = 7
    assert place["cyclomatic"] == 7
    assert place["max_nesting"] == 2            # for > if
    assert place["param_count"] == 2            # order, retries (self excluded)
    assert place["type_checks"] == 1
    assert place["reads_properties"] == ["total"] and place["writes_properties"] == ["total"]
    assert place["instantiates"] == ["requests.Session"]
    assert place["throws"] == ["ValueError"]
    assert helper["visibility"] == "private"
    assert helper["max_nesting"] == 2           # try > with
    assert helper["cyclomatic"] == 2            # 1 + except
    assert helper["throws"] == ["NotImplementedError"]


def test_python_units_score_with_plugin_vocabulary_and_skip_unsupplied_rules(tmp_path):
    from agent.plugins.languages.python import PythonLanguagePlugin
    from agent.core.capability import Capability

    chunks = list(_chunks(tmp_path).values())
    plugin = PythonLanguagePlugin()
    spec = plugin.producers()[0]
    for chunk in chunks:   # the indexer stamps these (producer_pass)
        chunk.update(metric_profile=spec.metric_profile, metric_fields=list(spec.metric_fields))
    rubric, _ = load_rubric()
    vocabulary = vocabulary_from_records(plugin.provide(Capability.DESIGN_VOCABULARY, None))
    units = build_units(chunks, rubric, vocabulary)
    assert len(units) == 1 and units[0]["language"] == "python" and units[0]["metric_profile"] == "python-1"
    assert units[0]["metrics"]["infrastructure_instantiations"] == 1   # requests.Session
    missing = {row["rule"]: row["missing_field"] for row in unavailable_rules(units, rubric)}
    assert missing == {"dip-concrete-dependencies": "resolved_types", "lsp-unsupported-override": "resolved_types"}
    concrete = next(rule for rule in rubric["rules"] if rule["id"] == "dip-concrete-dependencies")
    assert not exceeds(units[0], concrete)
