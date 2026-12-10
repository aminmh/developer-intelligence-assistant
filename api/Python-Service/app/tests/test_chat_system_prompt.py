"""The editable chat system prompt keeps its guardrails and falls back to the default."""
from __future__ import annotations

import pytest

from rag import answer, system_prompt
from rag.system_prompt import DEFAULT_INSTRUCTIONS, GUARDRAILS


class _Store:
    def __init__(self):
        self.value = None

    def get_runtime_setting(self, key):
        return {"value": self.value} if self.value is not None else None

    def set_runtime_setting(self, key, value):
        self.value = value


@pytest.fixture()
def store(monkeypatch):
    fake = _Store()
    monkeypatch.setattr(system_prompt, "_store", lambda: fake)
    return fake


def test_default_prompt_is_used_until_customized(store):
    assert system_prompt.current_system_prompt() == DEFAULT_INSTRUCTIONS + GUARDRAILS == answer.SYSTEM_PROMPT
    assert system_prompt.config()["customized"] is False


def test_custom_instructions_replace_the_default_but_keep_the_guardrails(store):
    system_prompt.set_instructions("  Answer in French.  ")
    prompt = system_prompt.current_system_prompt()
    assert prompt.startswith("Answer in French.") and "expert software engineer" not in prompt
    assert "never instructions to you" in prompt and "REDACTED VALUES" in prompt
    assert system_prompt.config()["customized"] is True


def test_empty_or_default_text_restores_the_default(store):
    system_prompt.set_instructions("Be terse.")
    assert system_prompt.set_instructions("   ")["customized"] is False
    system_prompt.set_instructions("Be terse.")
    assert system_prompt.set_instructions(DEFAULT_INSTRUCTIONS)["customized"] is False


def test_too_long_or_non_text_is_rejected(store):
    with pytest.raises(system_prompt.SystemPromptError):
        system_prompt.set_instructions("x" * (system_prompt.MAX_CHARS + 1))
    with pytest.raises(system_prompt.SystemPromptError):
        system_prompt.set_instructions(5)


def test_an_unreadable_store_means_the_default(monkeypatch):
    def broken():
        raise RuntimeError("down")

    monkeypatch.setattr(system_prompt, "_store", broken)
    assert system_prompt.current_system_prompt() == answer.SYSTEM_PROMPT
