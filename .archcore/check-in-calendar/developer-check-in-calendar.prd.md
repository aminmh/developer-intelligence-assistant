---
title: "Developer Check-in Calendar"
status: draft
tags:
  - "api"
  - "frontend"
  - "runtime-telemetry"
---

Author: @Amin · first drafted 2026-12-02 · converted to Archcore 2026-12-05

## Vision

The Developer Check-in Calendar turns signals from monitoring and engineering tools into owned, dated to-dos ("check-ins") that developers are accountable for until the problem is verifiably fixed.

Every meaningful signal becomes a check-in with an owner, a due date and its evidence attached, placed on a calendar. Exceptions arrive with a probable root cause and a suggested fix. A check-in closes only when the source confirms the problem is gone.

**Pitch.** A calendar of the things your code is asking you to look at, with the reasons attached and a deadline that matters.

### Target users

| Persona | Context | What they need |
| --- | --- | --- |
| Solo developer | Owns one or more side projects or client apps; no ops team | One place that tells them what needs attention this week, without watching five dashboards |
| Team developer | Member of a team sharing several services | Check-ins for the code they own, routed automatically, with enough context to act fast |
| Team lead | Responsible for health across several projects | Overdue and recurring problems across projects at a glance; confidence nothing is silently ignored |
| Workspace admin | Sets up the tool for a team | Connect integrations once, define rules and assignment, control noise |

## Problem

Developers already receive alerts from Sentry, CI, uptime monitors and APM tools, but alerts are fire-and-forget. Nobody owns the follow-up, regressions drift for weeks, and alert fatigue teaches people to ignore the channel.

### Core concepts

| Concept | Definition |
| --- | --- |
| Workspace | Top-level container. Every user gets a personal workspace; teams create shared ones. Owns members, projects, integrations and rules. A solo developer is a team of one. |
| Project | A codebase or service being watched (e.g. `checkout-api`). Maps to entities in each source (a Sentry project, a GitHub repo, a Datadog service). |
| Integration | A connected external tool with declared capabilities: source (emits events), action (receives check-ins), or both. |
| Event | A normalized signal from a source: `{source, project, type, severity, fingerprint, payload, occurred_at}`. |
| Rule | User-defined logic that turns events into check-ins: a condition, an assignment policy, a due-date policy and optional actions. |
| Check-in | The unit of accountability: title, project, owner, due date, severity, evidence, AI analysis, status, linked external items. |
| Recurring check-in | A scheduled responsibility not triggered by an event (e.g. weekly dependency review). |
| Verification | The condition that holds at the source before a check-in can close (e.g. issue silent for 72 hours). |

**Check-in kinds**

- **Reactive:** a discrete event happened (new exception, failed deploy, uptime drop).
- **Trend:** a metric drifted past a threshold compared with a baseline (p95 latency up 15% vs. 7-day baseline).
- **Recurring:** a scheduled task with no triggering event.

**Check-in lifecycle:** Open → In progress → Awaiting verification → Resolved. Side exits: Snoozed (returns on a date) and Dismissed (requires a reason).

## Goals & Metrics

### Goals

1. Convert signals from any configured source into check-ins with a clear owner, due date and evidence.
2. Make the report engine configurable: pluggable sources, user-defined rules, pluggable outbound actions.
3. Reduce time-to-resolution for exceptions by attaching an AI-generated probable root cause and suggested fix.
4. Close the loop: a check-in resolves only when the source confirms recovery.
5. Serve solo developers and teams with one product and one data model.
6. Keep noise low enough that developers trust and open the calendar daily.

### Non-goals

- Replacing monitoring tools (Sentry, Datadog) or issue trackers (Jira, Linear). We consume and link to them.
- Being an on-call paging system. Urgent incidents still go to PagerDuty or similar.
- Measuring individual developer performance. Team views report project health, not personal scores.
- Auto-merging AI fixes. Suggested fixes and draft PRs always need human review.

### Success metrics

All targets are [assumption] starting hypotheses to validate during the beta.

| Metric | Definition | Initial target |
| --- | --- | --- |
| Activation | New workspaces with 1+ connected source and 1+ check-in within 24 hours | 60% |
| Check-in resolution rate | Check-ins verified resolved within 14 days | 70% |
| Median time to resolve | Created to verified resolved, exception check-ins | 30% lower than the team's pre-adoption baseline |
| Dismiss rate | Check-ins dismissed as noise | Under 20% |
| AI usefulness | Root-cause analyses rated helpful | 50% or more |
| Weekly active developers | Users who open or act on a check-in in a week, as a share of members | 60% |
| Retention | Workspaces still active after 8 weeks | 40% |

## Requirements

### User stories

**Solo developer**

- As a solo developer, I connect Sentry and GitHub in under 5 minutes and see my first check-ins the same day.
- As a solo developer, when a new exception appears, I get a check-in with the stack trace, the suspect commit and a suggested fix.
- As a solo developer, I get a weekly check-in when my app's performance has declined against last week.

**Team developer**

- As a team developer, check-ins for code I own are assigned to me automatically via CODEOWNERS or project ownership.
- As a team developer, I can push a check-in to Jira or Linear, and when that ticket closes the check-in moves to Awaiting verification.
- As a team developer, I can snooze or dismiss a check-in with a reason so the rule can be tuned.
- As a team developer, my check-ins appear in Google Calendar or any iCal client.

**Team lead and admin**

- As a team lead, I see overdue and repeatedly reopened check-ins across all projects.
- As an admin, I define rules such as "if p95 of `checkout-api` rises more than 15% vs. the 7-day baseline, create a check-in for the project owner, due in 2 days".
- As an admin, I set a noise budget so no one gets more than N auto-generated check-ins per week; the rest roll into a digest. (MVP: each user sets their own budget, 1–100, default 10.)

### Functional requirements

**FR-1 Sources and ingestion**

- Events arrive by webhook where the source supports it, and by scheduled polling otherwise (polling is needed for trend rules).
- Every source payload is normalized into the common Event shape; the raw payload is kept as evidence.
- A generic inbound webhook lets users send custom events before a native connector exists.

**FR-2 Rules engine**

- Rules have a condition, an assignment policy, a due-date policy and optional actions.
- Condition types: event match (type, severity, project, tags), threshold, baseline comparison (% change vs. trailing window), count in window.
- Rules are editable in a UI and as YAML, versioned, and testable against the last 7 days of events ("dry run").
- Default rule templates ship per connector (e.g. "New Sentry issue", "p95 regression").

**FR-3 Dedup and grouping**

- Events group by fingerprint and time window; an open check-in is updated instead of a new one being created.
- A resolved check-in that recurs within a set window is reopened, and its reopen count increases.

**FR-4 AI enrichment**

- For exception check-ins, gather the stack trace, recent commits touching the implicated files, the latest deploy diff and related logs.
- Generate a probable root cause, a confidence level, a suggested fix and optionally a draft PR.
- All AI output is labeled as a hypothesis and links the evidence used. Users rate it helpful or not.

**FR-5 Assignment and scheduling**

- Personal workspace: assign to the owner. Team workspace: CODEOWNERS, last committer on implicated files, on-call rotation, or project default owner, in a configurable order.
- Due date derives from severity (e.g. critical = same day, high = 2 days, trend = 1 week), overridable per rule.
- Recurring check-ins use a cron-like schedule.

**FR-6 Views**

- Calendar (day, week, month), list (filter by project, status, owner, severity) and project-health views.
- Check-in detail: evidence, AI analysis, timeline of updates, linked external items, "why am I seeing this" link to the rule.
- Team view: overdue, reopened and unassigned check-ins across projects.

**FR-7 Resolution loop**

- Marking done moves a check-in to Awaiting verification. It resolves when the rule's verification condition holds (e.g. no new events for 72 hours, metric back within 5% of baseline).
- If verification fails within the window, the check-in reopens and notifies the owner.
- Snooze takes a return date; dismiss takes a reason from a short list plus free text.

**FR-8 Notifications and outbound actions**

- Daily digest by email or Slack; immediate notification only for critical severity.
- Actions: post to Slack or Discord, create a Jira, Linear or GitHub issue, open a draft PR, sync to Google Calendar, publish an iCal feed.
- Two-way sync: closing the linked ticket moves the check-in to Awaiting verification.

**FR-9 Noise control**

- Per-user weekly budget of auto-generated check-ins; overflow goes to a digest, ranked by severity.
- Per-rule stats: fired, dismissed, resolved, median time to resolve. Rules with a high dismiss rate are flagged for tuning.

### Integration and plugin model

Every integration is a plugin that declares its capabilities, so one tool (like GitHub) can be both a source and an action.

```typescript
interface Integration {
  id: string;                     // "sentry", "github", "webhook"
  auth: "oauth" | "token" | "none";
  capabilities: {
    source?: {
      webhook?: (req: Request) => Event[];
      poll?: (ctx: PollContext) => Promise<Event[]>;
      metrics?: (q: MetricQuery) => Promise<Series>; // for trend rules
    };
    action?: {
      kinds: string[];            // "create_issue", "post_message", "open_pr"
      run: (kind: string, checkIn: CheckIn) => Promise<ExternalLink>;
    };
    sync?: (link: ExternalLink) => Promise<ExternalStatus>; // two-way status
    enrich?: (checkIn: CheckIn) => Promise<Evidence[]>;     // e.g. commits, logs
  };
}
```

| Connector | Source | Action | Phase |
| --- | --- | --- | --- |
| Sentry | Issues, regressions, performance | — | MVP |
| GitHub | Failed CI, stale PRs, Dependabot | Issues, draft PRs | MVP |
| Generic webhook | Any JSON event | Outbound webhook | MVP |
| iCal feed | — | Calendar subscription | MVP |
| Slack | — | Digests, notifications | Phase 2 |
| Jira, Linear | — | Issues, two-way sync | Phase 2 |
| Google Calendar | — | Two-way sync | Phase 2 |
| Datadog, Grafana/Prometheus | Metrics, monitors | — | Phase 3 |
| PagerDuty, uptime monitors | Incidents, downtime | — | Phase 3 |

OAuth flows use Arctic; credentials are stored per workspace, encrypted at rest. Later phases open the plugin SDK to community connectors.

### Architecture and data model

Events enter through one ingest path, pass the rules engine and dedup, and land in a single check-in store; workers handle the slow work (AI analysis, verification, outbound actions) off the request path. (The original architecture diagram did not survive the export and still has to be redrawn.)

**Superseded for the MVP:** the MVP is built inside Developer Assistant (FastAPI service and the existing web app, SQLite storage, Sentry summaries plus GitHub and custom-event sources, project roles instead of workspaces, no team workspaces yet) per @.archcore/check-in-calendar/check-in-calendar-is-built-inside-developer-assistant.adr.md. The original proposal is kept below for a later standalone edition.

**Original proposed stack:** TypeScript end to end (Next.js web app, Node API and workers) on Postgres. The core domain (event model, connector interface, rules, dedup and the check-in lifecycle) is built in-house; the plumbing uses free, OSI-approved open-source tools that can be self-hosted and used commercially.

| Layer | Tool | License | When |
| --- | --- | --- | --- |
| Job queue, retries, cron, delayed jobs | [pg-boss](https://github.com/timgit/pg-boss) | MIT | MVP |
| Rule conditions (sandboxed user expressions) | [@marcbachmann/cel-js](https://www.npmjs.com/package/@marcbachmann/cel-js) (CEL) | MIT | MVP |
| Connector OAuth (authorization code, PKCE, refresh) | [Arctic](https://github.com/pilcrowonpaper/arctic) | MIT | MVP |
| Durable workflows (verification loop, multi-step actions) | [Trigger.dev](https://github.com/triggerdotdev/trigger.dev); [Temporal](https://github.com/temporalio/temporal) if scale demands | Apache 2.0 / MIT | Phase 2 |
| Outbound webhooks to users | [Svix server](https://github.com/svix/svix-webhooks) | MIT | Phase 2 |

Alternatives considered: BullMQ (MIT, needs Redis) instead of pg-boss; Hatchet (MIT) instead of Trigger.dev. Rejected as not OSI open source: Inngest (SSPL with delayed Apache 2.0) and Nango (Elastic License 2.0, free self-hosting limited to auth and proxy).

| Table | Key fields |
| --- | --- |
| workspaces | id, name, kind (personal, team), noise_budget, ai_enabled |
| members | workspace_id, user_id, role |
| projects | id, workspace_id, name, default_owner_id, source_mappings (json) |
| integrations | id, workspace_id, type, credentials (encrypted), capabilities, status |
| events | id, workspace_id, project_id, source, type, severity, fingerprint, payload, occurred_at |
| rules | id, workspace_id, version, definition (yaml/json), enabled, stats |
| check_ins | id, project_id, rule_id, owner_id, kind, title, severity, status, due_at, fingerprint, reopen_count, verification (json) |
| check_in_events | check_in_id, event_id |
| analyses | check_in_id, root_cause, confidence, suggested_fix, evidence_refs, rating |
| external_links | check_in_id, integration_id, external_id, url, external_status |
| activity | check_in_id, actor, action, reason, created_at |

### Non-functional requirements

- **Security:** OAuth where available; tokens encrypted at rest; least-privilege scopes per connector; workspace-level isolation on every query; audit log of rule and integration changes.
- **Privacy and AI:** code, stack traces and logs sent to the LLM are scoped to the check-in; a workspace can disable AI enrichment or use its own model key; no customer data used for training.
- **Reliability:** webhook ingest is idempotent (dedup by source event id); queued jobs retry with backoff; a source outage never deletes or resolves check-ins.
- **Latency:** a reactive check-in appears within 2 minutes of the source event; AI analysis within 5 minutes.
- **Scale (initial target):** 10k workspaces, 1M events per day, bursts of 1k events per second from a single noisy source.
- **Noise budget:** default 10 auto-generated check-ins per user per week, configurable; critical severity bypasses the budget.
- **Accessibility:** calendar and list views meet WCAG 2.1 AA; all actions available by keyboard.

### MVP scope and roadmap

The MVP proves one loop end to end: a Sentry signal becomes an owned check-in with an AI root cause and closes only when Sentry confirms the fix.

**In the MVP**

- Personal and team workspaces, projects, members, roles (owner, member). In the Developer Assistant MVP: projects and their existing roles only; workspaces wait for the organization platform.
- Sentry and GitHub connectors, generic inbound webhook, iCal feed.
- Rule types: new issue, issue regression, performance regression against baseline; default templates; YAML and UI editing.
- Dedup and grouping, reopen on recurrence.
- AI root cause and suggested fix for exceptions (no draft PRs yet).
- Assignment by project owner and CODEOWNERS; severity-based due dates.
- Calendar and list views, check-in detail, resolve-and-verify loop, snooze and dismiss with reasons.
- Daily email digest and noise budget.

**Out of the MVP:** Slack, Jira, Linear, Google Calendar sync, metric sources, draft PRs, on-call rotations, public plugin SDK, mobile app.

**Phases**

1. **MVP (private beta):** the scope above, with 10 to 20 design-partner developers and teams.
2. **Phase 2 — Work where teams work:** Slack, Jira, Linear and Google Calendar with two-way sync; team health view; recurring check-ins; rule dry runs; verification moved to Trigger.dev workflows; outbound webhooks via Svix.
3. **Phase 3 — Broader signals:** Datadog, Grafana/Prometheus, PagerDuty and uptime connectors; trend rules on arbitrary metrics; draft fix PRs.
4. **Phase 4 — Platform:** public API and plugin SDK, community connectors, bring-your-own-model for AI, self-hosted option.

## Falsification

The product thesis is that owned, verified check-ins get problems fixed where fire-and-forget alerts do not. The beta disproves it if any of these hold for the design partners [assumption — thresholds derived from the success-metric targets]:

1. Dismiss rate stays above 20% after rule tuning: the calendar is noise, as the alert channels were.
2. Fewer than 60% of members open or act on a check-in weekly by week 8: the calendar is not the daily place.
3. Exception median time to resolve does not drop against the team's pre-adoption baseline: accountability adds no speed.
4. Fewer than half of AI root-cause analyses are rated helpful: enrichment costs trust instead of saving time.
5. Teams answer "why not just Jira?" by staying in Jira: the verification layer adds no value over tracker links.

### Risks

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Noise overwhelms users | Calendar ignored, churn | Dedup, noise budget, dismiss reasons feeding rule tuning, conservative default rules |
| Wrong AI root cause | Wasted time, lost trust | Label as hypothesis, show confidence and evidence, collect ratings, allow disabling |
| Feels like surveillance in teams | Developer resistance | Frame team views as project health; no per-person leaderboards |
| Source API limits and changes | Missed or late events | Prefer webhooks, respect rate limits, connector health monitoring |
| Sensitive code sent to an LLM | Security objections from teams | Per-workspace AI opt-out, scoped context, bring-your-own-model in Phase 4 |
| Overlap with existing trackers | "Why not just Jira?" | Position as the accountability and verification layer that links to trackers |

### Open questions

- [ ] Pricing: free for personal workspaces and paid per seat for teams, or usage-based on events?
- [x] Default stack: settled 2026-12-05 — build inside Developer Assistant (see the ADR above).
- [ ] Which LLM provider and whether to offer bring-your-own-key from the MVP (remote tool-calling models only; local models are out of scope).
- [ ] Default verification windows per check-in kind (72 hours for exceptions is a guess).
- [ ] Is a self-hosted edition required for early team customers?
- [ ] Product name.
- [ ] Redraw the architecture diagram (ingest → rules → dedup → check-in store → workers → actions).
