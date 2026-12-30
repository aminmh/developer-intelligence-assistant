# Developer Assistant browser extension

Two tools for local development, neither of which changes the project under test:

- **Component inspector:** press a part of the page and see its component's UI map details.
- **Live screens:** sends screen views to the local helper.

## Component inspector

1. In Developer Assistant, create an IDE token (Settings → IDE extension).
2. Open your app from its **development server**, open the extension, paste the token and press **Save**. The Developer
   Assistant address is already filled in: a downloaded copy knows where it came from, and a copy loaded from the
   repository asks the helper on this computer. Check it when you use another one.
3. Choose the project from the list and save again. It shows the indexed projects your token may open. A site that is
   registered in the UI map's Live tab needs no choice.
4. Press **Inspect this page**, or Alt+Shift+C. Press any part of the page; press Esc to stop. Turn off **Selecting** to use
   the page while the panel stays open.

**If you change it** lists the screens a change to the component reaches, through every component that contains it, and the
API operations its requests call. Operations need an API contract attached to the project. Screens that show the component
only through a dialog opened from code are not known; the panel names those components instead.

The **Performance** tab has two parts. The panel stays on the tab you chose, for the next component and after a reload.

**This page now** measures LCP, INP and CLS of the visit that is going on, on any site, also one you do not track. The white dot
on each scale is this visit; the thin line is the usual value of the page, from recorded views. After an edit, press **Reload and
measure**: the page loads again and the inspector returns to the same component, about a second after the page has loaded,
because its own text would otherwise hide the page's LCP. LCP exists for a full page load only. For INP, turn off **Selecting**
and use the page; INP is the slowest press or key since the visit began. Presses on the inspector and its own movements are left
out. Nothing of this visit is stored or sent.

**Other screens it appears on** has the recorded LCP, INP and CLS of those screens, as in the UI map's Live tab. Recorded figures
are for the whole screen, not for the component, and count completed views only. They need the Runtime module, and views that were
recorded: see "Live screens" below.

**Requests** lists what the page really sent since it loaded, the newest first, with status, time and how often. Requests that
the component's code can also make, but the page did not send, are folded below it: a shared service often picks one of several
endpoints while the app runs. For requests from before the inspector opened, the browser knows the address but not the method.

**Sent by** names the component whose code sent the request, read from the call stack at the request. When the stack does not
show it, for example after some RxJS operators, "Probably sent by" names the only component on the page whose code can. A
request from before the inspector opened has no call stack: reload the page with the inspector open.

**Last recorded**, on the folded endpoints, is when Runtime last had a request to that route, from any page or client, and how
many. "Not recorded" does not prove that an endpoint is unused.

**Recorded by OpenTelemetry**, under a request, means that Runtime has it for the linked back end. The controller method, duration
and queries then come from the running back end. 
"Exactly this request" means that the back end gave the page the request's trace ID. The Developer Assistant PHP packages do so
in development environments, in the `Server-Timing` response header. "Matched by time" means that it was found by route, status
and time, so another request to that route at the same moment can be taken for it. Both work when the API is on another host.
When several fit, only their number is given. The first eight are looked up by themselves, the others on a press. This needs
Runtime set up for the back-end project, and that project linked to the front end under API contracts.

Each request also names the back-end code that answers it: the controller method, its file and line. The back end is the
project that provides or owns the API contract this front end uses, or one linked under API contracts. The token must be
allowed to read it. "Possibly" means more than one route fits. The first look at a back end can take a minute.

**Problems** lists requests that failed and errors that were thrown while the inspector is open, with the component, the source
file and the back-end method involved. **Suggest a fix** asks the AI; **Send to my coding agent** hands the problem over. Repeat
the action afterwards: a request that works again leaves the list. An error from opening the page leaves it a few seconds after a
reload without it; an error from a press stays until you clear it. **Reload and watch from the start** also catches errors of
the page's first moment, and the inspector then returns after every reload until you close it. Emails, ids and quoted text are
taken out of messages, and what a request sent is never read.

**What the back end did**, on a failed request, shows how long the back end took, its queries (the slowest and the repeated ones)
and the Sentry issues of the method that answers it. It needs Runtime telemetry or Sentry connected for the back-end project. The
stored request is found by its trace ID, or else by route, status and time. When several fit, the nearest five are listed, and you open the one you mean.

**Check answers**, under Problems, finds bugs that raise no error: a field your code reads that the real answer does not have, or
that has another type than the API contract says. It names the line that reads the field and, if there is one, the field that may be
its new name. It is off until you press it, and stays on for that site. Only field names and types are compared, inside the
extension; no value leaves the page. It works without a contract. The fields your code reads come from the last indexed revision.

**Ask AI** asks Developer Assistant's own model about the component: how it works, why it does something, or how to change
it. The model gets the component's indexed source, not the page's text, and changes nothing. It needs a personal token, a
model set up for the chat, and a project that allows its source to go to that model. **Send to my coding agent** saves your
text, and the answer if there is one, with the selection; then tell your agent "do what I asked in the panel".

**Change it with your coding agent:** the component the panel shows is also your selection. Ask Claude Code, Codex or Cursor
to "make the selected component's button smaller"; it calls `get_selected_component`, edits the source file, and your
development server shows the result. Set the agent up once with `ide/mcp/README.md`, using a token of the same person. A
selection lasts an hour, and only the component and the pressed element's tag and class names are sent, never the page's text.

In an Nx or Angular CLI workspace the panel answers for the application the page belongs to and names the others that
contain the component. The picker at the start of the panel fixes one application instead.

The inspector needs no standing access to the site: opening the extension or using the shortcut grants that tab only. The
token is kept in the extension's storage, is sent only to the address saved with it, and is not readable by pages or
content scripts. Rules: the spec `component-inspector` in `.archcore/frontend-assist/`.

- `inspect/detect.js` runs in the page and reads what the framework's development build keeps about an element.
- `inspect/bundle.js` finds the file of an Angular class in the dev server's scripts, for versions that do not record it.
- `inspect/match.js` finds that in the UI map: by file, then selector, then name with the map's `uses` links.
- `inspect/screens.js` names the page's screen and reads Live's figures for the panel.
- `inspect/visit.js` measures the visit that is going on.
- `inspect/contract.js` compares the shape of an answer with the fields the code reads and the API contract.
- `inspect/watch.js` records requests and errors in the page; `inspect/problems.js` ties them to the UI map and cleans them.
- `inspect/called.js` tells the requests the page sent from the others a component's code can make.
- `inspect/answer.js` reads the AI's stream and splits its Markdown into plain blocks.
- `inspect/panel.js` is the highlight and the panel. `inspect/service.js` holds the token and the map.

**Firefox** (162, tested 2026-12-23 on Vue 3 and Angular 15): picking, requests and controllers, Ask AI, Problems and the hand-off
work as in Chrome. One difference: Firefox forgets one-time access when a page reloads, so the inspector stays open through
reloads only on a site you allowed. Saving the connection asks for it; the panel says so when it is missing. The popup's own
prompts were not tested there.

**Tested with** (2026-12-22, Chromium, small sample apps): React 18.3 and 19.3 on Vite, Next.js 16 on Turbopack and webpack,
Vue 3.4 and 3.5, Svelte 4 and 5, Angular 15, 17 and 22. Vue 3.5.41 and 3.5.42 again on 2026-12-30, also
after a parent component rendered again. The fields `detect.js` reads are not public API, so repeat the check
when a framework has a new major version.

**Limits**

- Production builds of React, Next.js and Svelte carry no component names; the panel says so. Vue and Angular production
  builds are treated the same.
- Angular template overlays (`ng-template` in a CDK overlay) are reported as the component around the one that opened them.
  The panel shows a warning on every overlay.
- Svelte 4 does not record a component that only renders a library component; its parent is shown.
- Vue 2 and elements inside frames are not tested.

## Live screens

Sends screen views of the sites you choose to Developer Assistant's local helper, so the Live tab fills without any
change to the project under test. Design: the RFC `live-screens-without-project-setup`. Behavior: the spec
`live-screens-through-the-local-helper` (both in `.archcore/frontend-assist/`).

- `collector.js` runs in the page: one view per navigation (History API, popstate, hash changes), the path relative to
  `<base href>`, and the timings the browser reports: FCP, LCP, TTFB (full page loads only), CLS (0 until a layout shift)
  and INP (after an interaction, where the browser supports it). It sends a path, not a screen name.
  It also adds the view's `traceparent` header to same-origin `fetch` and XHR requests, so the back end can join its
  requests to the view. Cross-origin requests are left alone: an extra header would trigger a CORS preflight.
- `bridge.js` passes batches from the page to the background worker.
- `background.js` posts them to the helper at `http://127.0.0.1:47831/live-views`, only for the sites you chose. It is
  not bound by the page's mixed-content rules, which block a page-to-helper post in Safari.
- Nothing is injected anywhere until you press "Track this site" in the popup (a permission prompt for that host).

The helper accepts posts only from `chrome-extension://` and `moz-extension://` origins, names each screen with the front end's route
templates from the UI map (the path itself is never stored) and forwards it to the local collector.

### Use it

**Settings → Browser extension** in Developer Assistant offers these files as a ZIP and shows the steps below.

1. Start the stack with `just up-dev` (the helper must report API version 48 or higher at
   `http://127.0.0.1:47831/health`).
2. Load the extension. Reload it after pulling changes.
   - **Chrome, Edge, Brave, Opera, Arc:** open the extensions page → Developer mode → Load unpacked → this folder
     (`extension/live-screens`, not `extension`: Chrome reports "Manifest file is missing or unreadable" for a folder without `manifest.json`).
   - **Firefox 140 or newer:** open `about:debugging#/runtime/this-firefox` → Load Temporary Add-on → pick `manifest.json`
     in this folder. A temporary add-on is removed when Firefox quits, so load it again after a restart. When you press
     "Track this site", Firefox asks for the site and for the helper address (`127.0.0.1`).
3. In Developer Assistant: UI map → Live → Track on this computer → enter the address you open your app at → Register. The
   port counts: `localhost:3000` and `localhost:5173` are two sites.
4. Open your app, click the extension, press "Track this site", and click around.
5. In Live, press Refresh. Views appear as route templates (`/orders/:id`), newest first.

`http://127.0.0.1:47831/health` shows `live_views` counters (received, forwarded, failed, last error) when a view does
not arrive.

### Back-end requests

A view lists its back-end requests in two ways:

- **By trace ID (exact):** the request carried the view's `traceparent` and the back-end adapter recorded it. This needs a
  same-origin API and an adapter that calls `tagBrowserView` (the Symfony adapter did not before this work).
- **By time (approximate):** otherwise Live lists the back-end requests that arrived while the screen was open, marked
  `≈`. A request from another tab or user at the same moment can be included.

### Not done

- Safari packaging. Firefox works from a temporary load; a signed, installable Firefox add-on is not published. Firefox
  may not report INP (it needs the Event Timing API), in which case that column shows a dash.
- Pairing between the extension and the helper; the helper binds all interfaces and trusts the extension origin pattern.
- Apps of a monorepo beyond the first one in the UI map.
- An exact request join for cross-origin APIs.
- Errors and slow interactions; only page views and vitals are reported.

## Tests

`node --test extension/live-screens/collector.test.js extension/live-screens/inspect/*.test.js`

`dev/receiver.py` is a stand-in receiver for trying the extension without the helper.
