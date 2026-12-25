---
title: "Domain Knowledge Is Removed"
status: draft
tags:
  - "api"
  - "frontend"
---

## Context

The Domain knowledge feature offered a tab with a concept graph, a global vocabulary browser and an entity model; behind it sat API routes for domain concepts, context, the entity model and its AI enrichment, a concept store and recognizer (`projects/domain`), index-time concept extraction, a Laravel plugin extractor, a chat integration that added recognized concepts to answers, a Settings switch (`domainConceptsEnabled`) and Cohere re-embedding of concepts. On 2026-12-01 the user asked for it to be removed completely.

## Decision

- The tab, view, entity-model canvas, types, Settings card and the chat "explain this concept" wiring are removed from the web app, with the `/api/analysis/:id/domain-*` and `/api/domain/dictionary` proxy routes.
- The Python service drops the domain routes, the `projects/domain` package, `agent/domain_model.py`, the index-time extraction after a saved analysis, the Laravel plugin's `extract_domain_concepts`, the concept re-embedding in a Cohere rebuild, the `domain_concepts_enabled` setting and the answer-service domain context callback.
- Kept on purpose: the typo-correction vocabulary (`index/domain_dictionary.py`, `index/query_normalizer.py`, `config/domain_dictionary.txt`), which is a routing feature, not this one; saved analyses, which the schema visualization still uses; and the Data management entries for the old `domain_concepts` SQLite file and Qdrant collection, so existing data can still be deleted.

Decided by the user on 2026-12-01.

## Alternatives

- **Remove only the web UI.** Rejected by the user: the backend would keep unused routes, extraction at index time and a setting.

## Consequences

- Clauses 18 and 19 of @.archcore/knowledge-base/project-scoped-graph-identity.spec.md and task T15 of its plan no longer apply: there are no domain concepts to index or read.
- Stored concepts (`domain_concepts.db`, the `domain_concepts` Qdrant collections and any Cohere domain generations) stay on disk until removed through Data management.
- The Draw.io schema-editing documents still say "Entity Model and Domain Knowledge diagrams remain outside this change"; both are gone now.
