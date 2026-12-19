---
title: "Browser Profiling Stays in the Snippet and Cross-Browser"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Context

Browser telemetry already reports screen views, Web Vitals, slow interactions and JavaScript errors through the snippet and the same-origin relay (@.archcore/frontend-assist/browser-telemetry-through-a-same-origin-relay.rfc.md). A back-end request names the screen view that sent it (@.archcore/runtime-telemetry/requests-record-their-browser-screen-view-instead-of-joining-its-trace.adr.md). That already answers "was it the browser or the API".

On 2026-12-19 the user asked for front-end profiling that gives a developer six things: find slowness they cannot reproduce, tell front end from back end, catch regressions after a deploy, fix what matters first, prove a fix worked, and see what third-party scripts cost. Against what is built, the gaps are:

- A slow interaction is a duration only. It does not say whether the time went to a busy main thread, to the event handlers, or to rendering, and pointerdown, pointerup and click of one tap are stored as three spans.
- A developer cannot time their own code (a list render, a store update) and see it per screen.
- There is no way to compare two revisions of the same screens, and screens are ordered by view count, not by how many people had a poor experience.
- Nothing measures third-party resources or scripts.
- The relay sends `browser.vital.fcp_ms` and `browser.vital.ttfb_ms`, but the collector's keep list drops them.

Browser support was checked on 2026-12-19. Firefox has neither the JS Self-Profiling API (Mozilla bug 1687857 is open and unassigned) nor Long Animation Frames (not supported up to Firefox 155). Firefox 144 shipped `PerformanceEventTiming.interactionId`, so Event Timing and INP work in both browsers. User Timing and Resource Timing work in every current browser. The OpenTelemetry Browser SDK and its instrumentations are still experimental 0.x packages.

## Decision

- **Extend the snippet and the relay. Do not adopt the OpenTelemetry Browser SDK.** The relay validates a small fixed JSON shape and keeps the browser's own trace and span IDs, which the request link depends on. The SDK would mean relaying arbitrary OTLP, a larger bundle, and an experimental dependency for no data the snippet cannot collect.
- **Build on APIs that work in Chrome and Firefox.** Event Timing splits a slow interaction into input delay, processing and presentation delay, and names it a pointer or keyboard input. User Timing measures become `browser.measure` spans. Resource Timing counts third-party resources and their summed load time. One interaction is one span.
- **Use Chromium-only APIs only for extra numbers, sent only where measured.** Long Animation Frames splits script time into first-party and third-party, and `navigator.connection` gives the connection type. A browser without them sends nothing for those fields, and the app shows "not measured", never zero.
- **No sampling profiler in the browser for now.** The JS Self-Profiling API is Chromium-only, needs a `Document-Policy: js-profiling` response header, and its stacks carry script URLs and function names that the privacy filter does not accept today. A browser flame graph needs its own RFC.
- **Measures are opt-in by name.** The snippet sends only measures whose names start with a prefix (`app:` by default), so library and framework measures (React, Next.js) are not collected. Names must match `^[A-Za-z0-9_.:-]{1,64}$` in the snippet, the relay and the collector. The guide tells developers not to put user data in a name.
- **Add only numbers and fixed words to the privacy filter.** New attributes are integers, `mobile`/`desktop`, `slow-2g`/`2g`/`3g`/`4g`, `pointer`/`keyboard`, and the measure name. No URL, host name, selector or user agent: a resource or script URL is compared with the page's origin in the browser and discarded. The collector also keeps the FCP and TTFB values it was dropping.
- **Rank and compare when reading, not in the browser.** Screens are ordered by views with a poor Web Vital. Two revisions are compared by per-screen 75th percentiles: a change counts when it is over 10%, above a small absolute minimum, with at least 20 values on each side. This follows the benchmark comparison rule (p95 up more than 10%) and adds the sample floor because field data is noisier. A view's revision is its front-end revision when the snippet names one, else the back-end revision that relayed it.

## Alternatives

- **OpenTelemetry Browser SDK.** Rejected for now, for the reasons above. Revisit if the relay ever accepts OTLP directly.
- **JS Self-Profiling, as Sentry Browser Profiling does.** Deferred. Chromium-only data, an extra response header in every application, and URL-bearing stacks.
- **Send third-party host names.** Rejected for now. Counts and durations answer "how much do third-party scripts cost" without loosening the filter for text. Naming the costly host is a possible follow-up with its own validation.
- **Attribute third-party cost through Long Animation Frames only.** Rejected: that would give Firefox users nothing. Resource Timing gives a cross-browser number and LoAF adds detail where it exists.
- **Lighthouse in Code Quality instead.** Not an alternative: Lighthouse is a lab check of a page load and cannot see real devices, real interactions or the link to back-end requests. It can sit beside this as a pre-merge gate. The repository does not run Lighthouse today.

## Consequences

- Firefox users contribute interaction phases, measures, third-party resource counts and every Web Vital the snippet already reported. Script-time attribution and connection type come from Chromium users only.
- A screen view may now hold up to 26 spans (page, 10 interactions or errors, 15 measures), still within the relay's 30-span batch.
- Interaction spans written before this change have no phases or type; the UI shows their duration only.
- A comparison is only as wide as the runtime window. A release older than the window cannot be compared.
- Without front-end revision identifiers in the snippet configuration, comparisons fall back to back-end revisions, which only mark front-end changes when both ship together.
- The privacy filter grows by 15 attributes and one span name. Each is a number or is checked against a fixed pattern in the relay and again in the collector.
