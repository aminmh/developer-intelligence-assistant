const assert = require('node:assert/strict');
const test = require('node:test');
const { viewPath, screenAt, vitals, summary } = require('./screens.js');
const collector = require('../collector.js');

const map = (...paths) => ({ routes: paths.map((path) => ({ path })) });

test('the page has the path that the collector would send', () => {
  for (const [path, hash, base] of [['/orders/7', '', null], ['/shop/orders', '', '/shop/'], ['/shop', '', '/shop/'], ['/', '#/orders?tab=1', null], ['/app', '#!/orders', '/app/'], ['/orders', '#lines', '/'], ['', '', null]]) {
    assert.equal(viewPath(path, hash, base), collector.viewPath(path, hash, base), `${path}${hash} ${base}`);
  }
  assert.equal(viewPath('/shop/orders', '', '/shop/'), '/orders');
  assert.equal(viewPath(undefined, undefined, undefined), '/');
});

// The cases of api/Python-Service/app/tests/test_route_match.py: the helper names the stored views by the same rules.
test('an address is named by its most specific route, as the helper does', () => {
  const app = map('/', '/orders', '/orders/new', '/orders/:id', '/orders/:id/lines/:line', '/**');
  for (const [path, route] of [['/', '/'], ['/orders', '/orders'], ['/orders/new', '/orders/new'], ['/orders/42', '/orders/:id'], ['/orders/42/lines/7', '/orders/:id/lines/:line'],
    ['/orders/42/unknown', '/**'], ['/orders/42?tab=lines#top', '/orders/:id'], ['/orders/', '/orders']]) assert.equal(screenAt(app, path), route, path);
  const files = map('/', '/blog/[slug]', '/docs/[...parts]', '/shop/[[...rest]]', '/blog/archive');
  for (const [path, route] of [['/blog/hello', '/blog/[slug]'], ['/blog/archive', '/blog/archive'], ['/docs/a/b/c', '/docs/[...parts]'], ['/shop', '/shop/[[...rest]]'], ['/shop/x/y', '/shop/[[...rest]]']]) {
    assert.equal(screenAt(files, path), route, path);
  }
  assert.equal(screenAt(map('/orders/:id'), '/customers/7'), null);
  assert.equal(screenAt({}, '/orders'), null);
});

const screen = (route, more = {}) => ({ route, views: 4, last_view: '2026-12-30 10:00:00.123456789', poor_share: 0, lcp_p75_ms: 1200, inp_p75_ms: 90, cls_p75: 0.01, ...more });
const answer = (screens, more = {}) => ({ available: true, window_hours: 24, truncated: false, screens, ...more });

test("the page's screen stands apart; the others with views come as Live orders them, then those without", () => {
  const found = summary(answer([screen('/slow'), screen('/elsewhere'), screen('/orders'), screen('/orders/:id')]), ['/never', '/orders', '/orders/:id', '/slow'], '/orders/:id');
  assert.deepEqual([found.state, found.hours, found.counted, found.page.path, found.page.views], ['ready', 24, null, '/orders/:id', 4]);
  assert.deepEqual(found.rows.map((row) => [row.path, row.views]), [['/slow', 4], ['/orders', 4], ['/never', 0]]);
  assert.equal(found.page.last, Date.UTC(2026, 11, 30, 10, 0, 0, 123));
});

test("the page's screen has its figures also when the map does not lead the component to it, and may have no views", () => {
  assert.equal(summary(answer([screen('/dialogs')]), ['/orders'], '/dialogs').page.views, 4);
  const { page, rows } = summary(answer([screen('/orders')]), [], '/dialogs');
  assert.deepEqual([page.path, page.views, page.vitals.map((item) => item.text), rows], ['/dialogs', 0, ['–', '–', '–'], []]);
  assert.equal(summary(answer([screen('/orders')]), ['/orders'], null).page, null);
});

test('figures are graded as in the Live tab, and one that was not measured is a dash', () => {
  const { rows } = summary(answer([screen('/a', { lcp_p75_ms: 4800, inp_p75_ms: 201, cls_p75: 0, poor_share: 0.333 }), screen('/b', { lcp_p75_ms: null, inp_p75_ms: 200, cls_p75: 0.2504 })]), ['/a', '/b'], null);
  assert.deepEqual(rows.map((row) => row.vitals.map((item) => [item.name, item.text, item.grade])), [
    [['LCP', '4.8 s', 'poor'], ['INP', '201 ms', 'fair'], ['CLS', '0', 'good']],
    [['LCP', '–', null], ['INP', '200 ms', 'good'], ['CLS', '0.25', 'poor']]]);
  assert.deepEqual(rows.map((row) => row.poor), [33, 0]);
});

test('the place on the scale lies in the part of its grade', () => {
  const at = (lcp) => vitals({ lcp })[0].at;
  assert.deepEqual([0, 1250, 2500, 3250, 4000, 6000, 8000, 60000].map(at), [0, 16.7, 33.3, 50, 66.7, 83.3, 100, 100]);
  assert.equal(at(null), null);
});

test('no views, no answer and a cut-off answer are told apart', () => {
  assert.deepEqual(summary(answer([]), ['/a'], null), { state: 'empty', hours: 24 });
  assert.deepEqual(summary({ available: false, reason: 'Runtime telemetry is not configured.' }, ['/a'], null), { state: 'unavailable', reason: 'Runtime telemetry is not configured.' });
  assert.equal(summary(null, ['/a'], null).state, 'unavailable');
  assert.equal(summary(answer([screen('/a', { views: 150 }), screen('/b', { views: 50 })], { truncated: true }), ['/a'], null).counted, 200);
});
