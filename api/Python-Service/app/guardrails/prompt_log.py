"""The prompt log: no prompt or answer text by default, expiring full-prompt debug mode, retention.

Decision: @.archcore/security/prompt-logs-hold-no-source-by-default.adr.md.

Entries are JSON lines in ``<log_dir>/llm-prompts.log``. Summary entries hold the redacted
question, the route, each cited chunk as ``path:line`` plus a short SHA-256 of its text, and token
counts. Only debug entries add the prompt and the answer, and debug mode always carries an expiry:
the log covers the whole server, and administrators of any project can read it.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

LOG_FILE = "llm-prompts.log"
SETTING_KEY = "prompt_log"
MODES = ("off", "summary", "debug")
MAX_DEBUG_HOURS = 24
DEFAULT_RETENTION_DAYS = 7
_PRUNE_INTERVAL_SECONDS = 600
_HASH_CHARS = 16

_lock = threading.Lock()
_last_prune = 0.0


class PromptLogConfigError(ValueError):
    """A rejected change to the prompt-log configuration (status code in ``status``)."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _now() -> datetime:
    return datetime.now(timezone.utc)


def log_path() -> Path:
    from infra.settings import settings

    return Path(settings.log_dir) / LOG_FILE


def retention_days() -> int:
    try:
        value = int(os.getenv("PROMPT_LOG_RETENTION_DAYS", str(DEFAULT_RETENTION_DAYS)))
    except ValueError:
        value = DEFAULT_RETENTION_DAYS
    return max(1, min(value, 365))


def _default_mode() -> str:
    value = os.getenv("PROMPT_LOG_MODE", "summary").strip().lower()
    # Debug mode needs an administrator and an expiry; an environment variable has neither.
    return value if value in {"off", "summary"} else "summary"


def _store() -> Any:
    from telemetry.registry import default_registry

    return default_registry()


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def current_config() -> dict[str, Any]:
    """The effective configuration; an unreadable store behaves as ``off`` (fail closed)."""
    try:
        saved = (_store().get_runtime_setting(SETTING_KEY) or {}).get("value")
        readable = True
    except Exception:  # noqa: BLE001
        saved, readable = None, False
    base = _default_mode() if readable else "off"
    debug_until = None
    if isinstance(saved, dict):
        if saved.get("mode") in {"off", "summary"}:
            base = saved["mode"]
        until = _parse_time(saved.get("debug_until"))
        if until is not None and until > _now():
            debug_until = until
    return {
        "mode": "debug" if debug_until else base,
        "base_mode": base,
        "debug_until": debug_until.isoformat() if debug_until else None,
        "debug_enabled_by": saved.get("debug_by") if isinstance(saved, dict) and debug_until else None,
        "retention_days": retention_days(),
        "max_debug_hours": MAX_DEBUG_HOURS,
    }


def set_config(mode: Any, *, hours: Any = None, global_admin: bool = False, actor: str | None = None) -> dict[str, Any]:
    """Set ``off`` / ``summary``, or start a debug window of 1..24 hours (global admins only)."""
    if mode not in MODES:
        raise PromptLogConfigError("mode must be off, summary or debug.")
    if mode == "debug":
        if not global_admin:
            raise PromptLogConfigError("Only a global administrator can enable full-prompt debug mode.", 403)
        if type(hours) is not int or not 1 <= hours <= MAX_DEBUG_HOURS:
            raise PromptLogConfigError(f"Debug mode needs hours between 1 and {MAX_DEBUG_HOURS}.")
        value = {"mode": "summary", "debug_until": (_now() + timedelta(hours=hours)).isoformat(),
                 "debug_by": (actor or "")[:256] or None}
    else:
        value = {"mode": mode, "debug_until": None, "debug_by": None}
    _store().set_runtime_setting(SETTING_KEY, value)
    return current_config()


def citations(contexts: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """``path:line`` plus a short hash per retrieved chunk; never the chunk text."""
    rows = []
    for ctx in contexts or []:
        if not isinstance(ctx, dict):
            continue
        path = str(ctx.get("file") or ctx.get("path") or "")
        line = ctx.get("start_line") or ctx.get("line")
        code = str(ctx.get("code") or "")
        rows.append({
            "path": path,
            "line": line if isinstance(line, int) else None,
            "ref": f"{path}:{line}" if isinstance(line, int) else path,
            "sha256": hashlib.sha256(code.encode("utf-8")).hexdigest()[:_HASH_CHARS],
        })
    return rows


def _usage(usage: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(usage, dict):
        return None
    keys = ("prompt_tokens", "completion_tokens", "total_tokens", "estimated")
    return {key: usage[key] for key in keys if key in usage}


def record(question: str, *, contexts: Iterable[dict[str, Any]] | None = None, route: str | None = None,
           usage: dict[str, Any] | None = None, prompt: str | None = None) -> None:
    """Append one entry when logging is on; best effort, never raises."""
    try:
        config = current_config()
        if config["mode"] == "off":
            return
        entry: dict[str, Any] = {
            "timestamp": _now().isoformat(),
            "mode": config["mode"],
            "question": question,
            "route": route,
            "citations": citations(contexts),
            "usage": _usage(usage),
        }
        if prompt is not None and config["mode"] == "debug":
            entry["prompt"] = _redacted(prompt)
        if config["mode"] == "debug":
            entry["debug_until"] = config["debug_until"]
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if time.monotonic() - _last_prune > _PRUNE_INTERVAL_SECONDS:
            prune()
    except Exception:  # noqa: BLE001 — logging must never break an answer
        pass


def _caller() -> str:
    """``module.function`` of the first frame outside the model plumbing, so each call says who made it."""
    import sys

    frame = sys._getframe(2)
    skip = ("runtime.llm", "guardrails.prompt_log", "openai", "langchain", "httpx", "instructor")
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if not module.startswith(skip):
            return f"{module}.{frame.f_code.co_name}"
        frame = frame.f_back
    return "unknown"


def _redacted(text: str | None) -> str | None:
    if text is None:
        return None
    try:
        from guardrails.secrets import redact

        return redact(text).text
    except Exception:  # noqa: BLE001
        return "[unavailable: could not be redacted]"


def _error_kind(error: BaseException | str | None) -> str | None:
    """What failed, without the message: a provider's message can quote the prompt."""
    if not error:
        return None
    status = getattr(error, "status_code", None)
    kind = type(error).__name__ if isinstance(error, BaseException) else "error"
    return f"{kind} (HTTP {status})" if isinstance(status, int) else kind


_without_text: ContextVar[bool] = ContextVar("prompt_log_without_text", default=False)


@contextmanager
def without_text() -> Iterator[None]:
    """Calls made inside are logged without their prompt and answer, in every mode.

    For prompts with the source of one project: the log covers the whole server, so others can read it.
    """
    token = _without_text.set(True)
    try:
        yield
    finally:
        _without_text.reset(token)


def record_call(*, model: str | None, provider: str | None, usage: dict[str, Any] | None = None,
                prompt: str | None = None, response: str | None = None, duration_ms: int | None = None,
                error: BaseException | str | None = None, purpose: str | None = None, stream: bool = False) -> None:
    """Append one entry for a single model call, whoever made it; best effort, never raises.

    Summary mode keeps who called, which model, tokens, time and outcome. Only the expiring debug mode
    adds the redacted prompt and response (@.archcore/security/prompt-logs-hold-no-source-by-default.adr.md).
    """
    try:
        config = current_config()
        if config["mode"] == "off":
            return
        caller = purpose or _caller()
        entry: dict[str, Any] = {
            "timestamp": _now().isoformat(),
            "mode": config["mode"],
            "kind": "call",
            "question": caller,
            "route": None,
            "citations": [],
            "usage": _usage(usage),
            "model": model,
            "provider": provider,
            "duration_ms": duration_ms,
            "stream": stream,
            "status": "error" if error else "ok",
            "error": _error_kind(error),
        }
        if config["mode"] == "debug":
            entry["debug_until"] = config["debug_until"]
            if not _without_text.get():
                entry["prompt"] = _redacted(prompt)
                entry["response"] = _redacted(response)
                if error:
                    entry["error"] = _redacted(f"{entry['error']}: {error}"[:300])
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock, open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if time.monotonic() - _last_prune > _PRUNE_INTERVAL_SECONDS:
            prune()
    except Exception:  # noqa: BLE001 — logging must never break a model call
        pass


def _legacy_time(header: str) -> datetime | None:
    raw = header.strip()[1:-1]
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def json_entry(line: str) -> dict[str, Any] | None:
    """A JSON-lines entry (an object with a ``timestamp``), else None."""
    if not line.startswith("{"):
        return None
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) and "timestamp" in value else None


def prune(path: Path | None = None, *, now: datetime | None = None) -> int:
    """Drop entries (JSON or legacy text blocks) older than the retention limit; returns the count."""
    global _last_prune
    path = path or log_path()
    cutoff = (now or _now()) - timedelta(days=retention_days())
    with _lock:
        _last_prune = time.monotonic()
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        kept: list[str] = []
        dropped = 0
        block: list[str] = []
        block_time: datetime | None = None

        def close_block() -> None:
            nonlocal block, block_time, dropped
            if block:
                if block_time is not None and block_time >= cutoff:
                    kept.extend(block)
                else:
                    dropped += 1
            block, block_time = [], None

        for line in text.splitlines(keepends=True):
            stripped = line.strip()
            entry = json_entry(stripped)
            if entry is not None:
                close_block()
                stamp = _parse_time(entry.get("timestamp"))
                if stamp is not None and stamp >= cutoff:
                    kept.append(line)
                else:
                    dropped += 1
            elif stripped.startswith("[") and stripped.endswith("]") and _legacy_time(stripped) is not None:
                close_block()
                block, block_time = [line], _legacy_time(stripped)
            elif block:
                block.append(line)
            elif stripped:
                dropped += 1
        close_block()
        if dropped:
            tmp = path.with_suffix(".tmp")
            tmp.write_text("".join(kept), encoding="utf-8")
            os.replace(tmp, path)
        return dropped


def langchain_handler() -> Any:
    """A LangChain callback that logs each chat-model call of an agent run through :func:`record_call`."""
    from langchain_core.callbacks import BaseCallbackHandler

    class _Handler(BaseCallbackHandler):
        def __init__(self) -> None:
            self._runs: dict[Any, tuple[float, str, str]] = {}

        def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):  # noqa: ANN001
            flat = "\n\n".join(f"[{getattr(m, 'type', 'message')}] {getattr(m, 'content', '')}"
                                for batch in messages for m in batch)
            self._runs[run_id] = (time.monotonic(), flat, _caller())

        def on_llm_end(self, response, *, run_id, **kwargs):  # noqa: ANN001
            started, prompt, caller = self._runs.pop(run_id, (time.monotonic(), "", "agent"))
            generation = response.generations[0][0] if response.generations and response.generations[0] else None
            text = getattr(generation, "text", "") or ""
            tool_calls = getattr(getattr(generation, "message", None), "tool_calls", None)
            if tool_calls:
                text = (text + "\n" if text else "") + "tool calls: " + ", ".join(str(c.get("name")) for c in tool_calls)
            usage = (response.llm_output or {}).get("token_usage") if isinstance(response.llm_output, dict) else None
            record_call(model=(response.llm_output or {}).get("model_name") if isinstance(response.llm_output, dict) else None,
                        provider="remote", usage=usage, prompt=prompt, response=text,
                        duration_ms=int((time.monotonic() - started) * 1000), purpose=caller, stream=True)

        def on_llm_error(self, error, *, run_id, **kwargs):  # noqa: ANN001
            started, prompt, caller = self._runs.pop(run_id, (time.monotonic(), "", "agent"))
            record_call(model=None, provider="remote", prompt=prompt, error=error, purpose=caller,
                        duration_ms=int((time.monotonic() - started) * 1000))

    return _Handler()
