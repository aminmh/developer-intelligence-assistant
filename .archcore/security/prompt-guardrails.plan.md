---
title: "Implement Prompt Guardrails and Prompt-Log Privacy"
status: draft
tags:
  - "api"
  - "security"
---

## Goal

Implement @.archcore/security/prompt-guardrails.spec.md and @.archcore/security/prompt-logs-hold-no-source-by-default.adr.md (Part G of the 2026-11-28 product plan). After this, no secret typed into a question reaches a hosted model, repository content is quoted as data, and the prompt log keeps no source text.

Baseline (2026-11-28, before any Part G change, in a copy of the working tree with the Part G files at HEAD): full suite 26 failed, 2107 passed, 5 skipped, 1 collection error (`tests/test_runtime_storage.py`). `_log_prompt` (@api/Python-Service/app/rag/answer.py) wrote every full prompt; no input checks existed.

## Tasks

### Phase 1: Guardrails

1. [ ] T1 Add a standard-library secret scanner with provider patterns and an entropy check
   - files: @api/Python-Service/app/guardrails/secrets.py @api/Python-Service/app/tests/test_guardrails.py
   - covers: prompt-guardrails#2-3, prompt-guardrails#6, prompt-guardrails#F1
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py -k secret_scanner` passes
   - result 2026-11-28: passes (13 tests), uncommitted working tree; no proof sha yet
2. [ ] T2 Redact at the router, intent and answer entries, and tell the user
   - files: @api/Python-Service/app/rag/router.py @api/Python-Service/app/rag/intent.py @api/Python-Service/app/rag/answer_service.py
   - covers: prompt-guardrails#1, prompt-guardrails#4-5
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py -k "never_reaches or redact_before"` passes
   - result 2026-11-28: passes (3 tests), uncommitted working tree; no proof sha yet
3. [ ] T3 Quote retrieved chunks and tool results as data and add the system instruction
   - files: @api/Python-Service/app/guardrails/injection.py @api/Python-Service/app/rag/answer.py @api/Python-Service/app/agent_tools/runtime.py @api/Python-Service/app/tests/test_agent_fixture_revision.py
   - covers: prompt-guardrails#7-9, prompt-guardrails#11
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py tests/test_agent_fixture_revision.py tests/test_agent_runtime.py -k "quoted or fixture_revision or agent"` passes
   - result 2026-11-28: passes, uncommitted working tree; no proof sha yet
4. [ ] T4 Flag instruction-like chunk text in the answer's sources
   - files: @api/Python-Service/app/rag/answer_service.py @api/Python-Service/app/guardrails/injection.py
   - covers: prompt-guardrails#10
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py -k "injection or not_flagged"` passes
   - result 2026-11-28: passes (2 tests), uncommitted working tree; no proof sha yet

### Phase 2: Prompt log

5. [ ] T5 Replace the full-prompt log with an off-by-default summary log written after token counts are known
   - files: @api/Python-Service/app/guardrails/prompt_log.py @api/Python-Service/app/rag/answer.py
   - covers: prompt-guardrails#12-13, prompt-guardrails#F2-F3
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py -k "off_by_default or no_chunk_text"` passes
   - result 2026-11-28: passes (2 tests), uncommitted working tree; no proof sha yet
6. [ ] T6 Add the expiring, global-admin-only debug mode and its routes
   - files: @api/Python-Service/app/guardrails/prompt_log.py @api/Python-Service/app/routers/developer_logs.py @web/server.ts
   - covers: prompt-guardrails#14-15
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py -k debug_mode` passes and `cd web && npx tsc --noEmit` exits 0
   - result 2026-11-28: both pass (2 tests; tsc clean), uncommitted working tree; no proof sha yet
7. [ ] T7 Prune entries past retention and hide legacy prompt text in the viewer
   - files: @api/Python-Service/app/guardrails/prompt_log.py @api/Python-Service/app/infra/log_viewer.py @api/Python-Service/app/tests/test_log_viewer.py
   - covers: prompt-guardrails#16-17
   - done when: `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py tests/test_log_viewer.py -k "retention or legacy or list_logs"` passes
   - result 2026-11-28: passes (3 tests), uncommitted working tree; no proof sha yet

### Phase 3: Suite

8. [ ] T8 Show no new failures against the baseline
   - done when: `docker compose run --rm --no-deps python-api python -m pytest --continue-on-collection-errors` lists no failure absent from the baseline above
   - result 2026-11-28: 20 failed, 2152 passed, 5 skipped, 1 collection error; no new failure. The 6 baseline failures that now pass (`test_hybrid_graph_legs` ×4, `test_navigation_tools` ×1, `test_working_tree` ×1) come from the concurrent Part A work, not from this plan.

## Acceptance Criteria

- `docker compose run --rm --no-deps python-api python -m pytest tests/test_guardrails.py` passes (28 tests with `test_log_viewer.py`).
- Live check (plan Part G): ask a chat question holding a fake AWS key; the outgoing model request shows `[REDACTED:aws_access_key]`, and `llm-prompts.log` holds no source text. Not yet run.

## Dependencies

- Removing the README guardrails limitation line and clearing pre-existing logs through the data-admin audited deletion are owned outside this plan (Part G constraints).
- Approvals in @api/Python-Service/app/agent_tools/approvals.py are unchanged.

## Hazards

- Test isolation: `RuntimeSettings` has no `__setattr__`, so `monkeypatch.setattr(settings, "log_dir", …)` leaves an instance attribute after undo (@api/Python-Service/app/tests/test_log_viewer.py does this). Guardrail tests patch `settings.__dict__` with `setitem` and patch `prompt_log.log_path`. An earlier draft did not, and overwrote the developer's real `Python-Service/logs/llm-prompts.log` once.
- False positives: the scanner ignores hex digests, paths, identifiers, `$variables`, calls and validation rules; a redaction is always reported to the user, never silent.