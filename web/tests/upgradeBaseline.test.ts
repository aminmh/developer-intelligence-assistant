import assert from 'node:assert/strict';
import test from 'node:test';
import {
  baselineFor, chosenFrom, filterRoutes, parsePackages, routeKey, selectionChanged, selectionPayload, signalNotes, topRoutes,
  type RankedRoute,
} from '../src/components/regression/upgradeBaseline';

const route = (method: string, path: string, extra: Partial<RankedRoute> = {}): RankedRoute => ({
  method, path, handler: `App\\Http\\${path.replace(/\W/g, '')}Controller::show`, score: 0, reasons: [], requests: 0,
  p95_ms: null, coverage: [], packages: [], selected: false, ...extra,
});

test('package names are split, lowercased, deduplicated and checked', () => {
  assert.deepEqual(parsePackages('guzzlehttp/guzzle, Symfony/HTTP-client\nguzzlehttp/guzzle  guzzle  a/b/c'), {
    packages: ['guzzlehttp/guzzle', 'symfony/http-client'], invalid: ['guzzle', 'a/b/c'],
  });
  assert.deepEqual(parsePackages('  '), { packages: [], invalid: [] });
});

test('only signals that did not count produce notes', () => {
  assert.deepEqual(signalNotes({ traffic: 'ClickHouse is not configured', coverage: 'available', package_usage: 'no packages chosen' }),
    ['Runtime traffic was not used: ClickHouse is not configured.']);
  assert.deepEqual(signalNotes({ traffic: 'available', coverage: 'available', package_usage: 'partial: usage of guzzlehttp/guzzle was cut short' }),
    ['Package usage is incomplete: usage of guzzlehttp/guzzle was cut short.']);
});

test('routes filter by text, handler, selection and reason', () => {
  const routes = [
    route('GET', '/orders', { selected: true, reasons: [{ reason: 'reaches_package', detail: '' }] }),
    route('POST', '/orders', { reasons: [{ reason: 'untested', detail: '' }] }),
    route('GET', '/health'),
  ];
  const chosen = chosenFrom(routes);
  assert.deepEqual([...chosen], ['GET /orders']);
  const keys = (rows: RankedRoute[]) => rows.map(routeKey);
  assert.deepEqual(keys(filterRoutes(routes, chosen, { q: 'order', show: 'all', reason: '' })), ['GET /orders', 'POST /orders']);
  assert.deepEqual(keys(filterRoutes(routes, chosen, { q: 'healthcontroller', show: 'all', reason: '' })), ['GET /health']);
  assert.deepEqual(keys(filterRoutes(routes, chosen, { q: '', show: 'unselected', reason: '' })), ['POST /orders', 'GET /health']);
  assert.deepEqual(keys(filterRoutes(routes, chosen, { q: '', show: 'selected', reason: '' })), ['GET /orders']);
  assert.deepEqual(keys(filterRoutes(routes, chosen, { q: '', show: 'all', reason: 'untested' })), ['POST /orders']);
});

test('the saved selection keeps ranking order and reports whether it changed', () => {
  const routes = [route('GET', '/a', { selected: true }), route('GET', '/b'), route('get', '/c', { selected: true })];
  const chosen = chosenFrom(routes);
  assert.equal(selectionChanged(routes, chosen), false);
  chosen.delete('GET /a');
  chosen.add('GET /b');
  assert.equal(selectionChanged(routes, chosen), true);
  assert.deepEqual(selectionPayload(routes, chosen), [{ method: 'GET', path: '/b' }, { method: 'get', path: '/c' }]);
  assert.deepEqual([...topRoutes(routes, 2)], ['GET /a', 'GET /b']);
  assert.equal(topRoutes(Array.from({ length: 300 }, (_, i) => route('GET', `/r${i}`)), 999).size, 200);
});

test('the baseline of a revision is found in the list', () => {
  const list = [{ baseline_id: 'bl_1', revision_id: 'rev_a' }, { baseline_id: 'bl_2', revision_id: 'rev_b' }] as any;
  assert.equal(baselineFor(list, 'rev_b')?.baseline_id, 'bl_2');
  assert.equal(baselineFor(list, 'rev_c'), null);
});
