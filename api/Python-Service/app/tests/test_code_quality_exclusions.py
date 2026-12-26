import asyncio
import io
import sqlite3
import zipfile

import pytest

from code_quality.service import ReportStore
from inspection.source_inventory import inventory_archive
from infra.exclusions import matches_exclusion, normalize_exclusion_patterns


def _zip_sources(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return buffer.getvalue()


def test_normalize_project_exclusions_strips_deduplicates_and_rejects_unsafe_patterns():
    assert normalize_exclusion_patterns([" src/legacy/ ", "src/legacy", "**/generated/**"]) == [
        "**/generated/**", "src/legacy",
    ]

    for pattern in ("../secrets", "/etc/passwd", "src//file.py", "src/./file.py", "src/" + "a" * 300):
        with pytest.raises(ValueError):
            normalize_exclusion_patterns([pattern])


@pytest.mark.parametrize(
    ("path", "patterns", "expected"),
    [
        ("app/Legacy/Controller.php", ["app/Legacy"], True),
        ("app/Legacy/Controller.php", ["app/*/Controller.php"], True),
        ("packages/a/generated/client.py", ["**/generated/**"], True),
        ("app/Other/Controller.php", ["app/Legacy/Controller.php"], False),
        ("app/Legacy/Controller.php", ["app/Lega?y/*.php"], True),
    ],
)
def test_project_exclusion_globs_match_files_and_directory_descendants(path, patterns, expected):
    assert matches_exclusion(path, patterns) is expected


def test_inventory_applies_project_exclusions_before_source_evidence_collection():
    archive = _zip_sources({
        "src/Keep.php": "<?php\nreturn true;\n",
        "src/Legacy/Controller.php": "<?php\nreturn false;\n",
        "project_data/test_inputs/Example.py": "print('fixture')\n",
        "packages/app/templates/client.ts": "export const template = true;\n",
    })

    languages, _, files, stats, _ = inventory_archive(
        archive, ["src/Legacy", "project_data/test_inputs/**", "**/templates/**"],
    )

    assert files == ["src/Keep.php"]
    assert languages == {"php": 1}
    assert stats["user_excluded_files"] == 3
    assert stats["scanned_files"] == 1
    assert stats["detected_files"] == 4


def test_project_exclusions_persist_independently_per_project(tmp_path):
    store = ReportStore(tmp_path / "quality.db")

    saved = store.save_exclusions("pizza", ["tests/fixtures/**", "src/Legacy"])
    store.save_exclusions("other-project", ["vendor/**"])

    assert saved == ["src/Legacy", "tests/fixtures/**"]
    assert store.exclusions("pizza") == saved
    assert store.exclusions("other-project") == ["vendor/**"]
    assert store.exclusions("new-project") == []


def test_source_reads_use_the_saved_patterns_and_never_open_excluded_files_on_a_damaged_store(monkeypatch, tmp_path):
    from infra.exclusions import saved_exclusions

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    assert saved_exclusions("pizza") == []  # no assessment ran yet
    assert not (tmp_path / "code_quality.sqlite").exists()

    ReportStore().save_exclusions("pizza", ["src/Legacy"])
    assert saved_exclusions("pizza") == ["src/Legacy"]
    assert saved_exclusions("other-project") == []

    (tmp_path / "code_quality.sqlite").write_bytes(b"not a database" * 100)
    with pytest.raises(sqlite3.DatabaseError):
        saved_exclusions("pizza")


def test_assessment_shares_filtered_inventory_and_persists_exclusion_provenance(monkeypatch, tmp_path):
    import code_quality.flow_tracing as flow_tracing
    import code_quality.php_design as php_design
    import static_rules.rules as rules
    import code_quality.semantic_context as semantic_context
    import code_quality.service as service

    monkeypatch.setenv("TELEMETRY_SNAPSHOT_ROOT", str(tmp_path))
    store = ReportStore(tmp_path / "quality.db")
    store.save_exclusions("pizza", ["src/Legacy"])
    archive = _zip_sources({
        "src/Keep.php": "<?php\nreturn true;\n",
        "src/Legacy/Controller.php": "<?php\nreturn false;\n",
        "src/Legacy/README.md": "# Old\n",
        "README.md": "# Pizza\n",
        ".env": "DB_PASSWORD=x\n",
    })
    seen = {}

    def run_static(_archive, files, _custom_rules):
        seen["static"] = list(files)
        return [], [], None

    def retrieve_semantic(_project, _revision, _snapshot, files, *_args):
        seen["semantic"] = list(files)
        return ({"status": "available_no_matches", "revision_id": "rev_0123456789abcdef0123456789abcdef",
                 "retriever_version": "test", "query_count": 0, "evidence_count": 0, "reason": "No matches."}, [])

    def retrieve_flow(_project, _revision, _snapshot, files, **_kw):
        seen["flow"] = list(files)
        return ({"status": "unavailable", "revision_id": "rev_0123456789abcdef0123456789abcdef",
                 "tracer_version": "test", "flow_types": [], "limits": {}, "edge_types": [], "reason": "Unavailable."}, [])

    monkeypatch.setattr(rules, "CustomRuleStore", lambda: type("Rules", (), {"enabled": lambda self, _user, _project=None: []})())
    monkeypatch.setattr(service, "_run_static_rules", run_static)
    monkeypatch.setattr(semantic_context, "retrieve_revision_context", retrieve_semantic)
    monkeypatch.setattr(flow_tracing, "retrieve_revision_call_traces", retrieve_flow)
    monkeypatch.setattr(php_design, "build_php_assessment_evidence_from_archive", lambda *_args: (
        {"status": "unavailable", "reason": "Parser intentionally isolated in this inventory test."}, [], [],
    ))
    def score(evidence, *_args):
        categories = {
            category: {"assessed": True, "score": 60, "reason": f"Reviewed {category} source context.",
                       "evidence_ids": [next(row["evidence_id"] for row in evidence
                                             if row.get("category") == category and row.get("kind") != "coverage")]}
            for category in service.SOURCE_CATEGORIES
        }
        return categories, "test-model", "test-provider", None, [], []

    monkeypatch.setattr(service, "_score", score)

    report = service.assess_revision(
        "pizza", "rev_0123456789abcdef0123456789abcdef",
        {"commit_sha": "a" * 40, "source_archive_sha256": "b" * 64},
        archive, "alice", store,
    )

    assert seen == {"static": ["src/Keep.php"], "semantic": ["src/Keep.php"], "flow": ["src/Keep.php"]}
    assert report["coverage"]["user_exclusion_patterns"] == ["src/Legacy"]
    assert report["coverage"]["user_excluded_files"] == 1
    evidence = report["coverage"]["evidence_files"]  # plan task 13: excluded paths stay out, secrets by name only
    assert evidence["by_kind"] == {"docs": 1, "secret": 1} and evidence["excluded_files"] == 1
    assert {(row["path"], row["readable"]) for row in evidence["files"]} == {("README.md", True), (".env", False)}
    assert store.get_report("pizza", report["report_id"]) == report


def test_exclusion_api_requires_internal_service_auth_and_rejects_invalid_patterns(monkeypatch, tmp_path):
    from fastapi import HTTPException
    from starlette.requests import Request

    import code_quality.http as http

    store = ReportStore(tmp_path / "quality.db")
    monkeypatch.setattr(http, "ReportStore", lambda: store)
    monkeypatch.setenv("RAG_CALLBACK_SECRET", "x" * 40)

    def request(method: str, payload: bytes = b"", secret: bytes = b"x" * 40) -> Request:
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.request", "body": b"", "more_body": False}
            sent = True
            return {"type": "http.request", "body": payload, "more_body": False}

        return Request({
            "type": "http", "method": method, "path": "/projects/pizza/exclusions",
            "headers": [(b"x-internal-secret", secret), (b"x-user-id", b"alice")],
        }, receive)

    assert http.get_project_exclusions("pizza", request("GET")) == {"patterns": []}
    assert asyncio.run(http.put_project_exclusions(
        "pizza", request("PUT", b'{"patterns":["tests/fixtures/**"]}'),
    )) == {"patterns": ["tests/fixtures/**"]}
    assert store.exclusions("pizza") == ["tests/fixtures/**"]

    with pytest.raises(HTTPException) as invalid:
        asyncio.run(http.put_project_exclusions(
            "pizza", request("PUT", b'{"patterns":["../outside"]}'),
        ))
    assert invalid.value.status_code == 422
    assert store.exclusions("pizza") == ["tests/fixtures/**"]

    with pytest.raises(HTTPException) as unauthorized:
        http.get_project_exclusions("pizza", request("GET", secret=b"wrong"))
    assert unauthorized.value.status_code == 401


def test_exclusions_apply_to_an_archive_with_a_wrapper_folder_with_or_without_naming_it():
    files = {"repo-main/public/index.php": "<?php echo 1;", "repo-main/src/App.php": "<?php echo 2;",
             "repo-main/src/public/Keep.php": "<?php echo 3;"}
    for pattern, kept in (("public/**", 2), ("repo-main/public/**", 2)):
        _, _, scanned, stats, _ = inventory_archive(_zip_sources(files), [pattern])
        assert len(scanned) == kept
        assert stats["user_excluded_files"] == 1
        assert not any(path.endswith("public/index.php") for path in scanned)
    # A project-relative pattern does not reach a same-named folder deeper in the tree.
    assert any(path.endswith("src/public/Keep.php") for path in scanned)


def test_a_lone_project_folder_is_not_taken_for_a_wrapper():
    # `src/` is part of the project, so `Legacy/**` names a root folder that does not exist here.
    files = {"src/Legacy/a.php": "<?php echo 1;", "src/App.php": "<?php echo 2;"}
    _, _, scanned, stats, _ = inventory_archive(_zip_sources(files), ["Legacy/**"])
    assert sorted(scanned) == ["src/App.php", "src/Legacy/a.php"]
    assert stats["user_excluded_files"] == 0
    _, _, scanned, stats, _ = inventory_archive(_zip_sources(files), ["src/Legacy/**"])
    assert scanned == ["src/App.php"] and stats["user_excluded_files"] == 1


def test_source_tree_reports_the_wrapper_the_assessment_uses():
    from code_quality.source_view import list_source_tree

    wrapped = _zip_sources({"repo-main/public/index.php": "x", "repo-main/src/App.php": "y"})
    assert list_source_tree(wrapped)[1] == "repo-main"
    assert "repo-main/public" in list_source_tree(wrapped)[0]
    assert list_source_tree(_zip_sources({"src/App.php": "y", "src/Lib.php": "z"}))[1] == ""
    assert list_source_tree(_zip_sources({"composer.json": "{}", "repo-main/a.php": "y"}))[1] == ""
