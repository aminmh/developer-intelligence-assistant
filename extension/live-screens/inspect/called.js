/* Which of a component's requests the page really sent. The UI map lists every request the code can make; one of several is
 * often chosen while the app runs. Runs in the panel; nothing kept here outlives the page. */
(function (root) {
  'use strict';
  const { addressOf, cleanUrl } = typeof module !== 'undefined' && module.exports ? require('./problems.js') : root.IndexrProblems;
  const MAX_SEEN = 300;                                                    // different addresses
  const LIST_SIZE = 250;                                                   // the browser's own list of requests stops here, unless the page asks for more

  /** Keeps one request the page sent: per method and address the newest, with how often. The query is dropped. */
  function note(seen, { method = null, url, status, at: sentAt, ms, earlier = false }) {
    const at = Number(sentAt) || 0;
    const address = String(url || '').replace(/[?#].*$/, '');
    if (!/^https?:/.test(address)) return;
    const key = `${method || ''} ${address}`;
    const known = seen.get(key);
    const entry = known || { method, url: address, count: 0, at: 0 };
    entry.count += 1;
    if (at >= entry.at) Object.assign(entry, { status: Number(status) || 0, at, ms: Math.max(0, Math.round(Number(ms) || 0)), earlier });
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
      called.push({ call, last, sure: certain.length > 0, count: fits.reduce((sum, entry) => sum + entry.count, 0), addresses: new Set(fits.map((entry) => entry.url)).size });
    }
    called.sort((one, other) => other.last.at - one.last.at);
    return { called, rest };
  }

  /** The request to look for in the back end's stored ones: the UI map's address behind the part the app added at run time, so
   * no value of this page is in it. Null when it is not certain. */
  function lookupOf({ call, last, sure }) {
    const method = last.method || call.method;
    if (!sure || !/^[A-Z]{2,10}$/.test(method || '') || method === 'ANY') return null;
    const parts = addressOf(call, last.url).split('/');
    const own = String(call.url).split('/');
    const url = parts.map((part) => (own.includes(part) ? part : cleanUrl(`/${part}`, '').slice(1))).join('/');
    return { kind: 'request', status: last.status, at: last.at, ms: last.ms, call: { method, url, sure: true } };
  }

  const api = { note, split, lookupOf, LIST_SIZE };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.IndexrCalled = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
