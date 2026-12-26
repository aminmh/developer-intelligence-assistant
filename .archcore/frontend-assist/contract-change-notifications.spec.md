---
title: "Contract Change Notifications"
status: draft
tags:
  - "api"
  - "frontend"
---

## Purpose & Scope

This spec governs **change events**. It covers:
- what the system records when an API contract, the provider code behind it, or a consumer's use of it changes in a way the other side may feel;
- who caused each change;
- how events reach developers in their IDE: front-end developers for provider changes and drafts, back-end developers for usage changes.

That includes classification, code and usage drift, origin, drafts, event storage, automatic triggers, delivery (SSE and polling), and the `/api/ide` surface.

Out of scope:
- how contract versions are stored (@.archcore/frontend-assist/api-contract-sources-and-versions.spec.md);
- the shape of the impact and conformance reports (@.archcore/frontend-assist/contract-conformance-findings.spec.md);
- when contracts are read, how the AI review runs in the background, and how clients poll and reconnect (@.archcore/api-alerts-and-requests/api-change-alert-delivery.spec.md, which amends clauses 1, 10b–10f, 11–13b, 43, 49 and 50 here).

Token rules are decided in @.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md. Public exposure is decided in @.archcore/frontend-assist/only-the-ide-api-is-exposed-through-a-gateway.adr.md.

## Surface

**Python service**
- Classifier: @api/Python-Service/app/projects/contract_breaks.py (`classify`, `max_severity`).
- Code drift: @api/Python-Service/app/api_contracts/code_drift.py (`drift_items`, `changed_handlers`, `handlers_by_operation`).
- Usage drift: @api/Python-Service/app/api_contracts/usage_drift.py (`usage_items`).
- Commit metadata: @api/Python-Service/app/telemetry/commit_meta.py. It is stored as `commit` in the revision metadata.
- Events: tables `contract_change_events` and `contract_change_acks` in @api/Python-Service/app/api_contracts/store.py. Emission, reading and drafts are in @api/Python-Service/app/api_contracts/service.py; push is in @api/Python-Service/app/api_contracts/events.py; the background AI review is in @api/Python-Service/app/api_contracts/review.py.
- Python routes in @api/Python-Service/app/routers/api_contracts.py:
  - `GET /contracts/events/stream`
  - `GET /contracts/projects/{p}/events`
  - `GET /contracts/projects/{p}/events/{e}`
  - `POST .../ack`
  - `POST /contracts/projects/{p}/sources/{s}/drafts/preview`
  - `POST /contracts/projects/{p}/sources/{s}/drafts`

**Web server**
- IDE routes: `/api/ide/*` and `/api/ide-tokens` in @web/src/server/ideRoutes.ts.
- GitLab webhook: `POST /api/git/gitlab/webhook` in @web/src/server/gitWebhookRoutes.ts.

**Triggers and clients**
- Automatic triggers: `just install-index-hook` writes Git hooks (@scripts/index-hook.sh) that run @scripts/index-commit.sh. The GitLab webhook and the scheduled Git reconcile also trigger indexing.
- Client: the VS Code extension in @ide/vscode/ (drafts in @ide/vscode/src/drafts.ts). The JetBrains plugin in @ide/jetbrains/ is a second client. Its own spec says which of these clauses it satisfies: @.archcore/api-alerts-and-requests/jetbrains-api-alert-plugin.spec.md.

**Data shapes**
- Item fields: `severity` (`breaking`, `risky`, `safe`), `code`, `operation`, `pointer`, `message`, and `location` for usage items.
- Event fields:
  - `event_id`, `seq`, `source_id`, `provider_project_id`;
  - `kind`: `contract`, `code`, `usage` or `draft`;
  - from/to version and revision, `max_severity`, `summary`, `items`;
  - `origin`;
  - `consumer_project_id` (usage events);
  - `state` (drafts: `open`, `superseded`, `closed`; branch events: `open`, `closed`);
  - `lane` (the other branch a change was made on; empty for the tracked branch);
  - `review` (code events the AI model judges: `pending`, `done` or `cleared`; empty when none was needed).
- Origin fields:
  - `author`, `author_email`, `committer`, `committed_at`, `subject`, `branch`, `pushed_by`;
  - `commit_sha`, `project_id`, `revision_id`, `indexed_at`;
  - for drafts: `author_id`, `draft`, `draft_hash`.

## Normative Behavior

1. WHEN a new valid version follows an earlier one, the service MUST record one `contract` event with the classified items.
2. WHEN a document is unchanged or is the first version, the service MUST NOT record an event.
3. WHEN a response property is removed or changes type, the classifier MUST mark it `breaking`.
4. WHEN a request property or parameter becomes required, the classifier MUST mark it `breaking`.
5. WHEN a request property is removed, the classifier MUST mark it `risky`.
6. WHEN an operation is removed, the classifier MUST mark it `breaking`; WHEN one is added, `safe`.
7. WHEN a response property becomes optional or nullable, or gains an enum value, the classifier MUST mark it `risky`.
8. WHEN a provider revision becomes ready, the service MUST compare its routes with the previous ready committed revision.
9. WHEN a documented route disappears from code and no other route serves it, the drift check MUST report `route_removed_in_code` as `breaking`.
10. WHEN a documented operation's handler file changed and the contract did not, the drift check MUST report `handler_changed_contract_unchanged` as `risky`.
10a. WHEN a provider revision is compared and the contract did not change, the drift check MUST find the documented operations whose route handlers reach a changed symbol through the symbol graph (@api/Python-Service/app/api_contracts/ai_drift.py over the change impact engine).
10b. WHEN such operations exist, the drift check MUST ask the AI model, for up to 12 nearest operations, whether the changed code alters each one's request or response, giving it the diffs, the call path and the operation's contract.
10c. WHEN the model reports an effect, the drift check MUST record `ai_inferred_change` with its explanation, fields and confidence, at `risky` at most. The event is recorded before the model answers and updated when the review ends.
10d. WHEN an operation was not reviewed, because there is no model, sharing is off, or the budget ran out, the drift check MUST record `code_behind_operation_changed` as `risky` with the reason.
10e. WHEN an operation has an AI-review item, the drift check MUST drop its `handler_changed_contract_unchanged` item.
10f. WHEN the model is remote, the drift check MUST send source only if the project allows sending source to remote models.
11. WHEN a `contract`, `code` or `draft` event's most severe item is `breaking` or `risky`, the service MUST push it to streams of `follow_latest` consumers. While its AI review is `pending` and it has no `breaking` item, it MUST go only to clients that sent `updates=1`.
12. The service MUST list every `contract`, `code` and open `draft` event of a consumed contract to its consumers, pinned ones included, except those whose review is `pending` or `cleared` as the delivery spec says.
13. WHEN a client lists events with `after`, the service MUST return only events with a higher `seq`.
13a. WHEN a listing with `wait` finds no newer event, the service MUST hold it until an event arrives or `wait` (at most 25 s) passes.
13b. WHEN the live stream sends nothing within 10 s, the extension MUST switch to long-polling.
14. WHEN event detail is requested, the service MUST compute impact from the consumer's newest ready revision.
15. WHEN a user acknowledges an event, the service MUST record it for that user only.
16. WHEN an `/api/ide` request arrives, the web server MUST authenticate its IDE token and re-check project access.
17. WHEN an IDE token acknowledges an event, the web server MUST record the token owner, ignoring any user in the request.

### Origin

18. WHEN a revision is registered with commit metadata, the registry MUST keep it. A repeat registration MAY add metadata only when the first had none.
19. WHEN the service records an event caused by a revision, it MUST store an `origin` built from that revision's commit metadata.
20. WHEN an event is pushed or listed, the service MUST leave the origin's `author_email` out; event detail MAY include it.
21. The service MUST validate commit metadata for shape and size only: known fields, at most 200 characters each. It MUST NOT authorize anything because of it.

### Automatic triggers

22. WHEN `install-index-hook` has been run for a checkout, each new commit, merge or rewrite MUST start indexing of the committed HEAD in the background, without delaying the Git command.
23. WHEN a hook's commit is uploaded with `index=now`, the source service MUST queue it for indexing without waiting for a matching deployment.
24. WHEN a GitLab push webhook arrives with the configured secret for a configured branch, the web server MUST fetch and index that branch head. It MUST NOT trust the payload's commits. It MUST record the pusher's name as `pushed_by`.
25. IF the GitLab webhook secret is missing or wrong, THEN the web server MUST refuse the request (503 or 401).

### Usage events (consumer → provider)

26. WHEN a consumer revision becomes ready, the service MUST compare its use of each consumed contract with its previous ready committed revision, against the same contract version.
27. WHEN the newer revision has a finding the older one lacks, the service MUST report it as a `risky` usage item. The findings concerned are `unknown_operation`, `method_not_in_contract`, `unknown_body_property`, `unknown_query_parameter`, `model_property_not_in_contract` or `deprecated_operation`.
28. WHEN an operation is first used or no longer used, the service MUST report `operation_now_used` or `operation_no_longer_used` as `safe`.
29. WHEN findings are compared, the service MUST ignore line numbers, so a request that only moved is not a change.
30. WHEN a usage event is recorded, the service MUST name its `consumer_project_id`, push it (if `risky`) only to the contract's providers, and list it only to them. A provider is a provider attachment or the source's owning project.
31. WHEN usage event detail is requested, the service MUST return each consumer call site, plus the provider handler that answers the operation when the provider's routes are known.

### Drafts

32. WHEN an operator previews a draft, the service MUST classify it against the newest valid version and list the following consumers' affected calls. It MUST store nothing.
33. WHEN an operator shares a draft that changes the contract, the service MUST record a `draft` event with origin author, branch, base commit and draft hash, and push it as in clause 11.
34. WHEN an author shares a new draft for the same contract, the service MUST mark that author's previous open draft `superseded`.
35. WHEN a committed `contract` event is recorded for a source, the service MUST close every open draft of that source.
36. WHEN a draft is older than 72 hours, the service MUST NOT list it.
37. WHEN a draft request comes from a teammate token, or from a user without operator access to the serving project, the web server MUST refuse it.
38. The extension MUST NOT show a draft as more severe than `risky`.

### Branches

39. WHEN a repository-path source has a tracked branch, the service MUST make only versions from revisions on that branch, or with no known branch, its latest version.
40. WHEN a source has no tracked branch and a revision with a known branch is ingested, the service MUST adopt that branch as tracked.
41. WHEN a revision on another branch changes the contract, the service MUST store the version in that branch's lane. It MUST compare the version with the branch's previous version, or else with the tracked branch's newest.
42. WHEN the service records an event from another branch, it MUST mark the event with `lane` set to that branch.
43. The service MUST NOT push branch events, except the end of a review to clients that sent `updates=1`. It MUST list them while they are open, for at most 14 days.
44. WHEN the tracked branch receives a version equal to a branch's newest version, the service MUST close that branch's open events.
45. WHEN code drift or usage drift compares revisions, the service MUST use the previous ready revision on the same branch, or else the tracked branch's newest one before it.
46. WHEN a project attached as provider or consumer has no tracked branch, the service MUST adopt the branch of its first revision seen.
47. The extension MUST NOT show a branch event as more severe than `risky`. It MUST NOT notify about one unless the user enables that.

### Generated contracts

48. WHEN a project's OpenAPI document is produced by a library, the project MAY use a `generated` source, whose document the project uploads per commit.
49. WHEN a generated document arrives for a commit whose archive is stored, the service MUST ingest it at once, with that revision's branch lane.
50. WHEN a generated document arrives before its commit's archive is stored, the service MUST keep it until then.
51. WHEN the commit hook has a contract command, it MUST run the command only if the checkout has no uncommitted changes to tracked files.
52. The service MUST NOT run project code to produce a contract.
53. WHEN a generated document is uploaded, the API MUST require the project's upload token and a full commit SHA.

### Contract behind the code

54. WHEN a `code` event is recorded on the tracked branch, the service MUST push it to the contract's providers as well as to its following consumers.
55. WHEN the service lists or pushes an event, it MUST mark it with `recipient_role`: `provider` or `consumer`.
56. WHEN a provider asks for a code event's detail, the service MUST anchor each operation on the provider handler that answers it.
57. WHEN a provider asks, the service MUST propose an updated OpenAPI fragment for the code event's operations, made by the AI model from the diffs and the current contract.
58. The service MUST NOT write a proposed fragment into any file or contract.
59. WHEN a contract update is requested, the web server MUST require a personal token of a project operator.

### Freshness

60. WHEN the service returns a consumer event's detail, it MUST name the consumer revision its call sites came from: commit, branch and indexing time.
61. WHEN those call sites come from a commit other than the developer's checkout, the extension MUST say so.
62. WHEN the extension writes generated client code, it MUST record the contract version it came from, next to the code.
63. WHEN recorded generated code is older than the version its project follows, the extension MUST offer to regenerate it.

## Constraints & Invariants

- An event holds at most 500 items, most severe first, in a stable order.
- A pushed message carries at most 5 headline items; full items come from the detail route.
- Impact stays derived for `contract`, `code` and `draft` events: they store items, never consumer findings. Usage items record the consumer call location at that revision, as a fact of the change, not as live findings.
- Response shapes are never inferred by framework-specific rules. Code changes reach operations through the language-neutral symbol graph, and only the AI model judges their effect.
- AI findings never exceed `risky`. Only contract diffs and removed routes can be `breaking`.
- A draft never becomes a contract version, and never changes what consumers follow.
- Commit metadata is descriptive. It is never used for access decisions.

## Failure Behavior

1. IF event classification fails, THEN the service MUST still store the new contract version.
2. IF code or usage drift fails, THEN the revision hook MUST log it and indexing MUST continue.
3. IF a stream's queue is full, THEN the service MUST drop the message; the client backfills by polling.
4. IF the consumer has no UI map, THEN event detail MUST return no entries and a note, and usage drift MUST record nothing.
5. IF the local API is down or the project has no upload credential, THEN the commit hook MUST log why and exit without blocking Git.
6. IF a draft is not a valid contract, THEN preview MUST answer 400 with the parse errors.

## Conformance

Covered by these tests:
- @api/Python-Service/app/tests/test_contract_change_events.py
- @api/Python-Service/app/tests/test_contract_change_round2.py
- @api/Python-Service/app/tests/test_contract_early_read.py
- @api/Python-Service/app/tests/test_contract_background_review.py
- @web/tests/ideRoutes.test.ts
- @web/tests/gitWebhookRoutes.test.ts
- @web/tests/ideGateway.test.ts
- @ide/vscode/test/units.test.ts

**Scenario 1: a provider change reaches consumers**
- Given web consumes Pets API with `follow_latest`,
- When the provider uploads a version without `Pet.tag`,
- Then web's stream receives one `contract` event headed by `response_property_removed`,
- And event detail cites each call to an operation returning `Pet`.

**Scenario 2: a usage change reaches providers**
- Given web's next commit calls `GET /api/vets`, which the contract lacks,
- When that revision is indexed,
- Then the backend's stream receives one `usage` event with `unknown_operation` at web's call site,
- And web does not see it.
