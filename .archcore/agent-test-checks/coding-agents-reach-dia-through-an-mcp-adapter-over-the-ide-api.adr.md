---
title: "Coding Agents Reach DIA's Test Tools Through an MCP Adapter Over the IDE API"
status: accepted
tags:
  - "agent-tools"
  - "ide"
---

## Context

Developers now write much of their code with external agents (Claude Code, Cursor, Copilot) as well as DIA's own chat. Those agents discover tools through MCP. DIA already has an authenticated surface for editors and CI: `/api/ide` with personal and CI tokens, project matching by Git remote, and per-request re-checks of project access (@web/src/server/ideRoutes.ts). DIA's own agent defines tools as `ToolDefinition`s with an effect and an approval rule (@api/Python-Service/app/agent_tools/types.py). DIA uses MCP today only as a client of managed tools.

## Decision

1. Four tools: `test_targets`, `test_changes`, `test_verification` (read only) and `upload_test_report` (changes data). One handler module serves both DIA's chat and the IDE routes, so answers match.
2. DIA's chat gets them as built-in tools in the `chat` and `code_refactor` workflows; `upload_test_report` waits for the user's approval like every side-effecting tool.
3. External agents get them from a small stdio MCP server in `ide/mcp`, run on the developer's machine with `DIA_URL` and `DIA_TOKEN`. It forwards each call to an `/api/ide` route and adds nothing of its own.
4. Uploads through `/api/ide` need a personal token of a project operator, as contract drafts do.
5. The tools return targets and evidence, not test code. Characterization tests stay the only tests DIA writes, from recordings.

## Alternatives

- **An MCP endpoint inside the API.** One less package, but it is a new network-facing surface with its own authentication, and the IDE token model would have to be rebuilt there.
- **HTTP routes and documentation only.** Agents would not discover the tools, and each team would write its own wrapper.
- **VS Code language-model tools in the existing extension.** Reaches Copilot in VS Code only; the MCP adapter reaches every MCP-capable agent, including the extension's users.
- **DIA writes the tests for the agent.** Rejected: it would grade tests it wrote, which is the problem this feature addresses.

## Consequences

- One new package to build and release (`ide/mcp`), small because it holds no logic.
- The tools answer for indexed commits; an agent that wants answers for its work commits it, and the index hook indexes it.
- Accepted by the user 2026-12-19.
- 2026-12-19: the bootstrapper branch already registered `test_verification` and `test_priorities` in @api/Python-Service/app/agent_tools/regression.py. `test_verification` moves into the shared handler module, and `test_targets` replaces `test_priorities`, so each name is defined once.
- 2026-12-20, amending decisions 2 and 3 (confirmed by the user at the branch review): `api_fixtures` is not offered to DIA's chat. It returns recorded response values, Python has no project access model, and only the web server can check read access to the back end the fixtures come from, so it runs through the IDE route only (`IDE_ONLY_TOOLS` in @api/Python-Service/app/agent_tools/testing.py). The adapter's one addition of its own is `write_to` on `api_fixtures`: it writes the returned files into the agent's folder and refuses paths outside it.
- 2026-12-30: `api_fixtures`, `IDE_ONLY_TOOLS` and `write_to` are removed (@.archcore/regression/upgrade-baselines-and-recorded-fixtures-are-removed.adr.md), so the amendment of 2026-12-20 no longer applies.
- 2026-12-31: a fifth tool, `test_readiness` (read only), follows the same pattern (@.archcore/test-bootstrapper/test-readiness.spec.md). The adapter's own field `report_paths` reads report files on the agent's machine. `validate_changes` now returns its `check_id`, so an agent can continue with it.
