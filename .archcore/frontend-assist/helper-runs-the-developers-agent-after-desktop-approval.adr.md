---
title: "The Local Helper May Run the Developer's Own Coding Agent After Desktop Approval"
status: accepted
tags:
  - "api"
  - "frontend"
---

## Context

The component inspector finds a problem on the running page and hands it to the developer's coding agent over MCP. The developer then changes to a terminal, starts the agent, and comes back to see the result. Running the agent from the panel removes that change of place.

@.archcore/regression/agent-change-verification.spec.md says that DIA never builds, runs or edits project code. The rule keeps DIA's verdicts independent: what checks a change must not be what made it. It also means that a stolen DIA session cannot change a developer's files.

The helper already edits project files on the developer's computer, after a native dialog (@.archcore/runtime-telemetry/runtime-setup-in-browser-with-desktop-approval.adr.md).

## Decision

DIA's services never build, run or edit project code. On the developer's computer, the helper may start the developer's own coding agent in a checkout they chose, after they approve it on the desktop. The project owner accepted this on 2026-12-23.

1. The approval is a native dialog for each run. A web page, an extension or a DIA session cannot give it.
2. The agent works in a temporary copy. Its change reaches the checkout only when the developer asks for it, and can be undone.
3. The agent uses the developer's own account. DIA keeps no key for it, and its services never receive the change.
4. Verification does not change: a verdict never uses who or what made the change.

## Alternatives Considered

- **Keep only the hand-off.** It works today and needs no new rights. It stays, for agents the helper cannot start.
- **Let DIA's own model write the change.** DIA would then write what it verifies, and need an editing tool of its own.
- **Approve in the panel.** A page or another extension could imitate the press.

## Consequences

- The helper needs a pairing with the extension, since today it accepts any extension's origin.
- The behavior is fixed in @.archcore/frontend-assist/agent-runs-from-the-panel.spec.md. Nothing of it is built yet.
- An agent run can cost money on the developer's account, so each run has a limit.
