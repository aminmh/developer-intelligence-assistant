---
title: "Browser Profiling Evidence"
status: draft
tags:
  - "frontend"
  - "runtime-telemetry"
---

## Purpose & Scope

Normative for the profiling evidence the browser snippet adds to a screen view, how the relay and the collector check it, and how the app ranks screens and compares revisions. Decision: @.archcore/browser-profiling/browser-profiling-stays-in-the-snippet-and-cross-browser.adr.md.

Covered: interaction phases, developer measures, third-party attribution, device class and connection type, FCP and TTFB storage, screen ranking, revision comparison, and the Live tab.

Not covered: sampling profiles (flame graphs) of the page, third-party host names, Code Quality scores, and anything the snippet already did before this change (Web Vitals, errors, the request link).

## Surface

- Snippet: `resources/browser.js` in `aminmh/developer-assistant-otel-core`. Relay: `src/BrowserTelemetry.php` in the same package.
- Collector: @api/telemetry-dev/collector-runtime.yaml.
- Reading: @api/Python-Service/app/telemetry/browser.py, routes in @api/Python-Service/app/telemetry/http.py.
- Web: @web/src/server/frontendRoutes.ts, @web/src/utils/uiMap.ts, the Live tab of @web/src/components/UiMapView.vue.

## Normative Behavior

### Snippet

1. WHEN an interaction of 200 ms or more is observed, the snippet MUST send one `interaction` span per `interactionId`, whose duration is that of the interaction's longest event.
2. WHEN the interaction's events have processing times, the interaction span MUST carry `input_delay_ms`, `processing_ms` and `presentation_ms`, each rounded and at least 0, taken across all of its events: from the earliest event start to the first handler, from the first handler to the end of the last one, and from there to the paint. (pointerdown, pointerup and click of one tap end at the same paint, so the longest event alone can be one that ran no handler.)
3. WHEN the event is a pointer, mouse, touch or click event, the span MUST carry `interaction_type` `pointer`; for a key event, `keyboard`; otherwise no type.
4. WHEN a User Timing measure starts with the configured prefix and matches `^[A-Za-z0-9_.:-]{1,64}$`, the snippet MUST send it as a `measure` child span of the current view, with `measure_name`.
5. WHEN the prefix is not configured, the snippet MUST use `app:`; WHEN it is configured as an empty or invalid string, the snippet MUST send no measures.
6. WHEN a view already has 15 measure spans, the snippet MUST drop further measures of that view. Measures MUST NOT count toward the 10-span limit for interactions and errors.
7. WHEN a measure started before the current view, the snippet MUST NOT send it.
8. WHEN the browser reports Resource Timing, the page span MUST carry `third_party_resources` and `third_party_resource_ms` for resources from another origin that started during the view.
9. WHEN the browser reports Long Animation Frames, the page span MUST carry `first_party_script_ms` and `third_party_script_ms` from the frames' script entries; scripts without a source URL count toward neither.
10. IF the browser does not report an entry type, THEN the snippet MUST omit its fields rather than send zero.
11. WHEN a device hint is available, the page span MUST carry `device` `mobile` (touch-first) or `desktop`; WHEN the browser reports an effective connection type of `slow-2g`, `2g`, `3g` or `4g`, the page span MUST carry it as `connection`.
12. The snippet MUST NOT send a URL, host name, query string, selector, element text or user agent string. A resource or script URL MAY be compared with the page origin and MUST then be discarded.
13. WHEN the first screen is renamed after load, the snippet MUST give the new route to measure spans already queued for that view.

### Relay

14. WHEN the relay parses a batch, it MUST accept `measure` spans only with a parent span ID and a `measure_name` matching the measure pattern, and drop the whole span otherwise.
15. WHEN a page or interaction span carries profiling fields, the relay MUST keep a field only when it is an integer in range or one of the fixed words for that span type, and drop it otherwise.
16. WHEN the relay exports a span, it MUST map fields to the attributes listed in the attribute schema (`browser.device.class`, `browser.connection.type`, `browser.resources.third_party_count`, `browser.resources.third_party_ms`, `browser.script.first_party_ms`, `browser.script.third_party_ms`, `browser.interaction.type`, `browser.interaction.input_delay_ms`, `browser.interaction.processing_ms`, `browser.interaction.presentation_ms`, `browser.measure.name`).
17. WHEN a span name is not one of `browser.page`, `browser.interaction`, `browser.error`, `browser.measure`, the relay MUST NOT produce it.

### Collector

18. WHEN a span passes the privacy filter, the collector MUST keep the attributes of clause 16 and `browser.vital.fcp_ms` and `browser.vital.ttfb_ms`.
19. IF `browser.device.class`, `browser.connection.type`, `browser.interaction.type` or `browser.measure.name` does not match its fixed pattern, THEN the collector MUST delete that attribute.
20. WHEN a span is named `browser.measure`, the collector MUST keep its name.

### Reading

21. WHEN screen views are listed, each view MUST report its device class, whether it was poor, and its compared revision.
22. A view MUST count as poor when its LCP is over 4000 ms, its INP over 500 ms, or its CLS over 0.25.
23. WHEN screens are summarized, each screen MUST report its poor views, poor share and views per device class, and screens MUST be ordered by poor views, then by their latest view (newest first), then route.
24. WHEN screen views are listed, the response MUST list the compared revisions seen in the window, newest first, with their view counts and whether they are front-end revisions.
25. A view's compared revision MUST be its `browser.frontend.revision_id` when present, else the back-end revision that relayed it.
26. WHEN one screen view is read, the response MUST include its FCP, TTFB, device class, connection type, attribution numbers, slow interactions with type and phases, and measures.
27. IF an attribution value was not measured, THEN the response MUST return it as null.

### Comparison

28. WHEN a comparison is requested, the API MUST require two different revision IDs matching `^rev_[0-9a-f]{32}$` and the caller's project access.
29. WHEN two revisions are compared, the service MUST compute per screen the 75th percentile of LCP, INP and CLS for each revision, and per screen and measure name the 75th percentile of the measure's duration.
30. IF either side has fewer than 20 values for a metric, THEN its verdict MUST be `too_few`.
31. WHEN both sides have enough values, the verdict MUST be `regressed` or `improved` only if the change is over 10% of the earlier value and at least 50 ms for LCP, 20 ms for INP and measures, or 0.01 for CLS; otherwise `unchanged`.
32. WHEN a comparison is returned, screens and measures with regressions MUST come first, and the response MUST count regressions and improvements.
33. The comparison MUST read only the selected project's eligible spans inside the runtime window.

### Live tab

34. WHEN the Live tab lists screens, each row MUST show INP p75 and, when the screen has poor views, its poor share.
35. WHEN a screen view is opened, the panel MUST show where the time went: device and connection, server response and first paint, each slow interaction with its phases, each measure, and third-party resource and script time.
36. IF script time per origin is null, THEN the panel MUST say it is reported by Chromium browsers only.
37. WHEN the project has views from at least two revisions, the Live tab MUST offer a before/after comparison, defaulting to the previous revision against the latest.

## Constraints & Invariants

- Every new attribute is an integer or is checked against a fixed pattern twice: in the relay and in the collector.
- A screen view holds at most 26 spans: the page, 10 interactions or errors, and 15 measures.
- Interaction spans recorded before this change keep working; their type and phases read as null.

## Failure Behavior

- F1. IF ClickHouse cannot be read, THEN screen views, one view and the comparison MUST return `available: false` with a reason and empty lists.
- F2. IF the snippet's observers throw or an entry type is unsupported, THEN the page MUST keep working and the affected fields MUST be omitted.
- F3. IF a batch holds an invalid profiling field, THEN the relay MUST drop that field or span and still relay the rest.
- F4. IF a screen view has been open for 30 minutes, THEN the snippet MUST end and send it without waiting for the tab to be hidden. (The relay drops spans that started over an hour ago, and a page span starts at page load.)
- F5. WHEN an interaction, measure or error follows a view ended by F4, the snippet MUST record it in a new view of the same screen, without page-load vitals.
