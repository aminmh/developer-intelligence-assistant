'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { install, serverError } = require('./watch.js');

function page({ fetch } = {}) {
  const document = new EventTarget();
  const env = Object.assign(new EventTarget(), { document, URL, Error, performance, CustomEvent, console: { error() {} }, location: { href: 'http://h/app/' }, fetch });
  const seen = [];
  document.addEventListener('indexr-problem', (event) => seen.push(JSON.parse(event.detail)));
  return { env, seen, say: (word) => document.dispatchEvent(new CustomEvent('indexr-watch', { detail: word })), types: () => seen.map((item) => item.type) };
}
const settle = () => new Promise((resolve) => setTimeout(resolve, 10));

test('failed requests are reported, and the page gets its own answer', async () => {
  const answers = { '/ok': new Response('{}'), '/missing': new Response('secret', { status: 404 }), '/boom': new Response('{"exception":"App\\\\Boom","message":"null","file":"/app/B.php","line":7,"user":"Anna"}', { status: 500 }) };
  const { env, seen, say, types } = page({ fetch: async (url) => { if (!answers[url]) throw Object.assign(new TypeError('Failed to fetch'), url === '/stop' ? { name: 'AbortError' } : {}); return answers[url]; } });
  install(env);
  say('start');
  for (const url of ['/ok', '/missing']) await env.fetch(url, { method: 'post', body: 'private' });
  assert.equal(JSON.parse(await (await env.fetch('/boom')).text()).user, 'Anna');           // still readable by the page
  for (const url of ['/down', '/stop']) await assert.rejects(env.fetch(url));
  await settle();
  assert.deepEqual(types(), ['since', 'ok', 'request', 'request', 'request']);
  assert.deepEqual([seen[1].status, Number.isInteger(seen[1].at), Number.isInteger(seen[1].ms), typeof seen[1].start, /watch\.test\.js/.test(seen[1].stack)], [200, true, true, 'number', true]);
  assert.deepEqual(seen.slice(2).map((item) => [item.method, item.url, item.status]), [['POST', 'http://h/missing', 404], ['GET', 'http://h/boom', 500], ['GET', 'http://h/down', 0]]);
  assert.deepEqual(seen[3].server, { exception: 'App\\Boom', message: 'null', file: '/app/B.php', line: 7 });
  assert.ok(!/private|secret|Anna/.test(JSON.stringify(seen)));
});

test('an error is reported once, whoever logs it, and a failed request is not an error too', () => {
  const { env, seen, say } = page();
  install(env);
  const early = new TypeError('early');
  env.console.error('ERROR', early);                                       // before the panel is ready
  say('start');
  const inside = new Error('inside');
  env.console.error('ERROR', Object.assign(new Error('Uncaught (in promise)'), { rejection: inside }));
  env.dispatchEvent(Object.assign(new Event('error'), { error: inside }));
  env.console.error('just words', 7);
  env.console.error('ERROR', { name: 'HttpErrorResponse', message: 'Http failure' });
  env.dispatchEvent(Object.assign(new Event('unhandledrejection'), { reason: new RangeError('late') }));
  assert.deepEqual(seen.slice(1).map((item) => [item.name, item.message]), [['TypeError', 'early'], ['Error', 'inside'], ['RangeError', 'late']]);
});

test('the component is still in the call stack behind a long chain of library calls', async () => {
  const { env, seen, say } = page({ fetch: async () => new Response('', { status: 404 }) });
  install(env);
  say('start');
  const deep = (left) => (left ? deep(left - 1) : env.fetch('/x'));
  await (function componentCode() { return deep(120); })();
  await settle();
  assert.match(seen.at(-1).stack, /componentCode/);
});

test('closing the inspector puts the page\'s own functions back', () => {
  const own = async () => new Response('');
  const { env, seen, say } = page({ fetch: own });
  const log = env.console.error;
  install(env);
  say('start');
  assert.notEqual(env.fetch, own);
  say('stop');
  assert.equal(env.fetch, own);
  assert.equal(env.console.error, log);
  env.dispatchEvent(Object.assign(new Event('error'), { error: new Error('x') }));
  assert.equal(seen.length, 1);
  say('start');                                                            // and it can be opened again
  env.console.error(new Error('y'));
  assert.equal(seen.at(-1).message, 'y');
});

test('only a debug report of a known shape is read from a server error', () => {
  assert.deepEqual(serverError('{"class":"DomainException","detail":"No","trace":[{"file":"/s/A.php","line":4}]}'), { exception: 'DomainException', message: 'No', file: '/s/A.php', line: 4 });
  for (const text of ['<html>', '{"message":"Server Error"}', '[]', 'null', '', null]) assert.equal(serverError(text), null);
});

test('answers are looked at only when the check is on, and the page still gets its own', async () => {
  const json = (body, more) => new Response(body, { status: 200, headers: { 'content-type': 'application/json', ...more } });
  const answers = { '/a': () => json('{"data":[{"name":"Anna"}]}'), '/text': () => new Response('{"a":1}', { headers: { 'content-type': 'text/plain' } }), '/big': () => json('{"a":1}', { 'content-length': '2000000' }),
    '/broken': () => json('{"a":'), '/bad': () => json('{}', {}) };
  const { env, seen, say } = page({ fetch: async (url) => answers[url]() });
  env.setTimeout = setTimeout;
  install(env);
  say('start');
  await env.fetch('/a');
  await new Promise((resolve) => setTimeout(resolve, 90));
  assert.ok(!seen.some((item) => item.type === 'shape'));
  say('check');
  assert.equal((await (await env.fetch('/a')).json()).data[0].name, 'Anna');
  for (const url of ['/a', '/text', '/big', '/broken']) await env.fetch(url);
  await new Promise((resolve) => setTimeout(resolve, 90));
  const shapes = seen.filter((item) => item.type === 'shape');
  assert.deepEqual(shapes.map((item) => [item.method, item.url, item.status, item.shape]), [['GET', 'http://h/a', 200, { t: ['object'], k: { data: { t: ['array'], i: { t: ['object'], k: { name: { t: ['string'] } } } } } }]]);
  assert.ok(!/Anna/.test(JSON.stringify(seen)));
  say('uncheck');
  await env.fetch('/bad');
  await new Promise((resolve) => setTimeout(resolve, 90));
  assert.equal(seen.filter((item) => item.type === 'shape').length, 1);
});
