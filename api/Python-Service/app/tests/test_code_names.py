"""Guessed names of the code a question asks for (index/code_names.py)."""

import pytest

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
