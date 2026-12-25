---
title: "API Change Alert Delivery"
status: draft
tags:
  - "api"
  - "frontend"
  - "installation"
  - "security"
---

## Goal

Remove the five limits of API change alerts, as @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md specifies. First deliverable: contract alerts that arrive in seconds, also through a tunnel (Phases 1 and 2). Each phase ships by itself. The relay (Phase 5) starts only when it is needed.

| Phase | Solves | Size | Needs |
|---|---|---|---|
| 1. Independent polling and panel fixes | S1: 25 s delay; one lost project stops all; new and seen alerts mixed | Small | — |
| 2. Early contract read | S2: minutes of indexing | Medium | — |
| 3. Stable host | S4: changing address, foreground processes | Medium | A server or Cloudflare account for the stable address |
| 4. Background AI review | S3: 40 s of review | Medium | Phase 1 |
| 5. Self-hosted relay | S5: no alerts while the host is offline | Large | Phases 1 and 4, and the decisions in T16 |

Background review comes after the stable host because its gain is smaller: a code-change alert still waits minutes for the index, so saving 40 seconds matters less than alerts that stop when a terminal closes.

## Tasks

### Phase 1: Independent polling and panel fixes

1. [x] T1 Move the polling logic out of `extension.ts` into a module without `vscode`, with one loop, cursor and backoff per project; stop only the project that answers 403, and all loops on 401

   - files: @ide/vscode/src/delivery.ts @ide/vscode/src/extension.ts @ide/vscode/test/delivery.test.ts
   - covers: api-change-alert-delivery#1-5
   - done when: `npm test` in @ide/vscode/ passes, with one test where project B holds its request while A's event is shown, and one where B answers 403
   - proof: npm test in ide/vscode (test/delivery.test.ts) @ 32fe79d

2. [x] T2 Retry the first connection while the server is unreachable

   - files: @ide/vscode/src/delivery.ts @ide/vscode/src/extension.ts @ide/vscode/test/delivery.test.ts
   - covers: api-change-alert-delivery#6
   - done when: a test starts with a refused connection, the server appears, and the extension connects without a command
   - proof: npm test in ide/vscode (test/delivery.test.ts, test/extension.test.ts) @ 32fe79d

3. [x] T22 Fix the panel: "Seen" group, icon number, working menus and a line per unreachable project

   - files: @ide/vscode/src/tree.ts @ide/vscode/src/extension.ts @ide/vscode/src/model.ts @ide/vscode/package.json @ide/vscode/test/units.test.ts
   - covers: api-change-alert-delivery#53-57
   - needs: T1
   - done when: `npm test` in @ide/vscode/ passes, with one test per event kind for the commands it offers
   - proof: npm test in ide/vscode (test/extension.test.ts) @ 32fe79d

4. [ ] T3 Release extension 0.2.0, and correct the guide's "about 25 seconds" text

   - files: @ide/vscode/package.json @ide/vscode/README.md @README.md, `api-change-alerts.html` on branch `gh-pages`
   - covers: none
   - needs: T1, T2, T22
   - done when: the `.vsix` builds, and an alert through a real tunnel with two projects arrives without the 25-second wait
   - open: the `.vsix` 0.2.0 builds (32fe79d). The check through a real tunnel and the guide's text are left
   - proof: —

### Phase 2: Early contract read

4. [x] T4 Add the `stored` hook to the core and announce it after `upload_git_snapshot` releases the registry lock

   - files: @api/Python-Service/app/index/revision_hooks.py @api/Python-Service/app/telemetry/source.py @api/Python-Service/app/main.py @api/Python-Service/app/tests/test_revision_hooks.py
   - covers: api-change-alert-delivery#7, api-change-alert-delivery#F1
   - done when: a hook that raises does not fail the upload, and `tests/test_module_boundaries.py` still passes
   - proof: pytest tests/test_revision_hooks.py tests/test_module_boundaries.py @ 964ae60

5. [x] T5 Write the ordering tests first: early read then ready, two commits read before either is ready, an older commit read late, a revert commit, a branch commit, and a failed early read

   - files: @api/Python-Service/app/tests/test_contract_early_read.py
   - covers: api-change-alert-delivery#8-11, api-change-alert-delivery#F1-F2
   - done when: the tests run, and those for clauses 8, 10 and 11 fail for the expected reason
   - proof: pytest tests/test_contract_early_read.py @ 964ae60

6. [x] T6 Read contracts from stored revisions on one background thread; skip revisions already read; never let an older revision become the latest version

   - files: @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/api_contracts/store.py
   - covers: api-change-alert-delivery#8-11, api-change-alert-delivery#15-16
   - needs: T4, T5
   - done when: `python -m pytest tests/test_contract_early_read.py` passes
   - proof: pytest tests/test_contract_early_read.py @ 964ae60

7. [x] T7 Ingest generated documents once the archive is stored

   - files: @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/tests/test_contract_early_read.py
   - covers: api-change-alert-delivery#12
   - needs: T6
   - done when: a document uploaded while its revision is `indexing` records its event at once
   - proof: pytest tests/test_contract_early_read.py @ 964ae60

8. [x] T8 Make code drift and provider conformance use the revision's own contract version, generated contracts included

   - files: @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/tests/test_contract_early_read.py @api/Python-Service/app/tests/test_contract_conformance.py
   - covers: api-change-alert-delivery#13-14
   - needs: T6
   - done when: with a newer contract already read, the older ready revision reports no finding that belongs to the newer contract
   - proof: pytest tests/test_contract_early_read.py tests/test_contract_conformance.py @ 964ae60

9. [ ] T9 Measure on one real back-end project: time from archive stored to alert shown, before and after

   - files: this plan's Clarifications, @README.md, `api-change-alerts.html` on branch `gh-pages`
   - covers: api-change-alert-delivery#17
   - done when: both times are recorded here, and the guide says that contract alerts no longer wait for indexing
   - open: see Measured times in the Clarifications

### Phase 3: Stable host

10. [ ] T10 Give the containers that alerts need a restart policy, and check that `just stop` still keeps them stopped

    - files: @api/docker-compose.yml
    - covers: api-change-alert-delivery#34
    - done when: after a Docker restart, `python-api`, `qdrant`, `minio`, `tusd`, `neo4j` and web run again; after `just stop` and a Docker restart, they do not
    - open: the policy is set and a test checks it (`tests/installer/test_compose.py`, e2f60c3). Docker was not restarted

11. [x] T11 Install, report and remove the gateway and tunnel as launchd or systemd user services

    - files: @scripts/ide-services.py @justfile @scripts/tests/test_ide_services.py
    - covers: api-change-alert-delivery#30-33, api-change-alert-delivery#36, api-change-alert-delivery#F4
    - done when: `python3 -m unittest discover -s scripts/tests -v` passes, including a check that no generated file holds the frp token
    - proof: python3 -m unittest discover -s scripts/tests @ e2f60c3

12. [x] T12 Add the named Cloudflare tunnel, with the same two safety checks as the frp script

    - files: @scripts/ide-tunnel-cloudflare.sh @justfile @scripts/tests/test_ide_services.py
    - covers: api-change-alert-delivery#30, api-change-alert-delivery#32
    - done when: the script refuses port 3000 (the web app) and a port where nothing answers
    - proof: python3 -m unittest discover -s scripts/tests @ e2f60c3

13. [x] T13 Remove the services on uninstall

    - files: @scripts/installer/uninstall.py @scripts/installer/tests/test_uninstall.py @.archcore/clean-uninstall.spec.md
    - covers: api-change-alert-delivery#35
    - needs: T11
    - done when: `python3 -m unittest discover -s scripts/installer/tests -v` passes
    - proof: python3 -m unittest discover -s scripts/installer/tests @ e2f60c3

14. [ ] T14 Restart the host once and check the full path from an outside network; rewrite the guide's public-access step

    - files: @README.md @docs/installation.md, `api-change-alerts.html` on branch `gh-pages`
    - covers: api-change-alert-delivery#37
    - needs: T10, T11
    - done when: `just ide-services status` passes after the restart with no manual start, and the guide presents the quick tunnel for trials only
    - open: both READMEs and docs/installation.md are done (e2f60c3). The host restart, the check from an outside network and the guide are left

### Phase 4: Background AI review

15. [x] T15 Record code events before the review, finish them in a background worker, and teach the clients about updates. In order:
    - T15a separate finding candidates from asking the model;
    - T15b add the `review` column and `finish_review`, which raises `seq` and `sqlite_sequence` in one transaction;
    - T15c add the review worker, its restart recovery and its 5-minute limit;
    - T15d add `updates=1` to listing and stream;
    - T15e show pending events silently, replace finished ones, remove cleared ones.

    - files: @api/Python-Service/app/api_contracts/ai_drift.py @api/Python-Service/app/api_contracts/review.py @api/Python-Service/app/api_contracts/store.py @api/Python-Service/app/api_contracts/events.py @api/Python-Service/app/api_contracts/service.py @api/Python-Service/app/routers/api_contracts.py @web/src/server/ideRoutes.ts @ide/vscode/src/model.ts @ide/vscode/src/extension.ts @api/Python-Service/app/tests/test_contract_background_review.py @web/tests/ideRoutes.test.ts @ide/vscode/test/units.test.ts
    - covers: api-change-alert-delivery#18-29, api-change-alert-delivery#F3
    - needs: T1
    - done when: the three test suites pass, a client without `updates=1` shows each event once and never sees a `risky` event before its review ends, and the next index job starts while a review is still running
    - proof: pytest tests/test_contract_background_review.py, npx tsx --test tests/ideRoutes.test.ts, npm test in ide/vscode @ 64d6041

### Phase 5: Self-hosted relay

16. [ ] T16 Decide whether to build the relay now, and settle its open decisions: default level, offline limit, no sealing in the self-hosted release

    - files: @.archcore/frontend-assist/api-change-alerts-through-an-event-relay.rfc.md @.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md
    - covers: none (gate for Phase 5)
    - done when: the user has answered each decision, and the RFC is accepted or this phase is postponed

17. [ ] T17 Add the per-project setting, the outbox and the envelope builder with its field allow-list

    - files: @api/Python-Service/app/api_contracts/outbox.py @api/Python-Service/app/api_contracts/store.py @api/Python-Service/app/routers/api_contracts.py @api/Python-Service/app/tests/test_contract_relay_outbox.py
    - covers: api-change-alert-delivery#38-40, api-change-alert-delivery#51, api-change-alert-delivery#F6
    - needs: T15, T16
    - done when: a test puts a name, an e-mail address, a branch, a repository URL and an absolute path in an event, and none appears in an envelope at any level

18. [ ] T18 Build the relay: publish, inbox with long-polling, token registry, offline limit, acknowledgements and retention

    - files: @relay/ (Python, FastAPI and SQLite, like the API)
    - covers: api-change-alert-delivery#42-44, api-change-alert-delivery#46, api-change-alert-delivery#48-49
    - needs: T16
    - done when: the relay's tests pass, including one where a token asks for another project's envelopes and gets none

19. [ ] T19 Add the publisher and relay tokens to the web server and Settings

    - files: @web/src/server/relayPublisher.ts @web/src/server/oidcAuth.ts @web/src/components/config/IdeTokensCard.vue @web/tests/relayPublisher.test.ts
    - covers: api-change-alert-delivery#41, api-change-alert-delivery#45, api-change-alert-delivery#47, api-change-alert-delivery#F5
    - needs: T17, T18
    - done when: `npx tsx --test tests/relayPublisher.test.ts` in @web/ passes, including a relay that is down and comes back

20. [ ] T20 Connect the extension to a relay, alone or together with a server

    - files: @ide/vscode/src/delivery.ts @ide/vscode/src/extension.ts @ide/vscode/package.json @ide/vscode/test/delivery.test.ts
    - covers: api-change-alert-delivery#48-50, api-change-alert-delivery#52
    - needs: T18
    - done when: `npm test` in @ide/vscode/ passes, with one event received from both paths and shown once

21. [ ] T21 Run the full outage test, then document setup, what leaves the network, and removal

    - files: @README.md @docs/installation.md @.archcore/clean-uninstall.spec.md, `api-change-alerts.html` on branch `gh-pages`
    - covers: relay conformance scenario
    - needs: T19, T20
    - done when: with the host switched off, a fresh VS Code window on another network shows an earlier alert and "Source offline since …"

## Acceptance Criteria

- Phase 1: with two projects behind a tunnel, an alert in one does not wait for the other, and losing access to one does not stop the other. New alerts are told apart from seen ones, and every menu command does something.
- Phase 2: a contract alert arrives while its commit is still indexing, and no sequence of commits in T5 produces a duplicate or reversed alert.
- Phase 3: after a host restart, alerts reach an outside developer at the same address with nothing started by hand.
- Phase 4: a review never delays the next index job, a "no effect" review never causes a notification, and extension 0.1.0 still works.
- Phase 5: an alert published before an outage can be read during it, and no inbound connection to the host is needed.
- After every phase, the alerts spec has its amended clauses, and @README.md matches the behaviour (@.archcore/keep-github-repository-page-current.rule.md).

## Risks

| Risk | Handling |
|---|---|
| Early reads create reversed or duplicate alerts | T5 writes the ordering tests before the code. This was reproduced with today's code |
| Contract and code are out of step while a commit indexes | T8 ties drift and conformance to the revision's own contract version |
| Outside developers keep an old extension | They see today's behaviour until they install the new `.vsix`, because pending events need `updates=1` |
| A laptop sleeps, so services do not help | The guide recommends an always-on machine. Only the relay covers an offline host |
| The relay becomes a second product to run | T16 is a real stop: postpone it until someone needs alerts during outages |

## Dependencies

- @.archcore/frontend-assist/contract-change-notifications.spec.md: the rules this work amends.
- @.archcore/frontend-assist/api-change-alerts-through-an-event-relay.rfc.md: the design Phase 5 follows.
- @.archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md: only the gateway may be published.
- @.archcore/modules/optional-modules.spec.md: the core must not import the contracts module, so T4 uses a hook. The relay belongs to the `frontend` module.

## Clarifications

- 2026-12-25: written against branch `release.1.10.0` at `f2df7dd`.
- 2026-12-25: Phases 1 to 4 are built on branch `feature/api-change-alert-delivery`. T3, T9, T10 and T14 stay open: each needs a check on a real host, tunnel or back end, or the user guide.
- 2026-12-25: order changed from the first suggestion. S4 now comes before S3, and S3 no longer notifies before the review, because the review can find that nothing changed.
- 2026-12-25: Phases 1, 2 and 3 do not depend on each other and can run in parallel.
- 2026-12-25: T22 added after the extension's UI was reviewed. It does not depend on cross-team requests. It was first called T2a and had no number, so progress tracking did not count it.
- 2026-12-25: `neo4j` added to T10, because AI review reads the code graph. `web` already restarts by itself. `web-dev`, which `just up-dev` starts, did not; it was added to T10 later the same day.
- 2026-12-25: tasks get their `proof` line when their phase starts. Phases 1 to 4 have them.
- Measured times for T9: to be recorded. The database read on 2026-12-25 held no past contract or code event, so history gives no "before" time. Measure one commit without this change and one with it.
