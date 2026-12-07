---
title: "Coding Agents Verify Changes Through an MCP Server over IDE Tokens"
status: draft
tags:
  - "api"
  - "auth"
  - "code-quality"
---

## Context

@docs/Agent-Independent Engineering Intelligence Platform.md (§3.5, §10, Phase 8) asks that coding agents such as Codex and Claude Code submit their changes to DIA for independent verification, with MCP as the first integration. Today an agent can only read the release gate through `/api/ide` with an IDE token (@web/src/server/ideRoutes.ts). It cannot start or read a regression check, and DIA has no MCP server; the release gate plan deferred "a separate MCP server" (@.archcore/release/implement-release-readiness-gate.plan.md).

## Decision

- DIA ships a small MCP server that coding agents run locally (stdio). Its tools call `/api/ide` routes with the user's IDE token. It holds no project data and no other credentials.
- Tools: `validate_changes`, `get_verification`, `get_impact`, `submit_test_results`. Contracts: @.archcore/regression/agent-change-verification.spec.md.
- **Project knowledge tools** (added 2026-12-07 at the user's request, after a gap review against a proposed front-end assistant): `get_ui_map`, `get_component`, `list_api_operations`, `get_api_operation`, `check_api_contract`, `get_api_consumers`, `generate_api_client`. They only read, through new `/api/ide` read routes (@web/src/server/ideRoutes.ts), so any reader of the project may call them, teammate tokens included; CI tokens may not. `get_api_consumers` lists only consumer projects the caller can read, and separates components that make a request from components that only import the module that makes it.
- Authentication, project scoping and the gateway stay as decided in @.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md and @.archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md.
- A personal IDE token may start a verification and upload test results when its owner has operator access to the project. Teammate tokens and CI tokens stay as they are. Confirmed by the user on 2026-12-05; it widens "read-only" by one action.

Decided by the user on 2026-12-04 ("MCP over IDE tokens").

## Alternatives Considered

- **HTTP API and CLI only.** Rejected: agents would call DIA through shell commands, and the document puts MCP first.
- **MCP server inside the Python service.** Rejected: it would add a second exposed surface beside the gateway, with its own authentication.

## Consequences

- One new client package (the MCP server) to version and distribute, beside the VS Code extension under `ide/`.
- The IDE API gains write routes for verification and test results, guarded by token kind and the owner's project role.
- Agents get the same evidence and policy as the web UI and the release gate, so DIA, not the agent, judges the agent's work.
