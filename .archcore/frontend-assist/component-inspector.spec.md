---
title: "Component Inspector: From a Page Element to Its UI Map Entry"
status: draft
tags:
  - "frontend"
surface: behavior
---

## Purpose & Scope

Normative for the browser extension's component inspector: a developer presses an element of their running app and sees the UI map details of the component that wrote it. Code: @extension/live-screens/inspect/. It reads the UI map (@api/Python-Service/app/projects/ui_source/ui_map.py), which stays. It replaces the Components tab of the UI map page (@web/src/components/UiMapView.vue), removed on 2026-12-23: a component is now reached there from a route, a request or another component.

Not covered: production and staging builds, Vue 2, elements inside frames, and the UI map page itself.

## Surface

- Starts from the popup or the `inspect` command (Alt+Shift+C); uses `activeTab`, so no site permission is kept.
- Extension to web server: `GET /api/ide/projects/:projectId/ui-map` with a personal or teammate IDE token (@.archcore/frontend-assist/ide-tokens-are-personal-read-only-bearer-tokens.adr.md).
- Extension to web server: `GET /api/ide/projects/:projectId/components/impact?component=<id>`, for API operations only (@.archcore/frontend-assist/agent-project-reads.spec.md).
- Extension to web server: `GET /api/ide/projects/:projectId/request-handlers`, once per project and revision.
- Extension to web server: `PUT /api/ide/projects/:projectId/selection`, for each component shown.
- Extension to web server: `POST /api/ide/projects/:projectId/ask`, streamed over a port that the panel closes to stop it.
- Extension to web server: `GET /api/ide/projects`, the indexed projects the token's owner can read.
- Extension to web server: `GET /api/ide/projects/:projectId/screens`, the Live tab's figures per screen (views, last view, poor share, 75th percentile of LCP, INP and CLS), without single views or back-end projects. The extension keeps an answer for 30 s.
- The download adds `connection.json` with the app's address (@web/src/server/browserExtensionRoutes.ts).
- Extension to helper: `POST /live-views/lookup`, which also names the app's address (@.archcore/frontend-assist/live-screens-through-the-local-helper.spec.md).

## Normative Behavior

1. WHEN selecting is on and the page is pressed, the inspector MUST pick that element and MUST stop the press from reaching the page's own handlers on elements.
2. WHEN selecting is off, the inspector MUST leave the page's events alone.
3. WHEN an element is picked, the inspector MUST show the component whose source contains it, not the one it is mounted in: slot, children and projected content belong to the component that wrote them.
4. WHEN the build gives a source file, the matcher MUST use it before a selector, and a selector before a name.
5. WHEN an Angular build does not record a class's file, the panel MUST look for it in the scripts the page has loaded from its own origin, and MUST leave the file out when more than one fits. Rationale: two apps of a monorepo can share a class name and selector, but a page loads only one of them.
6. WHEN only a name is known and several components have it, the matcher MUST choose the one the surrounding component `uses`, and otherwise MUST offer all of them.
7. WHEN a component is matched by name alone, the panel MUST say so.
8. WHEN an element is drawn by a library's component, the panel MUST show the nearest project component and name the library's.
9. WHEN a project file is not in the UI map, the panel MUST show its name and file as not indexed, and MUST NOT show its parent in its place.
10. WHEN a component is shown, the panel MUST list the components around it and the details of the UI map page: routes, uses, used by, stores and requests.
11. WHEN the page is a production build, the panel MUST say so and MUST NOT guess.
12. WHEN no project is set for the page's origin, the extension MUST use the project its address is registered for in the Live tab.
13. WHEN a component is shown, the panel MUST list the screens a change to it reaches, through every component that contains it and the routes a layout wraps, without a depth limit.
14. WHEN a containing component is rendered by neither a route nor a template, the panel MUST name it and say its screens are not known. Rationale: a dialog opened from code would otherwise make the list look complete.
15. WHEN nothing in the project uses a component, the panel MUST say so, with the map's note on dynamic loading when there is one.
16. WHEN the project is a workspace of several applications and the developer chose none, the inspector MUST answer from the map of the application the page's components belong to, and MUST name the others that contain the component. @.archcore/frontend-assist/workspace-applications.spec.md
17. WHEN a component makes requests, the panel MUST list the API operations they match, from `GET /api/ide/projects/:projectId/components/impact`, after the rest of the details are shown.
18. WHEN a shown component makes requests, the panel MUST name the back-end code that answers each one, say when it is only possible, and say when no route does. @.archcore/frontend-assist/request-handlers.spec.md
19. WHEN a component is shown, the extension MUST save it as its owner's selection for their coding agent, and the panel MUST say whether that worked. @.archcore/frontend-assist/agent-project-reads.spec.md
20. WHEN the pressed element is in the shown component's own source, the selection MUST carry its tag and class names. It MUST NOT carry the page's text, attributes or address. Rationale: page content can hold customer data, or text written to steer an agent.
21. WHEN a component is shown, the panel MUST offer to ask DIA's AI about it and to give a typed request to the developer's coding agent. @.archcore/frontend-assist/ask-about-a-component.spec.md
22. WHILE the inspector is open, the panel MUST list the page's failed requests and errors. @.archcore/frontend-assist/page-problems.spec.md
23. WHILE no token is saved, the popup MUST offer the address in `connection.json`, else the one the helper gives, else `http://localhost:3000`.
24. WHEN a token is saved, the popup MUST offer the indexed projects that token can read as a list.
25. IF the saved project is not in that list, THEN the popup MUST keep it selected and say it was not found.
26. WHEN a component is shown, the panel MUST offer two tabs, Details and Performance. Performance MUST list the screens of clause 13 other than the page's own, each with its number of views, LCP, INP and CLS, those with views first. A figure that is not good MUST also carry its grade in words, not by color alone. Thresholds: those of the Live tab (@web/src/utils/uiMap.ts).
27. WHEN the page's address matches a route of the UI map, Performance MUST show the recorded figures of that screen beside those of the current visit (clause 31), and say so when it has no views. The match MUST follow the rules by which the helper names views (@api/Python-Service/app/projects/frontend/route_match.py).
28. WHEN figures are shown, the panel MUST name their time window and say that they are for the whole screen, that only completed views count, and that views from before the latest change can be included. Rationale: they are no measurement of the component or of the last edit.
29. WHEN the service left older views out, the panel MUST say how many views are counted.
30. WHEN a figure was not measured, the panel MUST show a dash, not 0. The panel MUST NOT show an error count. Rationale: the extension does not record errors, so 0 would mean "not measured".
31. WHEN Performance is shown, the panel MUST show LCP, INP and CLS of the visit that is going on, measured in the page (@extension/live-screens/inspect/visit.js), with the thresholds of clause 26. It MUST NOT store or send them.
32. WHEN the path changes without a page load, the panel MUST start a new visit without LCP. WHEN the inspector was opened after such a change, the visit MUST count from its opening and the panel MUST say so.
33. The figures of the visit MUST leave out the inspector's own text, layout shifts and presses, and presses that pick a component.
34. WHEN the developer reloads the page from the panel, the panel MUST return to the same component and tab. It MUST stay hidden until the page has loaded and shown nothing larger for 1 s, a press or key, or 5 s. Rationale: the browser reports only paints larger than all before, so the panel's text would hide the page's LCP.
35. WHEN a component's requests are shown, the panel MUST list the ones the page sent since it loaded, the newest first, with status, duration, time and count, apart from the ones that are only in the code. Rationale: a shared service often picks one of several endpoints at run time, and the UI map lists them all.
36. The panel MUST take what the page sent from the browser: the page script's reports (@extension/live-screens/inspect/watch.js) and, for requests from before the inspector opened, the browser's own list, and MUST say which are earlier. WHEN that list was full, the panel MUST say that some can be missing.
37. WHEN an address fits several requests of the UI map, the panel MUST mark it as possible only. A request whose address is built at run time MUST be named as one that cannot be recognized.
38. WHEN a sent request is certain, the panel MUST look for it in the linked back end's stored requests: the first eight by themselves, the others on a press. WHEN it is found, the panel MUST show the handler the back end recorded in place of the possible ones. @.archcore/frontend-assist/back-end-evidence-for-page-problems.spec.md
39. The panel MUST NOT say that a request which was not sent is unused. Rationale: apps reuse answers they already have.
40. The panel MUST name the component that sent a request when the call stack at the request leads to it. A template in the stack MUST NOT count as the sender. Rationale: a parent's template is in the stack of what its children do when they start.
41. WHEN the call stack does not name a component, the panel MUST say "probably" and name the one component on the page whose code has the request, or, when there are several or none, say that it is not known. A request from before the inspector opened has no call stack, and the panel MUST say that a reload shows it. Call stacks MUST NOT leave the extension.
42. WHEN the requests that were not sent are unfolded, the panel MUST show when each one's route was last recorded and how often, and MUST say that a route without a record can still be in use. @.archcore/frontend-assist/request-handlers.spec.md, clauses 9 and 10.

## Constraints & Invariants

- Addresses the page sent MUST stay in the extension. What is looked up is the UI map's address, with ids in the part the app adds in front replaced.
- The offered address MUST NOT come from an open page. Rationale: a page could name itself and receive the token.
- The token MUST stay in the extension's trusted contexts and MUST be sent only to the address it was saved with.
- The page's origin MUST come from the browser's sender data, not from a message.
- Hints come through the page: at most 60 are read, their strings are bounded, and the panel writes them as text, never HTML.
- The framework fields read are not public API. A new major version of a framework needs a check against a real build.

## Failure Behavior

1. IF Developer Assistant is unreachable, refuses the token or denies the project, THEN the panel MUST say which and show no component.
2. IF the API operations cannot be read, THEN the panel MUST say why and MUST keep the other details.
3. IF the Runtime module is off, the screen metrics cannot be read, or no views exist, THEN the panel MUST say which of the three it is and MUST keep the other details.
4. IF the element is in an Angular overlay, THEN the panel MUST warn that a template overlay is reported as the component around the one that opened it.

## Conformance

Clauses 3 to 10 and 13 to 16: @extension/live-screens/inspect/match.test.js, @extension/live-screens/inspect/detect.test.js and @extension/live-screens/inspect/bundle.test.js. Clauses 1, 2, 11, 12, 17 to 20, the token invariants and failures 1 and 2 were checked on 2026-12-22 and 2026-12-23 with the extension in Chromium against sample apps; that run is not in the repository. Clauses 23 to 25 were checked the same way on 2026-12-30, in Chrome 159 against a stand-in server; the route and the download: @web/tests/ideProjectRoutes.test.ts and @web/tests/browserExtension.test.ts. Clauses 26 to 30: @extension/live-screens/inspect/screens.test.js; the route: @web/tests/ideScreenRoutes.test.ts. Clauses 31 to 34: @extension/live-screens/inspect/visit.test.js. Clauses 35, 37 and the invariant on addresses: @extension/live-screens/inspect/called.test.js; clause 40: @extension/live-screens/inspect/problems.test.js; clauses 35 to 42 were also checked on 2026-12-30 in Chrome 159 with a Vue sample page, an API on another origin and stand-in telemetry. Clauses 26 to 34 and failure 3 were also checked on 2026-12-30 in Chrome 159 with a Vue sample page and stand-in data.
