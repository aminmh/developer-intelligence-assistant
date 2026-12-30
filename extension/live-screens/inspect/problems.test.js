'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { cleanText, cleanUrl, callsOf, describe, requestKey, requestOf, sendersOf, markOf, sameProblem, worked, isGone, wire } = require('./problems.js');
const { modulesIn, fileAt, framesOf } = require('./bundle.js');

const MAP = {
  components: [
    { id: 'src/orders.ts#OrdersComponent', name: 'OrdersComponent', file: 'src/orders.ts', http_calls: [0], via_imports: [] },
    { id: 'src/row.ts#RowComponent', name: 'RowComponent', file: 'src/row.ts', http_calls: [1], via_imports: [2] },
    { id: 'src/side.ts#SideComponent', name: 'SideComponent', file: 'src/side.ts', http_calls: [], via_imports: [2] },
  ],
  http_calls: [
    { method: 'GET', url: '/orders', file: 'src/orders.ts', line: 3 }, { method: 'GET', url: '/orders/{id}', file: 'src/row.ts', line: 4 },
    { method: 'GET', url: '{apiUrl}/users', file: 'src/api.ts', line: 1 }, { method: 'POST', url: null, raw: 'url', file: 'src/api.ts', line: 9 },
  ],
};
const ORIGIN = 'http://localhost:4040';
const request = (url, more) => describe(MAP, { type: 'request', method: 'GET', url: `${ORIGIN}${url}`, status: 500, at: 5, ...more }, ORIGIN);

test('messages keep what helps to fix the bug and lose what can belong to a person', () => {
  for (const [from, to] of [
    ["Cannot read properties of undefined (reading 'name')", "Cannot read properties of undefined (reading 'name')"],
    ["SQLSTATE[23000]: Duplicate entry 'anna@x.de' for key 'users.email' (Connection: mysql, SQL: insert into users values (Anna, 5))", "SQLSTATE[23000]: Duplicate entry '<email>' for key 'users.email' (SQL left out)"],
    ["Order 'Anna Smith' 12345678 not found at https://x.dev/a?token=1", "Order '<text>' <number> not found at https://x.dev/a"],
    ['NG0100: changed. Find more at https://angular.io/errors/NG0100', 'NG0100: changed. Find more at https://angular.io/errors/NG0100'],
    ['User 6f1c2b1a-1111-4222-8333-444455556666 with eyJhbGciOiJIUzI1NiIsInR5cCI6 failed', 'User <id> with <token> failed'],
    ['App\\Models\\Order::items() on null, line 42', 'App\\Models\\Order::items() on null, line 42'],
  ]) assert.equal(cleanText(from), to);
  assert.equal(cleanText({}), '');
  assert.equal(cleanUrl(`${ORIGIN}/api/orders/55/a@b.de/list?q=Anna`, ORIGIN), '/api/orders/{id}/{id}/list');
  assert.equal(cleanUrl('https://pay.example/v2/charge?card=1', ORIGIN), 'pay.example/v2/charge');
});

test('a request is found in the UI map, with the base address the app adds at run time', () => {
  const urls = (url, method = 'GET') => { const { calls, sure } = callsOf(MAP, method, `${ORIGIN}${url}`); return [...calls.map((call) => call.url), sure]; };
  assert.deepEqual(urls('/api/v1/orders/5?x=1'), ['/orders/{id}', true]);
  assert.deepEqual(urls('/orders'), ['/orders', true]);
  assert.deepEqual(urls('/api/users'), ['{apiUrl}/users', true]);
  assert.deepEqual(urls('/a/b/c/users'), ['{apiUrl}/users', false]);        // another resource's users: possible only
  assert.deepEqual(urls('/orders', 'DELETE'), [false]);
  assert.deepEqual(callsOf(MAP, null, `${ORIGIN}/orders`).calls.length, 1);  // the browser's own list has no method
});

test('a failed request names its component, or asks which one', () => {
  const row = request('/api/orders/77', { server: { exception: 'App\\Boom', message: "for 'Anna Smith'", file: '/var/www/app/B.php', line: 7 } });
  assert.equal(row.host, 'localhost:4040');
  assert.deepEqual([row.title, row.component.name, row.call], ['GET /orders/{id} returned 500', 'RowComponent', { method: 'GET', url: '/orders/{id}', sure: true }]);
  assert.deepEqual(row.server, { exception: 'App\\Boom', message: "for '<text>'", file: '/var/www/app/B.php', line: 7 });
  const shared = request('/api/users', { status: 0 });
  assert.deepEqual([shared.title, shared.component, shared.candidates.map((item) => item.name)], ['GET {apiUrl}/users got no answer', null, ['RowComponent', 'SideComponent']]);
  const traced = request('/api/users', { frames: [{ file: 'node_modules/rxjs/x.js', fn: 'a' }, { file: 'src/api.ts', fn: 'Api.users' }, { file: 'src/side.ts', fn: 'SideComponent.load' }] });
  assert.deepEqual([traced.component.name, traced.place], ['SideComponent', { file: 'src/api.ts', fn: 'Api.users' }]);
  assert.equal(request('/nothing/9').component, null);
  assert.ok(row.key.startsWith(requestKey(MAP, { method: 'GET', url: `${ORIGIN}/api/orders/12` }, ORIGIN)));   // the same request later, with another id
  assert.ok(!shared.key.startsWith(requestKey(MAP, { method: 'GET', url: `${ORIGIN}/api/orders/12` }, ORIGIN)));
});

test('a request is tied to the component whose code sent it, not to the one that draws it', () => {
  const at = (file, fn) => ({ file, fn });
  // Side draws Row, and Row asks for the users while it starts: Side's template is in the stack too.
  const started = [at('src/api.ts', 'Api.users'), at('src/row.ts', 'RowComponent.ngOnInit'), at('src/side.ts', 'SideComponent_Template')];
  const found = sendersOf(MAP, { method: 'GET', url: '{apiUrl}/users' }, [started, [at('src/api.ts', 'Api.users'), at('src/side.ts', 'SideComponent_div_0_Template')], []]);
  assert.deepEqual(found.senders.map((item) => item && item.name), ['RowComponent', null, null]);
  assert.deepEqual(found.candidates.map((item) => item.name), ['RowComponent', 'SideComponent']);
  assert.equal(request('/api/users', { frames: started.slice(2) }).component, null);
  assert.deepEqual(sendersOf(MAP, {}, 'x'), { senders: [], candidates: [] });
});

test('a failed request is looked up by its trace ID when the back end gave one', () => {
  const problem = { kind: 'request', call: { method: 'GET', url: '/orders', sure: true }, at: 1, ms: 2, status: 500 };
  assert.equal(requestOf({ ...problem, trace: 'a'.repeat(32) }).trace, 'a'.repeat(32));
  assert.ok(!('trace' in requestOf({ ...problem, trace: "a' OR 1" })));
});

test('only cleaned fields leave the browser', () => {
  const problem = { ...request('/api/orders/77'), at: 1766500000000, ms: 40.4, handlers: [{ back_end: 'shop-api', handler: 'B@show', file: 'app/B.php', line: 3 }], url: 'x', extra: 'y' };
  assert.deepEqual(wire(problem), { kind: 'request', title: 'GET /orders/{id} returned 500', request: { method: 'GET', url: '/orders/{id}', status: 500, at: 1766500000000, ms: 40 }, handler: { project: 'shop-api', handler: 'B@show', file: 'app/B.php', line: 3 } });
  assert.equal(wire({ ...problem, handlers: [...problem.handlers, ...problem.handlers] }).handler, undefined);   // two possible methods: neither is sent
  assert.equal(wire(null), null);
  assert.equal(wire(request('/nothing/9')).request, undefined);                 // not in the UI map, so its address stays here
  assert.equal(wire({ ...problem, call: { ...problem.call, sure: false } }).request, undefined);
});

test('a line of a bundled script leads to its source file', () => {
  const webpack = 'x\n/*!***!*\\\n  !*** ./src/app/a.ts ***!\n  \\***/\ncode\ncode\n/*!***!*\\\n  !*** ./node_modules/rxjs/b.js ***!\n  \\***/\ncode';
  assert.deepEqual([1, 5, 10].map((line) => fileAt(modulesIn(webpack), line)), [null, 'src/app/a.ts', 'node_modules/rxjs/b.js']);
  const esbuild = '// node_modules/@angular/core/x.mjs\ncode\n// src/app/a.component.ts\n// a comment about src/x\ncode';
  assert.deepEqual([2, 5].map((line) => fileAt(modulesIn(esbuild), line)), ['node_modules/@angular/core/x.mjs', 'src/app/a.component.ts']);
  assert.deepEqual(framesOf('TypeError: x\n    at Foo.bar [as baz] (http://h/main.js:12:5)\n    at async http://h/src/a.ts?t=1:3:1\n    at x (chrome-extension://id/watch.js:1:1)\nload@http://h/b.js:7:2'),
    [{ fn: 'Foo.bar', url: 'http://h/main.js', line: 12 }, { fn: '', url: 'http://h/src/a.ts?t=1', line: 3 }, { fn: 'load', url: 'http://h/b.js', line: 7 }]);
});

test('a request problem is fixed only when the same address works', () => {
  const key = 'request|GET|/orders/{id}|';
  const problem = () => ({ kind: 'request', key: `${key}500`, marks: [markOf('http://h/orders/7'), markOf('http://h/orders/8')] });
  const item = problem(), other = { kind: 'request', key: 'request|GET|/users|500', marks: [markOf('http://h/users')] }, earlier = { kind: 'request', key: 'request||/orders/{id}|404', marks: [markOf('http://h/orders/8')] };
  const step = (url) => { const { fixed, other: rest } = worked([item, other, earlier], key, url); return [fixed.length, rest.length]; };
  assert.deepEqual(step('http://h/orders/12'), [0, 2]);                    // another order works: nothing is fixed
  assert.deepEqual(step('http://h/orders/7'), [0, 2]);                     // one of two
  assert.deepEqual(step('http://h/orders/8'), [2, 0]);
  assert.ok(sameProblem('request||/a|404', 'request|GET|/a|404') && !sameProblem('request|POST|/a|404', 'request|GET|/a|404') && !sameProblem('request||/a|404', 'request||/b|404'));
  assert.ok(!markOf('http://h/orders/7').includes('7/') && markOf('http://h/a') !== markOf('http://h/b'));
});

test('an error is gone only when opening the same page again had the chance to repeat it', () => {
  const item = { kind: 'error', before: true, alone: true, path: '/faq', after: 2000 };
  const now = { path: '/faq', sinceLoad: 6000, othersFailed: false };
  assert.equal(isGone(item, now), true);
  for (const change of [{ sinceLoad: 4500 }, { path: '/home' }, { othersFailed: true }]) assert.equal(isGone(item, { ...now, ...change }), false);
  for (const change of [{ alone: false }, { before: false }, { kind: 'request' }]) assert.equal(isGone({ ...item, ...change }, now), false);
});
