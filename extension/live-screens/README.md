# Live screens extension (prototype)

Sends screen views of the sites you choose to Developer Assistant's local helper, so the Live tab fills without any
change to the project under test. See the RFC `live-screens-without-project-setup`.

- `collector.js` runs in the page: one view per navigation (History API, popstate, hash changes), the path relative to
  `<base href>`, load timings and Web Vitals. It sends a path, not a screen name.
- `bridge.js` passes batches from the page to the background worker.
- `background.js` posts them to the helper at `http://127.0.0.1:47831/live-views`, only for the sites you chose. It is
  not bound by the page's mixed-content rules, which block a page-to-helper post in Safari.
- Nothing is injected anywhere until you press "Track this site" in the popup (a permission prompt for that host).

## Try it

1. Chrome → `chrome://extensions` → Developer mode → Load unpacked → this folder.
2. Start the stand-in for the helper (the real helper has no `/live-views` endpoint yet):
   `python3 extension/live-screens/dev/receiver.py --routes routes.json`
   where `routes.json` is a JSON list of route templates, for example `["/", "/orders", "/orders/:id", "/**"]`.
3. Point the extension at it: open `chrome://extensions` → the extension's "service worker" → in the console run
   `chrome.storage.local.set({helper: 'http://127.0.0.1:47899'})`.
4. Open your app, click the extension, press "Track this site", and click around. The receiver prints each view with the
   template its path resolves to.

## Not done

- The helper's `/live-views` endpoint: validate, resolve paths with `route_match.py`, add the project and revision, forward to the collector.
- Safari packaging and Firefox; this is Chrome (Manifest V3) only.
- Back-end request joins (`traceparent`): `window.indexrBrowser.traceparent()` exists, but nothing adds it to requests.
- Errors and slow interactions; only page views and vitals are reported.

## Tests

`node --test extension/live-screens/collector.test.js`
