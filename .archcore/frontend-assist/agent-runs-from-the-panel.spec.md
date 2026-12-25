---
title: "Run the Developer's Coding Agent From the Panel, With Keep and Undo"
status: draft
tags:
  - "api"
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for a "Fix it here" action: the local helper starts the coding agent the developer already uses, shows its change on the running page, and lets them keep or undo it. Not built yet: @.archcore/frontend-assist/page-problems-next-steps.plan.md, Phase 3.

**This spec needs a decision first.** @.archcore/regression/agent-change-verification.spec.md says that DIA never builds, runs or edits project code. Nothing here may be built until an ADR changes that rule. The proposed wording: "DIA's services never build, run or edit project code. On the developer's computer, the helper may start the developer's own coding agent in a checkout they chose, after they approve it on the desktop."

Not covered: DIA's own model editing files, runs without the developer present, commits and pushes.

## Surface

- Helper: `POST /agent-runs`, `GET /agent-runs/{id}` (events), `POST /agent-runs/{id}/stop`, `/keep` and `/undo`.
- Panel: "Fix it here", progress, the changed files with their diff, **Keep** and **Undo**.
- First agent: Claude Code in its non-interactive mode. Others follow behind the same interface.

## Normative Behavior

### Starting

1. The helper MUST accept a run only from a browser extension it was paired with by a code the developer copied. Rationale: today it accepts any extension's origin, which is enough to store a screen view but not to start an agent.
2. WHEN a run is asked for, the helper MUST show a native dialog with the folder, the agent, the request and the limits, with Cancel as its default (@.archcore/runtime-telemetry/runtime-setup-in-browser-with-desktop-approval.adr.md).
3. The checkout MUST be a folder the developer granted for that project, and its Git remote MUST be the project's.
4. IF a run is active in a checkout, THEN another MUST be refused.

### Working

5. The agent MUST work in a temporary Git worktree that holds the checkout's current state, uncommitted changes included. It MUST NOT write to the checkout.
6. The agent MUST be limited to reading, searching and editing files in that worktree, and to Developer Assistant's MCP tools. It MUST NOT run commands or reach the network by itself.
7. A run MUST end after 10 minutes, or at the spending limit the developer set. [assumption] The limit starts at 1 US dollar.
8. WHEN the developer presses Stop, closes the panel or the helper ends, the agent and everything it started MUST be ended, and the worktree removed.
9. Texts from the page and the back end MUST reach the agent marked as data.

### Keep and Undo

10. WHEN the agent is done, the helper MUST show the diff first, and MUST change the checkout only after the developer presses "Show it on the page".
11. The helper MUST refuse a change that touches a file outside the checkout, a credential file, a Git or agent setting, a symbolic link, or more than 20 files.
12. IF a file changed in the checkout since the run started, THEN the helper MUST change nothing and say which file.
13. WHEN the change is applied, it MUST be applied to all files or to none, without a commit and without touching the index.
14. WHEN the developer presses Undo, the helper MUST restore the files exactly. IF one of them was edited since, THEN it MUST restore nothing and offer the reverse diff.
15. WHEN the page reloads, the panel MUST come back with the run and its buttons.
16. WHEN the developer presses Keep, the panel MUST offer `validate_changes`.

## Constraints & Invariants

- The developer's uncommitted work is never lost: the agent never sees the checkout as writable, and Undo never overwrites a newer edit.
- The agent uses the developer's own account and settings. DIA stores no key for it.
- Diffs and logs stay on the computer and are removed after 24 hours.

## Failure Behavior

1. IF the agent is not installed or not signed in, THEN the panel MUST say so and offer the hand-off that exists.
2. IF the agent ends without a change, THEN the panel MUST show its last message and leave the checkout alone.

## Conformance

Planned: helper tests on real temporary Git repositories for clauses 3 to 5, 8 and 10 to 14, with a stand-in agent; a browser run for 15.
