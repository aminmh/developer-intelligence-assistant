import assert from 'node:assert/strict';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test, { after, before, beforeEach } from 'node:test';
import express from 'express';
import { loginProviders } from '../src/server/gitLogin';

const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'git-sign-in-'));
const storePath = path.join(dir, 'auth-store.json');
Object.assign(process.env, { NODE_ENV: 'production', AUTH_STORE_PATH: storePath, OIDC_ISSUER: 'https://sso.test/realm', OIDC_INTERNAL_ISSUER: '',
  OIDC_CLIENT_ID: 'c', OIDC_CLIENT_SECRET: 's', OIDC_REDIRECT_URI: 'https://app.test/api/auth/callback', OIDC_BOOTSTRAP_ADMIN_SUB: 'boss',
  SESSION_SECRET: 'x'.repeat(40), SESSION_COOKIE_SECURE: 'false' });
const auth = await import('../src/server/oidcAuth');
const { registerGitSignIn } = await import('../src/server/gitLoginRoutes');

const TOKEN = 'provider-token-that-must-not-leak';
const HOST = 'git.example.com';
const DEV = `gitlab:${HOST}:7`;
let sources: any[]; let levels: Record<string, number | 'down'>; let inventory: any; let calls: Array<{ url: string; init?: RequestInit }>;
let listed: any[]; let syncOk: boolean; let tokenOk: boolean; let who: number;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const world = (async (input: any, init?: RequestInit) => {
  const url = new URL(String(input)); calls.push({ url: String(input), init });
  const p = decodeURIComponent(url.pathname);
  if (url.host === 'api.test') {
    if (p === '/telemetry/git/sources') return sources ? json({ sources }) : json({}, 503);
    if (p === '/data-admin/projects') return inventory ? json({ projects: inventory }) : json({}, 503);
    if (p.endsWith('/sync')) return syncOk ? json({ state: 'indexing' }) : json({ detail: 'Git said no.' }, 503);
    if (init?.method === 'PUT') return json({ source: { repository: `${HOST}/${JSON.parse(String(init.body)).repository.split('/').slice(3).join('/').replace('.git', '')}`.toLowerCase() } });
  }
  if (p === '/oauth/token') return tokenOk ? json({ access_token: TOKEN, expires_in: 7200 }) : json({ error: 'invalid_grant' }, 400);
  if (p === '/api/v4/user') return json({ id: who, name: 'Dev', email: 'dev@example.com', confirmed_at: '2026-01-01' });
  if (p === '/api/v4/projects') return json(listed);
  const member = /^\/api\/v4\/projects\/(.+)\/members\/all\/\d+$/.exec(p);
  if (member) { const level = levels[member[1]]; return level === 'down' ? json({}, 502) : level ? json({ access_level: level, state: 'active' }) : json({}, 404); }
  const project = /^\/api\/v4\/projects\/(.+)$/.exec(p);
  if (project) return json({ path_with_namespace: project[1], default_branch: 'main', visibility: 'private', permissions: {} });
  return json({}, 404);
}) as typeof fetch;

let base = ''; let server: any; let git: ReturnType<typeof registerGitSignIn>;
before(async () => {
  const app = express(); app.use(express.json());
  const providers = loginProviders({ GITLAB_LOGIN_URL: `https://${HOST}`, GITLAB_LOGIN_CLIENT_ID: 'id', GITLAB_LOGIN_CLIENT_SECRET: 'secret',
    GITHUB_LOGIN_CLIENT_ID: 'id', GITHUB_LOGIN_CLIENT_SECRET: 'secret' });
  git = registerGitSignIn(app, { apiUrl: 'http://api.test', internalSecret: 'i', webOrigin: 'https://app.test', providers, fetch: world,
    getUser: (res) => (res.locals as any).authUser });
  auth.installOidcAuth(app);
  git.registerProjects();
  app.all('/api/*', (_req, res) => { res.json({ reached: true }); });
  server = app.listen(0, '127.0.0.1'); await once(server, 'listening');
  base = `http://127.0.0.1:${server.address().port}`;
});
after(() => { server.close(); fs.rmSync(dir, { recursive: true, force: true }); });
beforeEach(() => {
  fs.rmSync(storePath, { force: true });
  sources = [{ project_id: 'shop', user_id: 'boss', repository: `${HOST}/team/shop` }];
  levels = { 'team/shop': 30 }; inventory = []; calls = []; listed = []; syncOk = true; tokenOk = true; who = 7;
});

const store = () => JSON.parse(fs.readFileSync(storePath, 'utf8'));
const edit = (change: (data: any) => void) => { const data = fs.existsSync(storePath) ? store() : {}; change(data); fs.writeFileSync(storePath, JSON.stringify(data)); };
const cookies = (response: Response) => response.headers.getSetCookie().filter((row) => !row.includes('Max-Age=0')).map((row) => row.split(';')[0]).join('; ');
const start = async () => {
  const response = await fetch(`${base}/api/auth/git/gitlab/login`, { redirect: 'manual' });
  return { cookie: cookies(response), state: new URL(response.headers.get('location')!).searchParams.get('state')! };
};
const finish = (flow: { cookie: string; state: string }, provider = 'gitlab', state = flow.state) =>
  fetch(`${base}/api/auth/git/${provider}/callback?code=c&state=${state}`, { redirect: 'manual', headers: { Cookie: flow.cookie } });
const signIn = async () => { const response = await finish(await start()); return { cookie: cookies(response), to: response.headers.get('location') }; };
const as = (cookie: string, url: string, init: RequestInit = {}) => fetch(`${base}${url}`, { ...init, headers: { Cookie: cookie, 'Content-Type': 'application/json',
  Origin: 'https://app.test', ...(init.headers as any) } });
const add = (cookie: string, body: unknown, headers = {}) => as(cookie, '/api/git-projects', { method: 'POST', body: JSON.stringify(body), headers });

test('a member signs in and gets their connected project as operator', async () => {
  const { cookie, to } = await signIn();
  assert.equal(to, '/');
  const text = await (await as(cookie, '/api/auth/me')).text();
  assert.deepEqual(JSON.parse(text).projects, [{ project_id: 'shop', role: 'operator' }]);
  assert.equal(text.includes(TOKEN), false);
  assert.equal(fs.readFileSync(storePath, 'utf8').includes(TOKEN), false, 'the Git token is never stored');
});

test('a wrong state, another provider, an expired or reused flow and a refused code all fail', async () => {
  const failed = async (response: Promise<Response>) => assert.equal((await response).headers.get('location'), '/?signin=failed');
  await failed(finish(await start(), 'gitlab', 'wrong'));
  await failed(finish(await start(), 'github'));
  await failed(finish(await start(), 'unknown'));
  await failed(finish({ cookie: '', state: '' }));
  const old = await start();
  edit((data) => { for (const flow of Object.values<any>(data.flows)) flow.expires = Date.now() - 1; });
  await failed(finish(old));
  const once = await start(); await finish(once); await failed(finish(once));
  tokenOk = false; await failed(finish(await start()));
});

test('an OIDC callback does not accept a Git flow', async () => {
  const flow = await start();
  const response = await fetch(`${base}/api/auth/callback?code=c&state=${flow.state}`, { headers: { Cookie: flow.cookie.replace('git_flow', 'oidc_flow') } });
  assert.equal(response.status, 401);
});

test('without any project there is no session, and an outage is not called a missing membership', async () => {
  levels = {};
  assert.deepEqual(await signIn(), { cookie: '', to: '/?signin=no_projects' });
  levels = { 'team/shop': 'down' };
  assert.deepEqual(await signIn(), { cookie: '', to: '/?signin=unavailable' });
  sources = undefined as any;
  assert.equal((await signIn()).to, '/?signin=unavailable');
});

test('only an administrator\'s source, or the repository a project was added from, lets people in', async () => {
  sources = [{ project_id: 'shop', user_id: 'mallory', repository: `${HOST}/team/shop` }];
  edit((data) => { data.memberships = [{ project_id: 'shop', subject: 'mallory', role: 'operator' }]; });
  assert.equal((await signIn()).to, '/?signin=no_projects');
  edit((data) => { data.git_projects = [{ project_id: 'shop', repository: `${HOST}/other/repo`, private: true, created_by: 'mallory' }]; });
  assert.equal((await signIn()).to, '/?signin=no_projects');
  edit((data) => { data.git_projects[0].repository = `${HOST}/team/shop`; });
  assert.equal((await signIn()).to, '/');
  edit((data) => { data.git_projects = []; data.memberships[0].role = 'admin'; });
  assert.equal((await signIn()).to, '/');
});

test('removal in Git ends access at the next sign-in; an outage keeps it without extending it', async () => {
  const changes: any[] = []; auth.authOnMembershipChange((change) => changes.push(change));
  await signIn();
  assert.deepEqual(changes, [{ project_id: 'shop', subject: DEV, role: 'operator' }]);
  const checked = new Date(Date.now() - 3600_000).toISOString();
  edit((data) => { data.git_access[0].checked_at = checked; });
  levels = { 'team/shop': 'down' };
  assert.equal((await signIn()).to, '/');
  assert.equal(store().git_access[0].checked_at, checked);
  levels = {};
  await signIn();
  assert.deepEqual(store().git_access, []);
  assert.deepEqual(changes.slice(1), [{ project_id: 'shop', subject: DEV, role: null }]);
});

test('access from Git pauses after 7 days for sessions and IDE tokens, but the handoff list keeps the person', async () => {
  const { cookie } = await signIn();
  const { token } = auth.authCreateIdeToken({ sub: DEV }, 'IDE');
  const viaToken = () => auth.authRoleFor(auth.authUserForIdeToken(`Bearer ${token}`)!, 'shop');
  assert.equal(viaToken(), 'operator');
  edit((data) => { data.git_access[0].checked_at = new Date(Date.now() - auth.GIT_ACCESS_TTL_MS - 1000).toISOString(); });
  assert.equal(viaToken(), null);
  assert.equal((await as(cookie, '/api/code-quality/projects/shop/x')).status, 403);
  assert.deepEqual(auth.authProjectsFor({ sub: DEV }), []);
  assert.deepEqual(auth.authMemberships(), [{ project_id: 'shop', subject: DEV, role: 'operator' }]);
});

test('a hand-given role wins over Git, and access from Git cannot be removed by hand', async () => {
  await signIn();
  edit((data) => { data.global_admins = [DEV]; });
  const { cookie } = await signIn();
  assert.equal((await as(cookie, `/api/auth/projects/shop/members/${encodeURIComponent(DEV)}`, { method: 'DELETE' })).status, 409);
  await as(cookie, `/api/auth/projects/shop/members/${encodeURIComponent(DEV)}`, { method: 'PUT', body: JSON.stringify({ role: 'viewer' }) });
  edit((data) => { data.global_admins = []; });
  assert.equal(auth.authRoleFor({ sub: DEV }, 'shop'), 'viewer');
  edit((data) => { data.memberships = []; });
  edit((data) => { data.global_admins = [DEV]; });
  const { members } = await (await as(cookie, '/api/auth/projects/shop/members')).json() as any;
  assert.equal(members[0].name, 'Dev');
  assert.equal(members[0].git.provider, 'gitlab');
  assert.equal(members[0].git.active, true);
});

test('a Git operator reaches neither other projects nor anything that covers the whole server', async () => {
  const { cookie } = await signIn();
  const status = async (method: string, url: string) => (await as(cookie, url, { method, ...(method === 'GET' ? {} : { body: '{}' }) })).status;
  assert.equal(await status('GET', '/api/code-quality/projects/shop/x'), 200);
  assert.equal(await status('GET', '/api/code-quality/projects/other/x'), 403);
  for (const url of ['/api/config', '/api/CONFIG', '/api/logs', '/api/analysis', '/api/analysis/1', '/api/evaluator/runs/1', '/api/runtime/settings',
    '/api/logs?project_id=shop', '/api/config?project_id=shop']) assert.equal(await status('GET', url), 403, url);
  for (const url of ['/api/config?project_id=shop', '/api/tools?project_id=shop', '/api/Tools?project_id=shop', '/api/lmstudio/load?project_id=shop',
    '/api/embeddings/rebuild-route-feedback?project_id=shop']) assert.equal(await status('POST', url), 403, url);
  assert.equal(await status('DELETE', '/api/analysis/1?project_id=shop'), 403);
  assert.equal(await status('POST', '/api/code-quality/PROJECTS/other/x?project_id=shop'), 400);
  assert.equal(await status('GET', '/api/tools'), 200);
});

test('someone who may only add repositories can sign in, add one and becomes its operator', async () => {
  sources = []; levels = { 'team/api': 40 };
  listed = [{ path_with_namespace: 'team/api', default_branch: 'main', visibility: 'private' }];
  const { cookie, to } = await signIn();
  assert.equal(to, '/');
  const list = await (await as(cookie, '/api/git-projects/repositories?search=api')).json() as any;
  assert.deepEqual(list.repositories, [{ path: 'team/api', default_branch: 'main', private: true, connected: false }]);
  const response = await add(cookie, { path: 'team/api', project_id: 'api' });
  const text = await response.text();
  assert.equal(response.status, 201, text);
  assert.deepEqual(JSON.parse(text), { project_id: 'api', private: true, synced: true });
  assert.equal(auth.authRoleFor({ sub: DEV }, 'api'), 'operator');
  const saved = calls.find((call) => call.init?.method === 'PUT')!;
  assert.deepEqual(JSON.parse(String(saved.init!.body)), { repository: `https://${HOST}/team/api.git`, branch: 'main' });
  const sync = calls.find((call) => call.url.endsWith('/sync'))!;
  assert.deepEqual(JSON.parse(String(sync.init!.body)), { token: TOKEN, token_username: 'oauth2' });
  assert.equal(fs.readFileSync(storePath, 'utf8').includes(TOKEN), false);
  // The creator's next sign-in still trusts the recorded repository.
  sources = [{ project_id: 'api', user_id: DEV, repository: `${HOST}/team/api` }];
  assert.equal((await signIn()).to, '/');
});

test('a failed first sync still leaves the project, and says so', async () => {
  const { cookie } = await signIn(); levels['team/api'] = 40; syncOk = false;
  const body = await (await add(cookie, { path: 'team/api', project_id: 'api' })).json() as any;
  assert.deepEqual(body, { project_id: 'api', private: true, synced: false, detail: 'Git said no.' });
});

test('adding is refused for used IDs, connected repositories, weak roles, bad input and foreign origins', async () => {
  const { cookie } = await signIn(); levels['team/api'] = 40;
  const refused = async (status: number, body: unknown, headers = {}) => {
    const response = await add(cookie, body, headers);
    assert.equal(response.status, status, await response.text());
  };
  inventory = [{ project_id: 'Legacy' }];
  await refused(409, { path: 'team/api', project_id: 'legacy' });
  await refused(409, { path: 'team/api', project_id: 'SHOP' });
  edit((data) => { data.memberships = [{ project_id: 'private', subject: 'x', role: 'admin' }]; });
  await refused(409, { path: 'team/api', project_id: 'private' });
  await refused(409, { path: 'team/shop', project_id: 'mine' });
  levels['team/read'] = 20;
  await refused(403, { path: 'team/read', project_id: 'mine' });
  await refused(400, { path: '../user', project_id: 'mine' });
  await refused(400, { path: 'team/api', project_id: '../x' });
  await refused(403, { path: 'team/api', project_id: 'mine' }, { Origin: 'https://evil.test' });
  inventory = undefined;
  await refused(503, { path: 'team/api', project_id: 'mine' });
  assert.equal(calls.some((call) => call.init?.method === 'PUT'), false, 'nothing was created');
});

test('the Git token ends with the session and goes only to the address it came from', async () => {
  who = 8; // a user no earlier test left signed in
  const DEV = `gitlab:${HOST}:8`;
  const { cookie } = await signIn();
  assert.equal(git.tokenFor(DEV, { remote_url: `https://${HOST}/team/shop.git` })?.username, 'oauth2');
  assert.equal(git.tokenFor(DEV, { remote_url: `https://${HOST}:8443/team/shop.git` }), null);
  assert.equal(git.tokenFor(DEV, { remote_url: null }), null, 'no remote address means github.com');
  assert.equal(git.tokenFor('boss', { remote_url: `https://${HOST}/team/shop.git` }), null);
  await as(cookie, '/api/auth/logout', { method: 'POST' });
  assert.equal(git.tokenFor(DEV, { remote_url: `https://${HOST}/team/shop.git` }), null);
  assert.equal((await as(cookie, '/api/git-projects/repositories')).status, 401);
});

test('a session without a Git token is asked to connect again', async () => {
  edit((data) => { data.global_admins = ['someone']; });
  const app = express();
  app.get('/start', (_req, res) => { auth.authStartSession(res, { sub: 'someone' }); res.end(); });
  const other = app.listen(0, '127.0.0.1'); await once(other, 'listening');
  const cookie = cookies(await fetch(`http://127.0.0.1:${(other.address() as any).port}/start`)); other.close();
  const response = await as(cookie, '/api/git-projects/repositories');
  assert.equal(response.status, 409);
  assert.equal((await response.json() as any).code, 'git_reconnect');
});

test('purging a project clears what Git granted', async () => {
  await signIn(); auth.authRemoveProjectMemberships('shop');
  assert.deepEqual(store().git_access, []);
});
