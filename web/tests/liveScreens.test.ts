import assert from 'node:assert/strict';
import test from 'node:test';
import { registerFrontendRoutes } from '../src/server/frontendRoutes';

/** The front-end routes, with handlers by path, a fake Python service, and a user who may open `allowed` projects. */
function routes(allowed: string[], upstream: (url: string) => unknown) {
  const handlers = new Map<string, (req: any, res: any) => Promise<any>>();
  const app = { get: (path: string, ...chain: Array<(req: any, res: any) => Promise<any>>) => { handlers.set(path, chain.at(-1)!); } };
  registerFrontendRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: 'secret', getUser: () => ({ sub: 'alice' }),
    canAccessProject: (_user, projectId) => allowed.includes(projectId) });
  const original = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => { urls.push(url); return new Response(JSON.stringify(upstream(url))); }) as typeof fetch;
  const call = async (path: string, params: Record<string, string>) => {
    const res = { statusCode: 200, body: undefined as any,
      status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await handlers.get(path)!({ params, query: {} }, res);
    return res;
  };
  return { call, urls, restore: () => { globalThis.fetch = original; } };
}

const TRACE = 'a'.repeat(32);
const view = { available: true, view: { trace_id: TRACE, route: '/orders/:id', backend_project_id: 'shop-api' },
  requests: [{ method: 'GET', route: '/api/orders/{id}' }, { method: 'GET', route: '/api/me' }] };

test("a view's back-end requests are shown only to people who can open that back end", async () => {
  const front = routes(['shop-web'], () => view);
  try {
    const hidden = await front.call('/api/projects/:projectId/screens/:traceId', { projectId: 'shop-web', traceId: TRACE });
    assert.equal(hidden.statusCode, 200);
    assert.deepEqual(hidden.body.requests, []);
    assert.equal(hidden.body.requests_hidden, 2);
    assert.match(hidden.body.requests_hidden_reason, /back-end project/);
    assert.ok(!JSON.stringify(hidden.body).includes('/api/orders'));
  } finally { front.restore(); }

  const both = routes(['shop-web', 'shop-api'], () => view);
  try {
    const shown = await both.call('/api/projects/:projectId/screens/:traceId', { projectId: 'shop-web', traceId: TRACE });
    assert.equal(shown.body.requests.length, 2);
    assert.equal(shown.body.requests_hidden, undefined);
  } finally { both.restore(); }

  const own = routes(['shop'], () => ({ ...view, view: { ...view.view, backend_project_id: 'shop' } }));
  try {
    const mine = await own.call('/api/projects/:projectId/screens/:traceId', { projectId: 'shop', traceId: TRACE });
    assert.equal(mine.body.requests.length, 2);
  } finally { own.restore(); }
});

test('setup status lists only the untagged back ends the user can open', async () => {
  const status = { available: true, views: 0, named: 0, with_fcp: 0, last_seen: null, window_hours: 24,
    untagged: [{ backend_project_id: 'shop-api', views: 7 }, { backend_project_id: 'secret-api', views: 3 }] };
  const front = routes(['shop-web', 'shop-api'], () => status);
  try {
    const res = await front.call('/api/projects/:projectId/screens-setup', { projectId: 'shop-web' });
    assert.equal(res.statusCode, 200);
    assert.deepEqual(res.body.untagged.map((row: any) => row.backend_project_id), ['shop-api']);
    assert.equal(front.urls[0], 'http://python-api/telemetry/runtime/projects/shop-web/screens-setup');
    assert.equal((await front.call('/api/projects/:projectId/screens-setup', { projectId: 'other' })).statusCode, 403);
  } finally { front.restore(); }
});
