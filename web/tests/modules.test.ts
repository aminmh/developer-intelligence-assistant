/**
 * Modules that are switched off, as the web server treats them
 * (.archcore/modules/optional-modules.spec.md clauses 4, 32 and F7).
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import test from 'node:test';
import express from 'express';
import { registerCheckinIngress } from '../src/server/checkinIngress';
import { registerCheckInRoutes } from '../src/server/checkinRoutes';
import { GITLAB_WEBHOOK_PATH, registerGitLabWebhook } from '../src/server/gitWebhookRoutes';
import { registerHandoffRoutes } from '../src/server/handoffRoutes';
import { registerIdeApi } from '../src/server/ideRoutes';
import { createModules, moduleRunning, needs, registerModuleList } from '../src/server/modules';
import { registerRegressionRoutes } from '../src/server/regressionRoutes';
import { registerReleaseGateRoutes } from '../src/server/releaseGateRoutes';
import { createReleaseStatusPublisher } from '../src/server/releaseStatusPublisher';

const row = (name: string, title: string, status = 'enabled', reason: string | null = null) => ({
  name, title, status, reason, audience: 'both', requires: [], views: [], settings: [],
  detail: status === 'disabled' ? `The module ${title} is switched off. DIA_MODULES does not select it.` : null });
const listOf = (off: string[]) => ({ modules: [['chat', 'Chat'], ['release-gate', 'Release gate'], ['check-ins', 'Check-ins and improvement plan'],
  ['handoff', 'Handoff'], ['regression', 'Regression check'], ['test-checks', 'Test checks'], ['frontend', 'UI map and API contracts']]
  .map(([name, title]) => off.includes(name) ? row(name, title, 'disabled', 'not_selected') : row(name, title)) });

const listen = async (server: http.Server) => {
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  return `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
};

/** A stub Python API with these modules off (null: the list cannot be read) and the web app's own routes in front of it. */
async function withApp(off: string[] | null, run: (url: string, reached: string[], app: express.Express) => Promise<void>) {
  const reached: string[] = [];
  const python = http.createServer((req, res) => {
    const list = req.url === '/modules';
    if (!list) reached.push(`${req.method} ${req.url}`);
    res.writeHead(list && !off ? 500 : 200, { 'Content-Type': 'application/json' }).end(JSON.stringify(list ? listOf(off ?? []) : { ok: true }));
  });
  const apiUrl = await listen(python);
  const app = express();
  app.use(express.json());
  app.locals.modules = createModules({ apiUrl, internalSecret: 's' });
  const any = () => true;
  registerIdeApi(app, { apiUrl, internalSecret: 's', webOrigin: 'http://web', canAccessProject: any, canManageProject: any, canOperateProject: any,
    userForToken: (header: string | undefined) => (header === 'Bearer ide' ? { sub: 'alice' }
      : header === 'Bearer ci' ? { sub: 'alice', ci: true, projects: ['shop'], token_id: 't1' } : null) } as any);
  registerCheckinIngress(app, { apiUrl, internalSecret: 's', canOperateProject: any, userForFeedToken: () => null,
    eventTokenFor: (header: string | undefined) => (header === 'Bearer event' ? { project_id: 'shop', issuer: { sub: 'alice' }, token_id: 'e1' } : null) } as any);
  // Stands for installOidcAuth: a request without a session goes no further.
  app.use('/api', (req, res, next) => {
    if (req.header('x-session') !== 'alice') return res.status(401).json({ detail: 'Sign in.' });
    res.locals.authUser = { sub: 'alice' };
    return next();
  });
  const deps = { apiUrl, internalSecret: 's', getUser: (res: express.Response) => res.locals.authUser, canReadProject: any, canAccessProject: any,
    canOperateProject: any, tokens: {} } as any;
  registerModuleList(app);
  registerReleaseGateRoutes(app, deps);
  registerRegressionRoutes(app, deps);
  registerCheckInRoutes(app, deps);
  const web = http.createServer(app);
  try { await run(await listen(web), reached, app); } finally { web.closeAllConnections(); web.close(); python.closeAllConnections(); python.close(); }
}

const ask = async (url: string, init: RequestInit = {}) => {
  const response = await fetch(url, init);
  return { status: response.status, body: await response.json() as any };
};
const session = { headers: { 'x-session': 'alice' } };
const bearer = (token: string, method = 'GET', body?: unknown): RequestInit => ({ method,
  headers: { authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }, ...(body ? { body: JSON.stringify(body) } : {}) });
const SHA = 'a'.repeat(40);

test('disabled module answers module_disabled for browser, IDE and CI', async () => {
  await withApp(['release-gate', 'chat', 'check-ins', 'test-checks'], async (url, reached) => {
    const gate = { code: 'module_disabled', module: 'release-gate', title: 'Release gate',
      detail: 'The module Release gate is switched off. DIA_MODULES does not select it.' };
    assert.deepEqual(await ask(`${url}/api/release/projects/shop/gate?environment=production`, session), { status: 404, body: gate });
    assert.deepEqual(await ask(`${url}/api/ide/projects/shop/release-gate?environment=production&candidate=${SHA}`, bearer('ide')), { status: 404, body: gate });
    assert.deepEqual(await ask(`${url}/api/ide/projects/shop/release-gate?environment=production&candidate=${SHA}`, bearer('ci')), { status: 404, body: gate });
    assert.deepEqual(await ask(`${url}/api/ide/projects/shop/release-baselines/production`, bearer('ci', 'PUT', { commit_sha: SHA })), { status: 404, body: gate });
    const off = async (address: string, init: RequestInit) => (await ask(`${url}${address}`, init)).body.module;
    assert.equal(await off('/api/ide/projects/shop/ask', bearer('ide', 'POST', { question: 'Why?' })), 'chat');
    assert.equal(await off('/api/checkins/digest', session), 'check-ins');
    assert.equal(await off('/api/checkin-events/projects/shop', bearer('event', 'POST', { events: [] })), 'check-ins');
    // One file, two modules: only the routes of the one that is off are refused.
    assert.equal(await off('/api/regression/projects/shop/test-priorities', session), 'test-checks');
    assert.deepEqual(reached, [], 'nothing of a module that is off reaches the API');
    assert.equal((await ask(`${url}/api/regression/projects/shop/checks`, session)).status, 200);
    assert.deepEqual(reached, ['GET /projects/shop/regression-checks']);
  });
});

test('nobody without a session or token learns which modules run', async () => {
  await withApp(['release-gate', 'check-ins'], async (url) => {
    for (const [address, init] of [['/api/modules', {}], ['/api/release/projects/shop/gate', {}], ['/api/ide/projects/shop/release-gate', bearer('wrong')],
      ['/api/checkin-events/projects/shop', bearer('wrong', 'POST', { events: [] })]] as Array<[string, RequestInit]>) {
      const answer = await ask(`${url}${address}`, init);
      assert.equal(answer.status, 401, address);
      assert.doesNotMatch(JSON.stringify(answer.body), /module/i);
    }
    assert.equal((await ask(`${url}/api/checkin-feed/unknown.ics`)).body.detail, 'Calendar feed not found.');
  });
});

test('the module list is served as the API gives it, and an unreadable one stops nothing', async () => {
  await withApp(['chat'], async (url) => assert.deepEqual(await ask(`${url}/api/modules`, session), { status: 200, body: listOf(['chat']) }));
  await withApp(null, async (url, reached) => {
    assert.equal((await ask(`${url}/api/modules`, session)).status, 502);
    assert.equal((await ask(`${url}/api/regression/projects/shop/checks`, session)).status, 200);
    assert.deepEqual(reached, ['GET /projects/shop/regression-checks']);
  });
});

test('the list is read once for a while, renewed later, and a module that failed to load counts as off', async () => {
  let now = 0; let reads = 0; let body: unknown = { modules: [row('chat', 'Chat', 'degraded', 'failed_to_load'), row('schema', 'Database schema', 'degraded', 'setting_missing')] };
  const modules = createModules({ apiUrl: 'http://api', internalSecret: 's', now: () => now,
    fetchImpl: (async () => { reads += 1; return Response.json(body); }) as typeof fetch });
  const [chat, schema] = await Promise.all([modules.off('chat'), modules.off('schema')]);
  assert.equal(chat?.title, 'Chat');
  assert.equal(schema, null, 'a module without one of its settings still answers');
  assert.equal(reads, 1, 'requests at the same time share one read');
  body = { modules: [row('chat', 'Chat')] };
  now = 31_000;
  await modules.off('chat');           // answered from the old list while a new one is read
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(await modules.off('chat'), null);
  assert.equal(reads, 2);
});

test('timed work of a module that is off is skipped without a call or a log line', async () => {
  await withApp(['handoff', 'release-gate'], async (_url, reached, app) => {
    const logged: string[] = [];
    const notifier = registerHandoffRoutes(app, { apiUrl: 'http://127.0.0.1:9', internalSecret: 's', getUser: () => null, canReadProject: () => false,
      isProjectAdmin: () => false, projectRole: () => null, memberships: () => [], reconcileIntervalMs: 0, log: (line: string) => logged.push(line) } as any);
    assert.equal(await notifier.reconcile(), false);
    assert.equal(await notifier.membershipChanged({ project_id: 'shop', subject: 'bob', role: null } as any), false);
    const calls: string[] = [];
    const publisher = createReleaseStatusPublisher({ apiUrl: 'http://api', internalSecret: 's', webOrigin: 'http://web', gitToken: async () => null,
      running: () => moduleRunning(app, 'release-gate'), fetchImpl: (async (address: string) => { calls.push(address); return Response.json({ items: [] }); }) as any });
    assert.deepEqual(await publisher.runOnce(), { posted: 0, failed: 0 });
    assert.deepEqual([logged, calls, reached], [[], [], []]);
  });
});

test('a deploy event is accepted and ignored while the release gate is off', async () => {
  for (const off of [['release-gate'], []]) await withApp(off, async (url, reached, app) => {
    const secret = 'g'.repeat(32);
    const apiUrl = (await listen(http.createServer((req, res) => { reached.push(req.url || ''); res.writeHead(202, { 'Content-Type': 'application/json' }).end('{}'); }).unref()));
    registerGitLabWebhook(app, { apiUrl, internalSecret: 's', syncGitTarget: async () => true, secret: () => secret });
    const answer = await ask(`${url}${GITLAB_WEBHOOK_PATH}`, { method: 'POST', headers: { 'x-session': 'alice', 'x-gitlab-token': secret,
      'x-gitlab-event': 'Deployment Hook', 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'success', environment: 'production',
      commit_url: `https://gitlab.com/a/b/-/commit/${SHA}`, project: { web_url: 'https://gitlab.com/a/b' } }) });
    assert.equal(answer.status, 202);
    assert.equal(reached.some((address) => address.includes('/release')), !off.length);
  });
});

// ----- every address names its module, or is on this list of the core's addresses -----

// The two check-in addresses check their own token first, then the module. A git webhook serves the core and ignores
// the events of a module that is off.
const CORE_ADDRESSES = new Set(`
DELETE /api/analysis/:id
DELETE /api/code-quality/projects/:projectId/external-analyzers/credential
DELETE /api/code-quality/projects/:projectId/git-source/credential
DELETE /api/code-quality/projects/:projectId/performance/targets/:targetId
DELETE /api/code-quality/projects/:projectId/revisions/:revisionId
DELETE /api/dockerfile/language/:sessionId
DELETE /api/files/:id
DELETE /api/ide-tokens/:tokenId
DELETE /api/logs
DELETE /api/logs/:type
DELETE /api/projects/:projectId/working-tree/grants/:grantId
DELETE /api/tools/:id
GET *
GET /api/analysis
GET /api/analysis/:id
GET /api/analysis/:id/schema-visualization
GET /api/auth/git/:provider/callback
GET /api/auth/git/:provider/login
GET /api/auth/projects/:projectId/remote-source
GET /api/auth/projects/:projectId/retention
GET /api/auth/providers
GET /api/chat/revisions
GET /api/checkin-feed/:file
GET /api/code-quality/git-webhook-address
GET /api/code-quality/projects
GET /api/code-quality/projects/:projectId/external-analyzers
GET /api/code-quality/projects/:projectId/git-source
GET /api/code-quality/projects/:projectId/git-source/credential
GET /api/code-quality/projects/:projectId/git-source/handshake
GET /api/code-quality/projects/:projectId/git-source/shared-credentials
GET /api/code-quality/projects/:projectId/performance/targets
GET /api/code-quality/projects/:projectId/revisions/:revisionId/index-progress
GET /api/config
GET /api/data-admin/audit
GET /api/data-admin/jobs
GET /api/data-admin/jobs/:jobId
GET /api/data-admin/me
GET /api/data-admin/orphans
GET /api/data-admin/projects
GET /api/data-admin/stores/:store/items
GET /api/data-admin/stores/:store/preview
GET /api/data-admin/summary
GET /api/dockerfile/language/status
GET /api/download-jobs/:downloadId/status
GET /api/embeddings/rebuild/:jobId
GET /api/files
GET /api/framework-updates
GET /api/git-projects/repositories
GET /api/health/llm
GET /api/ide-tokens
GET /api/ide/me
GET /api/ide/projects/match
GET /api/lmstudio/models
GET /api/logs
GET /api/logs/config
GET /api/logs/prompt-logging
GET /api/modules
GET /api/ollama/models
GET /api/projects/:projectId/working-tree/grants
GET /api/projects/scope
GET /api/rag/index-job
GET /api/runtime/projects
GET /api/runtime/projects/:projectId/runs
GET /api/sysmon
GET /api/tools
GET /favicon.svg
METHOD /api/code-quality/projects/:projectId/performance/targets/:targetId/credential
POST \${prefix}/events
POST /api/analysis
POST /api/checkin-events/projects/:projectId
POST /api/code-quality/github/webhook
POST /api/code-quality/projects/:projectId/external-analyzers/credential
POST /api/code-quality/projects/:projectId/external-analyzers/worker/check
POST /api/code-quality/projects/:projectId/external-analyzers/worker/fingerprint
POST /api/code-quality/projects/:projectId/git-source/credential
POST /api/code-quality/projects/:projectId/git-source/handshake
POST /api/code-quality/projects/:projectId/git-source/handshake/register
POST /api/code-quality/projects/:projectId/git-source/inspect
POST /api/code-quality/projects/:projectId/git-source/sync
POST /api/code-quality/projects/:projectId/git-source/webhook-secret
POST /api/code-quality/projects/:projectId/performance/targets
POST /api/code-quality/projects/:projectId/revisions/:revisionId/cancel-index
POST /api/code-quality/projects/:projectId/revisions/:revisionId/reindex
POST /api/code/impact
POST /api/code/index
POST /api/code/read
POST /api/config
POST /api/data-admin/deletions/execute
POST /api/data-admin/deletions/plan
POST /api/dockerfile/language/complete
POST /api/dockerfile/language/format
POST /api/dockerfile/language/open
POST /api/docretrieval/test
POST /api/embeddings/rebuild
POST /api/framework-updates/check
POST /api/git-projects
POST /api/health/test/embedding
POST /api/health/test/remote
POST /api/ide-tokens
POST /api/ide-tokens/ci
POST /api/ide-tokens/teammates
POST /api/ide/projects/:projectId/tool-reports
POST /api/lmstudio/load
POST /api/projects/:projectId/working-tree/grants
POST /api/rag/parse-code
POST /api/rag/upload
POST /api/structure/analyze
POST /api/tools
POST /api/tools/:id/disable
POST /api/tools/:id/enable
POST /api/tools/:id/test
POST /api/upload
POST /api/working-tree/upload
PUT /api/auth/projects/:projectId/remote-source
PUT /api/auth/projects/:projectId/retention
PUT /api/code-quality/git-webhook-address
PUT /api/code-quality/projects/:projectId/external-analyzers
PUT /api/code-quality/projects/:projectId/git-source
PUT /api/framework-updates/settings
PUT /api/logs/config
PUT /api/logs/prompt-logging
PUT /api/tools/:id
`.trim().split('\n'));

test('every web route names a module of the manifest or is a listed core address', () => {
  const known = new Set([...fs.readFileSync(path.join(import.meta.dirname, '../../api/Python-Service/app/config/modules.yml'), 'utf8')
    .split('\nmodules:\n')[1].matchAll(/^  ([\w-]+):$/gm)].map(([, name]) => name));
  const core: string[] = []; const named: string[] = [];
  const folder = path.join(import.meta.dirname, '../src/server');
  for (const file of [path.join(folder, '../../server.ts'), ...fs.readdirSync(folder).filter((name) => name.endsWith('.ts')).map((name) => path.join(folder, name))]) {
    const source = fs.readFileSync(file, 'utf8');
    const whole = /const app = moduleRoutes\(\w+, '([\w-]+)'\)/.exec(source)?.[1];
    if (whole) named.push(whole);
    for (const [, receiver, method, address, module] of source.matchAll(
      /\b(app|server)(?:\.(?=\w)|\[)(get|post|put|patch|delete|method)\]?\(\s*[`']([^`'\n]+)[`'],\s*(?:needs\('([\w-]+)'\))?/g)) {
      if (module) named.push(module);
      else if (!whole || receiver === 'server') core.push(`${method.toUpperCase()} ${address}`);
    }
  }
  assert.deepEqual([...new Set(named)].filter((name) => !known.has(name) || name === 'core'), []);
  assert.deepEqual([...known].filter((name) => name !== 'core' && !named.includes(name)), [], 'every module has web routes');
  assert.deepEqual(core.filter((route) => !CORE_ADDRESSES.has(route)), [], 'name the module with needs(…), or list a core address here');
  assert.deepEqual([...CORE_ADDRESSES].filter((route) => !core.includes(route)), [], 'listed, but no route');
});

test('a route without a module list in the app is served', async () => {
  const seen: string[] = [];
  await needs('chat')({ app: { locals: {} } } as any, {} as any, () => { seen.push('next'); });
  assert.deepEqual(seen, ['next']);
});
