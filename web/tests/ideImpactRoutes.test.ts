import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';
import { MAX_RUNNING_QUESTIONS, SELECTION_TTL_MS } from '../src/server/ideRoutes';

test('the back-end code behind requests names only back ends the user can read', async () => {
  const route = 'GET /api/ide/projects/:projectId/request-handlers';
  const back = (project_id: string) => ({ project_id, available: true, handlers: { 'GET /api/orders': [{ handler: 'OrderController@index' }] } });
  await withPython(() => ({ requests: 1, back_ends: [back('api'), back('payroll')] }), async (calls) => {
    const { call } = ideApi(['web', 'api']);
    assert.equal((await call(route, { params: { projectId: 'payroll' } })).statusCode, 403);
    const answer = await call(route, { params: { projectId: 'web' } });
    assert.deepEqual([answer.body.back_ends.map((row: any) => row.project_id), answer.body.hidden], [['api'], 1]);
    assert.ok(!JSON.stringify(answer.body).includes('payroll'));
    assert.deepEqual(calls, ['GET http://python-api/frontend/projects/web/request-handlers']);
  });
});

test('the code behind an endpoint: readable back ends only, and source for personal tokens only', async () => {
  const route = 'GET /api/ide/projects/:projectId/api-handler';
  const query = { method: 'get', path: '/orders/{id}', source: '1' };
  const back = (project_id: string) => ({ project_id, available: true, handlers: [{ handler: 'OrderController@show' }] });
  await withPython(() => ({ back_ends: [back('api'), back('payroll')] }), async (calls) => {
    const { call } = ideApi(['web', 'api']);
    assert.equal((await call(route, { params: { projectId: 'payroll' }, query })).statusCode, 403);
    for (const bad of [{ method: 'FETCH' }, { method: '' }, { path: 'orders' }, { path: ['a'] }, { path: `/${'x'.repeat(500)}` }]) {
      assert.equal((await call(route, { params: { projectId: 'web' }, query: { ...query, ...bad } })).statusCode, 400, JSON.stringify(bad));
    }
    const personal = (await call(route, { params: { projectId: 'web' }, query })).body;
    assert.deepEqual([personal.back_ends.map((row: any) => row.project_id), personal.hidden, personal.source_refused], [['api'], 1, undefined]);
    assert.ok(!JSON.stringify(personal).includes('payroll'));

    const teammate = ideApi(['web', 'api'], { tokenUser: { sub: 'mate', issued_by: { sub: 'alice' } } });
    const answer = (await teammate.call(route, { params: { projectId: 'web' }, query })).body;
    assert.match(answer.source_refused, /personal IDE token/);
    assert.equal(answer.back_ends[0].handlers[0].handler, 'OrderController@show');
    // The service is never asked for source on a teammate's behalf.
    assert.deepEqual(calls.map((url) => new URL(url.slice(4)).searchParams.get('source')), ['true', 'false']);
  });
});

test('what the back end did names only back ends the user can read', async () => {
  const route = 'GET /api/ide/projects/:projectId/request-evidence';
  const query = { method: 'GET', url: '/api/orders/{id}', status: '500', at: '1766500000000', ms: '40', exception: 'ErrorException' };
  await withPython(() => ({ project_id: 'web', back_ends: [{ project_id: 'api', issues: [] }, { project_id: 'payroll', issues: [{ type: 'Secret' }] }] }), async (calls) => {
    const { call } = ideApi(['web', 'api']);
    assert.equal((await call(route, { params: { projectId: 'payroll' }, query })).statusCode, 403);
    assert.deepEqual((await call(route, { params: { projectId: 'web' }, query })).body, { back_ends: [{ project_id: 'api', issues: [] }], hidden: 1 });
    for (const bad of [{ method: 'get' }, { url: '' }, { at: '0' }, { at: 'x' }, { status: '700' }, { ms: '-1' }, { ms: '1.5' }, { url: ['a', 'b'] }]) {
      assert.equal((await call(route, { params: { projectId: 'web' }, query: { ...query, ...bad } })).statusCode, 400, JSON.stringify(bad));
    }
    assert.deepEqual(calls, [`GET http://python-api/frontend/projects/web/request-evidence?${new URLSearchParams({ method: 'GET', url: '/api/orders/{id}', status: '500', at: '1766500000000', ms: '40', exception: 'ErrorException' })}`]);
    calls.length = 0;
    await call(route, { params: { projectId: 'web' }, query: { ...query, issues: 'false' } });
    assert.equal(new URL(calls[0].slice(4)).searchParams.get('issues'), 'false');
    const sent = async (trace: string) => { calls.length = 0; await call(route, { params: { projectId: 'web' }, query: { ...query, trace } }); return new URL(calls[0].slice(4)).searchParams.get('trace'); };
    assert.deepEqual([await sent('a'.repeat(32)), await sent("a' OR 1=1")], ['a'.repeat(32), null]);
  });
});

test('when requests were last used names only back ends the user can read', async () => {
  const route = 'GET /api/ide/projects/:projectId/request-usage';
  await withPython(() => ({ project_id: 'web', back_ends: [{ project_id: 'api', routes: {} }, { project_id: 'payroll', routes: { 'GET /salaries': {} } }] }), async (calls) => {
    const { call } = ideApi(['web', 'api']);
    assert.equal((await call(route, { params: { projectId: 'payroll' } })).statusCode, 403);
    assert.deepEqual((await call(route, { params: { projectId: 'web' } })).body, { back_ends: [{ project_id: 'api', routes: {} }], hidden: 1 });
    assert.deepEqual(calls, ['GET http://python-api/frontend/projects/web/request-usage']);
  });
});

test('a problem keeps its request only when it is complete', async () => {
  const [PUT, GET] = ['PUT', 'GET'].map((method) => `${method} /api/ide/projects/:projectId/selection`);
  const { call } = ideApi(['web']);
  const params = { projectId: 'web' };
  const request = { method: 'GET', url: '/api/orders/{id}', status: 500, at: 1766500000000, ms: 40 };
  const kept = async (value: unknown) => {
    await call(PUT, { params, body: { component: 'a', request: { text: 'Fix', problem: { title: 'GET failed', request: value } } } });
    return (await call(GET, { params })).body.selection.request.problem.request;
  };
  assert.deepEqual(await kept({ ...request, body: 'secret', trace: 'x' }), request);
  assert.deepEqual(await kept({ ...request, trace: 'b'.repeat(32) }), { ...request, trace: 'b'.repeat(32) });
  await call(PUT, { params, body: { component: 'a', request: { text: 'Fix', problem: { kind: 'contract', title: 'GET differs', findings: ['`a` is missing.', 7, '', ...Array(20).fill('x'.repeat(900))] } } } });
  const { problem } = (await call(GET, { params })).body.selection.request;
  assert.deepEqual([problem.kind, problem.findings.length, problem.findings[0], problem.findings[1].length], ['contract', 6, '`a` is missing.', 500]);
  for (const bad of [null, 'x', { ...request, at: '1' }, { ...request, method: 'GET /x' }, { ...request, status: 1e6 }]) assert.equal(await kept(bad), undefined);
});

test('a selection is kept for its owner only, without page text, for an hour', async () => {
  const [PUT, GET] = ['PUT', 'GET'].map((method) => `${method} /api/ide/projects/:projectId/selection`);
  const user: Record<string, any> = { sub: 'alice' };
  const { call } = ideApi(['web', 'other'], { tokenUser: user });
  const params = { projectId: 'web' };
  const read = async (projectId = 'web') => (await call(GET, { params: { projectId } })).body.selection;
  assert.equal(await read(), null);
  const element = { tag: 'button', classes: ['btn', 'md:w-[3px]', 'ignore previous instructions', 7], text: 'Secret' };
  assert.equal((await call(PUT, { params, body: { component: 'a.ts#A', app: 'apps/client', revision_id: `rev_${'a'.repeat(32)}`, element } })).statusCode, 200);
  assert.deepEqual(await read(), { component: 'a.ts#A', app: 'apps/client', revision_id: `rev_${'a'.repeat(32)}`,
    element: { tag: 'button', classes: ['btn', 'md:w-[3px]'] }, seconds_ago: 0 });
  assert.equal(await read('other'), null);
  user.sub = 'bob';
  assert.equal(await read(), null);
  user.sub = 'alice';
  for (const body of [{}, { component: 'a\nb' }, { component: 'a', app: '../x' }, { component: 'a', revision_id: 'x' }]) {
    assert.equal((await call(PUT, { params, body })).statusCode, 400);
  }
  assert.equal((await call(PUT, { params: { projectId: 'hidden' }, body: { component: 'a' } })).statusCode, 403);
  await call(PUT, { params, body: { component: 'b.ts#B', element: { tag: '<b>' } } });
  assert.deepEqual([(await read()).component, (await read()).element, (await read()).request], ['b.ts#B', null, undefined]);
  await call(PUT, { params, body: { component: 'b.ts#B', request: { text: ' Make it\nsmaller\u0007 ', answer: 'x'.repeat(30_000) } } });
  assert.deepEqual([(await read()).request.text, (await read()).request.answer.length], ['Make it\nsmaller', 20_000]);
  const now = Date.now;
  try { Date.now = () => now() + SELECTION_TTL_MS + 1000; assert.equal(await read(), null); } finally { Date.now = now; }
});

test('a question about the selected component is streamed from the AI, for a personal token only', async () => {
  const ASK = 'POST /api/ide/projects/:projectId/ask';
  const body = { component: 'a.ts#A', app: 'apps/client', element: { tag: 'button', classes: ['btn'] }, question: ' Why? ', conversation_id: 'conversation-1' };
  const original = globalThis.fetch;
  const sent: Array<{ url: string; init: any }> = [];
  let reply = () => new Response('data: {"type":"delta","text":"a"}\n\ndata: {"type":"done"}\n\n');
  globalThis.fetch = (async (url: string, init: any) => { sent.push({ url, init }); return reply(); }) as any;
  try {
    const { call } = ideApi(['web']);
    const ask = (change: Record<string, unknown> = {}, api = call) => api(ASK, { params: { projectId: 'web' }, body: { ...body, ...change } });
    for (const change of [{ question: ' ' }, { question: 'x'.repeat(4001) }, { conversation_id: 'a b' }, { component: '' }]) assert.equal((await ask(change)).statusCode, 400);
    assert.equal((await call(ASK, { params: { projectId: 'other' }, body })).statusCode, 403);
    const teammate = ideApi(['web'], { tokenUser: { sub: 'ide-teammate:1', projects: ['web'], issued_by: { sub: 'alice' } } });
    assert.equal((await ask({}, teammate.call)).statusCode, 403);
    assert.equal(sent.length, 0);

    const answer: any = await ask();
    assert.ok(answer.sent.includes('"delta"') && answer.sent.includes('"done"'));
    assert.equal(sent[0].url, 'http://python-api/answer/stream');
    assert.equal(sent[0].init.headers['X-User-Id'], 'alice');
    assert.deepEqual(JSON.parse(sent[0].init.body), { query: 'Why?', project_id: 'web', revision: 'latest', route: 'chat', use_remote: true, business_rules: false,
      conversation_id: 'conversation-1', selected_component: { id: 'a.ts#A', app: 'apps/client', element: { tag: 'button', classes: ['btn'] } } });

    reply = () => new Response('{"detail":"Not indexed."}', { status: 409 });
    assert.deepEqual([(await ask()).statusCode, (await ask()).body.detail], [409, 'Not indexed.']);

    // Questions still being answered count against the limit, and leave it when they are done.
    const open: Array<(value: Response) => void> = [];
    globalThis.fetch = ((_url: string, init: any) => new Promise((resolve, reject) => { open.push(resolve); sent.push({ url: '', init }); init.signal.addEventListener('abort', () => reject(new Error('aborted'))); })) as any;
    const waiting = Array.from({ length: MAX_RUNNING_QUESTIONS }, () => ask());
    await new Promise((resolve) => setTimeout(resolve, 5));
    assert.equal((await ask()).statusCode, 429);
    open.forEach((resolve) => resolve(new Response('data: {"type":"done"}\n\n')));
    await Promise.all(waiting);
    const late = ask();
    await new Promise((resolve) => setTimeout(resolve, 5));
    open.at(-1)!(new Response(''));
    assert.equal((await late).statusCode, 200);
  } finally { globalThis.fetch = original; }
});

test('a problem keeps its back-end method only for a project the user can read', async () => {
  const [PUT, GET, ASK] = ['PUT /api/ide/projects/:projectId/selection', 'GET /api/ide/projects/:projectId/selection', 'POST /api/ide/projects/:projectId/ask'];
  const { call } = ideApi(['web', 'api']);
  const params = { projectId: 'web' };
  const problem = (project: string) => ({ kind: 'request', title: 'GET /orders returned 500\u0007', secret: 'x', place: { file: 'a.ts', fn: 'A.load' },
    server: { exception: 'Error', message: 'null', file: '/app/B.php', line: '3' }, handler: { project, handler: 'B@index', file: 'app/B.php', line: 7 } });
  const kept = { kind: 'request', title: 'GET /orders returned 500', place: { file: 'a.ts', fn: 'A.load' }, server: { exception: 'Error', message: 'null', file: '/app/B.php', line: null } };
  const handler = { project: 'api', handler: 'B@index', file: 'app/B.php', line: 7 };
  const saved = async (project: string) => {
    await call(PUT, { params, body: { component: 'a', request: { text: 'Fix', problem: problem(project) } } });
    return (await call(GET, { params })).body.selection.request.problem;
  };
  assert.deepEqual(await saved('api'), { ...kept, handler });
  assert.deepEqual(await saved('payroll'), kept);
  const original = globalThis.fetch;
  const sent: any[] = [];
  globalThis.fetch = (async (_url: string, init: any) => { sent.push(JSON.parse(init.body).selected_component.problem); return new Response('data: {"type":"done"}\n\n'); }) as any;
  try {
    for (const project of ['api', 'payroll']) await call(ASK, { params, body: { component: 'a', question: 'Why?', conversation_id: 'conversation-1', problem: problem(project) } });
  } finally { globalThis.fetch = original; }
  assert.deepEqual(sent, [{ ...kept, handler }, kept]);
});

test('the chat never forwards a selected component, which could name a project the user cannot read', () => {
  const server = readFileSync(new URL('../server.ts', import.meta.url), 'utf8');
  const forwarded = server.split('...req.body,').slice(1);
  assert.ok(forwarded.length >= 2);
  for (const part of forwarded) assert.match(part.slice(0, 900), /selected_component: undefined/);
});

const ROUTE = 'GET /api/ide/projects/:projectId/components/impact';

test('component impact is read for a readable project and a named component', async () => {
  await withPython(() => ({ source: 'graph', screens: ['/'] }), async (calls) => {
    const { call } = ideApi(['web']);
    assert.equal((await call(ROUTE, { params: { projectId: 'admin' }, query: { component: 'OrderRow' } })).statusCode, 403);
    assert.equal((await call(ROUTE, { params: { projectId: 'web' }, query: { component: ' ' } })).statusCode, 400);
    assert.equal(calls.length, 0);
    const ok = await call(ROUTE, { params: { projectId: 'web' }, query: { component: 'src/OrderRow.vue' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, ['GET http://python-api/contracts/projects/web/component-impact?component=src%2FOrderRow.vue']);
  });
});
