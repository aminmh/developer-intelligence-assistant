---
title: "Live Screens Without Project Setup: The Local Helper as Relay and Route Names from the UI Map"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Summary

Proposal: for local development, the Live tab receives screen views without any change to the project under test. The snippet reaches the desktop helper on the developer's own machine instead of the project's back end; a browser extension puts the snippet in the page; and screen names come from matching the page path against the route templates Developer Assistant already indexed for the front end. Nothing depends on the back end's language, gateway, dev-server proxy or front-end framework. The same-origin relay of @.archcore/frontend-assist/browser-telemetry-through-a-same-origin-relay.rfc.md stays the path for deployed environments.

## Motivation

The first implementation of Live setup (@.archcore/frontend-assist/live-screens-setup-patch.spec.md, @.archcore/frontend-assist/live-screens-setup-adapts-to-the-environment.spec.md) generates per-project changes. Its coverage grows one environment at a time, and each environment is a separate piece of code:

- Gateways: Traefik rules are edited; nginx, Caddy, Apache and Kubernetes ingress are manual steps or planned work (@.archcore/frontend-assist/live-setup-covers-more-projects.plan.md).
- Front ends: eight frameworks have their own edit code, each with a framework-specific `setRoute` hook in @api/Python-Service/app/projects/frontend/live_setup.py.
- Back ends: only PHP has a relay; Node, Python, Java, .NET and Go have none.
- The skiplanner case needed five independent fixes (gateway route, dev-proxy target, session cookie, revision id, sample rate) before one view arrived.

The stated goal for this section is that a developer uses it easily and it does not depend on the project's infrastructure, framework or language. A setup that edits the project cannot meet that goal, because every project differs.

## Detailed Design

**Decision 1 — where views go.** The snippet posts to the desktop helper (`http://127.0.0.1:47831`, started by `just up`), and the helper forwards the validated batch to the local collector, which already listens on `127.0.0.1:24318` (@api/docker-compose.yml). The back end, the gateway and the dev proxy are not involved. The helper adds the Developer Assistant project and revision of the front end, so the collector's privacy filter accepts the span. The helper checks every field with the rules of `BrowserTelemetry` in the otel-core package (route template, bounded durations, span count, body size), allows only the origins the developer lists, and answers 204 to every post.

**Decision 2 — how the snippet reaches the page.** A browser extension injects the snippet on the hosts the developer lists in the Live tab, so the project needs no edit. The one-line script tag stays as the fallback for developers who do not install the extension. A reverse proxy that injects the snippet is rejected for the default path: it changes the page origin, which breaks absolute API URLs, CORS allow-lists and login redirects.

**Decision 3 — how screens are named.** The snippet reports the page path and watches the History API, which every client router uses. The helper resolves the path against the front end's route templates from the UI map (`ui_map.routes[].path`, @api/Python-Service/app/projects/ui_source/ui_map.py) and stores the template, never the path. A path that matches no template is stored as `(unmatched)` without its text. No per-framework router hook is needed.

**What degrades.** Joining a view to its back-end requests needs the back end to continue the `traceparent` the snippet sends (`indexer.browser.trace_id` on server spans). Without back-end telemetry, Live still shows views, vitals, errors and slow interactions; the request columns are empty. Views carry no back-end project, only the front end.

**Where it does not apply.** Deployed environments: the helper is reachable only from the developer's machine. They keep the same-origin relay, and the setup generator of the existing specs.

**Open questions for a spike, with the evidence that decides each.**

- Does a page served over HTTPS (for example `https://shop.example.localhost`) reach `http://127.0.0.1` in Chrome, Firefox and Safari, and what does Chrome's local-network preflight require. [assumption: Chrome and Firefox allow it; Safari may block it.]
- Does matching a path against `ui_map.routes[].path` name the screens of a real front end. Measure the share of visited paths that match a template for skiplanner-web and for one React and one Vue project.
- Does a Manifest V3 content script inject the snippet early enough to catch the first view, and can it post to the helper without a CORS preflight through its service worker.

## Spike Results

**Route matching (answered).** @api/Python-Service/app/projects/frontend/route_match.py names a path by the UI map's templates, most specific first, with a catch-all only as a last resort. On skiplanner-web (Angular, 121 routes, 97 distinct templates, one `/**`) every one of the 96 non-catch-all templates round-trips: a path filled from a template resolves back to it. Query strings, hash and trailing slashes are ignored, and an unknown path resolves to `/**`. Two findings: routes are stored absolute, so no parent prefixes are needed; and the app serves under `<base href="/tenant/">`, so the snippet reports the path relative to the document's base, or templates never match. [assumption: React, Vue and Next templates behave the same; only the formats are covered by unit tests, in @api/Python-Service/app/tests/test_route_match.py.]

**Snippet to helper over localhost (partly answered).** The desktop app's built-in browser blocks any page from reaching `127.0.0.1` (`ERR_BLOCKED_BY_CLIENT`), so the test ran in the developer's own browsers against a spike server that answers CORS preflights.

- Chrome 158: a JSON POST from a page at `http://localhost:3000` reached the server after one preflight (`OPTIONS`) and returned 204. That is an `http` page, not an `https` one, so it does not yet show that an `https` page such as a tenant host may call `http://127.0.0.1`; no private-network preflight header was sent because the page itself was local.
- Safari: the same call was blocked. The page origin was not recorded; [assumption: an `https` page, blocked as mixed content].
- Firefox: not tested.

A Safari block means a plain page-to-helper post cannot be the only path. A browser extension posts from its background context, which is not bound by the page's mixed-content rule [assumption, to verify], and that is one more reason the extension is the default delivery. Without an extension, Safari developers would need an `https` helper endpoint with a local certificate, or the existing same-origin relay.

## Implementation Outcome

Built as PRs #116 (route matcher and extension), #117 (helper endpoint) and #118 (Live tab). The behavior is specified in @.archcore/frontend-assist/live-screens-through-the-local-helper.spec.md. Findings from the first real run on skiplanner:

- **The extension posts from its background context.** Safari remains unsupported; Chrome works from `http` and `https` pages because the page never calls the helper.
- **The collector's published port is not reachable on the runtime profile.** Its network is `internal: true`, so the helper falls back to posting from inside the collector's container. Without that, every view was dropped while the helper still answered 204.
- **The collector's privacy filter drops spans without `indexer.code_dirty=false`.** The helper sets it on every batch.
- **Requests join to views by `traceparent` only when the API is same-origin.** skiplanner's front end calls its API on another origin whose CORS list does not allow `traceparent`, and an added header would block the call. The Symfony adapter also never called `tagBrowserView`. The reader therefore falls back to matching requests by the time the screen was open, marked as approximate.
- **INP, FCP and TTFB are partial by nature.** FCP, LCP and TTFB exist only on a full page load; INP exists only after an interaction and not in every browser. A missing value is shown as a dash, never as zero.

Still open: pairing between the extension and the helper (the helper binds `0.0.0.0` and trusts the extension origin pattern), Firefox, Safari, apps of a monorepo beyond the first in the UI map, and an exact request join for cross-origin APIs.

## Drawbacks

- Local development only; no coverage of staging or production.
- A browser extension is an install per browser, and Safari needs a separate packaging path. [assumption]
- The helper becomes a receiver of untrusted posts from any page the developer lists, so it needs size limits, origin checks and rate limits.
- Back-end request joins are optional and depend on the back end sending telemetry.
- The existing generator and the PHP relay remain for deployed setups, so two paths exist.

## Alternatives

- **Standalone relay container, routed from the gateway.** Removes the language problem but not the routing problem, and needs a cookie-rule decision. Kept as the option for shared staging servers.
- **More generator coverage (gateways, frameworks, relay per language).** Meets the goal only after covering every environment; the skiplanner case showed how many independent fixes one environment can need.
- **Direct post to a hosted collector with a project key.** Rejected by the earlier RFC: a key in the page protects nothing, and open ingestion lets anyone write spans.
- **Dev-server reverse proxy in the helper that injects the snippet.** No extension needed, but it changes the page origin and breaks tenant-host and CORS-restricted setups such as skiplanner.
