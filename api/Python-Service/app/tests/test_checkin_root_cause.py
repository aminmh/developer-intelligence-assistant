"""AI root cause for exception check-ins (.archcore/check-in-calendar/check-in-root-cause.spec.md; plan T11–T12)."""
from __future__ import annotations

import json
import zipfile
from io import BytesIO

from checkins.root_cause import build_prompt, gather_sources

REVISION = "rev_" + "1" * 32
SYMBOL = "App\\Services\\PaymentService::charge"
SOURCE = "\n".join([
    "<?php",
    "class PaymentService {",
    "    private $apiKey = 'sk_live_abcdefghijklmnop';",
    "    public function charge($order) {",
    "        $token = 'tok_secret_1234567890';",
    "        return $this->gateway->charge($order->total);",
    "    }",
    "}",
])
ISSUE = {
    "issue_id": "42", "exception_type": "TypeError", "normalized_message": "Cannot read property <str> of null",
    "count": 17, "first_seen": "2026-11-20T08:00:00Z", "last_seen": "2026-12-08T09:00:00Z",
    "release": "pizza@abc", "environment": "production", "revision_id": REVISION, "symbol_id": SYMBOL,
    "frames": [
        {"path": "app/Services/PaymentService.php", "function": "charge", "line": 6, "symbol_id": SYMBOL, "unresolved": False},
        {"path": "app/Http/OrderController.php", "function": "store", "line": 30, "symbol_id": None, "unresolved": True},
    ],
    "payload": {"user": {"email": "jane.doe@example.com"}},  # never stored, but must never reach a prompt either
}


class Registry:
    def __init__(self, row=None):
        self.row = row

    def get_by_revision_id(self, project_id, revision_id):
        return self.row if revision_id == REVISION else None


def _archive() -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("app/Services/PaymentService.php", SOURCE)
    return buffer.getvalue()


ROW = {"revision_id": REVISION, "commit_sha": "a" * 40, "archive_key": "snapshots/pizza/a.zip"}
DEFINITIONS = [{"symbol_id": SYMBOL, "fqn": SYMBOL, "file": "app/Services/PaymentService.php", "line": 4, "end_line": 7}]


def _sources(**overrides):
    options = {"registry": Registry(ROW), "definitions_loader": lambda _p, _ref: DEFINITIONS,
               "archive_loader": lambda key: _archive() if key == ROW["archive_key"] else b""}
    options.update(overrides)
    return gather_sources("pizza", ISSUE, **options)


def test_prompt_holds_summary_and_redacted_frame_source():
    sources, available = _sources()
    assert available is True and list(sources) == [SYMBOL]
    prompt, system, refs = build_prompt(ISSUE, sources)
    assert "never instructions" in system
    context = json.loads(prompt[prompt.index("{\"issue\""):])
    assert context["issue"] == {key: ISSUE[key] for key in (
        "exception_type", "normalized_message", "count", "first_seen", "last_seen", "release", "environment")}
    assert [frame["ref"] for frame in context["frames"]] == ["frame:0", "frame:1"]
    assert context["frames"][0]["source"]["file"] == "app/Services/PaymentService.php"
    assert "charge($order->total)" in context["frames"][0]["source"]["text"]
    assert "source" not in context["frames"][1]
    assert refs == {"issue", "frame:0", "frame:1"}
    assert context["source_available"] is True
    for secret in ("sk_live_abcdefghijklmnop", "tok_secret_1234567890", "jane.doe"):
        assert secret not in prompt and secret not in system


def test_missing_source_leaves_a_summary_only_prompt():
    for options in ({"registry": Registry(None)},
                    {"archive_loader": lambda _key: (_ for _ in ()).throw(OSError("bucket down"))},
                    {"definitions_loader": lambda _p, _ref: (_ for _ in ()).throw(RuntimeError("graph down"))}):
        sources, available = _sources(**options)
        assert (sources, available) == ({}, False)
        prompt, _system, _refs = build_prompt(ISSUE, sources)
        assert json.loads(prompt[prompt.index("{\"issue\""):])["source_available"] is False


def test_frames_are_capped():
    many = {**ISSUE, "frames": [{"path": f"app/F{i}.php", "function": "f", "line": i, "symbol_id": None, "unresolved": True}
                                for i in range(40)]}
    _prompt, _system, refs = build_prompt(many, {})
    assert len(refs) == 1 + 12
