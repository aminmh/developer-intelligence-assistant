# Live screens extension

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

## Use it

1. Start the stack with `just up-dev` (the helper must report API version 47 or higher at
   `http://127.0.0.1:47831/health`).
2. Load the extension. Reload it after pulling changes.
   - **Chrome, Edge, Brave, Opera, Arc:** open the extensions page → Developer mode → Load unpacked → this folder.
   - **Firefox 140 or newer:** open `about:debugging#/runtime/this-firefox` → Load Temporary Add-on → pick `manifest.json`
     in this folder. A temporary add-on is removed when Firefox quits, so load it again after a restart. When you press
     "Track this site", Firefox asks for the site and for the helper address (`127.0.0.1`).
3. In Developer Assistant: UI map → Live → Track on this computer → enter the address you open your app at → Register.
4. Open your app, click the extension, press "Track this site", and click around.
5. In Live, press Refresh. Views appear as route templates (`/orders/:id`), newest first.

`http://127.0.0.1:47831/health` shows `live_views` counters (received, forwarded, failed, last error) when a view does
not arrive.

## Back-end requests

A view lists its back-end requests in two ways:

- **By trace ID (exact):** the request carried the view's `traceparent` and the back-end adapter recorded it. This needs a
  same-origin API and an adapter that calls `tagBrowserView` (the Symfony adapter did not before this work).
- **By time (approximate):** otherwise Live lists the back-end requests that arrived while the screen was open, marked
  `≈`. A request from another tab or user at the same moment can be included.

## Not done

- Safari packaging. Firefox works from a temporary load; a signed, installable Firefox add-on is not published. Firefox
  may not report INP (it needs the Event Timing API), in which case that column shows a dash.
- Pairing between the extension and the helper; the helper binds all interfaces and trusts the extension origin pattern.
- Apps of a monorepo beyond the first one in the UI map.
- An exact request join for cross-origin APIs.
- Errors and slow interactions; only page views and vitals are reported.

## Tests

`node --test extension/live-screens/collector.test.js`

`dev/receiver.py` is a stand-in receiver for trying the extension without the helper.
