---
title: "Sentry Import Keeps Summaries, Not Payloads"
status: draft
tags:
  - "api"
  - "runtime-telemetry"
  - "security"
---

## Context

Many projects already send errors and performance traces to Sentry (sentry.io or self-hosted) but do not run this app's OpenTelemetry collector. Their runtime evidence — which methods throw, which routes are slow, which methods query which tables — exists, but only inside Sentry.

Sentry events carry much more than this app needs, and much of it is sensitive:
- raw exception messages (often with user input, ids or e-mail addresses);
- local variables of stack frames;
- request and response bodies, headers and cookies;
- breadcrumbs and user context;
- full SQL with bound values (the Laravel SDK collects bindings by default through `data_collection.database_query_data`).

The app sends evidence to hosted models (accepted ADR @.archcore/installation/local-mode-fits-an-8-gb-machine-with-hosted-models.adr.md), so whatever is imported can end up in a prompt.

## Decision

1. The app imports **summaries**, never payloads:
   - **Errors:** exception type, a normalized message, the top 5 in-app frames (as symbol ids or `path:line`), event count, first and last seen, release and its last commit id, environment, Sentry issue id and permalink, and the issue's Sentry substatus (such as `regressed`; added 2026-12-05 for check-in rules, @.archcore/check-in-calendar/check-in-rules.spec.md).
   - **Spans:** op, transaction or route name, method and status code of server spans, duration, status, trace, span and parent ids, `code.*` attributes, and the operation and table names parsed from a database statement.
2. Never stored: raw messages, frame variables or context lines, request or response data, headers, cookies, breadcrumbs, user context, tags beyond release and environment, full SQL or bound values.
3. The message is normalized before storage: numbers, quoted strings, UUIDs, hex ids, e-mail addresses and URLs become placeholders.
4. The token never reaches the Python service's storage. The web server reads it from the desktop credential helper per call (as for Outline) and passes it in a request header.
5. Calls go only to the configured Sentry base URL after a public-host check, with no redirects, a timeout, and the rate-limit headers respected.
6. The query surfaces are the organization issues endpoint, the organization issue-event endpoint, the release detail, the events table with `dataset=spans`, and the trace endpoint. The deprecated per-project issues endpoint and the `transactions`/`discover` datasets are not used.

## Alternatives Considered

- **Store full events and filter at read time.** Simplest import, but sensitive data would sit in the app's stores and could reach a model through any later feature. Rejected.
- **Sentry webhooks instead of polling.** Sentry recommends webhooks, but they need an internet-reachable endpoint, which a local install does not have. Polling every 10 minutes, with a cursor, is the round-one choice; webhooks can be added for server installs.
- **Use the per-project issues endpoint.** Marked deprecated in Sentry's API docs. Rejected.

## Consequences

- Sentry evidence can be shown to a model with the same exposure as the app's own runtime summaries.
- An imported error cannot be debugged from its payload in this app; the permalink leads to Sentry for that.
- Span-to-method links depend on what the project's SDK records. Sentry's docs do not confirm that the PHP SDKs attach `code.*` attributes to database spans, so links fall back to the parent span or to route level, and coverage is reported.
