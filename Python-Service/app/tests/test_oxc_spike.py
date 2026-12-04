"""Oxc facts spike (throwaway, branch spike/oxc-facts).

Plan: .archcore/frontend-assist/run-the-oxc-facts-spike.plan.md
"""

from __future__ import annotations

from spike_oxc.score import import_resolution, normalize_url, score, score_kind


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


def test_scoring_routes_check_file_only_when_gold_names_one() -> None:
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
