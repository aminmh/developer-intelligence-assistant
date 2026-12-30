/* Which of a component's requests the page really sent. The UI map lists every request the code can make; one of several is
 * often chosen while the app runs. Runs in the panel; nothing kept here outlives the page. */
(function (root) {
  'use strict';
  const { addressOf, cleanUrl, markOf } = typeof module !== 'undefined' && module.exports ? require('./problems.js') : root.IndexrProblems;
  const MAX_SEEN = 300;                                                    // different addresses
  const MAX_PLACES = 5;                                                    // different call stacks per address
  const MAX_TIMINGS = 1000;
  const LIST_SIZE = 250;                                                   // the browser's own list of requests stops here, unless the page asks for more

  /** Keeps one request the page sent: per method and address the newest, with how often. The query is dropped. */
  function note(seen, { method = null, url, status, at: sentAt, start, ms, earlier = false, frames = null }) {
    const at = Number(sentAt) || 0;
    const address = String(url || '').replace(/[?#].*$/, '');
    if (!/^https?:/.test(address)) return;
    const key = `${method || ''} ${address}`;
    const known = seen.get(key);
    const entry = known || { method, url: address, count: 0, at: 0, from: new Map() };
    entry.count += 1;
    const place = frames?.length ? JSON.stringify(frames) : '';            // '' for a request whose call stack is not known
    if (!entry.from.has(place) && entry.from.size < MAX_PLACES) entry.from.set(place, { frames: place ? frames : null });
    if (at >= entry.at) Object.assign(entry, { status: Number(status) || 0, at, ms: Math.max(0, Math.round(Number(ms) || 0)), earlier, start: Number(start) || 0, mark: markOf(url) });
    seen.delete(key);                                                      // the newest last
    seen.set(key, entry);
    if (seen.size > MAX_SEEN) seen.delete(seen.keys().next().value);
  }

  /** Splits a component's requests into the ones the page sent, the newest first, and the rest. `entry.calls` and `entry.sure`
   * say which requests of the map an address belongs to; an address that fits several is not certain for any. */
  function split(requests, seen) {
    const called = [], rest = [];
    for (const call of requests) {
      const all = call.dynamic ? [] : [...seen.values()].filter((entry) => (entry.calls || []).some((item) => item.method === call.method && item.url === call.url));
      const certain = all.filter((entry) => entry.sure);
      const fits = certain.length ? certain : all;
      if (!fits.length) { rest.push(call); continue; }
      const last = fits.reduce((one, other) => (other.at > one.at ? other : one));
      called.push({ call, last, fits, sure: certain.length > 0, count: fits.reduce((sum, entry) => sum + entry.count, 0), addresses: new Set(fits.map((entry) => entry.url)).size });
    }
    called.sort((one, other) => other.last.at - one.last.at);
    return { called, rest };
  }

  /** The request to look for in the back end's stored ones: the UI map's address behind the part the app added at run time, so
   * no value of this page is in it. Null when it is not certain. */
  function lookupOf({ call, last, sure }, timing) {
    const method = last.method || call.method;
    if (!sure || !/^[A-Z]{2,10}$/.test(method || '') || method === 'ANY') return null;
    const parts = addressOf(call, last.url).split('/');
    const own = String(call.url).split('/');
    const url = parts.map((part) => (own.includes(part) ? part : cleanUrl(`/${part}`, '').slice(1))).join('/');
    return { kind: 'request', status: last.status, at: last.at, ms: last.ms, call: { method, url, sure: true }, ...(timing?.trace ? { trace: timing.trace } : {}) };
  }

  /** What the browser measured of one request: the trace ID the back end gave in `Server-Timing`, and whether it was answered
   * inside the browser. The address stays only as a mark. */
  function noteTiming(timings, entry) {
    if (!/^(fetch|xmlhttprequest)$/.test(entry.initiatorType)) return;
    const named = (entry.serverTiming || []).find((item) => item.name === 'dia' && /^[0-9a-f]{32}$/.test(item.description));
    // Sizes are 0 too when another host does not share them, so only a known body that was not transferred says something.
    // A service worker can pass a request on or answer it from an older answer, and the page cannot tell which.
    if (entry.workerStart > 0) return;
    const inside = entry.transferSize === 0 && entry.decodedBodySize > 0;
    if (!named && !inside) return;
    timings.push({ mark: markOf(entry.name), start: entry.startTime, trace: named && !inside ? named.description : null, inside });
    if (timings.length > MAX_TIMINGS) timings.shift();
  }
  /** The measurement of a request, by its address and when it was started, both on the page's own clock. */
  function timingOf(timings, { mark, start }) {
    const near = timings.filter((item) => item.mark === mark && Math.abs(item.start - start) < 1000);
    return near.sort((one, other) => Math.abs(one.start - start) - Math.abs(other.start - start))[0] || null;
  }

  const api = { note, split, lookupOf, noteTiming, timingOf, LIST_SIZE };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrCalled = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
