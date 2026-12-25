---
title: "Sentry as a Runtime Evidence Source"
status: draft
tags:
  - "api"
  - "runtime-telemetry"
---

## Purpose & Scope

Normative for importing runtime evidence from a project's Sentry organization: errors (issues and their latest events) and performance traces (spans). Storage rules: @.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md.

Covered: the per-project connection, the import client, release-to-revision and frame-to-symbol resolution, where imported errors are stored, and sync runs. Spans (C2) are covered by clauses 20–28 and F4.

Not covered: the app's own OpenTelemetry pipeline, Sentry alerts and webhooks, writing anything to Sentry.

## Surface

- Connection and sync: @api/Python-Service/app/telemetry/sentry/ (`connection.py`, `client.py`, `errors.py`, `resolve.py`, `store.py`, `http.py`).
- Revisions: `SnapshotRegistry.get`, `latest_ready` (@api/Python-Service/app/telemetry/registry.py). Symbols: `snapshot_definitions` (@api/Python-Service/app/inspection/revisions.py).
- Error vectors: the `runtime_exceptions` Qdrant collection. Symbol properties: `Symbol` nodes of `sym_snapshot_<key>`.
- Runs: @.archcore/runs/analysis-run-store.spec.md, type `sentry_sync`.

## Normative Behavior

### Connection

1. WHEN a connection is saved, the service MUST store only the base URL, organization slug, project slug and a credential id.
2. IF the base URL is not HTTPS, THEN the service MUST refuse it unless private Sentry hosts are allowed.
3. WHEN the client calls Sentry, the client MUST check the host is public or allowed, send a bearer token, refuse redirects and time out.
4. WHEN Sentry reports no remaining rate limit, the client MUST stop the sync and keep its cursor.

### Errors (C1)

5. WHEN errors sync, the importer MUST page the organization issues endpoint for the project's unresolved issues seen since the cursor.
6. WHEN an issue is imported, the importer MUST read only its latest event.
7. WHEN an event is summarized, the importer MUST keep only the fields the storage ADR lists.
8. WHEN a message is summarized, the importer MUST replace numbers, quoted text, UUIDs, hex ids, e-mail addresses and URLs with placeholders.
9. WHEN frames are summarized, the importer MUST keep at most 5 in-app frames, innermost first.
10. WHEN an event's release names a commit SHA, the resolver MUST map it to that commit's ready revision.
11. IF no ready revision matches the release, THEN the resolver MUST use the latest ready revision and mark the issue `release_unmatched`.
12. WHEN a frame names a class and method, the resolver MUST match it to that method's symbol in the revision.
13. IF a frame has no name match, THEN the resolver MUST match its file and line to the enclosing definition.
14. IF a frame matches no symbol, THEN the resolver MUST keep it unresolved and create no edge for it.
15. WHEN an issue is stored, the importer MUST upsert one `runtime_exceptions` point with `source` `sentry`.
16. WHEN issues resolve to symbols, the importer MUST set `sentry_error_count`, `sentry_last_seen` and `sentry_issue_ids` on those symbols.
17. WHEN Sentry errors are stored on a symbol, the importer MUST NOT change its `runtime_error_rate`.
18. WHEN a sync runs, the service MUST record it as a `sentry_sync` run, one per project at a time.
19. WHEN a sync finishes, the service MUST advance the cursor only past issues it stored.

### Traces (C2)

20. WHEN traces sync, the importer MUST list the project's server transactions seen after the trace cursor, through the events table with `dataset=spans`.
21. WHEN a listed transaction is imported, the importer MUST read its whole trace through the trace endpoint, at most 200 traces per sync.
22. WHEN a span is stored, the importer MUST keep only the span fields the storage ADR lists.
23. WHEN a database span carries a statement, the importer MUST keep only the operation and table names parsed from it.
24. WHEN a server span is stored, the importer MUST set its route, method and status, and its handler symbol from the revision's static routes.
25. WHEN another span is stored, the importer MUST set its symbol from its `code.*` attributes.
29. IF a database span has no `code.*` symbol, THEN the importer MUST use its nearest ancestor span's symbol.
26. WHEN spans are written, the importer MUST give them the revision's identity, `indexer.source` `sentry` and the connection's traces sample rate when one is set.
27. IF the span table already holds collector spans for a revision's hour, THEN the importer MUST NOT write Sentry spans for that hour.
28. WHEN a trace sync finishes, the importer MUST advance the trace cursor only past transactions whose traces it stored.

### Consumers

30. WHEN business-rule runtime health is computed, the service MUST report each rule's recent Sentry issues from its linked symbols as errors reported, apart from span failures and error rates.
31. WHEN a change impact report lists changed or impacted symbols, the service MUST attach each one's recent Sentry issue count, event count, last seen and issue ids.
32. WHEN a Runtime summary is read, the service MUST report how many of the revision's retained spans came from the collector and how many from Sentry.
33. IF the Sentry issue store or the span table cannot be read, THEN business-rule health, change impact and the Runtime summary MUST still return, without Sentry evidence and marked unavailable where the report has a field for it.

An issue is recent when Sentry last saw it within the last 14 days. Issues count once per project and canonical symbol, whichever revision their release resolved to.

## Constraints & Invariants

- An issue id is stored once per project; a later sync updates its counts and last seen.
- `SENTRY_ALLOW_PRIVATE_HOSTS=1` allows a self-hosted Sentry on a private network, as `GIT_SOURCE_ALLOW_PRIVATE_HOSTS` does for Git; loopback and link-local stay refused.
- Imported summaries can be sent to a remote model under the same consent as the app's runtime summaries.

## Failure Behavior

- F1. IF Sentry answers 401 or 403, THEN the sync MUST fail with a credential error and keep the cursor.
- F2. IF the symbol graph is unreachable, THEN the importer MUST store the issues and report the symbols as unresolved.
- F3. IF an issue's latest event cannot be read, THEN the importer MUST skip it and continue.
- F4. IF the span table is unavailable, THEN the trace import MUST fail on its own and the error import MUST still finish.

## Conformance

- A recorded Sentry issue page with a PHP exception in `App\Http\Controllers\OrderController::store`, released at a commit with a ready revision, yields one stored issue resolved to that method's symbol, with no raw message or frame variables stored.
- A release with no matching revision is stored against the latest ready revision and marked `release_unmatched`.
- A private or loopback Sentry host is refused before any request.
