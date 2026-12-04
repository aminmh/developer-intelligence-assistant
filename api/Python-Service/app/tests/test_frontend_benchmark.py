"""UI map benchmark on pinned RealWorld front ends (plan port-import-aware-recognizers-to-the-ui-map, Phase 3).

Gold sets were labelled by hand from source in the Oxc facts spike (branch spike/oxc-facts); the
labelling rules are in the plan's task notes and in projects/frontend/benchmark.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter_language_pack")

from projects.frontend.benchmark import KINDS, import_resolution, normalize_url, score, score_kind, ui_map_facts

SAMPLES_DIR = Path(__file__).resolve().parent / "fixtures" / "frontend_samples"
SAMPLES = ("angular", "react", "vue", "heldout")
# The React FSD sample calls its API only through an Orval client generated at build time and not committed.
NO_VISIBLE_HTTP = {"react"}


# ── scorer ──

def test_scoring_normalizes_url_templates():
    assert normalize_url("${environment.apiUrl}/articles/${slug}/comments") == "/articles/{}/comments"
    assert normalize_url("/articles/:slug?limit=10") == "/articles/{}"
    assert normalize_url("https://api.example.com/user/") == "/user"
    assert normalize_url("articles/{id}") == "/articles/{}"
    assert normalize_url(None) is None


def test_scoring_matches_http_calls_within_two_lines():
    gold = [{"method": "GET", "url": "/articles/{}", "file": "src/api.ts", "line": 10}]
    assert score_kind("http_calls", gold, [{"method": "get", "url": "${base}/articles/${slug}", "file": "src/api.ts", "line": 12}])["tp"] == 1
    far = score_kind("http_calls", gold, [{"method": "GET", "url": "/articles/{}", "file": "src/api.ts", "line": 13}])
    assert (far["tp"], far["fp"], far["fn"]) == (0, 1, 1)


def test_scoring_import_resolution_share():
    imports = [{"file": "a.ts", "specifier": "./b", "resolved": "b.ts"},
               {"file": "a.ts", "specifier": "@/store", "resolved": None},
               {"file": "a.ts", "specifier": "vue", "resolved": None}]
    result = import_resolution(imports, ["@/"])
    assert (result["local"], result["resolved"], result["share"]) == (2, 1, 50.0)


# ── samples ──

@pytest.mark.parametrize("sample", SAMPLES)
def test_samples_are_pinned_and_labelled(sample):
    root = SAMPLES_DIR / sample
    repo, commit = (root / "PIN").read_text().split()
    assert re.fullmatch(r"[0-9a-f]{40}", commit) and (root / "LICENSE").is_file()
    gold = json.loads((root / "gold.json").read_text())
    assert (gold["repo"], gold["commit"]) == (repo, commit)
    assert gold["components"] and gold["routes"]
    assert gold["http_calls"] or sample in NO_VISIBLE_HTTP
    for kind in KINDS:
        for entry in gold[kind]:
            if entry.get("file"):
                assert (root / entry["file"]).is_file(), entry


@pytest.fixture(scope="module")
def results():
    return {sample: score(json.loads((SAMPLES_DIR / sample / "gold.json").read_text()),
                          ui_map_facts(SAMPLES_DIR / sample, sample)) for sample in SAMPLES}


def _totals(results, kinds):
    tp = sum(results[s][k]["tp"] for s in SAMPLES for k in kinds)
    fp = sum(results[s][k]["fp"] for s in SAMPLES for k in kinds)
    fn = sum(results[s][k]["fn"] for s in SAMPLES for k in kinds)
    return 100.0 * tp / (tp + fn), 100.0 * tp / (tp + fp)


def test_ui_map_scores_hold_on_the_samples(results):
    """Acceptance: HTTP calls plus components recall >= 98%, precision >= 95% (spike baseline: 86% / 95%)."""
    recall, precision = _totals(results, ("http_calls", "components"))
    assert recall >= 98.0, results
    assert precision >= 95.0, results


def test_ui_map_scores_hold_for_react_routes_and_stores(results):
    """React FSD routes are constants in other files and route objects split across files (spike baseline: 0%)."""
    assert results["react"]["routes"]["recall"] >= 95.0
    assert all(results[s]["stores"]["recall"] == 100.0 for s in SAMPLES)


def test_ui_map_scores_hold_for_generated_and_relative_clients(results):
    """Vue's generated client (`this.request({path, method})`) and the held-out axios calls with relative paths."""
    assert results["vue"]["http_calls"]["recall"] == 100.0
    assert results["heldout"]["http_calls"]["recall"] == 100.0
