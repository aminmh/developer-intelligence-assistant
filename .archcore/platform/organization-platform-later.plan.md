---
title: "Move to an Organization Platform (Deferred)"
status: draft
tags:
  - "api"
  - "auth"
  - "frontend"
---

## Goal

**Status: deferred, not started.** The user decided on 2026-11-27 to plan this move for later, not to build it now.

Turn the Developer Assistant from a per-project tool, run locally by one developer, into a platform for organizations. The platform would cover:
- organizations and workspaces with teams;
- several repositories per project and several services per repository;
- Git providers beyond GitHub;
- a central relational store;
- one organization-wide view of engineering health.

The idea came from an outside review (a ChatGPT conversation, 2026-11-27). It is recorded here so it is not lost, and so current work does not quietly drift toward it.

## Entry Conditions

Start this plan only when all of these are true:
- These plans are proven:
  - @.archcore/knowledge-base/project-scoped-graph-identity.plan.md (no cross-project graph leakage);
  - the shared analysis run store;
  - the Sentry runtime evidence source.
- A Team/Enterprise server edition exists, as foreseen by @.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md.
- The user decides to target organizations, not only individual developers and small teams.

## Tasks

Phases are listed here but not expanded; expand Phase 1 only when the entry conditions hold.

### Phase 1: Tenancy and domain store
- Add organizations, members, teams and workspaces above projects.
- Move domain data off SQLite and JSON stores to one relational system of record. [assumption: PostgreSQL]
- Replace project-level roles with organization-, workspace- and project-level roles.

### Phase 2: Repositories and providers
- Model project → repositories → services; one repository is not one service.
- Add a Git provider adapter: GitHub, GitLab, Bitbucket; pull request events; access revocation.

### Phase 3: Cross-repository intelligence
- Add cross-repository graph edges: `EXPOSES`, `CONSUMES_API`, `PUBLISHES_EVENT`, `CONSUMES_EVENT`, `USES_DATABASE`.
- Detect architecture drift across services, not only within one repository.
- Correlate root causes with queues, infrastructure events and deployments.

### Phase 4: Organization views
- Roll up engineering health and risk per organization, with drill-down to findings, evidence and commits.
- Create tickets in an issue tracker (for example Jira) from findings.

### Phase 5: Deployment
- Split into a control plane and a data plane so SaaS and self-hosted share one codebase.
- Make SaaS tenant isolation and auditing enterprise-grade.

## Acceptance Criteria

- Two organizations on one server never see each other's projects, graph nodes, vectors, runtime data or findings.
- An organization view drills down from a score to the repository, finding, evidence and commit behind it.

## Dependencies

- @.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md — local mode stays usable on an 8 GB machine. Local models (Ollama) are out of scope; the platform uses hosted models.
- @.archcore/knowledge-base/project-scoped-graph-identity.plan.md — graph identity must be project-scoped before it can be organization-scoped.

## Clarifications

- 2026-11-27: explicitly out of scope for now: replacing Vue/Node/FastAPI, microservices per bounded context, Kubernetes, more graph or vector databases, fine-tuning models.
- 2026-11-27: items from the same review that are *not* deferred — graph identity, the analysis run store, Sentry, guardrails, the architecture assistant, root-cause investigation and risk ranking — have their own plans.