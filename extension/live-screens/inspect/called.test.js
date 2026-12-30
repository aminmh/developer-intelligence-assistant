'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { note, split, lookupOf, noteTiming, timingOf } = require('./called.js');
const { callsNamed, markOf } = require('./problems.js');

// One shared service that picks an endpoint from the page's address while the app runs.
const API = 'https://api.shop.localhost';
const call = (method, url) => ({ method, url, file: 'src/profile.service.ts', line: 1 });
const MAP = { components: [], http_calls: [call('GET', '{serverUrl}/api/client/my-profile/'), call('GET', '{serverUrl}/api/landlord/admins/my-profile'), call('GET', '{serverUrl}/api/tenant/profile/'),
  call('GET', '{serverUrl}/api/orders/{id}'), call('PUT', '{serverUrl}/api/orders/{id}'), call('GET', '{a}/x/list'), call('GET', '{b}/x/list')] };
const requests = [...MAP.http_calls.map(({ method, url }) => ({ method, url, dynamic: false })), { method: 'GET', url: 'this.url', dynamic: true }];
const seenOf = (...sent) => {
  const seen = new Map();
  for (const [method, url, more] of sent) note(seen, { method, url: url.startsWith('/') ? API + url : url, status: 200, at: 100, ms: 5, ...more });
  for (const entry of seen.values()) Object.assign(entry, callsNamed(MAP, entry.method, entry.url));
  return seen;
};
const urls = (rows) => rows.map((row) => row.call.url);

test('only the endpoint the page called counts as called', () => {
  const { called, rest } = split(requests, seenOf(['GET', '/api/tenant/profile/?with=Anna']));
  assert.deepEqual(urls(called), ['{serverUrl}/api/tenant/profile/']);
  assert.equal(called[0].sure, true);
  assert.equal(rest.length, requests.length - 1);
  assert.ok(rest.some((item) => item.dynamic));
  assert.deepEqual(split(requests, new Map()).called, []);
});

test('repeated requests are one line with the newest answer', () => {
  const seen = seenOf(['GET', '/api/orders/7', { at: 10 }], ['GET', '/api/orders/8', { at: 30, status: 404 }], ['GET', '/api/orders/7', { at: 20 }], ['GET', '/api/tenant/profile/', { at: 25 }]);
  const { called } = split(requests, seen);
  assert.deepEqual(called.map((row) => [row.call.method, row.last.at, row.last.status, row.count, row.addresses]), [['GET', 30, 404, 3, 2], ['GET', 25, 200, 1, 1]]);
  assert.ok(![...seen.keys()].some((key) => key.includes('?')));
});

test('an address that fits several requests is only possible', () => {
  const same = split(requests, seenOf(['GET', '/x/list'])).called;
  assert.deepEqual([urls(same), same.map((row) => row.sure)], [['{a}/x/list', '{b}/x/list'], [false, false]]);
  // The browser's own list does not know the method, so GET and PUT both fit.
  const earlier = split(requests, seenOf([null, '/api/orders/7', { earlier: true }])).called;
  assert.deepEqual(earlier.map((row) => [row.call.method, row.sure]), [['GET', false], ['PUT', false]]);
  assert.equal(lookupOf(earlier[0]), null);
  const [known] = split(requests, seenOf([null, '/api/tenant/profile', { earlier: true, status: undefined }])).called;
  assert.deepEqual(lookupOf(known), { kind: 'request', status: 0, at: 100, ms: 5, call: { method: 'GET', url: '/api/tenant/profile', sure: true } });
});

test('what is looked up has no value of the page', () => {
  const [row] = split(requests, seenOf(['GET', `${API}/8812345/api/orders/7?name=Anna`])).called;
  assert.equal(lookupOf(row).call.url, '/{id}/api/orders/{id}');
  assert.doesNotMatch(JSON.stringify(lookupOf(row)), /8812345|Anna|localhost/);
});

test('other addresses and too many of them are left out', () => {
  const seen = new Map();
  note(seen, { method: 'GET', url: 'blob:http://h/1', status: 200, at: 1, ms: 1 });
  assert.equal(seen.size, 0);
  for (let index = 0; index < 400; index += 1) note(seen, { method: 'GET', url: `http://h/${index}`, status: 200, at: index, ms: 1 });
  assert.equal(seen.size, 300);
  assert.ok(seen.has('GET http://h/399') && !seen.has('GET http://h/0'));
});

test('each different call stack of an address is kept, and few of them', () => {
  const seen = new Map();
  const send = (frames) => note(seen, { method: 'GET', url: 'http://h/a', status: 200, at: 1, ms: 1, frames });
  send([{ url: 'http://h/x.js', line: 1 }]); send([{ url: 'http://h/x.js', line: 1 }]); send(null);
  assert.deepEqual([...seen.get('GET http://h/a').from.values()], [{ frames: [{ url: 'http://h/x.js', line: 1 }] }, { frames: null }]);
  for (let line = 2; line < 30; line += 1) send([{ url: 'http://h/x.js', line }]);
  assert.equal(seen.get('GET http://h/a').from.size, 5);
});

test('a request gets its own trace ID, and none when the browser answered it', () => {
  const timings = [], url = `${API}/api/tenant/profile/?with=Anna`;
  const measured = (startTime, trace, more) => noteTiming(timings, { name: url, initiatorType: 'fetch', startTime, transferSize: 300, decodedBodySize: 10, serverTiming: trace ? [{ name: 'dia', description: trace }] : [], ...more });
  measured(1000, 'a'.repeat(32)); measured(1400, 'b'.repeat(32));
  measured(5000, null);                                                    // a back end that gives none
  measured(6000, 'x', {}); measured(7000, 'c'.repeat(32), { transferSize: 0 }); measured(8000, 'd'.repeat(32), { initiatorType: 'img' });
  measured(9000, 'e'.repeat(32), { workerStart: 9001, transferSize: 0 });   // a service worker: not known
  const of = (start, address = url) => timingOf(timings, { mark: markOf(address), start });
  assert.deepEqual([of(999)?.trace[0], of(1399)?.trace[0], of(5000), of(6000), of(8000 + 1), of(9000)], ['a', 'b', null, null, null, null]);
  assert.deepEqual([of(7000).trace, of(7000).inside], [null, true]);
  assert.equal(of(1000, `${API}/api/tenant/profile/?with=Ben`), null);     // another address with the same path
  assert.ok(!/Anna/.test(JSON.stringify(timings)));
  const [row] = split(requests, seenOf(['GET', '/api/tenant/profile/'])).called;
  assert.equal(lookupOf(row, of(1000)).trace, 'a'.repeat(32));
  assert.ok(!('trace' in lookupOf(row, null)));
});
