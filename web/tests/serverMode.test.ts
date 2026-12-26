// Server mode of the web server (.archcore/installation/public-server-mode.spec.md, clauses 6, 9-11, F1, F2).
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import express from 'express';
import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';
import { bodyParsers, refuseUnsafeStart, serverMode, unsafeSettings } from '../src/server/serverMode';

const SAFE = {
  APP_DEPLOYMENT_MODE: 'production', SESSION_SECRET: 's'.repeat(64), RAG_CALLBACK_SECRET: 'r'.repeat(64), OIDC_CLIENT_SECRET: 'o'.repeat(64),
  WEB_ORIGIN: 'https://dia.example.com', OIDC_ISSUER: 'https://login.example.com/realms/developer-assistant', NODE_ENV: 'production',
};
const CREDENTIAL = '12345678-1234-5678-1234-567812345678';

async function inServerMode<T>(run: () => Promise<T>): Promise<T> {
  const previous = process.env.APP_DEPLOYMENT_MODE;
  process.env.APP_DEPLOYMENT_MODE = 'production';
  try { return await run(); }
  finally { if (previous === undefined) delete process.env.APP_DEPLOYMENT_MODE; else process.env.APP_DEPLOYMENT_MODE = previous; }
}

test('a local install starts with any settings, a safe server starts too', () => {
  assert.equal(serverMode({}), false);
  assert.doesNotThrow(() => refuseUnsafeStart({ SESSION_SECRET: 'x', NODE_ENV: 'development', WEB_ORIGIN: 'http://localhost:3000' }));
  assert.deepEqual(unsafeSettings(SAFE), []);
});

test('each unsafe setting stops a server start and is named without its value', () => {
  const cases: Array<[Record<string, string | undefined>, RegExp]> = [
    [{ SESSION_SECRET: undefined }, /SESSION_SECRET is missing/],
    [{ SESSION_SECRET: 'generate-at-least-32-random-characters' }, /SESSION_SECRET is a published default/],
    [{ RAG_CALLBACK_SECRET: 'change-me-to-a-random-secret' }, /RAG_CALLBACK_SECRET is a published default/],
    [{ OIDC_CLIENT_SECRET: 'q7Zk' }, /OIDC_CLIENT_SECRET is shorter than 16 characters/],
    [{ KEYCLOAK_ADMIN_PASSWORD: 'admin' }, /KEYCLOAK_ADMIN_PASSWORD is a published default/],
    [{ NODE_ENV: 'development' }, /signs everybody in as an administrator/],
    [{ WEB_ORIGIN: 'http://dia.example.com' }, /WEB_ORIGIN is not an https address/],
    [{ OIDC_ISSUER: 'http://localhost:8180/realms/x' }, /OIDC_ISSUER is not an https address/],
    [{ SESSION_COOKIE_SECURE: 'false' }, /SESSION_COOKIE_SECURE is false/],
    [{ APP_DEPLOYMENT_MODE: 'prod' }, /APP_DEPLOYMENT_MODE must be developer or production/],
  ];
  for (const [change, expected] of cases) {
    assert.throws(() => refuseUnsafeStart({ ...SAFE, ...change }), expected);
    assert.equal(unsafeSettings({ ...SAFE, ...change }).length, 1, JSON.stringify(change));
  }
  assert.throws(() => refuseUnsafeStart({ ...SAFE, OIDC_CLIENT_SECRET: 'q7Zk' }), (error: Error) => !error.message.includes('q7Zk'));
});

test('the Git token is saved, checked, read for a sync and removed through the API, never the desktop helper', async () => {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (route: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${route}`, chain.at(-1)!)]));
  const { gitToken } = registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://helper', webOrigin: 'https://dia.example.com',
    getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
  } as any);
  const originalFetch = globalThis.fetch;
  const actions: any[] = [];
  let synced: any;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    assert.ok(url.startsWith('http://python-api/'), `the desktop helper was called: ${url}`);
    if (url.endsWith('/projects/shop')) return Response.json({ source: { credential_id: CREDENTIAL } });
    if (url.endsWith('/projects/shop/sync')) { synced = JSON.parse(String(init?.body)); return Response.json({ state: 'queued' }); }
    assert.ok(url.endsWith('/projects/shop/credential'), url);
    assert.equal((init?.headers as Record<string, string>)['X-Internal-Secret'], 'x'.repeat(40));
    const body = JSON.parse(String(init?.body)); actions.push(body);
    return Response.json(body.action === 'read' ? { token: 'stored-secret' } : { saved: body.action !== 'remove' });
  }) as typeof fetch;
  const call = async (route: string, body: unknown = {}) => {
    const response = { statusCode: 200, body: undefined as any,
      status(code: number) { this.statusCode = code; return this; }, json(value: unknown) { this.body = value; return this; } };
    await handlers.get(route)!({ params: { projectId: 'shop' }, body }, response);
    return response;
  };
  const source = '/api/code-quality/projects/:projectId/git-source';
  try {
    await inServerMode(async () => {
      assert.deepEqual((await call(`POST ${source}/credential`, { token: 'typed-secret' })).body, { saved: true });
      assert.deepEqual((await call(`GET ${source}/credential`)).body, { saved: true });
      const sync = await call(`POST ${source}/sync`);
      assert.equal(sync.statusCode, 200);
      assert.ok(!JSON.stringify(sync.body).includes('stored-secret'));
      assert.equal(await gitToken('shop', CREDENTIAL), 'stored-secret');
      assert.deepEqual((await call(`DELETE ${source}/credential`)).body, { saved: false });
    });
  } finally { globalThis.fetch = originalFetch; }
  assert.deepEqual(synced, { token: 'stored-secret' });
  assert.deepEqual(actions.map((entry) => entry.action), ['save', 'status', 'status', 'read', 'read', 'remove']);
  assert.ok(actions.every((entry) => entry.credential_id === CREDENTIAL));
  assert.deepEqual(actions.filter((entry) => 'token' in entry).map((entry) => entry.token), ['typed-secret']);
});

test('on a server only global admins reach whole-server settings; a local install also lets project admins in', async () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'dia-server-mode-'));
  const secret = 'session-secret-for-this-test-only-0123456789';
  Object.assign(process.env, { AUTH_STORE_PATH: path.join(folder, 'auth.json'), SESSION_SECRET: secret,
    OIDC_ISSUER: 'https://login.example.com/realms/dia', OIDC_INTERNAL_ISSUER: '', OIDC_CLIENT_ID: 'dia', OIDC_CLIENT_SECRET: 'c'.repeat(32),
    OIDC_REDIRECT_URI: 'https://dia.example.com/api/auth/callback', OIDC_BOOTSTRAP_ADMIN_SUB: 'owner' });
  const session = (sub: string) => [crypto.createHmac('sha256', secret).update(`sid-${sub}`).digest('hex'),
    { user: { sub }, expires: Date.now() + 60_000 }];
  fs.writeFileSync(process.env.AUTH_STORE_PATH!, JSON.stringify({ flows: {}, global_admins: ['chief'],
    sessions: Object.fromEntries(['owner', 'chief', 'lead', 'reader'].map(session)),
    memberships: [{ project_id: 'shop', subject: 'lead', role: 'admin' }, { project_id: 'shop', subject: 'reader', role: 'viewer' }] }));
  const { authIsKnownCaller, installOidcAuth } = await import(`../src/server/oidcAuth?server-mode=${Date.now()}`);
  const app = express();
  installOidcAuth(app);
  app.all('/api/*', (_req, res) => { res.json({ reached: true }); });
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const status = async (sub: string, method: string, route: string) => (await fetch(
    `http://127.0.0.1:${(server.address() as any).port}/api${route}`, { method, headers: { Cookie: `devassistant_session=sid-${sub}` } })).status;
  try {
    for (const [method, route] of [['GET', '/config'], ['POST', '/config'], ['GET', '/logs'], ['POST', '/framework-updates/check'], ['POST', '/unscoped']]) {
      assert.equal(await status('lead', method, route), 200, `local: ${method} ${route}`);
      await inServerMode(async () => {
        assert.equal(await status('lead', method, route), 403, `server: ${method} ${route}`);
        assert.equal(await status('chief', method, route), 200, `server, global admin: ${method} ${route}`);
        assert.equal(await status('owner', method, route), 200, `server, first admin: ${method} ${route}`);
      });
    }
    const caller = (headers: Record<string, string>) => authIsKnownCaller({ headers });
    assert.equal(caller({ cookie: 'devassistant_session=sid-lead' }), true);
    assert.equal(caller({ cookie: 'devassistant_session=forged' }), false);
    assert.equal(caller({ authorization: 'Bearer ide_forged' }), false);
    assert.equal(caller({}), false);
    await inServerMode(async () => {
      assert.equal(await status('lead', 'POST', '/code-quality/projects/shop/anything'), 200, 'a project admin keeps their own project');
      assert.equal(await status('lead', 'POST', '/code-quality/projects/other/anything'), 403);
      // A viewer writes one thing only: a planning request in their own project.
      assert.equal(await status('reader', 'POST', '/planning/projects/shop/requests'), 200);
      assert.equal(await status('reader', 'POST', '/planning/projects/other/requests'), 403);
      for (const [method, route] of [['POST', '/planning/projects/shop/goals'], ['PATCH', '/planning/projects/shop/requests/x'], ['POST', '/planning/projects/shop/recommendations']]) {
        assert.equal(await status('reader', method, route), 403, `${method} ${route}`);
      }
    });
  } finally {
    await new Promise((resolve) => server.close(resolve));
    fs.rmSync(folder, { recursive: true, force: true });
  }
});

test('strangers may send small bodies only on a public server; known callers and local installs keep the large limit', async () => {
  const app = express();
  app.use(bodyParsers((req) => req.get('x-known') === 'yes', (req, _res, buf) => { req.rawBody = Buffer.from(buf); }));
  app.post('/', (req, res) => { res.json({ size: req.body.text.length, raw: (req as any).rawBody.length > 0 }); });
  app.use((error: any, _req: any, res: any, _next: any) => res.status(error.status).end());
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const send = async (megabytes: number, headers: Record<string, string> = {}) => (await fetch(`http://127.0.0.1:${(server.address() as any).port}/`,
    { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify({ text: 'x'.repeat(megabytes * 1024 * 1024) }) })).status;
  try {
    assert.equal(await send(6), 200, 'local');
    await inServerMode(async () => {
      assert.equal(await send(4), 200);
      assert.equal(await send(6), 413);
      assert.equal(await send(6, { 'x-known': 'yes' }), 200);
    });
  } finally { await new Promise((resolve) => server.close(resolve)); }
});
