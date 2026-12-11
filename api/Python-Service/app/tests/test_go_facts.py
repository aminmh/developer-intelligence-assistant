"""Go design metrics (profile go-1), call facts and reachability models on the Tree-sitter producer.

Spec: @.archcore/code-quality/language-fact-producers.spec.md, rules 25-28 and 32-34.
"""
from __future__ import annotations

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects import ts_index

STORE = '''package store

import (
	"database/sql"
	"net/http"
	osexec "os/exec"
)

type Repo struct {
	db    *sql.DB
	limit int
	Logger
}

type Finder interface{ Find(id string) error }

func (r *Repo) Handle(w http.ResponseWriter, req *http.Request) {
	q := req.FormValue("q")
	if q == "" && r.limit > 0 {
		return
	} else if q == "x" {
		r.limit++
	}
	for i := 0; i < 3; i++ {
		switch v := any(q).(type) {
		case string:
			_ = v
		default:
		}
	}
	r.run(q)
	_ = &http.Client{}
}

func (r *Repo) run(q string) {
	rows, _ := r.db.Query("select " + q)
	_ = rows
	cmd := osexec.Command("sh", q)
	_ = cmd
}

func Open(dsn string) (*Repo, error) {
	db, err := sql.Open("postgres", dsn)
	return &Repo{db: db}, err
}
'''

LOGGER = '''package store

type Logger struct{ prefix string }

func (l Logger) Log(message string) { _ = l.prefix + message }
'''


@pytest.fixture
def go_output(tmp_path):
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "repo.go").write_text(STORE)
    (tmp_path / "store" / "logger.go").write_text(LOGGER)
    return ts_index.produce_chunks(str(tmp_path), "go")


def _by_name(output):
    return {chunk["fq_symbol_name"]: chunk for chunk in output["chunks"]}


def test_go_chunks_carry_code_metrics_under_go_1(go_output):
    chunks = _by_name(go_output)
    repo, handle, run = chunks["store\\Repo"], chunks["store\\Repo::Handle"], chunks["store\\Repo::run"]
    assert repo["node_type"] == "class" and repo["metric_schema"] == "code-metrics-1"
    assert repo["constructor_dependencies"] == [{"name": "db", "type": "database/sql.DB"},
                                                {"name": "Logger", "type": "store\\Logger"}]
    assert chunks["store\\Finder"]["node_type"] == "interface"
    assert handle["parent_symbol"] == "store\\Repo" and handle["visibility"] == "public"
    assert run["visibility"] == "private"
    # 1 + if + && + else-if + for + `case string` = 6 (the default case does not count)
    assert handle["cyclomatic"] == 6
    assert handle["max_nesting"] == 2                       # for > type switch; else-if stays at depth 1
    assert handle["type_checks"] == 1                       # the type switch
    assert handle["param_count"] == 2
    assert handle["reads_properties"] == ["limit"] and handle["writes_properties"] == ["limit"]
    assert handle["instantiates"] == ["net/http.Client"]
    assert run["reads_properties"] == ["db"]
    assert chunks["store\\Open"]["node_type"] == "function"
    assert chunks["store\\Open"]["instantiates"] == ["database/sql.Open", "store\\Repo"]
    assert "store\\Repo::run" in handle["called_symbols"]


def test_go_units_score_with_plugin_vocabulary_and_skip_type_rules(go_output):
    from agent.core.capability import Capability
    from agent.plugins.languages.go import GoLanguagePlugin
    from code_quality.design_metrics import build_units, load_rubric, unavailable_rules, vocabulary_from_records

    plugin = GoLanguagePlugin()
    spec = plugin.producers()[0]
    assert (spec.metric_profile, spec.tier, spec.version) == ("go-1", "syntax", "tree-sitter-go-2")
    chunks = go_output["chunks"]
    for chunk in chunks:                                     # the indexer stamps these (producer_pass)
        chunk.update(metric_profile=spec.metric_profile, metric_fields=list(spec.metric_fields))
    rubric, _ = load_rubric()
    units = build_units(chunks, rubric, vocabulary_from_records(plugin.provide(Capability.DESIGN_VOCABULARY, None)))
    repo = next(unit for unit in units if unit["declaration"]["fq_symbol_name"] == "store\\Repo")
    assert repo["language"] == "go" and repo["metric_profile"] == "go-1"
    assert repo["metrics"]["method_count"] == 2
    assert repo["metrics"]["infrastructure_instantiations"] == 1     # &http.Client{} in Handle
    missing = {row["rule"]: row["missing_field"] for row in unavailable_rules(units, rubric)}
    assert missing == {"dip-concrete-dependencies": "resolved_types", "lsp-unsupported-override": "throws"}


def test_go_sites_match_the_plugin_reachability_models(go_output):
    from agent.plugins.languages.go.plugin import reachability_models
    from code_quality.flow_tracing import _matches
    from projects.go_facts import GoFacts

    sites = GoFacts(go_output["facts"]).sites()
    models = reachability_models()

    def matched(role):
        return {(site["scope"], (site.get("call") or {}).get("name") or (site.get("input") or {}).get("name"))
                for site in sites for model in models if model.role == role and _matches(model.match_dict(), site)}

    assert matched("source") == {("store\\Repo::Handle", "FormValue")}
    assert matched("sink") == {("store\\Repo::run", "Query"), ("store\\Repo::run", "Command")}


def test_request_input_reaches_sql_and_command_sinks_through_the_call_graph(go_output):
    from agent.plugins.languages.go.plugin import reachability_models
    from code_quality.flow_tracing import build_call_traces
    from projects.go_facts import GoFacts
    from telemetry.snapshot import Snapshot

    project, revision, sha = "shop", "rev_" + "0" * 31 + "1", "a" * 64
    snapshot = {"state": "ready", "project_id": project, "revision_id": revision, "commit_sha": None,
                "source_archive_sha256": sha, "collection_name": Snapshot(project, None, sha).collection}
    from telemetry.snapshot import source_filter

    identity = {"project_id": project, "revision_id": revision, "source_archive_sha256": sha, "dirty": False,
                "collection": snapshot["collection_name"], **source_filter(snapshot)}
    payloads = [{**chunk, "file_path": chunk["file"], **identity} for chunk in go_output["chunks"]]
    summary, evidence = build_call_traces(project, revision, snapshot, payloads, ["store/repo.go", "store/logger.go"],
                                          sites=GoFacts(go_output["facts"]).sites(), models=reachability_models())
    assert summary["languages"] == ["go"] and summary["trace_count"] >= 1
    paths = [row for row in evidence if row.get("kind") == "semantic_trace"]
    assert any("Handle" in str(row) and "run" in str(row) for row in paths)
