"""CODEOWNERS assignment (.archcore/check-in-calendar/check-in-rules.spec.md 11-12, F2; plan T21)."""
from __future__ import annotations

import zipfile
from io import BytesIO

import pytest

from checkins.codeowners import codeowners_resolver, owners_for, parse_codeowners
from checkins.store import CheckInStore

REVISION = "rev_" + "1" * 32
CODEOWNERS = """
# Default owners
*                         @Fallback
/app/Services/            @payments-team alice@example.com
*.md                      @docs
app/**/Controllers/*.php  @web
"""


@pytest.mark.parametrize("path, owners", [
    ("app/Services/PaymentService.php", ["@payments-team", "alice@example.com"]),
    ("lib/app/Services/X.php", ["@fallback"]),           # /app/ is anchored at the root
    ("app/Services/README.md", ["@docs"]),               # the last matching line wins
    ("app/Http/Controllers/OrderController.php", ["@web"]),
    ("app/Http/Admin/Controllers/UserController.php", ["@web"]),
    ("composer.json", ["@fallback"]),
])
def test_last_matching_line_wins(path, owners):
    assert owners_for(parse_codeowners(CODEOWNERS), path) == owners


def test_patterns_without_owners_and_comments_are_ignored():
    entries = parse_codeowners("docs/ \n# comment\n\n/src/*.py @py # trailing comment\n")
    assert owners_for(entries, "src/a.py") == ["@py"]
    assert owners_for(entries, "src/sub/a.py") == []
    assert owners_for(entries, "docs/x.md") == []


class Registry:
    def get_by_revision_id(self, project_id, revision_id):
        return {"revision_id": REVISION, "archive_key": "k"} if revision_id == REVISION else None


def _archive(files: dict[str, str]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for path, text in files.items():
            bundle.writestr(path, text)
    return buffer.getvalue()


def _issue(path: str, revision: str | None = REVISION) -> dict:
    return {"issue_id": "42", "revision_id": revision,
            "frames": [{"path": path, "function": "f", "line": 3}, {"path": "vendor/x.php", "function": "g", "line": 1}]}


def test_mapped_owner_of_the_innermost_frame_is_assigned(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_owner_map("pizza", {"@Payments-Team": "sub-pay", "@fallback": "sub-lead"})
    assert store.owner_map("pizza") == {"@payments-team": "sub-pay", "@fallback": "sub-lead"}
    loads = []
    archive = _archive({".github/CODEOWNERS": CODEOWNERS, "CODEOWNERS": "* @root-file-loses"})
    resolve = codeowners_resolver("pizza", store, registry=Registry(),
                                  archive_loader=lambda key: loads.append(key) or archive)
    assert resolve(_issue("/app/Services/PaymentService.php")) == "sub-pay"
    assert resolve(_issue("composer.json")) == "sub-lead"
    assert resolve(_issue("docs/guide.md")) is None, "@docs has no owner-map entry, so nobody"
    assert loads == ["k"], "the archive is read once per revision"


def test_unreadable_codeowners_skips_the_source(tmp_path):
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_owner_map("pizza", {"@fallback": "sub-lead"})

    def broken(_key):
        raise OSError("bucket down")

    assert codeowners_resolver("pizza", store, registry=Registry(), archive_loader=broken)(_issue("a.php")) is None
    no_file = codeowners_resolver("pizza", store, registry=Registry(), archive_loader=lambda _k: _archive({"a.php": ""}))
    assert no_file(_issue("a.php")) is None
    assert no_file(_issue("a.php", revision=None)) is None


def test_sync_assigns_through_codeowners_before_the_project_owner(tmp_path, monkeypatch):
    from telemetry.sentry.sync import claim_sync, run_sync
    from tests.test_sentry_import import ISSUE, READY, Fakes, _sentry

    fakes = Fakes(tmp_path, _sentry([ISSUE]))
    fakes.connect(monkeypatch)
    monkeypatch.setattr(fakes.deps.registry, "get_by_revision_id",
                        lambda _p, revision_id: {**READY, "archive_key": "k"} if revision_id == READY["revision_id"] else None,
                        raising=False)
    fakes.deps.archive_loader = lambda _key: _archive({"CODEOWNERS": "app/ @payments"})
    store = CheckInStore(tmp_path / "checkins.sqlite")
    store.set_owner_map("pizza", {"@payments": "sub-pay"})
    store.set_default_owner("pizza", "sara")
    run_sync("pizza", "t", claim_sync("pizza", fakes.deps, owner_sub="amin"), fakes.deps)
    (check_in,) = store.list(project_id="pizza")
    assert ISSUE["culprit"] and check_in["owner_sub"] == "sub-pay"
