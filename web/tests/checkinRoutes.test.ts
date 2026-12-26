import assert from 'node:assert/strict';
import test from 'node:test';
import { registerCheckInRoutes } from '../src/server/checkinRoutes';

// Contract: .archcore/check-in-calendar/check-in-lifecycle.spec.md (API surface); plan T7.
const CHECK_IN = { id: 'ci_1', project_id: 'pizza', status: 'open', fingerprint: 'sentry:42' };

function harness(options: { user?: { sub: string } | null; canAccess?: boolean; canOperate?: boolean } = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  registerCheckInRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40),
    getUser: () => (options.user === undefined ? { sub: 'alice' } : options.user),
    canAccessProject: () => options.canAccess ?? true, canOperateProject: () => options.canOperate ?? true,
  });
  const response = () => ({ statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } });
  return { handlers, response };
}

type Call = { url: string; init?: RequestInit };
function mockFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return handler(String(input), init);
  }) as typeof fetch;
  return { calls, restore: () => { globalThis.fetch = original; } };
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const headers = (call: Call) => call.init?.headers as Record<string, string>;
const TRANSITION = 'POST /api/runtime/projects/:projectId/checkins/:checkInId/transition';

test('lists a project\'s check-ins with only known filters', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch(() => json({ check_ins: [CHECK_IN] }));
  try {
    const res = response();
    await handlers.get('GET /api/runtime/projects/:projectId/checkins')!(
      { params: { projectId: 'pizza' }, query: { status: 'open', owner: 'mine', limit: '50', evil: 'x' } }, res);
    assert.equal(res.statusCode, 200);
    assert.deepEqual(res.body, { check_ins: [CHECK_IN] });
    const url = new URL(mock.calls[0].url);
    assert.equal(url.pathname, '/checkins');
    assert.deepEqual(Object.fromEntries(url.searchParams), { project_id: 'pizza', status: 'open', owner_sub: 'alice', limit: '50' });
    assert.equal(headers(mock.calls[0])['X-Internal-Secret'], 'x'.repeat(40));
  } finally { mock.restore(); }
});

test('refuses anonymous users and projects the user cannot access', async () => {
  for (const [options, status] of [[{ user: null }, 401], [{ canAccess: false }, 403]] as const) {
    const { handlers, response } = harness(options);
    const mock = mockFetch(() => { throw new Error('must not reach the API'); });
    try {
      const res = response();
      await handlers.get('GET /api/runtime/projects/:projectId/checkins')!({ params: { projectId: 'pizza' }, query: {} }, res);
      assert.equal(res.statusCode, status);
      assert.equal(mock.calls.length, 0);
    } finally { mock.restore(); }
  }
});

test('hides a check-in of another project behind 404', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch(() => json({ check_in: { ...CHECK_IN, project_id: 'other' }, activity: [] }));
  try {
    const detail = response();
    await handlers.get('GET /api/runtime/projects/:projectId/checkins/:checkInId')!(
      { params: { projectId: 'pizza', checkInId: 'ci_1' } }, detail);
    assert.equal(detail.statusCode, 404);
    const moved = response();
    await handlers.get(TRANSITION)!({ params: { projectId: 'pizza', checkInId: 'ci_1' },
      body: { status: 'in_progress' } }, moved);
    assert.equal(moved.statusCode, 404);
    assert.equal(mock.calls.some((call) => call.url.endsWith('/transition')), false);
  } finally { mock.restore(); }
});

test('forwards transitions with the signed-in user', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/checkins/ci_1') && !init?.method) return json({ check_in: CHECK_IN, activity: [] });
    if (url.endsWith('/checkins/ci_1/transition')) return json({ check_in: { ...CHECK_IN, status: 'dismissed' } });
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const res = response();
    await handlers.get(TRANSITION)!({ params: { projectId: 'pizza', checkInId: 'ci_1' },
      body: { status: 'dismissed', reason: 'noise', note: 'flaky', owner_sub: 'mallory', extra: 1 } }, res);
    assert.equal(res.statusCode, 200);
    const call = mock.calls.find((c) => c.url.endsWith('/transition'))!;
    assert.equal(call.init?.method, 'POST');
    assert.equal(headers(call)['X-User-Id'], 'alice');
    assert.deepEqual(JSON.parse(String(call.init?.body)), { status: 'dismissed', reason: 'noise', note: 'flaky' });
  } finally { mock.restore(); }
});

test('passes API errors through and rejects malformed ids', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url) => url.endsWith('/transition')
    ? json({ detail: 'A check-in cannot move from dismissed to in_progress.' }, 409)
    : json({ check_in: CHECK_IN, activity: [] }));
  try {
    const res = response();
    await handlers.get(TRANSITION)!({ params: { projectId: 'pizza', checkInId: 'ci_1' }, body: { status: 'in_progress' } }, res);
    assert.equal(res.statusCode, 409);
    const bad = response();
    await handlers.get(TRANSITION)!({ params: { projectId: 'pizza', checkInId: '../runs' }, body: { status: 'open' } }, bad);
    assert.equal(bad.statusCode, 400);
  } finally { mock.restore(); }
});

test('only operators set the project default owner', async () => {
  const denied = harness({ canOperate: false });
  const mock = mockFetch(() => json({ owner_sub: 'sara' }));
  try {
    const res = denied.response();
    await denied.handlers.get('PUT /api/runtime/projects/:projectId/checkins/owner')!(
      { params: { projectId: 'pizza' }, body: { owner_sub: 'sara' } }, res);
    assert.equal(res.statusCode, 403);
    const allowed = harness();
    const ok = allowed.response();
    await allowed.handlers.get('PUT /api/runtime/projects/:projectId/checkins/owner')!(
      { params: { projectId: 'pizza' }, body: { owner_sub: 'sara' } }, ok);
    assert.deepEqual(ok.body, { owner_sub: 'sara' });
    const call = mock.calls.at(-1)!;
    assert.equal(new URL(call.url).pathname, '/checkins/projects/pizza/owner');
    assert.deepEqual(JSON.parse(String(call.init?.body)), { owner_sub: 'sara' });
  } finally { mock.restore(); }
});

test('forwards analysis requests for the project\'s own check-ins', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/checkins/ci_1') && !init?.method) return json({ check_in: CHECK_IN, activity: [] });
    if (url.endsWith('/checkins/ci_1/analysis') && init?.method === 'POST') return json({ analysis: { label: 'hypothesis' } });
    if (url.endsWith('/checkins/ci_1/analysis')) return json({ analysis: null });
    if (url.endsWith('/checkins/ci_1/analysis/rating')) return json({ analysis: { rating: 'helpful' } });
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const params = { projectId: 'pizza', checkInId: 'ci_1' };
    const read = response();
    await handlers.get('GET /api/runtime/projects/:projectId/checkins/:checkInId/analysis')!({ params }, read);
    assert.deepEqual(read.body, { analysis: null });
    const started = response();
    await handlers.get('POST /api/runtime/projects/:projectId/checkins/:checkInId/analysis')!({ params, body: { provider: 'local' } }, started);
    assert.deepEqual(started.body, { analysis: { label: 'hypothesis' } });
    const post = mock.calls.find((c) => c.url.endsWith('/analysis') && c.init?.method === 'POST')!;
    assert.equal(headers(post)['X-User-Id'], 'alice');
    assert.equal(post.init?.body, undefined, 'the browser cannot choose the provider');
    const rated = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/checkins/:checkInId/analysis/rating')!(
      { params, body: { rating: 'helpful', rated_by: 'mallory' } }, rated);
    assert.deepEqual(rated.body, { analysis: { rating: 'helpful' } });
    const put = mock.calls.find((c) => c.url.endsWith('/analysis/rating'))!;
    assert.deepEqual(JSON.parse(String(put.init?.body)), { rating: 'helpful' });
  } finally { mock.restore(); }
});

test('analysis of another project\'s check-in is 404 and never reaches the model', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch(() => json({ check_in: { ...CHECK_IN, project_id: 'other' }, activity: [] }));
  try {
    const res = response();
    await handlers.get('POST /api/runtime/projects/:projectId/checkins/:checkInId/analysis')!(
      { params: { projectId: 'pizza', checkInId: 'ci_1' } }, res);
    assert.equal(res.statusCode, 404);
    assert.equal(mock.calls.some((c) => c.url.endsWith('/analysis')), false);
  } finally { mock.restore(); }
});

test('only operators change rules and the owner map', async () => {
  const writes: [string, string, any][] = [
    ['PUT /api/runtime/projects/:projectId/checkins/rules', '/checkins/projects/pizza/rules', { rules: ['id: a'] }],
    ['POST /api/runtime/projects/:projectId/checkins/rules/dry-run', '/checkins/projects/pizza/rules/dry-run', { rule: 'id: a' }],
    ['PUT /api/runtime/projects/:projectId/checkins/owner-map', '/checkins/projects/pizza/owner-map', { owner_map: { '@a': 'sub-a' } }],
  ];
  for (const [route, upstream, body] of writes) {
    const denied = harness({ canOperate: false });
    const mock = mockFetch(() => json({ ok: true }));
    try {
      const refused = denied.response();
      await denied.handlers.get(route)!({ params: { projectId: 'pizza' }, body }, refused);
      assert.equal(refused.statusCode, 403, route);
      assert.deepEqual(refused.body, { detail: 'Operator access to this project is required.' }, route);
      assert.equal(mock.calls.length, 0);
      const allowed = harness();
      const ok = allowed.response();
      await allowed.handlers.get(route)!({ params: { projectId: 'pizza' }, body: { ...body, extra: 'dropped' } }, ok);
      assert.equal(ok.statusCode, 200, route);
      const call = mock.calls.at(-1)!;
      assert.equal(new URL(call.url).pathname, upstream);
      assert.deepEqual(JSON.parse(String(call.init?.body)), body);
      assert.equal(headers(call)['X-User-Id'], 'alice');
    } finally { mock.restore(); }
  }
});

test('members read rules, versions and the owner map; bad bodies never reach the API', async () => {
  const { handlers, response } = harness({ canOperate: false });
  const mock = mockFetch(() => json({ rules: [] }));
  try {
    for (const [route, params, upstream] of [
      ['GET /api/runtime/projects/:projectId/checkins/rules', { projectId: 'pizza' }, '/checkins/projects/pizza/rules'],
      ['GET /api/runtime/projects/:projectId/checkins/rules/:ruleId/versions', { projectId: 'pizza', ruleId: 'new-sentry-issue' },
        '/checkins/projects/pizza/rules/new-sentry-issue/versions'],
      ['GET /api/runtime/projects/:projectId/checkins/owner-map', { projectId: 'pizza' }, '/checkins/projects/pizza/owner-map'],
    ] as const) {
      const res = response();
      await handlers.get(route)!({ params }, res);
      assert.equal(res.statusCode, 200, route);
      assert.equal(new URL(mock.calls.at(-1)!.url).pathname, upstream);
    }
    const badId = response();
    await handlers.get('GET /api/runtime/projects/:projectId/checkins/rules/:ruleId/versions')!(
      { params: { projectId: 'pizza', ruleId: '../owner-map' } }, badId);
    assert.equal(badId.statusCode, 400);
    const operator = harness();
    for (const [route, body] of [
      ['PUT /api/runtime/projects/:projectId/checkins/rules', { rules: 'id: a' }],
      ['PUT /api/runtime/projects/:projectId/checkins/rules', { rules: Array(51).fill('id: a') }],
      ['POST /api/runtime/projects/:projectId/checkins/rules/dry-run', { rule: 42 }],
      ['PUT /api/runtime/projects/:projectId/checkins/owner-map', { owner_map: ['@a'] }],
    ] as const) {
      const res = operator.response();
      const before = mock.calls.length;
      await operator.handlers.get(route)!({ params: { projectId: 'pizza' }, body }, res);
      assert.equal(res.statusCode, 400, route);
      assert.equal(mock.calls.length, before);
    }
  } finally { mock.restore(); }
});

test('forwards the digest subscription for the signed-in user', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url, init) => json({ ok: true, url, method: init?.method || 'GET' }));
  try {
    const saved = response();
    await handlers.get('PUT /api/checkins/digest')!({ body: { email: 'alice@example.com', hour_utc: 6, weekly_budget: 5, owner: 'mallory' } }, saved);
    assert.equal(saved.statusCode, 200);
    const put = mock.calls.at(-1)!;
    assert.equal(new URL(put.url).pathname, '/checkins/digest/subscription');
    assert.equal(put.init?.method, 'PUT');
    assert.equal(headers(put)['X-User-Id'], 'alice');
    assert.deepEqual(JSON.parse(String(put.init?.body)), { email: 'alice@example.com', hour_utc: 6, weekly_budget: 5 });
    for (const [route, upstream] of [['GET /api/checkins/digest', '/checkins/digest/subscription'],
      ['DELETE /api/checkins/digest', '/checkins/digest/subscription'], ['GET /api/checkins/digest/preview', '/checkins/digest/preview']]) {
      const res = response();
      await handlers.get(route)!({}, res);
      assert.equal(res.statusCode, 200, route);
      assert.equal(new URL(mock.calls.at(-1)!.url).pathname, upstream);
      assert.equal(headers(mock.calls.at(-1)!)['X-User-Id'], 'alice');
    }
    const before = mock.calls.length;
    for (const body of [{ email: 42, hour_utc: 6 }, { email: 'a@b.c', hour_utc: 24 }, { email: 'a@b.c', hour_utc: 6, weekly_budget: 'many' }]) {
      const res = response();
      await handlers.get('PUT /api/checkins/digest')!({ body }, res);
      assert.equal(res.statusCode, 400, JSON.stringify(body));
    }
    assert.equal(mock.calls.length, before, 'bad bodies never reach the API');
    const anonymous = harness({ user: null });
    const refused = anonymous.response();
    await anonymous.handlers.get('GET /api/checkins/digest')!({}, refused);
    assert.equal(refused.statusCode, 401);
  } finally { mock.restore(); }
});

test('project members read rule stats', async () => {
  const { handlers, response } = harness({ canOperate: false });
  const mock = mockFetch(() => json({ stats: [{ rule_id: 'noisy', needs_tuning: true }] }));
  try {
    const res = response();
    await handlers.get('GET /api/runtime/projects/:projectId/checkins/rules/stats')!({ params: { projectId: 'pizza' } }, res);
    assert.deepEqual(res.body, { stats: [{ rule_id: 'noisy', needs_tuning: true }] });
    assert.equal(new URL(mock.calls[0].url).pathname, '/checkins/projects/pizza/rules/stats');
  } finally { mock.restore(); }
});

// Improvement plan (.archcore/check-in-calendar/check-in-improvement-plan.spec.md, clauses 28-34).
const PLAN = 'GET /api/runtime/projects/:projectId/checkins/plan';
const GENERATE = 'POST /api/runtime/projects/:projectId/checkins/plan';
const PLAN_TASK = 'PUT /api/runtime/projects/:projectId/checkins/plan/tasks/:taskId';
const TASK_ID = `ipt_${'a'.repeat(32)}`;

test('plan routes come before the check-in routes so plan is never read as a check-in id', () => {
  const { handlers } = harness();
  const order = [...handlers.keys()];
  assert.ok(order.indexOf(PLAN) < order.indexOf('GET /api/runtime/projects/:projectId/checkins/:checkInId'));
});

test('members read the plan; only operators write a new version, with a checked period', async () => {
  const mock = mockFetch((url, init) => json(init?.method === 'POST' ? { run_id: 'ipr_1' } : { plan: null }, init?.method === 'POST' ? 202 : 200));
  try {
    const member = harness({ canOperate: false });
    const read = member.response();
    await member.handlers.get(PLAN)!({ params: { projectId: 'pizza' } }, read);
    assert.equal(read.statusCode, 200);
    assert.equal(new URL(mock.calls[0].url).pathname, '/checkins/projects/pizza/plan');
    const refused = member.response();
    await member.handlers.get(GENERATE)!({ params: { projectId: 'pizza' }, body: {} }, refused);
    assert.equal(refused.statusCode, 403);
    const operator = harness();
    const bad = operator.response();
    await operator.handlers.get(GENERATE)!({ params: { projectId: 'pizza' }, body: { period_from: '1/2/2026' } }, bad);
    assert.equal(bad.statusCode, 400);
    const started = operator.response();
    await operator.handlers.get(GENERATE)!({ params: { projectId: 'pizza' },
      body: { period_from: '2026-11-01', period_to: '2026-11-30', provider: 'local' } }, started);
    assert.equal(started.statusCode, 202);
    const sent = mock.calls.at(-1)!;
    assert.deepEqual(JSON.parse(String(sent.init?.body)), { period_from: '2026-11-01', period_to: '2026-11-30' });
    assert.equal(headers(sent)['X-User-Id'], 'alice');
  } finally { mock.restore(); }
});

test('plan tasks: id and status are checked, done is never forwarded, assigning needs an operator', async () => {
  const mock = mockFetch(() => json({ task: { task_id: TASK_ID } }));
  try {
    const member = harness({ canOperate: false });
    for (const [params, body, status] of [
      [{ projectId: 'pizza', taskId: 'ipt_bad' }, { status: 'accepted' }, 400],
      [{ projectId: 'pizza', taskId: TASK_ID }, { status: 'done' }, 400],
      [{ projectId: 'pizza', taskId: TASK_ID }, { assign: true, owner_sub: 'bob' }, 403],
    ] as const) {
      const res = member.response();
      await member.handlers.get(PLAN_TASK)!({ params, body }, res);
      assert.equal(res.statusCode, status);
    }
    assert.equal(mock.calls.length, 0);
    const moved = member.response();
    await member.handlers.get(PLAN_TASK)!({ params: { projectId: 'pizza', taskId: TASK_ID }, body: { status: 'accepted' } }, moved);
    assert.equal(moved.statusCode, 200);
    assert.equal(new URL(mock.calls[0].url).pathname, `/checkins/projects/pizza/plan/tasks/${TASK_ID}`);
    assert.deepEqual(JSON.parse(String(mock.calls[0].init?.body)), { status: 'accepted' });
  } finally { mock.restore(); }
});

test('plan settings are two switches and only operators change them', async () => {
  const mock = mockFetch(() => json({ settings: { weekly_refresh: true, auto_regenerate: false } }));
  try {
    const member = harness({ canOperate: false });
    const refused = member.response();
    await member.handlers.get('PUT /api/runtime/projects/:projectId/checkins/plan/settings')!(
      { params: { projectId: 'pizza' }, body: { weekly_refresh: true, auto_regenerate: true } }, refused);
    assert.equal(refused.statusCode, 403);
    const operator = harness();
    const bad = operator.response();
    await operator.handlers.get('PUT /api/runtime/projects/:projectId/checkins/plan/settings')!(
      { params: { projectId: 'pizza' }, body: { weekly_refresh: 'yes', auto_regenerate: true } }, bad);
    assert.equal(bad.statusCode, 400);
    assert.equal(mock.calls.length, 0);
  } finally { mock.restore(); }
});

// Sentry backlog (.archcore/check-in-calendar/check-in-rules.spec.md 23-26).
test('members see the backlog; only operators move it, with a confirmed count', async () => {
  const mock = mockFetch((_url, init) => json(init?.method === 'POST' ? { removed: 3, count: 0 } : { count: 3, sample: [] }));
  try {
    const member = harness({ canOperate: false });
    const read = member.response();
    await member.handlers.get('GET /api/runtime/projects/:projectId/checkins/backlog')!({ params: { projectId: 'pizza' } }, read);
    assert.equal(read.statusCode, 200);
    assert.equal(new URL(mock.calls[0].url).pathname, '/checkins/projects/pizza/backlog');
    const refused = member.response();
    await member.handlers.get('POST /api/runtime/projects/:projectId/checkins/backlog/release')!(
      { params: { projectId: 'pizza' }, body: { expected: 3 } }, refused);
    assert.equal(refused.statusCode, 403);
    const operator = harness();
    const unconfirmed = operator.response();
    await operator.handlers.get('POST /api/runtime/projects/:projectId/checkins/backlog/release')!(
      { params: { projectId: 'pizza' }, body: {} }, unconfirmed);
    assert.equal(unconfirmed.statusCode, 400);
    const moved = operator.response();
    await operator.handlers.get('POST /api/runtime/projects/:projectId/checkins/backlog/release')!(
      { params: { projectId: 'pizza' }, body: { expected: 3, everything: true } }, moved);
    assert.equal(moved.statusCode, 200);
    assert.deepEqual(JSON.parse(String(mock.calls.at(-1)!.init?.body)), { expected: 3 });
    const order = [...operator.handlers.keys()];
    assert.ok(order.indexOf('GET /api/runtime/projects/:projectId/checkins/backlog')
      < order.indexOf('GET /api/runtime/projects/:projectId/checkins/:checkInId'));
  } finally { mock.restore(); }
});

// Plan exports and the roadmap (.archcore/check-in-calendar/check-in-roadmap-and-exports.spec.md).
const CARD_ID = `irc_${'a'.repeat(32)}`;
test('plan exports only as md or txt and roadmap routes check roles, ids and bodies', async () => {
  const mock = mockFetch(() => json({ roadmap: null }));
  try {
    const member = harness({ canOperate: false });
    const exported = member.response();
    await member.handlers.get('GET /api/runtime/projects/:projectId/checkins/plan/export')!({ params: { projectId: 'pizza' }, query: { format: 'exe' } }, exported);
    assert.equal(new URL(mock.calls[0].url).search, '?format=md');
    const saved = member.response();
    await member.handlers.get('POST /api/runtime/projects/:projectId/checkins/roadmap')!({ params: { projectId: 'pizza' } }, saved);
    assert.equal(saved.statusCode, 403);
    const card = 'PUT /api/runtime/projects/:projectId/checkins/roadmap/cards/:cardId';
    for (const [params, body, status] of [
      [{ projectId: 'pizza', cardId: 'irc_bad' }, { column: 'done' }, 400],
      [{ projectId: 'pizza', cardId: CARD_ID }, { column: 'archived' }, 400],
      [{ projectId: 'pizza', cardId: CARD_ID }, { step: 1 }, 400],
      [{ projectId: 'pizza', cardId: CARD_ID }, { assign: true, owner_sub: 'bob' }, 403],
    ] as const) {
      const res = member.response();
      await member.handlers.get(card)!({ params, body }, res);
      assert.equal(res.statusCode, status);
    }
    const before = mock.calls.length;
    const moved = member.response();
    await member.handlers.get(card)!({ params: { projectId: 'pizza', cardId: CARD_ID }, body: { column: 'done', extra: 1 } }, moved);
    assert.deepEqual(JSON.parse(String(mock.calls[before].init?.body)), { column: 'done', before: null });
    const removed = member.response();
    await member.handlers.get('DELETE /api/runtime/projects/:projectId/checkins/roadmap/cards/:cardId')!({ params: { projectId: 'pizza', cardId: CARD_ID } }, removed);
    assert.equal(removed.statusCode, 403);
    const order = [...member.handlers.keys()];
    assert.ok(order.indexOf('GET /api/runtime/projects/:projectId/checkins/roadmap') < order.indexOf('GET /api/runtime/projects/:projectId/checkins/:checkInId'));
  } finally { mock.restore(); }
});
