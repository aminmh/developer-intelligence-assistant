import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { githubRepository, registerIdeApi, registerIdeTokenRoutes, repositoryIdentity } from '../src/server/ideRoutes';

const ORIGIN = 'http://localhost:3000';
const EVENT = 'ce_' + 'b'.repeat(32);
const SOURCE = 'cs_' + 'a'.repeat(32);
const VERSION = 'cv_' + 'c'.repeat(32);

type Handler = (...args: any[]) => any;

function setup(access: string[], { tokenUser = { sub: 'alice' } as Record<string, any> | null, admin = [] as string[],
  operate = [] as string[] } = {}) {
  const routes = new Map<string, Handler>();
  let middleware: Handler | undefined;
  const tokens: any[] = [];
  const app = {
    use: (_path: string, handler: Handler) => { middleware = handler; },
    ...Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
      (route: string, ...handlers: Handler[]) => routes.set(`${method.toUpperCase()} ${route}`, handlers.at(-1)!)])),
  };
  const deps = {
    apiUrl: 'http://python-api', internalSecret: 's'.repeat(40), webOrigin: ORIGIN,
    userForToken: (header: string | undefined) => (header === 'Bearer good' ? tokenUser : null),
    canAccessProject: (_user: unknown, projectId: string) => access.includes(projectId),
    getUser: () => ({ sub: 'alice' }),
    createToken: (_user: unknown, name: string) => {
      const row = { token_id: 'f'.repeat(24), name, created_at: '', expires_at: '', last_used_at: null };
      tokens.push(row);
      return { token: 'ide_secret', row };
    },
    listTokens: () => tokens,
    revokeToken: (_user: unknown, tokenId: string) => tokens.some((row) => row.token_id === tokenId),
    canManageProject: (_user: unknown, projectId: string) => admin.includes(projectId),
    canOperateProject: (_user: unknown, projectId: string) => operate.includes(projectId),
    issueTeammateToken: (_user: unknown, teammate: string, projects: string[]) => {
      const row = { token_id: 'e'.repeat(24), name: teammate, created_at: '', expires_at: '', last_used_at: null, kind: 'teammate' as const, projects };
      tokens.push(row);
      return { token: 'ide_teammate', row };
    },
    issueCiToken: (_user: unknown, projectId: string) => {
      const row = { token_id: 'd'.repeat(24), name: `CI for ${projectId}`, created_at: '', expires_at: '', last_used_at: null, kind: 'ci' as const, projects: [projectId] };
      tokens.push(row);
      return { token: 'ide_ci', row };
    },
  };
  registerIdeApi(app as any, deps);
  registerIdeTokenRoutes(app as any, deps);
  const response = () => ({ statusCode: 200, body: undefined as any, locals: {} as Record<string, unknown>,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; },
    on() { /* the client stays connected */ }, set() { /* not checked here */ }, flushHeaders() { /* not checked here */ },
    write: () => true, end() { /* nothing to close */ } });
  /** Run the token middleware (for /api/ide routes) and then the route handler. */
  const call = async (route: string, req: Record<string, any> = {}) => {
    const res = response();
    const headers: Record<string, string> = { authorization: 'Bearer good', origin: ORIGIN, ...(req.headers || {}) };
    const request = { method: route.split(' ')[0], params: {}, query: {}, body: {}, ...req, get: (name: string) => headers[name.toLowerCase()] };
    let passed = !route.includes('/api/ide/');
    if (!passed) await middleware!(request, res, () => { passed = true; });
    if (passed) await routes.get(route)!(request, res);
    return res;
  };
  return { call };
}

async function withPython(handler: (url: string, init?: RequestInit) => unknown, run: (calls: string[]) => Promise<void>) {
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    calls.push(`${init?.method || 'GET'} ${url}`);
    assert.equal((init?.headers as Record<string, string>)['X-Internal-Secret'], 's'.repeat(40));
    return new Response(JSON.stringify(handler(url, init) ?? {}), { status: 200 });
  }) as typeof fetch;
  try { await run(calls); } finally { globalThis.fetch = original; }
}

test('git remotes are reduced to GitHub owner/name', () => {
  for (const remote of ['https://github.com/acme/shop-web.git', 'git@github.com:acme/shop-web.git',
    'ssh://git@github.com/acme/shop-web', 'https://token@github.com/acme/shop-web/']) {
    assert.equal(githubRepository(remote), 'acme/shop-web');
  }
  assert.equal(githubRepository('https://gitlab.com/acme/shop-web.git'), null);
  assert.equal(githubRepository('acme/shop-web'), null);
});

test('IDE routes need a valid token', async () => {
  const { call } = setup(['web']);
  await withPython(() => ({}), async (calls) => {
    const res = await call('GET /api/ide/projects/:projectId/events', { params: { projectId: 'web' }, headers: { authorization: 'Bearer bad' } });
    assert.equal(res.statusCode, 401);
    assert.equal(calls.length, 0);
  });
});

test('events are read as the token owner, only for projects the owner can access', async () => {
  const { call } = setup(['web']);
  await withPython(() => ({ events: [] }), async (calls) => {
    assert.equal((await call('GET /api/ide/projects/:projectId/events', { params: { projectId: 'admin' } })).statusCode, 403);
    assert.equal((await call('GET /api/ide/projects/:projectId/events', { params: { projectId: '../x' } })).statusCode, 400);
    assert.equal(calls.length, 0);
    const ok = await call('GET /api/ide/projects/:projectId/events', { params: { projectId: 'web' }, query: { after: '12', user_id: 'mallory' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, ['GET http://python-api/contracts/projects/web/events?after=12&limit=50&user_id=alice&wait=0']);
  });
});

test('only clients that ask for updates get changes whose AI review is still running', async () => {
  const { call } = setup(['web']);
  await withPython(() => ({ events: [] }), async (calls) => {
    for (const updates of ['1', '0', undefined, ['1', '1']]) {
      await call('GET /api/ide/projects/:projectId/events', { params: { projectId: 'web' }, query: { updates } });
      await call('GET /api/ide/events/stream', { query: { projects: 'web', updates } });
    }
    assert.deepEqual(calls.map((row) => /updates=1/.test(row)), [true, true, false, false, false, false, false, false]);
    assert.match(calls[1], /events\/stream\?projects=web&updates=1$/);
  });
});

test('acknowledging records the token owner, never a user from the request', async () => {
  const { call } = setup(['web']);
  const bodies: unknown[] = [];
  await withPython((_url, init) => { bodies.push(JSON.parse(String(init?.body))); return { acknowledged: true }; }, async (calls) => {
    assert.equal((await call('POST /api/ide/projects/:projectId/events/:eventId/ack',
      { params: { projectId: 'web', eventId: 'nope' } })).statusCode, 400);
    const ok = await call('POST /api/ide/projects/:projectId/events/:eventId/ack',
      { params: { projectId: 'web', eventId: EVENT }, body: { user_id: 'mallory' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, [`POST http://python-api/contracts/projects/web/events/${EVENT}/ack`]);
    assert.deepEqual(bodies, [{ user_id: 'alice' }]);
  });
});

test('workspace matching only returns accessible projects of the same repository', async () => {
  const { call } = setup(['web', 'web-staging']);
  await withPython(() => ({ sources: [
    { project_id: 'web', repository: 'Acme/Shop-Web' }, { project_id: 'web-private', repository: 'acme/shop-web' },
    { project_id: 'web-staging', repository: 'acme/shop-web' }, { project_id: 'api', repository: 'acme/shop-api' }] }), async () => {
    const res = await call('GET /api/ide/projects/match', { query: { remote: 'git@github.com:acme/shop-web.git' } });
    assert.deepEqual(res.body, { repository: 'acme/shop-web', projects: ['web', 'web-staging'] });
  });
});

test('code generation needs access to a project that owns or consumes the contract', async () => {
  const { call } = setup(['web']);
  const route = 'POST /api/ide/contracts/sources/:sourceId/versions/:versionId/generate';
  await withPython((url) => (url.endsWith(`/sources/${SOURCE}`)
    ? { source: { project_id: 'backend', attachments: [{ project_id: 'other' }] } } : { files: [] }), async (calls) => {
    assert.equal((await call(route, { params: { sourceId: SOURCE, versionId: VERSION } })).statusCode, 404);
    assert.equal(calls.length, 1);
  });
  await withPython((url) => (url.endsWith(`/sources/${SOURCE}`)
    ? { source: { project_id: 'backend', attachments: [{ project_id: 'web' }] } } : { files: [] }), async (calls) => {
    const ok = await call(route, { params: { sourceId: SOURCE, versionId: VERSION }, body: { target: 'vue' } });
    assert.equal(ok.statusCode, 200);
    assert.equal(calls[1], `POST http://python-api/contracts/sources/${SOURCE}/versions/${VERSION}/generate`);
  });
});

test('the event stream refuses projects the owner cannot access', async () => {
  const { call } = setup(['web']);
  assert.equal((await call('GET /api/ide/events/stream', { query: { projects: 'web,admin' } })).statusCode, 403);
  assert.equal((await call('GET /api/ide/events/stream', { query: { projects: '' } })).statusCode, 400);
});

test('token management requires the application origin for changes', async () => {
  const { call } = setup(['web']);
  assert.equal((await call('POST /api/ide-tokens', { headers: { origin: 'http://evil' }, body: { name: 'x' } })).statusCode, 403);
  const created = await call('POST /api/ide-tokens', { body: { name: 'Laptop' } });
  assert.equal(created.body.token, 'ide_secret');
  assert.equal((await call('GET /api/ide-tokens')).body.tokens.length, 1);
  assert.equal((await call('DELETE /api/ide-tokens/:tokenId', { params: { tokenId: 'zz' } })).statusCode, 400);
  assert.equal((await call('DELETE /api/ide-tokens/:tokenId', { params: { tokenId: 'f'.repeat(24) } })).statusCode, 200);
});

test('stored tokens verify, expire, and revoke', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ide-tokens-'));
  process.env.AUTH_STORE_PATH = path.join(dir, 'auth-store.json');
  const auth = await import('../src/server/oidcAuth');
  const alice = { sub: 'alice', name: 'Alice' };
  const { token, row } = auth.authCreateIdeToken(alice, 'Laptop');
  assert.match(token, /^ide_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$/);
  assert.equal(JSON.stringify(auth.authStoreSnapshot()).includes(token), false, 'only a hash is stored');
  assert.equal(auth.authUserForIdeToken(`Bearer ${token}`)?.sub, 'alice');
  assert.equal(auth.authUserForIdeToken(`Bearer ${token.slice(0, -1)}x`), null);
  assert.equal(auth.authUserForIdeToken(token), null);
  assert.equal(auth.authRevokeIdeToken({ sub: 'mallory' }, row.token_id), false);
  assert.equal(auth.authRevokeIdeToken(alice, row.token_id), true);
  assert.equal(auth.authUserForIdeToken(`Bearer ${token}`), null);
  fs.rmSync(dir, { recursive: true, force: true });
});

test('issuing a teammate token needs administrator access to every project it names', async () => {
  const { call } = setup(['web', 'admin'], { admin: ['web'] });
  const route = 'POST /api/ide-tokens/teammates';
  assert.equal((await call(route, { headers: { origin: 'http://evil' }, body: { teammate: 'Sara', projects: ['web'] } })).statusCode, 403);
  assert.equal((await call(route, { body: { teammate: '', projects: ['web'] } })).statusCode, 400);
  assert.equal((await call(route, { body: { teammate: 'Sara', projects: [] } })).statusCode, 400);
  assert.equal((await call(route, { body: { teammate: 'Sara', projects: ['../x'] } })).statusCode, 400);
  const refused = await call(route, { body: { teammate: 'Sara', projects: ['web', 'admin'] } });
  assert.equal(refused.statusCode, 403);
  assert.match(refused.body.detail, /admin/);
  const ok = await call(route, { body: { teammate: 'Sara', projects: ['web', 'web'] } });
  assert.equal(ok.statusCode, 200);
  assert.deepEqual(ok.body.row.projects, ['web']);
});

test('a teammate token tells the extension its projects', async () => {
  const { call } = setup(['web'], { tokenUser: { sub: 'ide-teammate:x', name: 'Sara', projects: ['web', 'gone'], issued_by: { sub: 'alice' } } });
  const me = await call('GET /api/ide/me');
  assert.deepEqual(me.body.projects, ['web'], 'projects the token can no longer read are left out');
  const personal = setup(['web']);
  assert.equal((await personal.call('GET /api/ide/me')).body.projects, null);
});

test('teammate tokens are scoped, revocable by their issuer, and listed for the issuer', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ide-teammates-'));
  process.env.AUTH_STORE_PATH = path.join(dir, 'auth-store.json');
  const auth = await import('../src/server/oidcAuth');
  const alice = { sub: 'alice-teammates' };
  const { token, row } = auth.authIssueTeammateToken(alice, 'Sara (front end)', ['web', 'web', 'admin']);
  assert.equal(row.kind, 'teammate');
  assert.deepEqual(row.projects, ['admin', 'web']);
  const user = auth.authUserForIdeToken(`Bearer ${token}`)!;
  assert.equal(user.sub, `ide-teammate:${row.token_id}`);
  assert.deepEqual(user.projects, ['admin', 'web']);
  assert.equal(user.issued_by?.sub, 'alice-teammates');
  assert.deepEqual(auth.authListIdeTokens(alice).map((r) => r.token_id), [row.token_id]);
  assert.equal(auth.authListIdeTokens({ sub: `ide-teammate:${row.token_id}` }).length, 0, 'the teammate does not manage it');
  assert.equal(auth.authRevokeIdeToken({ sub: 'mallory' }, row.token_id), false);
  assert.equal(auth.authRevokeIdeToken(alice, row.token_id), true);
  assert.equal(auth.authUserForIdeToken(`Bearer ${token}`), null);
  fs.rmSync(dir, { recursive: true, force: true });
});


test('remotes on other hosts match by host and path, as Git sources store them', () => {
  assert.equal(repositoryIdentity('ssh://git@gitlab.birad.example:2222/skiplanner/skiplanner-api.git'),
    'gitlab.birad.example/skiplanner/skiplanner-api');
  assert.equal(repositoryIdentity('https://GitLab.example.test/Group/Sub/App.git'), 'gitlab.example.test/group/sub/app');
  assert.equal(repositoryIdentity('git@gitlab.example.test:group/app.git'), 'gitlab.example.test/group/app');
  assert.equal(repositoryIdentity('git@github.com:acme/shop-web.git'), 'acme/shop-web');
  assert.equal(repositoryIdentity('not a remote'), null);
});

test('drafts need a personal token of a project operator, a contract id, and at most 2 MB', async () => {
  const route = 'POST /api/ide/projects/:projectId/contracts/:sourceId/drafts';
  const params = { projectId: 'backend', sourceId: SOURCE };
  const body = { content: 'openapi: 3.0.3', branch: 'feature/x', base_commit: 'd'.repeat(40) };
  await withPython(() => ({ event: { kind: 'draft' } }), async (calls) => {
    const viewer = setup(['backend']);
    assert.equal((await viewer.call(route, { params, body })).statusCode, 403);
    const teammate = setup(['backend'], { operate: ['backend'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['backend'] } });
    assert.equal((await teammate.call(route + '/preview', { params, body })).statusCode, 403);
    const operator = setup(['backend'], { operate: ['backend'], tokenUser: { sub: 'alice', name: 'Alice' } });
    assert.equal((await operator.call(route, { params: { ...params, sourceId: 'nope' }, body })).statusCode, 400);
    assert.equal((await operator.call(route, { params, body: {} })).statusCode, 400);
    assert.equal((await operator.call(route, { params, body: { content: 'x'.repeat(2 * 1024 * 1024 + 1) } })).statusCode, 413);
    assert.equal(calls.length, 0);
    const shared = await operator.call(route, { params, body });
    assert.equal(shared.statusCode, 200);
    assert.deepEqual(calls, [`POST http://python-api/contracts/projects/backend/sources/${SOURCE}/drafts`]);
    const preview = await operator.call(route + '/preview', { params, body });
    assert.equal(preview.statusCode, 200);
    assert.equal(calls.at(-1), `POST http://python-api/contracts/projects/backend/sources/${SOURCE}/drafts/preview`);
  });
  await withPython((_url, init) => JSON.parse(String(init?.body)), async () => {
    const operator = setup(['backend'], { operate: ['backend'], tokenUser: { sub: 'alice', name: 'Alice' } });
    const echoed = (await operator.call(route, { params, body })).body;
    assert.deepEqual(echoed.author, { id: 'alice', name: 'Alice' });
    assert.equal(echoed.branch, 'feature/x');
    assert.equal(echoed.base_commit, 'd'.repeat(40));
  });
});

test('ide token reads gate but cannot start for a teammate', async () => {
  const route = 'GET /api/ide/projects/:projectId/release-gate';
  const sha = 'b'.repeat(40);
  const gate = async (setupOptions: Parameters<typeof setup>[1],
    query: Record<string, string> = { candidate: sha, environment: 'production' }, projectId = 'shop') => {
    const seen: Array<{ url: string; headers: Record<string, string> }> = [];
    let res: any;
    await withPython((url, init) => {
      seen.push({ url, headers: init?.headers as Record<string, string> });
      return { outcome: 'incomplete', reason: 'check_running' };
    }, async () => { res = await setup(['shop'], setupOptions).call(route, { params: { projectId }, query }); });
    return { res, seen };
  };

  // An operator's personal token reads the gate and may start a check; the user is the token's owner.
  const own = await gate({ operate: ['shop'] });
  assert.equal(own.res.statusCode, 200);
  assert.equal(own.res.body.outcome, 'incomplete');
  assert.equal(own.seen.length, 1);
  assert.match(own.seen[0].url, /\/projects\/shop\/release-gate\?candidate=b{40}&environment=production$/);
  assert.equal(own.seen[0].headers['X-User-Id'], 'alice');
  assert.equal(own.seen[0].headers['X-Release-Can-Start'], 'true');

  // A teammate token, or a reader without operator access, reads only: it never starts a check.
  const teammate = await gate({ operate: ['shop'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['shop'] } });
  assert.equal(teammate.res.statusCode, 200);
  assert.equal(teammate.seen[0].headers['X-Release-Can-Start'], undefined);
  const reader = await gate({});
  assert.equal(reader.seen[0].headers['X-Release-Can-Start'], undefined);

  // Clause 17: project access is re-checked, and exact commits and an environment are required.
  assert.equal((await gate({}, undefined, 'other')).res.statusCode, 403);
  for (const query of [{ candidate: 'main', environment: 'production' }, { candidate: sha, environment: 'prod env' },
    { candidate: sha, environment: 'production', baseline: 'HEAD' }, { environment: 'production' }]) {
    const bad = await gate({}, query as Record<string, string>);
    assert.equal(bad.res.statusCode, 400);
    assert.equal(bad.seen.length, 0);
  }
  const withBaseline = await gate({}, { candidate: sha, environment: 'production', baseline: 'a'.repeat(40) });
  assert.match(withBaseline.seen[0].url, /&baseline=a{40}$/);
});

test('contract update proposals need a personal token of a project operator', async () => {
  const route = 'POST /api/ide/projects/:projectId/events/:eventId/contract-patch';
  const params = { projectId: 'backend', eventId: EVENT };
  await withPython(() => ({ patch_yaml: 'paths: {}' }), async (calls) => {
    assert.equal((await setup(['backend']).call(route, { params })).statusCode, 403);
    const teammate = setup(['backend'], { operate: ['backend'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['backend'] } });
    assert.equal((await teammate.call(route, { params })).statusCode, 403);
    assert.equal(calls.length, 0);
    const operator = setup(['backend'], { operate: ['backend'] });
    assert.equal((await operator.call(route, { params })).statusCode, 200);
    assert.deepEqual(calls, [`POST http://python-api/contracts/projects/backend/events/${EVENT}/contract-patch`]);
  });
});

// --- project CI tokens (release gate Phase 4: T13, T14) ------------------------------------------

const CI_USER = { sub: 'ide-ci:' + 'd'.repeat(24), name: 'CI for shop', ci: true, projects: ['shop'], issued_by: { sub: 'alice' } };

test('ci token reaches only the gate, project matching and baselines', async () => {
  // F9: every other /api/ide route refuses a CI token before it runs.
  const { call } = setup(['shop'], { tokenUser: CI_USER });
  for (const [route, path, method] of [['GET /api/ide/me', '/me', 'GET'],
    ['GET /api/ide/projects/:projectId/events', '/projects/shop/events', 'GET'],
    ['GET /api/ide/projects/:projectId/contracts', '/projects/shop/contracts', 'GET']] as const) {
    const res = await call(route, { method, path, params: { projectId: 'shop' } });
    assert.equal(res.statusCode, 403, route);
    assert.match(res.body.detail, /CI token/);
  }
  await withPython(() => ({ repository: 'acme/shop', projects: [] , sources: [] }), async () => {
    const match = await call('GET /api/ide/projects/match', { method: 'GET', path: '/projects/match', query: { remote: 'x' } });
    assert.equal(match.statusCode, 200);
  });
});

test('issuing a ci token needs administrator access to its project', async () => {
  const route = 'POST /api/ide-tokens/ci';
  const { call } = setup(['shop'], { admin: ['shop'] });
  assert.equal((await call(route, { headers: { origin: 'http://evil' }, body: { project: 'shop' } })).statusCode, 403);
  assert.equal((await call(route, { body: { project: '../x' } })).statusCode, 400);
  assert.equal((await call(route, { body: { project: 'other' } })).statusCode, 403);
  const ok = await call(route, { body: { project: 'shop' } });
  assert.equal(ok.statusCode, 200);
  assert.equal(ok.body.row.kind, 'ci');
  assert.deepEqual(ok.body.row.projects, ['shop']);
});

test('ci tokens are scoped to one project and revocable by its administrators', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ide-ci-'));
  process.env.AUTH_STORE_PATH = path.join(dir, 'auth-store.json');
  const auth = await import('../src/server/oidcAuth');
  const alice = { sub: 'alice-ci' };
  const { token, row } = auth.authIssueCiToken(alice, 'shop');
  assert.equal(row.kind, 'ci');
  const user = auth.authUserForIdeToken(`Bearer ${token}`)!;
  assert.equal(user.sub, `ide-ci:${row.token_id}`);
  assert.equal(user.ci, true);
  assert.deepEqual(user.projects, ['shop']);
  assert.equal(user.issued_by?.sub, 'alice-ci');
  const adminOfShop = (projectId: string) => projectId === 'shop';
  assert.deepEqual(auth.authListIdeTokens({ sub: 'bob-ci' }, adminOfShop).map((r) => r.token_id), [row.token_id],
    'another administrator of the project sees it');
  assert.equal(auth.authListIdeTokens({ sub: 'carol-ci' }).length, 0);
  assert.equal(auth.authRevokeIdeToken({ sub: 'carol-ci' }, row.token_id), false);
  assert.equal(auth.authRevokeIdeToken({ sub: 'bob-ci' }, row.token_id, adminOfShop), true);
  assert.equal(auth.authUserForIdeToken(`Bearer ${token}`), null);
  fs.rmSync(dir, { recursive: true, force: true });
});

test('ci token starts checks while its issuer operates the project', async () => {
  const route = 'GET /api/ide/projects/:projectId/release-gate';
  const query = { candidate: 'b'.repeat(40), environment: 'production' };
  for (const [operate, expected] of [[['shop'], 'true'], [[], undefined]] as const) {
    const seen: Record<string, string>[] = [];
    await withPython((_url, init) => { seen.push(init?.headers as Record<string, string>); return { outcome: 'pass' }; }, async () => {
      const res = await setup(['shop'], { tokenUser: CI_USER, operate: [...operate] })
        .call(route, { method: 'GET', path: '/projects/shop/release-gate', params: { projectId: 'shop' }, query });
      assert.equal(res.statusCode, 200);
    });
    assert.equal(seen[0]['X-Release-Can-Start'], expected);
  }
});

test('ci token records the deployed commit', async () => {
  // Clause 23: the commit, the token and its creator are recorded; only a CI token may do it from outside.
  const route = 'PUT /api/ide/projects/:projectId/release-baselines/:environment';
  const params = { projectId: 'shop', environment: 'production' };
  const body = { commit_sha: 'a'.repeat(40), user: 'mallory' };
  const sent: Array<{ url: string; method?: string; headers: Record<string, string>; body: any }> = [];
  await withPython((url, init) => {
    sent.push({ url, method: init?.method, headers: init?.headers as Record<string, string>, body: JSON.parse(String(init?.body)) });
    return { commit_sha: 'a'.repeat(40) };
  }, async () => {
    for (const tokenUser of [{ sub: 'alice' }, { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['shop'] }]) {
      const refused = await setup(['shop'], { tokenUser, operate: ['shop'] }).call(route, { method: 'PUT', params, body });
      assert.equal(refused.statusCode, 403);
    }
    const ci = setup(['shop'], { tokenUser: CI_USER });
    const path = '/projects/shop/release-baselines/production';
    assert.equal((await ci.call(route, { method: 'PUT', path, params: { ...params, environment: 'prod env' }, body })).statusCode, 400);
    assert.equal((await ci.call(route, { method: 'PUT', path, params, body: { commit_sha: 'main' } })).statusCode, 400);
    assert.equal((await ci.call(route, { method: 'PUT', path, params: { ...params, projectId: 'other' }, body })).statusCode, 403);
    assert.equal(sent.length, 0);
    const recorded = await ci.call(route, { method: 'PUT', path, params, body });
    assert.equal(recorded.statusCode, 200);
  });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].url, 'http://python-api/projects/shop/release-baselines/production');
  assert.equal(sent[0].method, 'PUT');
  assert.deepEqual(sent[0].body, { commit_sha: 'a'.repeat(40) });
  assert.equal(sent[0].headers['X-User-Id'], `ide-ci:${'d'.repeat(24)} via alice`);
});

// --- agent change verification (.archcore/regression/agent-change-verification.spec.md clause 21) ---

const VERIFICATION = 'ver_' + 'a'.repeat(32);

test('only a personal token of a project operator starts a verification, with documented fields only', async () => {
  const route = 'POST /api/ide/projects/:projectId/verifications';
  const params = { projectId: 'backend' };
  const sent: any[] = [];
  await withPython((_url, init) => { sent.push(JSON.parse(String(init?.body))); return { verification_id: VERIFICATION, verdict: 'incomplete' }; },
    async (calls) => {
      assert.equal((await setup(['backend']).call(route, { params })).statusCode, 403);  // reader only
      const teammate = setup(['backend'], { operate: ['backend'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['backend'] } });
      assert.equal((await teammate.call(route, { params })).statusCode, 403);
      const operator = setup(['backend'], { operate: ['backend'] });
      assert.equal((await operator.call(route, { params, body: { candidate: '../x' } })).statusCode, 400);
      assert.equal((await operator.call(route, { params, body: { base_revision_id: 'main' } })).statusCode, 400);
      assert.equal(calls.length, 0);
      const ok = await operator.call(route, { params, body: { intent: { contract: 'none' }, extra: 'dropped' } });
      assert.equal(ok.statusCode, 200);
      assert.deepEqual(calls, ['POST http://python-api/projects/backend/verifications']);
      assert.deepEqual(sent[0], { candidate_revision_id: 'working_tree', intent: { contract: 'none' } });
      await operator.call(route, { params, body: { candidate: 'f'.repeat(40), intent: [1] } });
      assert.deepEqual(sent[1], { candidate_revision_id: 'f'.repeat(40) });  // a non-object intent is dropped
    });
});

test('a project reader reads a verification; a CI token cannot reach verifications', async () => {
  const route = 'GET /api/ide/projects/:projectId/verifications/:verificationId';
  await withPython(() => ({ verification_id: VERIFICATION, verdict: 'pass' }), async (calls) => {
    const reader = setup(['backend']);
    const res = await reader.call(route, { params: { projectId: 'backend', verificationId: VERIFICATION } });
    assert.equal(res.statusCode, 200);
    assert.equal(res.body.verdict, 'pass');
    assert.equal((await reader.call(route, { params: { projectId: 'backend', verificationId: 'x' } })).statusCode, 400);
    assert.equal((await reader.call(route, { params: { projectId: 'other', verificationId: VERIFICATION } })).statusCode, 403);
    assert.deepEqual(calls, [`GET http://python-api/projects/backend/verifications/${VERIFICATION}`]);
  });
  const ci = setup(['shop'], { tokenUser: CI_USER });
  const refused = await ci.call('POST /api/ide/projects/:projectId/verifications',
    { method: 'POST', path: '/projects/shop/verifications', params: { projectId: 'shop' } });
  assert.equal(refused.statusCode, 403);
});

test('a project reader predicts impact; only an operator uploads test results', async () => {
  const predictRoute = 'POST /api/ide/projects/:projectId/impact-predictions';
  const sent: any[] = [];
  await withPython((_url, init) => { sent.push(JSON.parse(String(init?.body))); return { prediction_id: 'prd_x' }; }, async (calls) => {
    const reader = setup(['backend']);
    assert.equal((await reader.call(predictRoute, { params: { projectId: 'backend' }, body: {} })).statusCode, 400);
    assert.equal((await reader.call(predictRoute, { params: { projectId: 'backend' }, body: { symbols: ['x'.repeat(501)] } })).statusCode, 400);
    assert.equal((await reader.call(predictRoute, { params: { projectId: 'backend' }, body: { revision: '../x', paths: ['src'] } })).statusCode, 400);
    const ok = await reader.call(predictRoute, { params: { projectId: 'backend' }, body: { paths: ['src/Order.php'], extra: 1 } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(sent[0], { paths: ['src/Order.php'] });
    assert.deepEqual(calls, ['POST http://python-api/projects/backend/impact-predictions']);
  });
  const uploadRoute = 'POST /api/ide/projects/:projectId/verifications/:verificationId/test-results';
  const params = { projectId: 'backend', verificationId: VERIFICATION };
  await withPython(() => ({ verdict: 'pass' }), async (calls) => {
    assert.equal((await setup(['backend']).call(uploadRoute, { params, body: { junit_xml: '<testsuite/>' } })).statusCode, 403);
    const operator = setup(['backend'], { operate: ['backend'] });
    assert.equal((await operator.call(uploadRoute, { params, body: {} })).statusCode, 400);
    assert.equal((await operator.call(uploadRoute, { params, body: { junit_xml: 'x'.repeat(5 * 1024 * 1024 + 1) } })).statusCode, 413);
    assert.equal(calls.length, 0);
    assert.equal((await operator.call(uploadRoute, { params, body: { junit_xml: '<testsuite/>' } })).statusCode, 200);
    assert.deepEqual(calls, [`POST http://python-api/projects/backend/verifications/${VERIFICATION}/test-results`]);
  });
});

// --- project knowledge for coding agents -------------------------------------------------------------

const ATTACHMENT = 'ca_' + 'e'.repeat(32);
const REVISION = 'rev_' + 'f'.repeat(32);

test('a project reader reads the UI map, with its query checked, and a teammate token may too', async () => {
  const route = 'GET /api/ide/projects/:projectId/ui-map';
  await withPython(() => ({ framework: 'vue', routes: [] }), async (calls) => {
    const reader = setup(['web']);
    assert.equal((await reader.call(route, { params: { projectId: 'other' } })).statusCode, 403);
    assert.equal((await reader.call(route, { params: { projectId: 'web' }, query: { revision_id: 'latest' } })).statusCode, 400);
    assert.equal((await reader.call(route, { params: { projectId: 'web' }, query: { app: '../etc' } })).statusCode, 400);
    assert.equal(calls.length, 0);
    const ok = await reader.call(route, { params: { projectId: 'web' }, query: { revision_id: REVISION, app: 'apps/admin' } });
    assert.equal(ok.statusCode, 200);
    assert.equal(ok.body.framework, 'vue');
    assert.equal(calls[0], `GET http://python-api/frontend/projects/web/ui-map?revision_id=${REVISION}&app=apps%2Fadmin`);
    const teammate = setup(['web'], { tokenUser: { sub: 'ide-teammate:x', projects: ['web'], issued_by: { sub: 'alice' } } });
    assert.equal((await teammate.call(route, { params: { projectId: 'web' } })).statusCode, 200);
  });
  const ci = setup(['web'], { tokenUser: CI_USER });
  assert.equal((await ci.call(route, { method: 'GET', path: '/projects/web/ui-map', params: { projectId: 'web' } })).statusCode, 403);
});

test('conformance is read per attachment of an accessible project', async () => {
  const route = 'GET /api/ide/projects/:projectId/contracts/attachments/:attachmentId/conformance';
  await withPython(() => ({ check: 'consumer', findings: [] }), async (calls) => {
    const reader = setup(['web']);
    assert.equal((await reader.call(route, { params: { projectId: 'web', attachmentId: 'ca_x' } })).statusCode, 400);
    assert.equal((await reader.call(route, { params: { projectId: 'other', attachmentId: ATTACHMENT } })).statusCode, 403);
    assert.equal(calls.length, 0);
    assert.equal((await reader.call(route, { params: { projectId: 'web', attachmentId: ATTACHMENT } })).statusCode, 200);
    assert.equal(calls[0], `GET http://python-api/contracts/projects/web/attachments/${ATTACHMENT}/conformance`);
  });
});

test('consumers of an operation leave out projects the caller cannot read', async () => {
  const route = 'GET /api/ide/projects/:projectId/contracts/consumers';
  const answer = { sources: [{ source_id: SOURCE }], consumers: [
    { project_id: 'web', components: [{ name: 'OrderRow' }] }, { project_id: 'secret-admin', components: [{ name: 'X' }] }] };
  await withPython(() => answer, async (calls) => {
    const reader = setup(['backend', 'web']);
    for (const query of [{ method: 'FETCH', path: '/orders' }, { method: 'GET', path: 'orders' }, { method: 'GET' },
      { method: 'GET', path: '/orders', source_id: 'cs_x' }]) {
      assert.equal((await reader.call(route, { params: { projectId: 'backend' }, query })).statusCode, 400);
    }
    assert.equal(calls.length, 0);
    const ok = await reader.call(route, { params: { projectId: 'backend' }, query: { method: 'get', path: '/orders/{id}' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(ok.body.consumers.map((row: any) => row.project_id), ['web']);
    assert.ok(!JSON.stringify(ok.body).includes('secret-admin'));
    assert.equal(calls[0], 'GET http://python-api/contracts/projects/backend/consumers?method=get&path=%2Forders%2F%7Bid%7D');
  });
});

test('consumers can be narrowed to one response field', async () => {
  const route = 'GET /api/ide/projects/:projectId/contracts/consumers';
  await withPython(() => ({ sources: [], consumers: [] }), async (calls) => {
    const reader = setup(['backend']);
    for (const field of ['customer name', '.name', 'a..b', 'x'.repeat(201)]) {
      const bad = await reader.call(route, { params: { projectId: 'backend' }, query: { method: 'GET', path: '/orders', field } });
      assert.equal(bad.statusCode, 400);
    }
    assert.equal(calls.length, 0);
    const ok = await reader.call(route, { params: { projectId: 'backend' },
      query: { method: 'GET', path: '/orders', field: 'items[].customer.name' } });
    assert.equal(ok.statusCode, 200);
    assert.equal(calls[0], 'GET http://python-api/contracts/projects/backend/consumers?method=GET&path=%2Forders&field=items%5B%5D.customer.name');
  });
});

test('contract versions and operations are read only through a project that owns or uses the contract', async () => {
  const versionRoute = 'GET /api/ide/contracts/sources/:sourceId/versions/:versionId';
  const operationRoute = 'GET /api/ide/contracts/sources/:sourceId/versions/:versionId/operation';
  const source = (attachments: string[]) => (url: string) => (url.endsWith(`/sources/${SOURCE}`)
    ? { source: { project_id: 'backend', attachments: attachments.map((project_id) => ({ project_id })) } }
    : { version: { operations: [] }, operation: { operation: 'GET /orders' } });
  await withPython(source(['other']), async (calls) => {
    const reader = setup(['web']);
    assert.equal((await reader.call(versionRoute, { params: { sourceId: SOURCE, versionId: VERSION } })).statusCode, 404);
    assert.equal((await reader.call(operationRoute, { params: { sourceId: SOURCE, versionId: VERSION }, query: { method: 'GET', path: '/orders' } })).statusCode, 404);
    assert.equal(calls.length, 2);                                     // only the visibility lookups
  });
  await withPython(source(['web']), async (calls) => {
    const reader = setup(['web']);
    assert.equal((await reader.call(versionRoute, { params: { sourceId: 'cs_x', versionId: VERSION } })).statusCode, 400);
    assert.equal((await reader.call(operationRoute, { params: { sourceId: SOURCE, versionId: VERSION }, query: { method: 'GET' } })).statusCode, 400);
    assert.equal((await reader.call(versionRoute, { params: { sourceId: SOURCE, versionId: VERSION } })).statusCode, 200);
    const operation = await reader.call(operationRoute, { params: { sourceId: SOURCE, versionId: VERSION }, query: { method: 'GET', path: '/orders/7' } });
    assert.equal(operation.statusCode, 200);
    assert.equal(calls.at(-1), `GET http://python-api/contracts/sources/${SOURCE}/versions/${VERSION}/operation?method=GET&path=%2Forders%2F7`);
  });
});

test('handoff reads are the token owner’s, and a brief never names another member', async () => {
  const { call } = setup(['shop']);
  await withPython(() => ({ ok: true }), async (calls) => {
    const brief = await call('GET /api/ide/projects/:projectId/reentry-brief', { params: { projectId: 'shop' }, query: { prose: 'true', member: 'bob' } });
    assert.equal(brief.statusCode, 200);
    assert.equal((await call('GET /api/ide/projects/:projectId/context', { params: { projectId: 'shop' } })).statusCode, 200);
    assert.equal((await call('GET /api/ide/projects/:projectId/handoff-notes', { params: { projectId: 'shop' }, query: { limit: '5' } })).statusCode, 200);
    assert.deepEqual(calls, ['GET http://python-api/handoff/projects/shop/brief?prose=true',
      'GET http://python-api/handoff/projects/shop/context', 'GET http://python-api/handoff/projects/shop/notes?limit=5']);
    assert.equal((await call('GET /api/ide/projects/:projectId/context', { params: { projectId: 'other' } })).statusCode, 403);
  });
});

test('a handoff draft needs a personal token and people publish in the app', async () => {
  const teammate = setup(['shop'], { tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['shop'] } });
  assert.equal((await teammate.call('POST /api/ide/projects/:projectId/handoff-notes/draft', { params: { projectId: 'shop' } })).statusCode, 403);
  const { call } = setup(['shop']);
  await withPython((_url, init) => JSON.parse(String(init?.body)), async (calls) => {
    const saved = await call('POST /api/ide/projects/:projectId/handoff-notes/draft',
      { params: { projectId: 'shop' }, body: { sections: { next_steps: 'ship' }, extra: 'dropped', successor: 'nina' } });
    assert.deepEqual(saved.body, { sections: { next_steps: 'ship' }, successor: 'nina' });
    assert.deepEqual(calls, ['POST http://python-api/handoff/projects/shop/notes/agent-draft']);
  });
  for (const route of ['/handoff-notes/:noteId/publish', '/handoff-notes/:noteId/withdraw', '/transfers', '/transfers/:batchId/undo']) {
    assert.equal((await call(`POST /api/ide/projects/:projectId${route}`, { params: { projectId: 'shop' } })).statusCode, 403);
  }
});

test('work-log entries need an operator’s personal token and CI tokens read nothing', async () => {
  const viewer = setup(['shop']);
  assert.equal((await viewer.call('POST /api/ide/projects/:projectId/work-log', { params: { projectId: 'shop' }, body: { goal: 'g' } })).statusCode, 403);
  const teammate = setup(['shop'], { operate: ['shop'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['shop'] } });
  assert.equal((await teammate.call('POST /api/ide/projects/:projectId/work-log', { params: { projectId: 'shop' }, body: { goal: 'g' } })).statusCode, 403);
  const { call } = setup(['shop'], { operate: ['shop'] });
  await withPython((_url, init) => (init?.body ? JSON.parse(String(init.body)) : { entries: [] }), async (calls) => {
    const saved = await call('POST /api/ide/projects/:projectId/work-log', { params: { projectId: 'shop' },
      body: { goal: 'g', done: 'd', commits: ['ab12cd3'], client_name: 'claude-code', author_sub: 'mallory' } });
    assert.deepEqual(saved.body, { goal: 'g', done: 'd', commits: ['ab12cd3'], client_name: 'claude-code' });
    await call('GET /api/ide/projects/:projectId/work-log', { params: { projectId: 'shop' }, query: { author: 'alice' } });
    assert.deepEqual(calls, ['POST http://python-api/handoff/projects/shop/work-log',
      'GET http://python-api/handoff/projects/shop/work-log?author=alice']);
  });
  const ci = setup(['shop'], { tokenUser: CI_USER });
  for (const route of ['GET /api/ide/projects/:projectId/work-log', 'GET /api/ide/projects/:projectId/reentry-brief']) {
    const [method, path] = route.split(' ');
    const refused = await ci.call(route, { method, path: path.replace('/api/ide', '').replace(':projectId', 'shop'), params: { projectId: 'shop' } });
    assert.equal(refused.statusCode, 403);
  }
});
