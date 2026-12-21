"""Co-authors in commit metadata (work-log spec 17-19)."""
import base64
import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

from telemetry.commit_meta import FORMAT, clean, decode_header, parse_log

GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "Ana", "GIT_AUTHOR_EMAIL": "ana@shop.test",
           "GIT_COMMITTER_NAME": "Ana", "GIT_COMMITTER_EMAIL": "ana@shop.test", "PATH": os.environ.get("PATH", "")}


def _repo(tmp_path: Path, message: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *args: subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, check=True, capture_output=True)  # noqa: E731
    run("init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a")
    run("add", "a.txt")
    run("commit", "-q", "-m", message)
    return repo


def _log(repo: Path) -> bytes:
    return subprocess.run(["git", "log", "-1", f"--format={FORMAT}"], cwd=repo, env=GIT_ENV, check=True,
                          capture_output=True).stdout


def test_parse_log_reads_co_author_trailers_case_insensitively(tmp_path):
    repo = _repo(tmp_path, "Fix totals\n\nco-authored-by: Claude <noreply@anthropic.com>\nCo-Authored-By: Bo <bo@shop.test>\n")
    meta = parse_log(_log(repo), "main")
    assert meta["subject"] == "Fix totals" and meta["branch"] == "main"
    assert meta["co_authors"] == ["Claude <noreply@anthropic.com>", "Bo <bo@shop.test>"]


def test_a_commit_without_trailers_and_the_old_five_part_format_still_parse(tmp_path):
    repo = _repo(tmp_path, "Plain commit")
    meta = parse_log(_log(repo))
    assert meta["subject"] == "Plain commit" and "co_authors" not in meta
    old = "Ana\x1fana@shop.test\x1fAna\x1f2026-12-01T10:00:00+00:00\x1fOld hook"
    assert parse_log(old)["subject"] == "Old hook"
    assert parse_log("too\x1ffew") is None


def test_co_authors_are_capped_at_ten_of_200_characters():
    meta = clean({"subject": "s", "co_authors": [f"P{i} <p{i}@x.test>" for i in range(15)] + ["x" * 201, 5, " A  <a@x.test> "]})
    assert len(meta["co_authors"]) == 10 and all(len(value) <= 200 for value in meta["co_authors"])
    assert clean({"subject": "s", "co_authors": "not a list"}) == {"subject": "s"}


def test_the_header_carries_co_authors():
    header = base64.b64encode(json.dumps({"subject": "s", "co_authors": ["Claude <noreply@anthropic.com>"]}).encode()).decode()
    assert decode_header(header)["co_authors"] == ["Claude <noreply@anthropic.com>"]


SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "commit-meta.py"


@pytest.mark.skipif(not SCRIPT.is_file(), reason="scripts/ is not mounted in the API image")
@pytest.mark.parametrize("message, expected", [
    ("Fix\n\nCo-authored-by: Claude <noreply@anthropic.com>\n", ["Claude <noreply@anthropic.com>"]), ("Plain", None)])
def test_the_hook_script_sends_co_authors(tmp_path, message, expected):
    spec = importlib.util.spec_from_file_location("commit_meta_script", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    repo = _repo(tmp_path, message)
    out = subprocess.run(["python3", str(SCRIPT), str(repo)], env=GIT_ENV, check=True, capture_output=True, text=True).stdout
    meta = json.loads(base64.b64decode(out))
    assert meta["subject"] == message.splitlines()[0] and meta.get("co_authors") == expected
    assert decode_header(out.strip())["subject"] == meta["subject"]
