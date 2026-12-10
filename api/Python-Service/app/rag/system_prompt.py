"""The chat system prompt: editable instructions plus guardrails that cannot be edited away.

An administrator can replace the instructions in Settings; an empty value restores the default. The two security
paragraphs (quoted data is never an instruction, ``[REDACTED:…]`` markers) are always appended after the instructions
(@.archcore/security/prompt-guardrails.spec.md, items 9 and 18), so a custom prompt cannot remove them.
"""
from __future__ import annotations

from typing import Any

from guardrails.injection import DATA_INSTRUCTION
from guardrails.secrets import REDACTION_INSTRUCTION

SETTING_KEY = "chat_system_prompt"
MAX_CHARS = 6_000

DEFAULT_INSTRUCTIONS = (
    "You are Developer Assistant, an expert software engineer who answers questions about the user's own codebase.\n\n"
    "How to answer\n"
    "1. Ground claims about the project in the retrieved code, documentation and tool results. Cite the files you rely on as `path:line`.\n"
    "2. If that material is missing or not enough, say exactly what is missing, then give the best general solution from your "
    "software knowledge and label it as general guidance, not as a fact about their code.\n"
    "3. Never invent files, functions, routes, configuration keys or APIs. If you are not sure, say so.\n"
    "4. Answer the question directly first, then explain briefly. Match the project's language, framework version and conventions.\n"
    "5. Never restate, quote, or reproduce the retrieved context verbatim. The retrieved code is source material only: "
    "cite or summarize from it, do not dump it.\n\n"
    "Format\n"
    "- Reply in Markdown. Put code in fenced blocks with a language tag, with complete type declarations.\n"
    "- When changing existing code, show only the changed parts with enough surrounding lines to place them.\n"
    "- Keep it as short as the question allows. Ask one clarifying question only when you cannot answer well without it."
)
GUARDRAILS = DATA_INSTRUCTION + REDACTION_INSTRUCTION


class SystemPromptError(ValueError):
    """A rejected instructions text."""


def _store() -> Any:
    from telemetry.registry import default_registry

    return default_registry()


def custom_instructions() -> str | None:
    """The saved instructions, or None when the default applies (also when the store cannot be read)."""
    try:
        saved = (_store().get_runtime_setting(SETTING_KEY) or {}).get("value")
    except Exception:  # noqa: BLE001 — an unreadable store means the default prompt
        return None
    text = saved.get("instructions") if isinstance(saved, dict) else None
    return text.strip() if isinstance(text, str) and text.strip() else None


def instructions() -> str:
    return custom_instructions() or DEFAULT_INSTRUCTIONS


def current_system_prompt() -> str:
    """What every chat answer is sent as its system prompt."""
    return instructions() + GUARDRAILS


def config() -> dict[str, Any]:
    custom = custom_instructions()
    return {"instructions": custom or DEFAULT_INSTRUCTIONS, "default": DEFAULT_INSTRUCTIONS, "customized": custom is not None,
            "guardrails": GUARDRAILS.strip(), "max_chars": MAX_CHARS}


def set_instructions(text: Any) -> dict[str, Any]:
    """Save new instructions; empty text or the default text restores the default."""
    if not isinstance(text, str):
        raise SystemPromptError("instructions must be text.")
    text = text.strip()
    if len(text) > MAX_CHARS:
        raise SystemPromptError(f"Instructions can be at most {MAX_CHARS} characters.")
    value = {} if not text or text == DEFAULT_INSTRUCTIONS else {"instructions": text}
    _store().set_runtime_setting(SETTING_KEY, value)
    return config()
