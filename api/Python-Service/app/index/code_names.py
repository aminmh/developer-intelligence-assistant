"""Likely class and method names for a question, guessed by the external model.

Keyword search only finds words that stand in the code. A question in other words, or in another language, holds few
of them; the names a developer would probably have used hold more. Only the question goes to the model. Callers of
``code_names`` have already removed secrets from it and checked the project's consent; ``project_code_names`` does both
(@.archcore/knowledge-base/code-search-with-keywords-and-embeddings.spec.md).
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

logger = logging.getLogger(__name__)

# Search goes on without the names after this; the model usually answers in under a second.
TIMEOUT_SECONDS = 5
_MAX_QUESTION_CHARS = 2000
_MAX_NAMES = 12
_REQUESTS_AT_ONCE = 5
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,79}")

# On 36 questions, names put the right code in the top 10 for 72% to 81% of them (the answers vary), loose words 69%.
_INSTRUCTIONS = """You help a keyword search find source code. The search only matches words that appear in the code, \
which is written in English.
Given a question about a code base in any language, guess how a developer would have named the code that answers it. \
Reply with 6 to 10 likely class or method names in camelCase, most likely first, with different wordings of the same \
idea.
Reply with the names only, separated by spaces."""


def code_names(question: str) -> str:
    """The guessed names, separated by spaces; empty when the external model is not set up or does not answer."""
    from runtime.llm import remote_configured, remote_endpoint

    if not question.strip() or not remote_configured():
        return ""
    base_url, _, model = remote_endpoint()
    try:
        return _ask(question.strip()[:_MAX_QUESTION_CHARS], base_url, model)
    except Exception as exc:  # noqa: BLE001 — the names only add to the search
        logger.warning("No code names for the question: %s", type(exc).__name__)
        return ""


def project_code_names(project_id: str | None, text: str) -> str:
    """The names for a text about one project's code, such as a business rule. Empty unless the project lets its content
    go to the external model."""
    from guardrails.secrets import GuardrailError, redact_or_block
    from infra.remote_consent import RemoteSourceNotAllowed, require_remote_source_allowed

    if not project_id:  # consent belongs to a project, so without one nobody has given it
        return ""
    try:
        require_remote_source_allowed(project_id)
        clean = redact_or_block(text).text
    except (RemoteSourceNotAllowed, GuardrailError) as exc:
        logger.info("No code names for project=%s: %s", project_id, type(exc).__name__)
        return ""
    return code_names(clean)


def names_for_each(project_id: str, texts: list[str]) -> list[str]:
    """``project_code_names`` of several texts, asked for at the same time."""
    if not texts:
        return []
    with ThreadPoolExecutor(max_workers=_REQUESTS_AT_ONCE) as pool:
        return list(pool.map(lambda text: project_code_names(project_id, text), texts))


@lru_cache(maxsize=256)
def _ask(question: str, base_url: str, model: str) -> str:
    """One model call; the endpoint and model are arguments so that changing them asks again. Failures are not kept."""
    from runtime.llm import complete_with_model

    answer = complete_with_model(question, system=_INSTRUCTIONS, temperature=0, max_tokens=300, provider="remote",
                                 timeout=TIMEOUT_SECONDS, fallback_to_local=False, max_retries=0)[0]
    return " ".join(list(dict.fromkeys(_NAME.findall(answer)))[:_MAX_NAMES])
