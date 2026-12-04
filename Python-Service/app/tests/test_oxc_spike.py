"""Oxc facts spike (throwaway, branch spike/oxc-facts).

Plan: .archcore/frontend-assist/run-the-oxc-facts-spike.plan.md
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from spike_oxc.score import KINDS, import_resolution, normalize_url, score, score_kind

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "oxc_spike"
SAMPLES = ("angular", "react", "vue")
MINIMUM = {"http_calls": 5, "components": 5, "routes": 3}
# The React sample reaches its API only through an Orval client generated at build time and not
# committed (src/shared/api/generated/), so no endpoint URL is visible: it tests HTTP false positives only.
NO_VISIBLE_HTTP = {"react"}


@pytest.mark.parametrize("sample", (*SAMPLES, "heldout"))
def test_gold_sample_is_pinned_and_labelled(sample: str) -> None:
    root = FIXTURES / sample
    repo, commit = (root / "PIN").read_text().split()
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    gold = json.loads((root / "gold.json").read_text())
    assert (gold["sample"], gold["repo"], gold["commit"]) == (sample, repo, commit)
    for kind, minimum in MINIMUM.items():
        if kind == "http_calls" and sample in NO_VISIBLE_HTTP:
            assert gold[kind] == []
            continue
        assert len(gold[kind]) >= minimum, f"{sample}: {kind} has {len(gold[kind])} entries"
    for kind in KINDS:
        for entry in gold[kind]:
            if not entry.get("file"):
                continue
            path = root / entry["file"]
            assert path.is_file(), f"{sample}: {kind} names a missing file {entry['file']}"
            if "line" in entry:
                assert 1 <= entry["line"] <= len(path.read_text(encoding="utf-8").splitlines()), entry


@pytest.mark.parametrize("sample", SAMPLES)
def test_baseline_exports_every_kind(sample: str) -> None:
    from spike_oxc.treesitter_facts import facts

    result = facts(FIXTURES / sample, sample)
    assert result["producer"] == "tree-sitter" and result["sample"] == sample
    assert result["components"], f"{sample}: no components"
    assert result["imports"], f"{sample}: no imports"
    assert all({"file", "specifier", "resolved"} <= set(i) for i in result["imports"])
    assert all(set(c) == {"method", "url", "file", "line"} for c in result["http_calls"])
    assert result["seconds"] >= 0
    json.dumps(result)


def test_baseline_counts_parse_errors_in_broken_files() -> None:
    from spike_oxc.treesitter_facts import facts

    result = facts(FIXTURES / "broken" / "react", "react")
    assert len(result["parse_errors"]) == 10


@pytest.mark.parametrize("sample", SAMPLES)
def test_gold_sample_has_ten_broken_files(sample: str) -> None:
    from spike_oxc.make_broken import COUNT, SUFFIXES, has_error

    broken = FIXTURES / "broken" / sample
    files = [p for p in broken.rglob("*") if p.suffix in SUFFIXES]
    assert len(files) == COUNT
    assert all(has_error(p) for p in files)
    assert (broken / "package.json").is_file()


def test_scoring_normalizes_url_templates() -> None:
    assert normalize_url("${environment.apiUrl}/articles/${slug}/comments") == "/articles/{}/comments"
    assert normalize_url("/articles/:slug?limit=10") == "/articles/{}"
    assert normalize_url("https://api.example.com/user/") == "/user"
    assert normalize_url("`/profiles/${username}/follow`") == "/profiles/{}/follow"
    assert normalize_url("articles/{id}") == "/articles/{}"
    assert normalize_url(None) is None


def test_scoring_matches_http_calls_within_two_lines() -> None:
    gold = [{"method": "GET", "url": "/articles/{}", "file": "src/api.ts", "line": 10}]
    near = [{"method": "get", "url": "${base}/articles/${slug}", "file": "src/api.ts", "line": 12}]
    far = [{"method": "GET", "url": "/articles/{}", "file": "src/api.ts", "line": 13}]
    assert score_kind("http_calls", gold, near)["tp"] == 1
    result = score_kind("http_calls", gold, far)
    assert (result["tp"], result["fp"], result["fn"]) == (0, 1, 1)


def test_scoring_counts_each_found_item_once() -> None:
    gold = [{"name": "ArticleList", "file": "src/ArticleList.tsx"}] * 2
    found = [{"name": "ArticleList", "file": "src/ArticleList.tsx", "line": 3}]
    result = score_kind("components", gold, found)
    assert (result["tp"], result["fn"], result["recall"], result["precision"]) == (1, 1, 50.0, 100.0)


def test_scoring_routes_check_file_only_when_expected_names_one() -> None:
    assert score_kind("routes", [{"path": "/editor/:slug", "file": None}],
                      [{"path": "/editor/{}", "file": "src/Editor.vue"}])["tp"] == 1
    assert score_kind("routes", [{"path": "/editor/:slug", "file": "src/Editor.vue"}],
                      [{"path": "/editor/{}", "file": "src/Other.vue"}])["tp"] == 0


def test_scoring_import_resolution_share() -> None:
    imports = [
        {"file": "a.ts", "specifier": "./b", "resolved": "b.ts"},
        {"file": "a.ts", "specifier": "@/store", "resolved": None},
        {"file": "a.ts", "specifier": "vue", "resolved": None},
    ]
    result = import_resolution(imports, ["@/"])
    assert (result["local"], result["resolved"], result["share"], result["unresolved"]) == (2, 1, 50.0, ["@/store"])


def test_scoring_whole_sample() -> None:
    gold = {"sample": "vue", "local_prefixes": [], "stores": [{"name": "useUser", "file": "src/store/user.ts"}]}
    facts = {"producer": "oxc", "stores": [{"name": "useUser", "file": "./src/store/user.ts", "line": 4}],
             "parse_errors": [{"file": "x.ts", "count": 2}], "seconds": 0.5}
    result = score(gold, facts)
    assert result["stores"]["recall"] == 100.0
    assert result["http_calls"]["recall"] is None
    assert (result["parse_errors"], result["seconds"]) == (2, 0.5)
