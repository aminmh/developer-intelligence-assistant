"""Guessed names of the code a question asks for (index/code_names.py)."""

import pytest

import infra.remote_consent as consent

import runtime.llm as llm
from index import code_names as names


@pytest.fixture
def model(monkeypatch):
    """The external model: answers with ``reply``, or raises it, and keeps the calls."""
    state = type("Model", (), {"reply": "redeemGiftCode applyGiftCode", "calls": []})()

    def complete(prompt, **options):
        state.calls.append((prompt, options))
        if isinstance(state.reply, Exception):
            raise state.reply
        return llm.CompletionResult(state.reply, "m", "remote")

    names._ask.cache_clear()
    monkeypatch.setattr(llm, "complete_with_model", complete)
    monkeypatch.setattr(llm, "remote_configured", lambda: True)
    monkeypatch.setattr(llm, "remote_endpoint", lambda: ("http://model/v1", "key", "m"))
    yield state
    names._ask.cache_clear()


def test_only_the_question_is_sent_and_never_to_the_local_model(model):
    assert names.code_names("کد هدیه کجا استفاده می‌شود؟") == "redeemGiftCode applyGiftCode"
    prompt, options = model.calls[0]
    assert prompt == "کد هدیه کجا استفاده می‌شود؟"
    assert options["provider"] == "remote" and options["fallback_to_local"] is False
    assert options["timeout"] == names.TIMEOUT_SECONDS and options["max_retries"] == 0


def test_a_repeated_question_is_asked_once(model):
    assert names.code_names("where?") == names.code_names("where?") and len(model.calls) == 1


def test_a_failed_call_gives_no_names_and_is_tried_again(model):
    model.reply = TimeoutError("slow")
    assert names.code_names("where?") == ""
    model.reply = "findIt"
    assert names.code_names("where?") == "findIt"


def test_only_names_are_kept_from_the_answer(model):
    model.reply = "1. `redeemGift()`, redeemGift\n- کد " + " ".join(f"name{i}" for i in range(30))
    found = names.code_names("where?").split()
    assert found[:2] == ["redeemGift", "name0"] and len(found) == names._MAX_NAMES


def test_no_external_model_means_no_call(model, monkeypatch):
    monkeypatch.setattr(llm, "remote_configured", lambda: False)
    assert names.code_names("where?") == "" and model.calls == []


# --- names for a project's own texts ------------------------------------------------------------------

@pytest.fixture
def allowed(monkeypatch):
    projects = {"shop"}

    def require(project_id):
        if project_id not in projects:
            raise consent.RemoteSourceNotAllowed(project_id)

    monkeypatch.setattr(consent, "require_remote_source_allowed", require)
    return projects


def test_a_projects_text_goes_out_only_with_its_consent(model, allowed):
    assert names.project_code_names("shop", "A gift code works once.") == model.reply
    for project in ("other", None, ""):
        assert names.project_code_names(project, "A gift code works once.") == ""
    assert len(model.calls) == 1


def test_secrets_are_removed_from_a_projects_text(model, allowed):
    names.project_code_names("shop", "Sign in with password=hunter2hunter2 first")
    assert "hunter2" not in model.calls[0][0]


def test_several_texts_keep_their_order(model, allowed, monkeypatch):
    monkeypatch.setattr(names, "code_names", lambda text: text.upper())
    assert names.names_for_each("shop", ["a", "b", "c"]) == ["A", "B", "C"]
    assert names.names_for_each("shop", []) == []


def test_data_checks_look_for_the_names_of_the_description(monkeypatch):
    from data_checks import evidence
    from index import llamaindex_layer as layer

    asked = {}
    monkeypatch.setattr(names, "project_code_names", lambda project, text: f"{project}: {text}")
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: type("R", (), {
        "get_by_revision_id": staticmethod(lambda *_: {"collection_name": "snapshot_a"})})())
    monkeypatch.setattr(layer.CodePropertyGraph, "hybrid_retrieve",
                        lambda self, *_args, code_names=None, **_options: asked.update(names=code_names()) or {"results": []})
    context = type("C", (), {"project_id": "shop", "revision_id": "rev"})()
    assert evidence._described(context, None, "orders without a customer") == []
    assert asked == {"names": "shop: orders without a customer"}


@pytest.mark.parametrize("collection, asked", [("snapshot_a", "shop: refunds"), ("legacy", None), (None, None)])
def test_the_search_endpoint_asks_only_for_a_projects_revision(monkeypatch, collection, asked):
    import main
    from index import llamaindex_layer as layer

    monkeypatch.setattr(names, "project_code_names", lambda project, text: f"{project}: {text}")
    monkeypatch.setattr("telemetry.registry.default_registry", lambda: type("R", (), {
        "ready_revision_for_collection": staticmethod(
            lambda name: {"project_id": "shop", "revision_id": "rev"} if name.startswith("snapshot_") else None)})())
    monkeypatch.setattr(layer.CodePropertyGraph, "hybrid_retrieve",
                        lambda self, *, code_names=None, **_options: {"names": code_names() if code_names else None})
    assert main.search_all({"query": "refunds", "collection": collection}) == {"names": asked}
