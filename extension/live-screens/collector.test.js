const test = require('node:test');
const assert = require('node:assert/strict');
const { viewPath, buildSpan, randomHex } = require('./collector.js');
const { webcrypto } = require('node:crypto');

test('the path is relative to <base>, a hash router uses the hash path', () => {
  assert.equal(viewPath('/orders/42', '', null), '/orders/42');
  assert.equal(viewPath('/tenant/orders/42', '', '/tenant/'), '/orders/42');
  assert.equal(viewPath('/tenant/', '', '/tenant/'), '/');
  assert.equal(viewPath('/tenant', '', '/tenant/'), '/');
  assert.equal(viewPath('/other/x', '', '/tenant/'), '/other/x');
  assert.equal(viewPath('/index.html', '#/orders/42?tab=1', null), '/orders/42');
  assert.equal(viewPath('/app', '#section', null), '/app');           // an in-page anchor is not a route
  assert.equal(viewPath('', '', null), '/');
});

test('a span has the shape the relay validates, and carries the path or the name the page gave', () => {
  const view = { trace: randomHex(32, webcrypto), span: randomHex(16, webcrypto), start: 1_700_000_000_000, t0: 100, path: '/orders/42', fcp_ms: 812.4, lcp_ms: -1, cls: 0.12345 };
  const span = buildSpan(view, 1350.6);
  assert.match(span.trace_id, /^[0-9a-f]{32}$/);
  assert.match(span.span_id, /^[0-9a-f]{16}$/);
  assert.deepEqual([span.type, span.path, span.duration_ms, span.fcp_ms, span.cls], ['page', '/orders/42', 1251, 812, 0.123]);
  assert.equal('lcp_ms' in span, false);
  assert.equal(buildSpan({ ...view, inp_ms: 215.4 }, 1350).inp_ms, 215);                               // an invalid vital is left out
  assert.equal('route' in span, false);
  const named = buildSpan({ ...view, route: '/orders/:id' }, 1350);
  assert.equal(named.route, '/orders/:id');
  assert.equal('path' in named, false);
  assert.equal(buildSpan(view, 99999999999).duration_ms, 1800000);       // bounded like the relay does
});

test('a single-page navigation ends the view and posts it; a page that names its route wins', async () => {
  const { install } = require('./collector.js');
  const posted = [];
  const listeners = {};
  const location = { pathname: '/tenant/orders', hash: '', href: 'https://x.test/tenant/orders', origin: 'https://x.test' };
  const history = { pushState(_s, _t, url) { location.pathname = url; }, replaceState() {} };
  const env = {
    document: { querySelector: () => ({ getAttribute: () => '/tenant/' }), addEventListener() {}, visibilityState: 'visible' },
    performance: { now: () => 500, getEntriesByType: () => [{ responseStart: 40 }], timeOrigin: 1_700_000_000_000 },
    location, history, crypto: webcrypto, URL, setTimeout: (fn) => fn(),
    addEventListener: (type, fn) => { listeners[type] = fn; },
    postMessage: (message) => posted.push(message),
  };
  env.top = env.self = env;
  install(env);
  assert.ok(env.indexrBrowser);
  env.history.pushState({}, '', '/tenant/orders/42');
  assert.equal(posted.length, 1);
  const first = posted[0].payload.spans[0];
  assert.equal(posted[0].source, 'indexr-live');
  assert.deepEqual([first.path, first.ttfb_ms], ['/orders', 40]);
  env.indexrBrowser.setRoute('/orders/:id');
  env.indexrBrowser.flush();
  assert.equal(posted[1].payload.spans[0].route, '/orders/:id');
  env.indexrBrowser = env.indexrBrowser;
  const again = { ...env, indexrBrowser: {} };
  install(again);                                                       // already installed by the project: left alone
  assert.deepEqual(again.indexrBrowser, {});
});

test('a same-origin request carries the view\'s traceparent; cross-origin and self-set ones are left alone', async () => {
  const { install } = require('./collector.js');
  const sent = [];
  const location = { pathname: '/orders', hash: '', href: 'https://x.test/orders', origin: 'https://x.test' };
  const env = {
    document: { querySelector: () => null, addEventListener() {}, visibilityState: 'visible' },
    performance: { now: () => 500, getEntriesByType: () => [], timeOrigin: 1_700_000_000_000 },
    location, history: { pushState() {}, replaceState() {} }, crypto: webcrypto, URL, Headers, setTimeout: (fn) => fn(),
    addEventListener() {}, postMessage() {},
    fetch: async (input, init) => { sent.push(new Headers((init && init.headers) || undefined).get('traceparent')); },
  };
  env.top = env.self = env;
  install(env);
  const expected = env.indexrBrowser.traceparent();
  await env.fetch('/api/orders');
  await env.fetch('https://x.test/api/orders', { headers: { Accept: 'json' } });
  await env.fetch('https://other.test/api');
  await env.fetch('/api/own', { headers: { traceparent: '00-' + 'a'.repeat(32) + '-' + 'b'.repeat(16) + '-01' } });
  assert.equal(sent[0], expected);
  assert.equal(sent[1], expected);
  assert.equal(sent[2], null);
  assert.equal(sent[3], '00-' + 'a'.repeat(32) + '-' + 'b'.repeat(16) + '-01');
  assert.match(expected, /^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
});
