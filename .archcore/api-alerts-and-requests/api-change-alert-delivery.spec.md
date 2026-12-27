---
title: "API Change Alert Delivery: Fast, Independent and Available"
status: draft
tags:
  - "api"
  - "frontend"
  - "installation"
  - "security"
---

## Purpose & Scope

Remove the five limits of API change alerts named in the user guide: the delay behind a tunnel, the wait for indexing, the wait for AI review, a public address that changes, and no alerts while the host is offline.

This spec covers when alerts are produced, how they reach an IDE, and the small panel changes that the new states need. What counts as a change, its severity, branches and drafts stay in @.archcore/frontend-assist/contract-change-notifications.spec.md (the *alerts spec*), which this one amends (see Amendments). The relay design comes from @.archcore/frontend-assist/api-change-alerts-through-an-event-relay.rfc.md (the *relay RFC*).

Excluded: a relay that we host for several customers, end-to-end sealing (required before any hosted relay), code generation through the relay, faster indexing itself, and IDEs other than VS Code (JetBrains IDEs: @.archcore/api-alerts-and-requests/jetbrains-api-alert-plugin.spec.md).

| # | Limit today | Cause in the code | Solution |
|---|---|---|---|
| S1 | About 25 s behind a tunnel | `startLongPoll()` waits for every project's request before it shows any answer | One request loop per project |
| S2 | Minutes until a contract alert | Contracts are read only by the `ready` hook, after language servers, graph and embeddings | Read contracts when the archive is stored |
| S3 | About 40 s more for code-change alerts | `detect_code_drift()` records the event only after the model answers, while the index worker's lock is held | Record first, review in the background |
| S4 | The address changes, and a closed terminal stops alerts | Quick tunnel; gateway and `frpc` run in the foreground | Stable address, installed as services |
| S5 | Nothing arrives while the host is offline | Events are readable only on the host | Self-hosted relay that keeps published alerts |

## Surface

**S1, extension**
- @ide/vscode/src/delivery.ts (new): request loops, cursors, backoff and startup retry, with no `vscode` import so they can be tested.
- @ide/vscode/src/extension.ts, @ide/vscode/src/api.ts, @ide/vscode/src/model.ts.

**S2, early contract read**
- @api/Python-Service/app/index/revision_hooks.py: `on_stored(module, hook)` and `announce_stored(project_id, source_ref)`.
- @api/Python-Service/app/telemetry/source.py: `upload_git_snapshot` announces a stored revision.
- @api/Python-Service/app/api_contracts/service.py: `on_revision_stored`, and changes to `on_revision_ready`, `receive_generated`, `detect_code_drift`, `_provider_conformance`.
- @api/Python-Service/app/projects/frontend/module.py: registers the hook and, at startup, continues interrupted reviews (S3).

**S3, background review**
- @api/Python-Service/app/api_contracts/ai_drift.py: finding candidates is separate from asking the model.
- @api/Python-Service/app/api_contracts/review.py (new): the review worker.
- @api/Python-Service/app/api_contracts/store.py: column `review` on `contract_change_events`; `finish_review`.
- @api/Python-Service/app/api_contracts/events.py, @api/Python-Service/app/routers/api_contracts.py, @web/src/server/ideRoutes.ts: the `updates=1` option on listing and stream.

**S4, stable host**
- @justfile: `ide-services install|status|uninstall`.
- @scripts/ide-services.py (new): writes launchd agents (macOS) or systemd user units (Linux).
- @scripts/ide-tunnel-cloudflare.sh (new): runs a named Cloudflare tunnel. @scripts/ide-tunnel-frp.sh stays.
- @api/docker-compose.yml and @web/docker-compose.yml: restart policies. @scripts/installer/uninstall.py: removes the services.

**S5, relay**
- @relay/ (new): the relay program and its container.
- @api/Python-Service/app/api_contracts/outbox.py (new): outbox and envelope builder.
- @web/src/server/relayPublisher.ts (new): publishes, pulls acknowledgements and renews the token registry. Python keeps the queue and the web server posts it, as the removed release gate did for commit statuses (@.archcore/release/release-gate-is-removed.adr.md).
- @web/src/components/config/IdeTokensCard.vue: relay tokens. Extension settings: `developerAssistant.relayUrl`, read from user settings only like `serverUrl`, and a relay token in VS Code secret storage.

**Event fields added**

| Field | Values | Meaning |
|---|---|---|
| `review` | absent, `pending`, `done`, `cleared` | State of the AI review of a `code` event |
| `seq` | integer | Unchanged meaning (a cursor). An event gets a new, higher `seq` when its review ends |

## Normative Behavior

### S1. Independent long-polling

1. WHILE long-polling, the extension MUST run one request loop per project, each with its own cursor and backoff.
2. WHEN a project's request returns events, the extension MUST show them without waiting for any other project's request.
3. IF a project answers 403, THEN the extension MUST stop that project's loop, name the project, and keep the other loops running.
4. IF any request answers 401, THEN the extension MUST stop all loops and show the token-rejected state.
5. WHEN some projects cannot be reached, the status bar MUST name them and MUST NOT report the others as disconnected.
6. IF the server cannot be reached when the extension starts, THEN the extension MUST keep retrying, at most 60 s apart, and connect without user action when it answers.

### S2. Contracts read when the archive is stored

7. WHEN a committed revision's archive is stored and its indexing is queued, the core MUST announce it as stored through the revision hooks, after releasing the registry lock.
8. WHEN a revision is announced as stored, the contracts module MUST read each of the project's repository-path contracts from the archive, and record and push the change without waiting for indexing.
9. The contracts module MUST read stored revisions one at a time, in the order announced, and MUST NOT make the upload request wait for them.
10. WHEN a revision becomes ready, the service MUST skip each contract whose read of that revision is already recorded as `valid` or `missing`. It MUST read contracts with no recorded read, or whose read `failed`.
11. IF a newer revision on the same branch has already been read, THEN reading an older revision MUST NOT record an event and MUST NOT change the contract's latest version.
12. WHEN a generated document arrives for a commit whose archive is stored, the service MUST ingest it at once, whether or not the revision is ready. Before that, it MUST keep the document, and ingest it when the archive is stored.
13. WHEN code drift judges a provider revision, it MUST use the contract version read from that revision when there is one, not the newest version.
14. WHEN provider conformance checks a revision, it MUST do the same for repository-path and generated contracts of that project.
15. WHEN an event's revision is not ready, its origin's `indexed_at` MUST be empty.
16. IF indexing later fails or is cancelled, THEN the contract event MUST stay, because the commit exists.
17. A contract alert SHOULD reach a connected IDE within 10 s of the archive being stored [target, to be measured].

A revision that waits for a matching deployment is not announced as stored. Its contracts are read when it is ready, as today.

### S3. AI review in the background

18. WHEN code drift finds operations that a model will review, the service MUST record the `code` event at once with `review: pending`, and the ready hook MUST return without waiting for the model.
19. A pending event MUST hold the findings that need no model, plus one `code_behind_operation_changed` item per candidate operation, saying that AI review is running.
20. WHEN a pending event has a `breaking` item, the service MUST push it to every client. WHEN its most severe item is `risky`, the service MUST push and list it only for clients that sent `updates=1`.
21. WHEN a review ends, the service MUST, in one transaction, store the final items, severity and summary in the same event, set `review: done`, and give it a `seq` higher than any used before. It MUST then push the event to every client that may see it. An event that ends `safe`, or that is on another branch, MUST be pushed only to clients that sent `updates=1`.
22. IF the review leaves no items, THEN the service MUST set `review: cleared`. It MUST send the cleared event to `updates=1` clients that ask with a cursor, and MUST NOT list it to anyone else.
23. WHILE an event is pending and not breaking, the extension MUST show it in the panel and on affected lines as "AI review running", and MUST NOT show a notification.
24. WHEN a review ends with a `breaking` or `risky` item, the extension MUST replace the cached event and its detail, and notify once, unless it already notified for this event.
25. WHEN a cleared event arrives, the extension MUST remove the event, its detail and its line warnings.
26. WHEN a review finds an effect, the service MUST remove acknowledgements made while the event was pending.
27. The review worker MUST run outside the index worker's lock, one review at a time, oldest first, and MUST pick up pending events after a restart.
28. IF a review has not ended 5 minutes after its event was recorded, THEN the service MUST end it with `code_behind_operation_changed` items that say why it was not reviewed.
29. WHEN no model is configured or the project does not allow sending source, the service MUST record the final event at once, as today.

### S4. Stable host and address

30. WHEN `just ide-services install --tunnel frp|cloudflare` runs, it MUST install the gateway and the chosen tunnel as user services that start with the machine or at sign-in and restart after they exit.
31. Service files MUST use absolute program paths and MUST NOT contain secrets. The frp token stays in @deploy/frp/frpc.env with mode 600.
32. WHEN a tunnel service starts, it MUST refuse to publish a port where no gateway answers or that serves more than the IDE API, and try again after a delay.
33. WHEN `just ide-services status` runs, it MUST check these in order and name the first that fails, with its fix: the app, the gateway, the tunnel service, public `/healthz` (200), public `/api/config` (404), public `/api/ide/me` without a token (401).
34. WHEN Docker or the host restarts, every container the alerts need MUST start again unless the user stopped it. These are `python-api`, `qdrant`, `minio`, `tusd`, `neo4j` and the web container, `web` or `web-dev`.
35. WHEN the services or the app are uninstalled, the uninstaller MUST remove the service files and stop the services.
36. On Linux, IF user services would stop at sign-out, THEN install MUST say so and name the command that keeps them running.
37. The user guide MUST present the quick tunnel as a trial option only.

### S5. Self-hosted relay

38. Relay delivery MUST be off for every project until an administrator turns it on, and MUST offer three levels: Notice, Contract (default) and Impact, with the contents the relay RFC lists.
39. WHEN an event for a project with relay delivery is recorded, finished or cleared, the service MUST write an outbox row in the same transaction. Clause 20's `risky` pending events are not sent until their review ends.
40. The envelope builder MUST copy only allowed fields. Source code, handler bodies, repository URLs, branch names, people's names, e-mail addresses and absolute paths MUST NOT leave at any level.
41. The publisher MUST only open outbound HTTPS connections. It MUST retry until the relay confirms, and keep each project's order.
42. The relay MUST keep an append-only log with its own sequence, and MUST drop a repeat of the same event id and `seq`.
43. WHEN an IDE asks `GET /v1/inbox?after=&wait=`, the relay MUST return later envelopes of the token's projects, or hold the request at most 25 s.
44. A relay token MUST be separate from `ide_` tokens, name its projects, and expire within 90 days. The relay MUST store only its SHA-256, and MUST identify projects only by a keyed hash.
45. WHEN a token is revoked, or its issuer loses access to a project, the publisher MUST tell the relay on its next exchange.
46. IF the instance has not contacted the relay for 72 hours, THEN the relay MUST stop serving that instance's tokens until it does.
47. WHEN an IDE acknowledges through the relay, the publisher MUST pull the acknowledgement and record it for the token's owner.
48. The relay MUST report when the instance was last seen. WHEN that is more than 10 minutes ago, the extension MUST show "Source offline since …".
49. The relay MUST delete envelopes after 30 days. IF a cursor is older, THEN it MUST answer 410 with the oldest sequence it has, and the extension MUST say that some alerts expired.
50. WHEN the extension uses both a server and a relay, it MUST keep a separate cursor for each and show each event once, keeping the copy with the higher `seq`.
51. WHEN a consumer project at level Impact gets a new ready revision, the service MUST send updated affected lines for its open events.
52. The extension MUST hide commands the relay cannot serve (regenerate client, drafts, contract proposals) when only a relay is connected.

### Panel

53. The extension MUST list acknowledged events in a collapsed "Seen" group below the new ones, with their number.
54. The number on the sidebar icon MUST be the number of new `breaking` and `risky` events. Pending events that are not breaking MUST NOT count until their review ends.
55. An event's menu MUST offer only commands that work for that event. "Regenerate API client" MUST be offered only for `contract` and `code` events that name a contract version.
56. WHEN an event is the developer's own code change that left the contract behind, its menu MUST offer "Propose Contract Update".
57. WHEN a project cannot be reached, the panel MUST show one line that names it and offers to try again, above the events.

## Constraints & Invariants

- An alert never waits for something it does not need: contract alerts need the archive, code alerts need the index, and only the AI's explanation needs the model.
- One change makes one event. A review updates its event and never adds a second one.
- `seq` never repeats, also after events are deleted. SQLite does not track a changed `seq` by itself, so `finish_review` MUST also raise the table's entry in `sqlite_sequence`.
- An extension that does not send `updates=1` shows each event once, as today. It gets a `risky` event only when its review has ended. It may receive a breaking event twice, and ignores the repeat because it knows the event id.
- The core imports no module. The early read is registered through @api/Python-Service/app/index/revision_hooks.py.
- Alerts inside the network never depend on the relay.
- The gateway stays the only published port (@.archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md). The relay needs no published port.
- AI findings never exceed `risky`.

## Failure Behavior

- F1. IF the early read fails, THEN the upload and the indexing MUST continue, and the ready hook MUST read the contract again.
- F2. IF the process stops between storing and the early read, THEN the ready hook MUST read the contract.
- F3. IF the model fails, THEN the event MUST end as `done` with items that say it was not reviewed.
- F4. IF a tunnel program is missing, THEN `ide-services install` MUST stop before writing any service file and name the program.
- F5. IF the relay is unreachable, THEN outbox rows MUST stay queued, and indexing and in-network alerts MUST NOT slow down or fail.
- F6. IF building an envelope fails, THEN the publisher MUST log the event id, skip that row after 5 attempts and continue with the next.

## Amendments to Existing Documents

| Document | Change |
|---|---|
| Alerts spec, clauses 1 and 39–45 | A repository-path contract may be read before its revision is ready (clauses 7–11 here) |
| Alerts spec, clauses 10c–10f | The findings arrive as an update of a recorded event (clauses 18–29) |
| Alerts spec, clause 11 | Adds the pending exception (clause 20) |
| Alerts spec, clause 43 | The end of a review of a branch event is pushed to clients that show it (clause 21) |
| Alerts spec, clause 13b | Long-polling is per project (clauses 1–5) |
| Alerts spec, clause 14 | For the relay, impact is computed when published and refreshed on a new consumer revision (clause 51) |
| Alerts spec, clauses 49–50 | Generated documents need the archive, not a ready revision (clause 12) |
| Relay RFC | The publisher runs in the web server, which holds the tokens and access checks. The first release has no sealing |
| Gateway ADR | Adds the named Cloudflare tunnel script and the services |
| @.archcore/clean-uninstall.spec.md | Adds removal of the services and relay credentials |

## Conformance

- Given an IDE that long-polls for projects A and B, When A gets an event and B gets none, Then A's alert appears at once, not when B's request ends.
- Given an IDE with projects A and B, When access to B is removed, Then A's alerts still arrive.
- Given contract versions from commits r1, r2 and r3, where r3 adds an operation, When r2 and r3 are read early and then become ready in turn, Then exactly two events exist and none says an operation was removed.
- Given a commit that changes a handler and a model that finds no effect, When the review ends, Then no client was notified and the panel no longer shows the event.
- Given a commit that removes a documented route, When its index is ready, Then every client gets the breaking alert before the model answers.
- Given the services are installed, When the host restarts and the user signs in, Then `just ide-services status` passes with no manual start.
- Given an alert published to the relay, When the host is switched off and an outside developer opens VS Code, Then the alert appears with "Source offline since …".

Check map (Python tests: `docker compose run --rm --no-deps python-api python -m pytest tests/<file> -k <name>`):

- 1–6: `npm test` in @ide/vscode/ (test/delivery.test.ts)
- 7–16, F1–F2: test_contract_early_read.py
- 17: measured by hand on one real back-end project, recorded in the plan
- 18–22, 26–29, F3: test_contract_background_review.py; listing options in `npx tsx --test tests/ideRoutes.test.ts` in @web/
- 23–25: `npm test` in @ide/vscode/ (test/units.test.ts)
- 30–36, F4: `python3 -m unittest discover -s scripts/tests -v` and `-s scripts/installer/tests -v`
- 37: read the published guide
- 38–40, 51, F6: test_contract_relay_outbox.py
- 41, 45, 47, F5: `npx tsx --test tests/relayPublisher.test.ts` in @web/
- 42–44, 46, 48–49: the relay's own tests in @relay/tests/
- 50, 52: `npm test` in @ide/vscode/ (test/delivery.test.ts)
- 53–57: `npm test` in @ide/vscode/ (test/units.test.ts), and by hand in VS Code

## Clarifications

- 2026-12-25: the user asked for a spec and plan covering all five solutions.
- 2026-12-25, tested: with today's code, reading contracts early and again when ready produced two extra events in a three-commit case, one of them a false `operation_removed` marked breaking. Clauses 10 and 11 exist for this.
- 2026-12-25, read in the code: today one project that answers 403 fails the whole polling round, so the other projects' alerts stop too (clause 3). An extension started while the host is offline never retries by itself (clause 6).
- 2026-12-25, read in the code: the AI review can find "no effect" and drop an item. Notifying before the review would therefore cause false alarms, so only breaking findings notify at once (clauses 20 and 23).
- 2026-12-25, read in the code: the review runs inside the index worker's lock and before the release gate's hook, so it also delays the next indexing job and the gate's checks. Clause 27 removes both waits.
- 2026-12-25, read in the code: acknowledged events stay mixed with new ones, the sidebar icon has no number, "Regenerate API client" is offered for drafts and usage changes where it does nothing, and "Propose Contract Update" is missing from the menu. Clauses 53–57 fix these.
- 2026-12-25, corrected: `neo4j` added to clause 34. AI review finds the operations it judges in the code graph (@api/Python-Service/app/api_contracts/ai_drift.py), so code alerts need it. Docker does not apply `depends_on` when it restarts containers by itself.
- 2026-12-25, built: clauses 1–37 and 53–57, except what the plan's T3, T9, T10 and T14 still have to check on a real host. The limits in the table above describe the code before that. The relay (clauses 38–52) is not built.
- 2026-12-25, built: only the search for candidates (code graph and diffs) stays in the ready hook. The table of events is the review queue, so nothing extra is stored for a restart: an interrupted review finds its candidates again from the two revisions. Source code is never stored for a review.
- 2026-12-25, built: `forget acknowledgements` (clause 26) applies when the review finds a `breaking` or `risky` effect. If the model failed, nothing new was found, so an acknowledged event stays acknowledged.
- 2026-12-25, built: a running review is marked on affected lines as information, not as a warning, and never hides a certain change of the same call.
- 2026-12-25, not verified: launchd and systemd were stand-ins in the tests. macOS may stop a service from reading an external volume; `just ide-services status` then points to its log and to Full Disk Access.
- Open: the relay RFC's decisions. This spec assumes its proposals: level Contract by default, a 72-hour limit when the instance is offline, and no code generation. The user has not confirmed them.
- Open: the 5-minute review limit (clause 28) and the 10-second target (clause 17) are assumptions.
