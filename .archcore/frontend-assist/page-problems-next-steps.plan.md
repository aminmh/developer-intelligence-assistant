---
title: "Next Steps for the Component Inspector: Evidence, Contract Check, Agent Runs"
status: draft
tags:
  - "api"
  - "frontend"
  - "runtime-telemetry"
---

## Goal

Shorten the way from "something is wrong on this page" to a fix that is known to work, in three steps that are each useful alone:

1. Show what the back end did: @.archcore/frontend-assist/back-end-evidence-for-page-problems.spec.md
2. Find bugs that raise no error: @.archcore/frontend-assist/responses-checked-against-the-contract.spec.md
3. Fix without leaving the page: @.archcore/frontend-assist/agent-runs-from-the-panel.spec.md

## Design

The user confirmed the order and the rule change on 2026-12-23. [assumption] The limits below are not confirmed.

1. **Back-end evidence comes first.** Its data exists: on 2026-12-23 the first project that uses the inspector had 835 imported Sentry issues, linked to handlers, and runtime telemetry. It adds no new collection and no new privacy rule.
2. **The contract check comes second, and only if the contract is good enough.** That project's contract source is marked `missing`, so its version is older than the code. A check against an outdated contract reports the wrong side. T5 measured this on 2026-12-24: the schemas are usable, but almost no field is required, so the check starts from the fields the code reads and works without a contract.
3. **Agent runs come last.** They needed a change of a standing rule (T9, accepted) and need a pairing between the extension and the helper. The hand-off through MCP already covers the need; its cost is one switch to the terminal.
4. Each phase ends with a week of real use. The next one starts only if its stop rule does not hold.

## Tasks

### Phase 1: Back-end evidence

1. [x] T1 Find the stored request of a page problem, by route, status and time

   - files: @api/Python-Service/app/telemetry/request_evidence.py, @api/Python-Service/app/projects/frontend/handlers.py
   - covers: evidence clauses 1-4, failure 3
   - done when: tests with stored rows give one request, several candidates, and nothing for another status or route
   - proof: `python -m pytest tests/test_request_evidence.py`, 2026-12-23; there is no trace ID to match by, see clause 4

2. [x] T2 Add the Sentry issues of the handler, the same error first

   - files: api/Python-Service/app/telemetry/request_evidence.py, @api/Python-Service/app/telemetry/sentry/store.py
   - covers: evidence clauses 8-10, failures 1-2
   - done when: a test finds an issue by its handler and one by a frame, and puts the reported exception first
   - proof: `python -m pytest tests/test_request_evidence.py -k "issues or source"`, 2026-12-23

3. [x] T3 Serve it to IDE tokens, without back ends the caller cannot read

   - files: @api/Python-Service/app/routers/frontend.py, @web/src/server/ideRoutes.ts
   - covers: evidence clauses 11-12
   - done when: a route test gives `hidden: 1` and no name for a back end the user cannot read
   - proof: `npm test` in web, `what the back end did names only back ends the user can read`, 2026-12-23

4. [x] T4 Show it in the panel and give it to the agent

   - files: @extension/live-screens/inspect/panel.js, @ide/mcp/dia_mcp.py
   - covers: evidence clauses 5-7, 13
   - done when: a browser run shows the queries of a request that failed on purpose, and `get_selected_component` returns them
   - proof: Chromium run with late-stored requests, and `ide/mcp/test_dia_mcp.py`, 2026-12-23; not yet used on a real project

**Stop rule:** in ten real failed requests, fewer than five get a request or an issue. Then improve the matching before Phase 2.

### Phase 2: Contract check

5. [x] T5 Measure how much of a real contract can be checked

   - files: none; a script run against an attached contract
   - covers: the measurement in the contract spec's purpose
   - done when: the share of operations with a usable JSON schema for success is known, and the contract matches the back end's newest revision
   - proof: measured on 2026-12-24: 291 of 380 operations describe response fields, 382 of 387 matched requests have a response schema, 51 of 3374 fields are required. The contract does not match the newest revision: `openapi.yaml` is no longer in it. The check therefore starts from the fields the code reads

6. [x] T6 Read a response's shape in the page

   - files: @extension/live-screens/inspect/watch.js
   - covers: contract clauses 1-5, failure 2
   - done when: a unit test finds no value in the output, and a 1 MB response takes under 10 ms
   - proof: `node --test inspect/watch.test.js inspect/contract.test.js`, 2026-12-24; 3 to 7 ms for 860,000 characters

7. [x] T7 Compare a shape with the fields the code reads and an operation's schema

   - files: @extension/live-screens/inspect/contract.js
   - covers: contract clauses 6-10
   - done when: tests cover a missing, renamed, null and wrongly typed field, and give nothing for an unknown keyword
   - proof: `node --test inspect/contract.test.js`, 2026-12-24

8. [x] T8 List the findings, and clear them when the response is right again

   - files: @extension/live-screens/inspect/panel.js, @extension/live-screens/inspect/service.js
   - covers: contract clauses 11-16, failure 1
   - done when: a browser run reports a renamed field and clears it after the back end is fixed
   - proof: Chromium (Vue 3, Angular 15) and Firefox 162 (Vue 3) runs, 2026-12-24; not yet used on a real project

**Stop rule:** T5 finds a usable schema for fewer than half of the operations a page calls. Then fix the contract first; the check would mostly stay silent.

### Phase 3: Agent runs

9. [x] T9 Decide on the rule that DIA never edits project code, as an ADR

   - files: .archcore/frontend-assist/ (new ADR), @.archcore/regression/agent-change-verification.spec.md
   - covers: the precondition of the agent-run spec
   - done when: the user accepts or rejects the ADR; a rejection ends this phase
   - proof: @.archcore/frontend-assist/helper-runs-the-developers-agent-after-desktop-approval.adr.md, accepted 2026-12-23

10. [ ] T10 Pair the extension with the helper

    - files: @api/telemetry-dev/runtime_setup.py, @extension/live-screens/background.js
    - covers: agent-run clause 1
    - done when: a helper test refuses a run from an extension that was not paired
    - proof: —

11. [ ] T11 Run a stand-in agent in a temporary worktree, and end it cleanly

    - files: api/telemetry-dev/agent_runs.py (new)
    - covers: agent-run clauses 2-8
    - done when: tests on a real Git repository show an untouched checkout after success, stop, timeout and crash
    - proof: —

12. [ ] T12 Apply, keep and undo a change

    - files: api/telemetry-dev/agent_runs.py
    - covers: agent-run clauses 10-14
    - done when: tests refuse every case of clause 11, and Undo restores the files byte for byte
    - proof: —

13. [ ] T13 Connect Claude Code and the panel

    - files: api/telemetry-dev/agent_runs.py, @extension/live-screens/inspect/panel.js
    - covers: agent-run clauses 9, 15-16, failures 1-2
    - done when: a planted bug is fixed, shown, undone and kept from the panel on a real project
    - proof: —

**Stop rule:** after two weeks with the hand-off, developers do not name the switch to the terminal as a problem. Then leave this phase out.

## Acceptance Criteria

- For a request that fails on purpose, the panel shows the back end's error and queries within 20 seconds, without opening another tool.
- A field renamed in the back end is reported by name, and no response value leaves the browser.
- After Undo, `git diff` in the checkout is the same as before the run.

## Dependencies

- @.archcore/frontend-assist/page-problems.spec.md, @.archcore/frontend-assist/request-handlers.spec.md
- Phase 1: Sentry or runtime telemetry connected for the back end.
- Phase 2: an attached contract that matches the code.
- Phase 3: the ADR of T9.
