---
title: "IDE Tokens Are Personal, Read-Only Bearer Tokens Checked by the Web Server"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
---

## Context

The VS Code extension must read contract change events outside a browser session. Sessions are OIDC cookies (@web/src/server/oidcAuth.ts), and the Python service trusts only the web server's internal secret. Working-tree grants (@web/src/server/workingTreeRoutes.ts) are per project and upload-only.

## Decision

- A signed-in user creates personal IDE tokens in Settings → IDE extension, in the form `ide_<id>.<secret>`. The web server stores only a SHA-256 of the token in its auth store, together with the owner, a name and a 90-day expiry. A user may have at most 20 tokens.
- `/api/ide/*` is registered before session authentication and accepts only `Authorization: Bearer ide_…`. A token acts as its owner and re-checks project access on every request, so removing a membership stops the IDE at once.
- A token can do the following:
  - read events, impact and generated code;
  - list the indexed projects its owner can read (added 2026-12-30, for the browser extension's project list);
  - read the UI map, contract versions and operations, conformance reports, and where consumers call an operation (added 2026-12-07 for the MCP server's project knowledge tools);
  - read the Web Vitals per screen (added 2026-12-30, for the browser extension's component inspector; teammate tokens too). Single screen views stay in the app, since they name the back-end project that served them;
  - find the back-end handler of one endpoint: its name, file, line and commit (added 2026-12-25). A personal token whose owner can read the back-end project may also read the handler's own lines, at most 200 and with secrets redacted; a teammate token never gets source code (@.archcore/api-alerts-and-requests/cross-team-requests.spec.md, clauses 6–11);
  - acknowledge events for its owner;
  - ask DIA's AI about the component its owner selected (added 2026-12-23; personal tokens only, since each question uses the model);
  - save the component its owner selected in the browser, for the owner's own coding agent (added 2026-12-23; teammate tokens too, since nobody else reads it);
  - preview and share contract drafts, as described below;
  - start an agent change verification and upload its test results, when its owner operates the project (added 2026-12-05, @.archcore/regression/coding-agents-verify-changes-through-mcp-over-ide-tokens.adr.md);
  - upload a test, coverage or mutation report through the `upload_test_report` test tool, when its owner operates the project (added 2026-12-20, @.archcore/agent-test-checks/coding-agents-reach-dia-through-an-mcp-adapter-over-the-ide-api.adr.md).

  It cannot change contracts or anything else.
- A workspace is matched to a project by its Git remote, compared with the configured Git sources: `owner/name` on GitHub, `host/path` on other hosts such as a self-hosted GitLab. Otherwise the user chooses the project by hand.
- **Teammate tokens** (added 2026-11-29):
  - A project administrator issues one for someone with no account here, such as a front-end developer on another network.
  - It names its projects and acts as `ide-teammate:<id>`.
  - It reads a project only while the issuer still has access to that project.
  - `/api/ide/me` returns those projects, so the extension uses them without a Git remote match.
  - They are issued in Settings → IDE extension → Tokens for teammates; the issuer lists and revokes them.
- **Drafts** (added 2026-11-29, amending "read-only"):
  - A personal token may preview an uncommitted contract document for a project it operates (operator or admin), and may share it with that contract's consumers as a draft alert.
  - Preview stores nothing. Sharing records one `draft` event, which never becomes a contract version.
  - Teammate tokens are refused, so they stay read-only.

## Alternatives

- **Reuse OIDC in the IDE (device flow):** the web server has no session refresh path yet, so this is more work for the same reach.
- **Per-project scoped tokens for every user:** stricter, but a developer would manage one token per project, and access is already re-checked on every request. Scoping is used only for teammate tokens, where there is no membership to check.
- **Let the extension call the Python service directly:** that service has no per-user authentication.
- **A separate upload-scoped token for drafts:** a second secret to manage for one action. The operator check on the personal token gives the same limit.

## Consequences

- One token works for all of a user's projects. Revoking it in Settings stops every extension that uses it.
- Tokens live in the JSON auth store beside sessions. A store with many users may need a database later.
- The extension stores the token in VS Code secret storage.
- A leaked personal token of an operator can send misleading draft alerts until it is revoked. It still cannot change any contract.
