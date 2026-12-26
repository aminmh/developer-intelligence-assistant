import assert from 'node:assert/strict';
import test from 'node:test';
import { registerSentryRoutes } from '../src/server/sentryRoutes';

// Contract: .archcore/runtime-telemetry/sentry-runtime-evidence.spec.md
const CREDENTIAL = '12345678-1234-5678-1234-567812345678';
const TOKEN = 'sntrys_transient_secret';
const CONNECTION = { base_url: 'https://sentry.io', organization: 'acme', sentry_project: 'pizza-api', credential_id: CREDENTIAL };

function harness(options: { canAccess?: boolean; canOperate?: boolean } = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  const routes = registerSentryRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }),
    canAccessProject: () => options.canAccess ?? true, canOperateProject: () => options.canOperate ?? true,
    syncIntervalMs: 0,
  });
  const response = () => ({ statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } });
  return { handlers, response, routes };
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

test('Sync reads the token from the OS helper, passes it only in X-Sentry-Token and never returns it', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/telemetry/sentry/pizza/connection')) return json({ connection: CONNECTION });
    if (url.endsWith('/code-quality-sentry-use')) {
      assert.equal(JSON.parse(String(init?.body)).target_id, CREDENTIAL);
      return json({ token: TOKEN });
    }
    if (url.endsWith('/telemetry/sentry/pizza/sync?trigger=manual')) {
      assert.equal((init?.headers as Record<string, string>)['X-Sentry-Token'], TOKEN);
      assert.equal(init?.body, undefined);
      return json({ run_id: 'ss_1', status: 'running' }, 202);
    }
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const res = response();
    await handlers.get('POST /api/runtime/projects/:projectId/sentry/sync')!({ params: { projectId: 'pizza' } }, res);
    assert.equal(res.statusCode, 202);
    assert.deepEqual(res.body, { run_id: 'ss_1', status: 'running' });
    assert.equal(JSON.stringify(res.body).includes(TOKEN), false);
  } finally { mock.restore(); }
});

test('Saving a connection stores the token in the helper and never sends it to the Python service', async () => {
  const { handlers, response } = harness();
  let saved: any = null;
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/telemetry/sentry/pizza/connection') && !init?.method) return json({ connection: saved });
    if (url.endsWith('/telemetry/sentry/pizza/connection') && init?.method === 'PUT') {
      assert.equal(String(init.body).includes(TOKEN), false);
      saved = JSON.parse(String(init.body));
      return json({ connection: saved });
    }
    if (url.endsWith('/code-quality-sentry')) {
      const body = JSON.parse(String(init?.body));
      return json(body.action === 'save' ? { saved: true } : { saved: body.target_id === saved.credential_id });
    }
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const missingToken = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/sentry')!({ params: { projectId: 'pizza' },
      body: { organization: 'acme', sentry_project: 'pizza-api' } }, missingToken);
    assert.equal(missingToken.statusCode, 422);

    const res = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/sentry')!({ params: { projectId: 'pizza' },
      body: { organization: 'acme', sentry_project: 'pizza-api', token: TOKEN } }, res);
    assert.equal(res.statusCode, 200);
    assert.deepEqual(res.body.credential, { saved: true });
    assert.equal(saved.base_url, 'https://sentry.io');
    assert.equal(saved.traces_sample_rate, null);
    assert.match(saved.credential_id, /^[0-9a-f-]{36}$/);
    const helperSave = mock.calls.find((call) => call.url.endsWith('/code-quality-sentry') && String(call.init?.body).includes('"save"'));
    assert.ok(helperSave && String(helperSave.init?.body).includes(TOKEN));
    for (const call of mock.calls.filter((c) => c.url.startsWith('http://python-api'))) {
      assert.equal(String(call.init?.body ?? '').includes(TOKEN), false);
    }

    // A new Sentry URL never reuses the old token.
    const moved = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/sentry')!({ params: { projectId: 'pizza' },
      body: { base_url: 'https://sentry.acme.example', organization: 'acme', sentry_project: 'pizza-api' } }, moved);
    assert.equal(moved.statusCode, 422);
  } finally { mock.restore(); }
});

test('A failed token save rolls the connection back', async () => {
  const { handlers, response } = harness();
  const methods: string[] = [];
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/telemetry/sentry/pizza/connection')) {
      methods.push(init?.method || 'GET');
      return init?.method === 'PUT' ? json({ connection: JSON.parse(String(init.body)) }) : json({ connection: null });
    }
    if (url.endsWith('/code-quality-sentry')) return json({ detail: 'Unlock the macOS Keychain, then retry.' }, 423);
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const res = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/sentry')!({ params: { projectId: 'pizza' },
      body: { organization: 'acme', sentry_project: 'pizza-api', token: TOKEN } }, res);
    assert.equal(res.statusCode, 423);
    assert.deepEqual(methods, ['GET', 'PUT', 'DELETE']);
  } finally { mock.restore(); }
});

test('Reads need project access and changes need operator access', async () => {
  const mock = mockFetch(() => { throw new Error('no upstream call expected'); });
  try {
    const viewer = harness({ canOperate: false });
    for (const key of ['PUT /api/runtime/projects/:projectId/sentry', 'DELETE /api/runtime/projects/:projectId/sentry',
      'POST /api/runtime/projects/:projectId/sentry/sync']) {
      const res = viewer.response();
      await viewer.handlers.get(key)!({ params: { projectId: 'pizza' }, body: {} }, res);
      assert.equal(res.statusCode, 403, key);
    }
    const stranger = harness({ canAccess: false });
    for (const key of ['GET /api/runtime/projects/:projectId/sentry', 'GET /api/runtime/projects/:projectId/sentry/issues',
      'GET /api/runtime/projects/:projectId/runs']) {
      const res = stranger.response();
      await stranger.handlers.get(key)!({ params: { projectId: 'pizza' }, query: {} }, res);
      assert.equal(res.statusCode, 403, key);
    }
    assert.equal(mock.calls.length, 0);
  } finally { mock.restore(); }
});

test('Issue and run lists pass only valid filters', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch(() => json({ issues: [], runs: [] }));
  try {
    await handlers.get('GET /api/runtime/projects/:projectId/sentry/issues')!({ params: { projectId: 'pizza' },
      query: { revision_id: 'rev_' + 'a'.repeat(32), limit: '50' } }, response());
    await handlers.get('GET /api/runtime/projects/:projectId/sentry/issues')!({ params: { projectId: 'pizza' },
      query: { revision_id: '../x', limit: '99999' } }, response());
    await handlers.get('GET /api/runtime/projects/:projectId/runs')!({ params: { projectId: 'pizza' },
      query: { type: 'sentry_sync', status: 'running', limit: '5' } }, response());
    await handlers.get('GET /api/runtime/projects/:projectId/runs')!({ params: { projectId: 'pizza' },
      query: { type: 'DROP TABLE', status: 'done' } }, response());
    assert.deepEqual(mock.calls.map((c) => c.url), [
      `http://python-api/telemetry/sentry/pizza/issues?revision_id=rev_${'a'.repeat(32)}&limit=50`,
      'http://python-api/telemetry/sentry/pizza/issues',
      'http://python-api/runs?project_id=pizza&type=sentry_sync&status=running&limit=5',
      'http://python-api/runs?project_id=pizza',
    ]);
  } finally { mock.restore(); }
});

test('The schedule syncs every connected project and skips one whose token cannot be read', async () => {
  const { routes } = harness();
  const synced: string[] = [];
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/telemetry/sentry/connections')) {
      return json({ connections: [{ project_id: 'pizza', credential_id: CREDENTIAL },
        { project_id: 'burger', credential_id: '87654321-4321-8765-4321-876543218765' }] });
    }
    if (url.endsWith('/code-quality-sentry-use')) {
      const body = JSON.parse(String(init?.body));
      return body.project_id === 'pizza' ? json({ token: TOKEN }) : json({ detail: 'No Sentry auth token is saved.' }, 422);
    }
    if (url.includes('/sync?trigger=scheduled')) {
      synced.push(url);
      return json({ run_id: 'ss_2', status: 'running' }, 202);
    }
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    await routes.runScheduledSync();
    assert.deepEqual(synced, ['http://python-api/telemetry/sentry/pizza/sync?trigger=scheduled']);
  } finally { mock.restore(); }
});

test('An out-of-date desktop helper gets a message saying to restart it', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch((url, init) => {
    if (url.endsWith('/telemetry/sentry/pizza/connection')) {
      return init?.method === 'PUT' ? json({ connection: JSON.parse(String(init.body)) }) : json({ connection: null });
    }
    if (url.endsWith('/code-quality-sentry')) return json({ detail: 'Not found.' }, 404);
    throw new Error(`Unexpected request ${url}`);
  });
  try {
    const res = response();
    await handlers.get('PUT /api/runtime/projects/:projectId/sentry')!({ params: { projectId: 'pizza' },
      body: { organization: 'acme', sentry_project: 'pizza-api', token: TOKEN } }, res);
    assert.equal(res.statusCode, 404);
    assert.match(res.body.detail, /Restart it/);
  } finally { mock.restore(); }
});
