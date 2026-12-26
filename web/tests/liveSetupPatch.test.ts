import assert from 'node:assert/strict';
import test from 'node:test';
import { registerFrontendRoutes } from '../src/server/frontendRoutes';

/** The front-end routes with handlers by path, a fake Python service, and a user who may open `allowed` projects. */
function routes(allowed: string[], upstream: (url: string) => { status?: number; body: unknown }) {
  const handlers = new Map<string, (req: any, res: any) => Promise<any>>();
  const app = { get: (path: string, ...chain: Array<(req: any, res: any) => Promise<any>>) => { handlers.set(path, chain.at(-1)!); } };
  registerFrontendRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: 'secret', getUser: () => ({ sub: 'alice' }),
    canAccessProject: (_user, projectId) => allowed.includes(projectId) });
  const original = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => {
    urls.push(url);
    const reply = upstream(url);
    return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
  }) as typeof fetch;
  const call = async (params: Record<string, string>, query: Record<string, string> = {}) => {
    const res = { statusCode: 200, body: undefined as any, headers: {} as Record<string, string>,
      status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; },
      set(name: string, value: string) { this.headers[name.toLowerCase()] = value; return this; },
      type(value: string) { this.headers['content-type'] = value; return this; }, send(body: unknown) { this.body = body; return this; } };
    await handlers.get('/api/projects/:projectId/screens-setup/patch')!({ params, query }, res);
    return res;
  };
  return { call, urls, restore: () => { globalThis.fetch = original; } };
}

const changes = {
  frontend: 'shop-web', backend: { project_id: 'shop-api', how_found: 'contracts', kind: 'symfony' },
  projects: [
    { role: 'frontend', project_id: 'shop-web', commit_sha: 'a'.repeat(40), files: ['src/main.ts'], diff: 'diff --git a/src/main.ts b/src/main.ts\n' },
    { role: 'backend', project_id: 'shop-api', commit_sha: 'b'.repeat(40), files: ['public/index.php'], diff: 'diff --git a/public/index.php b/public/index.php\n' },
  ],
  commands: ['composer update aminmh/developer-assistant-otel-core'], env: { file: '.env.local', lines: ['INDEXER_OTEL_BROWSER=true'] },
  manual: [], notes: [],
};

test('setup changes: the back end only for people who can open it, and patches as downloads', async () => {
  const both = routes(['shop-web', 'shop-api'], () => ({ body: changes }));
  try {
    const json = await both.call({ projectId: 'shop-web' }, { backend: 'shop-api' });
    assert.equal(json.statusCode, 200);
    assert.deepEqual(json.body.projects.map((p: any) => p.role), ['frontend', 'backend']);
    assert.equal(both.urls[0], 'http://python-api/frontend/projects/shop-web/live-setup?backend=shop-api');
    const patch = await both.call({ projectId: 'shop-web' }, { repo: 'backend', format: 'patch' });
    assert.equal(patch.statusCode, 200);
    assert.match(patch.headers['content-disposition'], /attachment; filename="shop-api-live-setup\.patch"/);
    assert.match(String(patch.body), /^diff --git a\/public\/index\.php/);
  } finally { both.restore(); }

  const front = routes(['shop-web'], () => ({ body: changes }));
  try {
    const json = await front.call({ projectId: 'shop-web' });
    assert.deepEqual(json.body.projects.map((p: any) => p.role), ['frontend']);
    assert.equal(json.body.backend_hidden, true);
    assert.ok(!JSON.stringify(json.body).includes('public/index.php'));
    assert.equal((await front.call({ projectId: 'shop-web' }, { repo: 'backend', format: 'patch' })).statusCode, 404);
    assert.equal((await front.call({ projectId: 'other' })).statusCode, 403);
    assert.equal((await front.call({ projectId: 'shop-web' }, { backend: "x'; rm" })).statusCode, 400);
  } finally { front.restore(); }

  // No single back end: the candidates the user can open, so the Live tab can offer a choice.
  const ask = routes(['shop-web', 'api-1'], () => ({ status: 409, body: { detail: 'Name the back end.', candidates: ['api-1', 'api-2'] } }));
  try {
    const res = await ask.call({ projectId: 'shop-web' });
    assert.equal(res.statusCode, 409);
    assert.deepEqual(res.body.candidates, ['api-1']);
  } finally { ask.restore(); }
});
