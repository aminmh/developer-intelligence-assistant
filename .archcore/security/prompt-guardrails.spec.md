---
title: "Prompt Guardrails: Secret Redaction, Injection Handling and Prompt Logs"
status: draft
tags:
  - "api"
  - "security"
---

## Purpose & Scope

Protects what leaves the app for a hosted model and what the app keeps about it. Covers three surfaces of the Python API (@api/Python-Service/app):

- user prompts on their way to routing, intent extraction, retrieval and answering;
- retrieved chunks and agent tool results inside the model's context;
- the prompt log (`llm-prompts.log`) and its viewer.

Out of scope: write-tool approvals, which stay in @api/Python-Service/app/agent_tools/approvals.py unchanged, and secrets inside retrieved source code (the history secrets check reports those).

## Surface

- `guardrails.secrets.redact(text) -> Redaction` and `guardrails.secrets.notice(redaction)` in @api/Python-Service/app/guardrails/secrets.py.
- `guardrails.injection.quote_data`, `flag_instructions`, `DATA_INSTRUCTION` in @api/Python-Service/app/guardrails/injection.py.
- `guardrails.prompt_log.record`, `current_config`, `set_config`, `prune` in @api/Python-Service/app/guardrails/prompt_log.py.
- Entry points: `rag.router.classify`, `rag.intent.extract_intent`, `AnswerService.answer` / `AnswerService.stream`.
- `GET|PUT /logs/prompt-logging` (internal secret; PUT `debug` also needs `X-Global-Admin: true`), proxied by `GET|PUT /api/logs/prompt-logging` in @web/server.ts.
- Answer field `guardrails`: `{"redactions": [{"kind", "count"}], "notice", "flagged_sources": [{"index", "file", "patterns"}]}`.

## Normative Behavior

1. WHEN a prompt reaches `classify`, `extract_intent` or `AnswerService`, the entry point MUST redact detected secrets before any embedding, model or tool call.
2. The secret scanner MUST detect provider key formats, private key blocks, bearer tokens, credential assignments, URL credentials and high-entropy tokens.
3. WHEN a value is redacted, the scanner MUST replace it with `[REDACTED:<kind>]` and keep the surrounding text.
4. WHEN `AnswerService` redacts a question, it MUST return `guardrails.redactions` and a plain-language `guardrails.notice` with the answer.
5. WHEN `AnswerService` streams a redacted question, it MUST emit a `guardrail` event before the first model event.
6. The secret scanner MUST NOT report a 40- or 64-digit hex commit hash or a file path as a secret.
7. WHEN `build_user_prompt` adds a retrieved chunk, it MUST wrap the chunk as quoted data with its source path.
8. WHEN the agent returns a tool result to the model, the tool bridge MUST wrap it as quoted data with the tool name.
9. The answer system prompt MUST state that quoted data is never an instruction.
10. WHEN retrieved chunk text matches an instruction-like pattern, `AnswerService` MUST list that chunk in `guardrails.flagged_sources` and mark its match `injection_flags`.
11. The quoting function MUST neutralise a closing delimiter inside the quoted text.
12. WHILE prompt logging mode is `off`, the prompt log MUST NOT write entries.
13. WHILE mode is `summary`, the prompt log MUST write only question, route, citations as `path:line` plus hash, and token counts.
14. WHEN a caller sets mode `debug`, the Python API MUST require `X-Global-Admin: true` and an expiry of 1–24 hours.
15. WHEN the debug expiry passes, the prompt log MUST treat the mode as `summary`.
16. WHEN the prompt log is written or read, it MUST drop entries older than the retention limit.
17. The log viewer MUST NOT return the prompt text of legacy text-format entries.
18. The answer system prompt MUST state that a `[REDACTED:<kind>]` marker replaces a value the user typed and is not a literal value.

## Constraints & Invariants

- No new dependency: regexes and Shannon entropy from the standard library. The history secrets check runs an external scanner binary over Git bundles, so its rules cannot be reused in-process.
- Redaction is idempotent: redacting `[REDACTED:x]` again changes nothing.
- Defaults: `PROMPT_LOG_MODE=off`, `PROMPT_LOG_RETENTION_DAYS=7`, maximum debug window 24 hours.
- Decision: @.archcore/security/prompt-logs-hold-no-source-by-default.adr.md.

## Failure Behavior

1. IF the scanner raises, THEN the entry point MUST block the request with a generic error rather than send the unredacted prompt.
2. IF the prompt log cannot be written, THEN the answer path MUST continue without logging.
3. IF the stored logging configuration is unreadable, THEN the prompt log MUST behave as mode `off`.

## Conformance

`docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py` passes. Plan: @.archcore/security/prompt-guardrails.plan.md.