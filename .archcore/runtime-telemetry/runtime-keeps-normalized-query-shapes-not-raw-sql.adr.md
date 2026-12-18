---
title: "Runtime Keeps Normalized Query Shapes, Not Raw SQL"
status: accepted
tags:
  - "api"
  - "runtime-telemetry"
  - "security"
---

## Context

Runtime request detail groups database calls by operation, tables and issuing method, but keeps no statement text (spec @.archcore/runtime-telemetry/runtime-trace-summary.spec.md, clauses 14 and 36). Without filter, join and sort columns an AI cannot judge whether a query is served by an index, so index suggestions would be guesses.

The user chose on 2026-11-29 to capture a **normalized query shape** and to take existing indexes from the saved Draw.io runtime schema baseline. Live EXPLAIN is out of scope.

## Decision

1. The PHP SDK emits `indexer.db.shape` (the statement with every literal and binding replaced by `?`) and `indexer.db.shape_hash`.
2. Normalization: string and numeric literals, hex ids, UUIDs and e-mail addresses become `?`; `IN (...)` lists collapse to `IN (?)`; comments are removed; whitespace is collapsed; the result is capped at 1,000 characters (a longer shape is dropped and only the hash is kept).
3. The Collector re-normalizes and caps the shape before storage, so an SDK that sends raw literals cannot store them. A shape that still contains a single quote or a digit run of 6 or more after normalization is dropped.
4. Raw SQL, bindings, `db.query.text` and `db.statement` stay dropped. Shapes live in `SpanAttributes` with the span TTL and go to a model only with project consent.
5. Index analysis is on demand, transient, and labelled as AI inference from shapes plus the saved schema baseline.
6. The Sentry import keeps its summary-only rule (@.archcore/runtime-telemetry/sentry-import-keeps-summaries-not-payloads.adr.md): no shapes from Sentry until a separate decision.

## Alternatives Considered

- **Infer from source only.** No privacy change, but low-confidence results.
- **Live EXPLAIN.** Strongest evidence, but needs shape text first plus new authorization and write-safety decisions.
- **Store raw SQL.** Rejected: bound values can hold personal data.

## Consequences

- Clauses 14 and 36 of the Runtime spec are amended: raw SQL stays omitted, shapes are allowed.
- A shape can still reveal table and column names; it carries no values.
- Projects on an older SDK show a "no query shapes captured" state, unless the library still sends `db.query.text` with literals already replaced: the Collector then copies it to `indexer.db.shape` before `keep_keys` drops it, applies clause 3 to it like any other shape (a statement with an escaped quote, a dollar-quoted string or a long digit run yields no shape), and sets `indexer.db.shape_hash` when the SDK sent none. An SDK shape is never overwritten, and `db.query.text` itself is still never stored.
- Findings depend on the saved baseline's date and can be stale against the live database.
