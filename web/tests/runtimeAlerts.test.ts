import assert from 'node:assert/strict';
import test from 'node:test';
import { registerRuntimeAlertRoutes } from '../src/server/runtimeAlerts';

// Contract: .archcore/runtime-telemetry/runtime-performance-alerts.spec.md
const alert = (id: string, project: string) => ({ seq: 1, id, project_id: project, title: 'GET /orders took 2.4 s', body: 'Project shop' });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

function harness(options: { user?: { sub: string } | null; canChange?: boolean; modules?: any } = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = { locals: { modules: options.modules }, ...Object.fromEntries(['get', 'post', 'put', 'patch', 'delete'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)])) };
  const { tick } = registerRuntimeAlertRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831', webOrigin: 'http://localhost:3000',
    getUser: () => options.user === undefined ? { sub: 'alice' } : options.user,
    canAccessProject: (_user, project) => project === 'shop', canChangeSettings: () => options.canChange ?? true, desktopIntervalMs: 0,
  });
  const call = async (route: string, request: any = {}) => {
    const response = { statusCode: 200, body: undefined as any,
      status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await handlers.get(route)!({ params: {}, query: {}, body: {}, ...request }, response);
    return response;
  };
  return { call, tick };
}

async function withFetch(answer: (url: string, init: RequestInit) => Response, run: (calls: { url: string; init: RequestInit }[]) => Promise<void>) {
  const calls: { url: string; init: RequestInit }[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (url: any, init: any) => { calls.push({ url: String(url), init }); return answer(String(url), init); }) as typeof fetch;
  try { await run(calls); } finally { globalThis.fetch = original; }
}

test('a user gets only alerts of projects they can open', async () => {
  await withFetch(() => json({ cursor: 7, alerts: [alert('a1', 'shop'), alert('a2', 'secret')] }), async (calls) => {
    const listed = await harness().call('GET /api/runtime/alerts', { query: { after: '3' } });
    assert.deepEqual(listed.body.alerts.map((item: any) => item.id), ['a1']);
    assert.equal(listed.body.cursor, 7);
    assert.ok(calls[0].url.endsWith('/telemetry/runtime/alerts?after=3'));
    assert.equal((await harness({ user: null }).call('GET /api/runtime/alerts')).statusCode, 401);
    assert.equal((await harness().call('GET /api/runtime/alerts', { query: { after: '1&limit=9' } })).statusCode, 422);
    assert.equal(calls.length, 1);
  });
});

test('another project\'s alert cannot be claimed and looks like a missing one', async () => {
  await withFetch((url) => url.endsWith('/claim') ? json({ claimed: true }) : json(alert('a', url.includes('a2') ? 'secret' : 'shop')), async (calls) => {
    const { call } = harness();
    assert.equal((await call('POST /api/runtime/alerts/:alertId/claim', { params: { alertId: 'a2' } })).statusCode, 404);
    assert.equal(calls.length, 1);
    const claimed = await call('POST /api/runtime/alerts/:alertId/claim', { params: { alertId: 'a1' }, body: { claimer: 'desktop' } });
    assert.deepEqual(claimed.body, { claimed: true });
    assert.deepEqual(JSON.parse(String(calls.at(-1)!.init.body)), { claimer: 'user:alice' });
  });
});

test('only an operator or administrator changes settings or tests the desktop', async () => {
  await withFetch(() => json({ enabled: true }), async (calls) => {
    const { call } = harness({ canChange: false });
    assert.equal((await call('PUT /api/runtime/alert-settings', { body: { enabled: true } })).statusCode, 403);
    assert.equal((await call('POST /api/runtime/alerts/test-desktop')).statusCode, 403);
    assert.equal(calls.length, 0);
    assert.deepEqual((await call('GET /api/runtime/alert-settings')).body, { enabled: true, can_edit: false, desktop: true });
    assert.equal((await harness().call('PUT /api/runtime/alert-settings', { body: { enabled: true } })).body.can_edit, true);
  });
});

test('the desktop shows an alert only after it wins the claim, once', async () => {
  let claimed = false;
  await withFetch((url) => url.includes('/unclaimed') ? json({ alerts: [alert('a1', 'shop'), alert('taken', 'shop')] })
    : url.endsWith('/claim') ? json({ claimed: !url.includes('taken') && !claimed && (claimed = true) }) : json({ detail: 'No desktop.' }, 503), async (calls) => {
    const { tick } = harness();
    await tick(); await tick();
    assert.ok(calls[0].url.endsWith('/alerts/unclaimed?min_age=10&max_age=120'));
    const shown = calls.filter((call) => call.url === 'http://127.0.0.1:47831/notify');
    assert.equal(shown.length, 1);
    assert.deepEqual(JSON.parse(String(shown[0].init.body)), { title: 'GET /orders took 2.4 s', text: 'Project shop' });
    const headers = shown[0].init.headers as Record<string, string>;
    const claims = JSON.parse(Buffer.from(headers.Authorization.split('.')[1], 'base64url').toString());
    assert.equal(claims.operation, 'runtime-notify');
    assert.equal(headers['X-Internal-Secret'], undefined);
  });
});

test('nothing reaches the helper in server mode or while Runtime is off', async () => {
  const before = process.env.APP_DEPLOYMENT_MODE;
  await withFetch(() => json({ alerts: [alert('a1', 'shop')], claimed: true }), async (calls) => {
    await harness({ modules: { off: async () => ({ title: 'Runtime' }) } }).tick();
    process.env.APP_DEPLOYMENT_MODE = 'production';
    try {
      const { call, tick } = harness();
      await tick();
      assert.equal((await call('POST /api/runtime/alerts/test-desktop')).statusCode, 503);
      assert.equal(calls.length, 0);
      assert.equal((await call('GET /api/runtime/alert-settings')).body.desktop, false);
    } finally { if (before === undefined) delete process.env.APP_DEPLOYMENT_MODE; else process.env.APP_DEPLOYMENT_MODE = before; }
  });
});

test('an older or stopped helper is explained', async () => {
  await withFetch(() => json({}, 404), async () => {
    assert.match((await harness().call('POST /api/runtime/alerts/test-desktop')).body.detail, /just up again/);
  });
  await withFetch(() => { throw new Error('refused'); }, async () => {
    assert.match((await harness().call('POST /api/runtime/alerts/test-desktop')).body.detail, /does not answer/);
  });
});
