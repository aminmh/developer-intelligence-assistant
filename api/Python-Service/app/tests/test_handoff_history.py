"""Commit ranges, changed files and co-author trailers from a history artifact (handoff 37, F3-F4; worklog 20)."""
import shutil
import subprocess

import pytest

from infra.commit_history import clean_co_authors, read_range
from tests.test_history_secrets import GIT_ENV, _artifact, _git

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed here")


@pytest.fixture
def repo(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "--quiet", "--initial-branch=main")
    shas = []
    for number in range(5):
        (origin / f"f{number}.py").write_text(f"x = {number}\n")
        _git(origin, "add", "--all")
        message = f"commit {number}"
        if number == 3:
            message += ("\n\nBody line\n\nCo-authored-by: Claude <noreply@anthropic.com>\n"
                        "co-authored-by: Pat <pat@example.test>")
        subprocess.run(["git", "commit", "--quiet", "-m", message], cwd=origin, env=GIT_ENV, check=True)
        shas.append(_git(origin, "rev-parse", "HEAD"))
    return origin, shas


def test_a_range_lists_commits_after_the_base_newest_first_with_files_and_trailers(tmp_path, repo):
    origin, shas = repo
    artifact = _artifact(tmp_path, origin, shas[-1], 5)
    result = read_range(artifact, shas[-1], shas[1])
    assert result["status"] == "complete"
    assert [c["sha"] for c in result["commits"]] == [shas[4], shas[3], shas[2]]
    third = result["commits"][1]
    assert third["subject"] == "commit 3" and third["files"] == ["f3.py"]
    assert third["co_authors"] == ["Claude <noreply@anthropic.com>", "Pat <pat@example.test>"]
    assert third["author_email"] == "dev@example.test"
    assert result["files"] == ["f2.py", "f3.py", "f4.py"]


def test_a_base_older_than_the_artifact_lists_everything_as_partial(tmp_path, repo):
    origin, shas = repo
    artifact = _artifact(tmp_path, origin, shas[-1], 2)
    result = read_range(artifact, shas[-1], shas[0])
    assert (result["status"], result["reason"]) == ("partial", "beyond_history")
    assert [c["sha"] for c in result["commits"]] == [shas[4], shas[3]]


def test_no_artifact_or_a_bad_one_is_unavailable(tmp_path, repo):
    origin, shas = repo
    assert read_range(None, shas[-1], shas[0])["reason"] == "no_history"
    assert read_range(b"junk", shas[-1], shas[0])["reason"] == "history_failed"
    artifact = _artifact(tmp_path, origin, shas[-1], 5)
    assert read_range(artifact, shas[-1], "not-a-sha")["status"] == "unavailable"


def test_co_authors_are_capped_and_trimmed():
    many = [f"Agent {n} <a{n}@x.test>" for n in range(15)] + ["x" * 300, "  Agent 1   <a1@x.test> "]
    cleaned = clean_co_authors(many)
    assert len(cleaned) == 10 and all(len(value) <= 200 for value in cleaned)
    assert cleaned.count("Agent 1 <a1@x.test>") == 1
