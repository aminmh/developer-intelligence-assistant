"""One long answer from the external model, streamed, and what to tell the user when it fails.

Used by the features that write a whole document at once: the improvement plan and Planning.
"""
from __future__ import annotations

import time
from typing import Any


def remote_model_call(prompt: str, **kwargs: Any) -> tuple[str, str, str]:
    """Stream the answer: a plan takes long, and a proxy in front of the model can drop a silent non-streaming request."""
    from infra.settings import settings
    from runtime import llm

    if not llm.remote_configured():
        return tuple(llm.complete_with_model(prompt, **kwargs))  # type: ignore[return-value]
    model = settings.llm_remote_model or settings.ollama_llm_model
    messages = ([{"role": "system", "content": kwargs["system"]}] if kwargs.get("system") else []) + [
        {"role": "user", "content": prompt}]
    started = time.monotonic()
    client = llm._get_remote_client()
    try:
        stream = client.chat.completions.create(
            model=model, messages=messages, max_tokens=kwargs.get("max_tokens", 2048), temperature=kwargs.get("temperature"),
            top_p=kwargs.get("top_p"), timeout=kwargs.get("timeout"), stream=True)
        parts = [choice.delta.content for chunk in stream for choice in (chunk.choices or []) if choice.delta.content]
    except Exception as exc:
        llm._log_call(model, client, messages, error=exc, started=started, stream=True)
        raise
    content = "".join(parts)
    llm._log_call(model, client, messages, response=content, started=started, stream=True)
    if not content:
        raise RuntimeError("The configured remote model returned an empty completion.")
    return content, model, "remote"


def failure_message(exc: Exception) -> str:
    """Say what went wrong with the model call without echoing its error text (it may include the prompt)."""
    name = type(exc).__name__
    if name == "APITimeoutError" or isinstance(exc, TimeoutError):
        return "The model took too long to answer. Try again, with a shorter evidence period if there is one."
    if name in ("AuthenticationError", "PermissionDeniedError"):
        return "The model rejected the saved API key. Check the remote model settings."
    if name == "RateLimitError":
        return "The model is rate limited right now. Wait a minute and try again."
    if name == "APIConnectionError":
        return "The connection to the model dropped before it answered. Try again; if it keeps happening, test the connection in settings."
    return "The model could not complete the answer. Try again."
