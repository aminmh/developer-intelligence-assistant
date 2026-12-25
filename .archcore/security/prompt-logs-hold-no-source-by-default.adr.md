---
title: "Prompt Logs Hold No Source Code by Default"
status: draft
tags:
  - "api"
  - "security"
---

## Context

Until 2026-11-28 `_log_prompt` in @api/Python-Service/app/rag/answer.py appended every final prompt to `llm-prompts.log`, including retrieved source code, project grounding and tool context. The developer log viewer (@api/Python-Service/app/infra/log_viewer.py) served that file to anyone who could open the log page. The log had no retention limit and no off switch. Projects that consented to sending code to a hosted model did not consent to the app keeping a second, long-lived copy of that code on disk.

## Decision

- Prompt logging is **off by default** (`PROMPT_LOG_MODE=off`).
- When an administrator turns it on (`summary` mode), each entry holds only:
  - the user question, after secret redaction;
  - the route;
  - each cited chunk as `path:line` plus the first 16 hex digits of the SHA-256 of its text;
  - token counts (provider usage, or the estimate).
  It never holds chunk text, grounding, tool context or the assembled prompt.
- **Full-prompt debug mode** writes the whole prompt. Only a global administrator can enable it, through the web server, which checks `isGlobalAdmin` before calling the Python API. Every enablement carries an expiry of 1 to 24 hours. After the expiry the effective mode falls back to `summary` without anyone acting.
- Entries older than `PROMPT_LOG_RETENTION_DAYS` (default 7) are pruned whenever the log is written or read.
- Entries are JSON lines, so the viewer never has to parse free text that might hold source.
- Legacy entries written before this change are still shown, but the viewer hides their `FINAL_PROMPT` text. They are cleared through the data-admin audited deletion (Part G of the 2026-11-28 product plan), or age out under the retention limit.

## Alternatives

- **Keep full prompts but restrict the viewer to administrators.** Rejected: the copy on disk is the problem, whoever reads it.
- **Encrypt full prompts at rest.** Rejected: key management for a diagnostic log is more than it is worth; hashes already let an administrator match a citation to a chunk.
- **Remove prompt logging entirely.** Rejected: the question, citations and token counts are what developers use to debug routing and context budgets.

## Consequences

- Debugging a bad answer from the log alone no longer shows the code the model saw. The context-window preview (`preview_mode`) or a short, expiring debug window covers that.
- A chunk hash identifies *which* text was sent, without revealing it.
- Turning debug mode on is an auditable, time-boxed administrator action.
- Spec: @.archcore/security/prompt-guardrails.spec.md.
- 2026-12-24, decided by the user: prompts and answers are kept in debug mode only, for every feature. This ends the change of 2026-12-10 (`5dd98e5`), which kept them whenever logging was on. That change also made `summary` the default mode, and this part stays: an entry then says who called which model, when, with how many tokens, and what kind of error came back. The viewer hides text that was stored in between until it ages out.