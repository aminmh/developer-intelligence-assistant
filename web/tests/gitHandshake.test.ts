import assert from 'node:assert/strict';
import test from 'node:test';
import { checkAccess, providerTarget } from '../src/server/gitHandshake';

/** A fake provider API: each route answers from the table, and every call is recorded. */
function fakeProvider(routes: Record<string, (init: RequestInit, url: URL) => { status?: number; body?: unknown; headers?: Record<string, string> }>) {
  const calls: Array<{ method: string; url: string; headers: Record<string, string>; body?: any }> = [];
  const fetchFn = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = new URL(String(input));
    const method = init.method || 'GET';
    calls.push({ method, url: url.toString(), headers: init.headers as Record<string, string>,
      body: init.body ? JSON.parse(String(init.body)) : undefined });
    const route = routes[`${method} ${url.origin}${url.pathname}`];
    if (!route) return new Response('{"message":"404 Not Found"}', { status: 404 });
    const { status = 200, body = {}, headers = {} } = route(init, url);
    return new Response(status === 204 ? null : JSON.stringify(body), { status, headers });
  }) as typeof fetch;
  return { fetchFn, calls };
}

const GITLAB = { repository: 'gitlab.example.com/team/shop', remote_url: 'https://gitlab.example.com/team/shop.git' };
const GITHUB = { repository: 'acme/shop', remote_url: null };
const GL = 'https://gitlab.example.com/api/v4/projects/team%2Fshop';

test('provider targets come from the stored repository identity', () => {
  assert.deepEqual(providerTarget(GITLAB), { provider: 'gitlab', apiBase: 'https://gitlab.example.com/api/v4', path: 'team/shop' });
  assert.deepEqual(providerTarget(GITHUB), { provider: 'github', apiBase: 'https://api.github.com', path: 'acme/shop' });
  assert.equal(providerTarget({ repository: 'not a repo' }), null);
});

test('checks repository and status scope on GitLab with the saved token', async () => {
  const { fetchFn, calls } = fakeProvider({
    [`GET ${GL}`]: () => ({ body: { permissions: { project_access: { access_level: 40 }, group_access: null } } }),
    'GET https://gitlab.example.com/api/v4/personal_access_tokens/self': () => ({ body: { scopes: ['api'] } }),
  });
  const result = await checkAccess(providerTarget(GITLAB)!, 'glpat-token', fetchFn);
  assert.deepEqual(result.steps.map((step) => [step.name, step.state]), [['repository', 'passed'], ['status_scope', 'passed']]);
  assert.equal(result.canManageHooks, true);
  assert.ok(calls.every((call) => call.headers['PRIVATE-TOKEN'] === 'glpat-token'));
  assert.ok(calls.every((call) => call.url.startsWith('https://gitlab.example.com/')), 'only the source host is called');
});

test('checks repository and status scope: a read-only GitLab token fails with the fix', async () => {
  const { fetchFn } = fakeProvider({
    [`GET ${GL}`]: () => ({ body: { permissions: { project_access: { access_level: 30 } } } }),
    'GET https://gitlab.example.com/api/v4/personal_access_tokens/self': () => ({ body: { scopes: ['read_api', 'read_repository'] } }),
  });
  const result = await checkAccess(providerTarget(GITLAB)!, 'glpat-token', fetchFn);
  const scope = result.steps.find((step) => step.name === 'status_scope')!;
  assert.equal(scope.state, 'failed');
  assert.match(scope.fix, /api scope/);
  assert.equal(result.canManageHooks, false, 'Developer access with read scopes cannot manage webhooks');
});

test('checks repository and status scope: an unknown scope list is unknown, a rejected token fails', async () => {
  const unknown = fakeProvider({ [`GET ${GL}`]: () => ({ body: { permissions: { group_access: { access_level: 50 } } } }) });
  const scopes = await checkAccess(providerTarget(GITLAB)!, 'project-token', unknown.fetchFn);
  assert.equal(scopes.steps[1].state, 'unknown');

  const rejected = fakeProvider({ [`GET ${GL}`]: () => ({ status: 401, body: { message: '401 Unauthorized' } }) });
  const failed = await checkAccess(providerTarget(GITLAB)!, 'bad', rejected.fetchFn);
  assert.deepEqual(failed.steps.map((step) => [step.name, step.state]), [['repository', 'failed'], ['status_scope', 'skipped']]);
  assert.match(failed.steps[0].reason, /rejected/i);
});

test('checks repository and status scope on GitHub from classic scopes, or unknown for fine-grained tokens', async () => {
  const classic = fakeProvider({ 'GET https://api.github.com/repos/acme/shop': () => ({
    body: { permissions: { admin: true } }, headers: { 'x-oauth-scopes': 'repo, admin:repo_hook' } }) });
  const ok = await checkAccess(providerTarget(GITHUB)!, 'ghp-token', classic.fetchFn);
  assert.deepEqual(ok.steps.map((step) => step.state), ['passed', 'passed']);
  assert.equal(ok.canManageHooks, true);
  assert.equal(classic.calls[0].headers.Authorization, 'Bearer ghp-token');

  const fine = fakeProvider({ 'GET https://api.github.com/repos/acme/shop': () => ({ body: { permissions: { admin: false, push: true } } }) });
  const unknown = await checkAccess(providerTarget(GITHUB)!, 'github_pat_x', fine.fetchFn);
  assert.equal(unknown.steps[1].state, 'unknown');
  assert.equal(unknown.canManageHooks, false);
});

// --- route wiring -------------------------------------------------------------------------------------

import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';

export function routeHarness(api: (url: string, init: RequestInit) => Response | undefined, options: { operator?: boolean } = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'https://dia.example.com', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
    canOperateProject: () => options.operator ?? true, isGlobalAdmin: () => false,
    handshakeDeliveryTimeoutMs: 200, handshakePollMs: 10,
  } as any);
  const calls: Array<{ method: string; url: string; body?: any }> = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ method: init.method || 'GET', url, body: init.body ? JSON.parse(String(init.body)) : undefined });
    const answer = api(url, init);
    if (answer) return answer;
    throw new Error(`Unexpected request: ${init.method || 'GET'} ${url}`);
  }) as typeof fetch;
  const run = async (key: string, req: any) => {
    const response = { statusCode: 200, body: undefined as any, setHeader() {},
      status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await handlers.get(key)!(req, response);
    return response;
  };
  return { run, calls, restore: () => { globalThis.fetch = originalFetch; } };
}

export const SOURCE = { project_id: 'shop', repository: 'gitlab.example.com/team/shop', remote_url: 'https://gitlab.example.com/team/shop.git',
  branch: 'main', credential_id: '12345678-1234-5678-1234-567812345678', webhook_verified_at: null };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

test('checks repository and status scope: without a saved token the handshake stops at the repository', async () => {
  const h = routeHarness((url) => {
    if (url.endsWith('/telemetry/git/projects/shop')) return json({ source: SOURCE });
    if (url.endsWith('/telemetry/git/webhook-address')) return json({ url: null });
    if (url.endsWith('/code-quality-github')) return json({ saved: false });
    return undefined;
  });
  try {
    const result = await h.run('GET /api/code-quality/projects/:projectId/git-source/handshake', { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 200);
    assert.deepEqual(result.body.steps.map((item: any) => [item.name, item.state]),
      [['repository', 'failed'], ['status_scope', 'skipped'], ['webhook', 'skipped'], ['delivery', 'skipped']]);
    assert.match(result.body.steps[0].reason, /token|helper/i);
    assert.ok(!h.calls.some((call) => call.url.includes('gitlab.example.com')), 'no provider call without a token');
  } finally { h.restore(); }
});

// --- registration (T8) --------------------------------------------------------------------------------

const GL_PROJECT = 'https://gitlab.example.com/api/v4/projects/team%2Fshop';
const HOOK_URL = 'https://dia.example.com/api/git/gitlab/webhook';

function gitlabApi(options: { hooks?: any[]; refuse?: boolean; level?: number } = {}) {
  const hooks = options.hooks ?? [];
  return (url: string, init: RequestInit): Response | undefined => {
    const method = init.method || 'GET';
    if (url.endsWith('/telemetry/git/projects/shop')) return json({ source: SOURCE });
    if (url.endsWith('/telemetry/git/webhook-address')) return json({ url: 'https://dia.example.com' });
    if (url.endsWith('/telemetry/git/projects/shop/webhook-secret') && method === 'PUT') return json({ set_at: '2026-12-07 12:00:00' });
    if (url.endsWith('/code-quality-github')) return json({ saved: true });
    if (url.endsWith('/code-quality-github-use')) return json({ token: 'glpat-token' });
    if (url === GL_PROJECT) return json({ permissions: { project_access: { access_level: options.level ?? 40 } } });
    if (url === 'https://gitlab.example.com/api/v4/personal_access_tokens/self') return json({ scopes: ['api'] });
    if (url.startsWith(`${GL_PROJECT}/hooks`) && method === 'GET') return json(hooks);
    if (url === `${GL_PROJECT}/hooks` && method === 'POST') {
      if (options.refuse) return json({ message: '403 Forbidden' }, 403);
      hooks.push({ id: 31, url: HOOK_URL });
      return json({ id: 31, url: HOOK_URL }, 201);
    }
    if (url.startsWith(`${GL_PROJECT}/hooks/`) && method === 'PUT') return json({ id: 7, url: HOOK_URL });
    if (url.includes('/test/push_events')) return json({ message: '201 Created' }, 201);
    return undefined;
  };
}
const REGISTER = 'POST /api/code-quality/projects/:projectId/git-source/handshake/register';

test('registers one webhook per source: a new GitLab hook carries the secret, events and address', async () => {
  const h = routeHarness(gitlabApi());
  try {
    const result = await h.run(REGISTER, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 200, JSON.stringify(result.body));
    const created = h.calls.find((call) => call.method === 'POST' && call.url === `${GL_PROJECT}/hooks`)!;
    assert.equal(created.body.url, HOOK_URL);
    assert.equal(created.body.push_events, true);
    assert.equal(created.body.deployment_events, true);
    assert.equal(created.body.merge_requests_events, true);
    assert.equal(created.body.enable_ssl_verification, true);
    const stored = h.calls.find((call) => call.method === 'PUT' && call.url.endsWith('/webhook-secret'))!;
    assert.equal(stored.body.secret, created.body.token, 'the app keeps exactly the secret GitLab received');
    assert.equal(stored.body.hook_id, '31');
    assert.ok(created.body.token.length >= 32);
    assert.ok(!JSON.stringify(result.body).includes(created.body.token), 'the answer never carries the secret');
    assert.equal(result.body.steps.find((item: any) => item.name === 'webhook').state, 'passed');
  } finally { h.restore(); }
});

test('registers one webhook per source: an existing hook for the address is updated, not duplicated', async () => {
  const h = routeHarness(gitlabApi({ hooks: [{ id: 7, url: HOOK_URL }, { id: 8, url: 'https://elsewhere.example/hook' }] }));
  try {
    const result = await h.run(REGISTER, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 200);
    assert.ok(h.calls.some((call) => call.method === 'PUT' && call.url === `${GL_PROJECT}/hooks/7`));
    assert.ok(!h.calls.some((call) => call.method === 'POST' && call.url === `${GL_PROJECT}/hooks`));
  } finally { h.restore(); }
});

test('registers one webhook per source: a refused registration leaves the source unchanged', async () => {
  const h = routeHarness(gitlabApi({ refuse: true }));
  try {
    const result = await h.run(REGISTER, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 502);
    assert.match(result.body.detail, /403 Forbidden/);
    assert.ok(!h.calls.some((call) => call.url.endsWith('/webhook-secret')), 'no secret is stored when the provider refuses');
  } finally { h.restore(); }
});

test('registers one webhook per source: a token that cannot manage webhooks gets the manual settings', async () => {
  const h = routeHarness(gitlabApi({ level: 30 }));
  try {
    const result = await h.run(REGISTER, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 422);
    assert.deepEqual(result.body.manual, { webhook_url: HOOK_URL, events: ['Push events', 'Merge request events', 'Deployment events'] });
    const read = await h.run('GET /api/code-quality/projects/:projectId/git-source/handshake', { params: { projectId: 'shop' } });
    const webhook = read.body.steps.find((item: any) => item.name === 'webhook');
    assert.equal(webhook.state, 'failed');
    assert.match(webhook.fix, /by hand/);
    assert.ok(read.body.manual);
    assert.ok(!h.calls.some((call) => call.method !== 'GET' && call.url.includes('gitlab.example.com')));
  } finally { h.restore(); }
});

test('registers one webhook per source: GitHub hooks use JSON delivery and the push and deployment_status events', async () => {
  const github = { ...SOURCE, repository: 'acme/shop', remote_url: null };
  const h = routeHarness((url, init) => {
    const method = init.method || 'GET';
    if (url.endsWith('/telemetry/git/projects/shop')) return json({ source: github });
    if (url.endsWith('/telemetry/git/webhook-address')) return json({ url: 'https://dia.example.com' });
    if (url.endsWith('/telemetry/git/projects/shop/webhook-secret')) return json({ set_at: 'now' });
    if (url.endsWith('/code-quality-github')) return json({ saved: true });
    if (url.endsWith('/code-quality-github-use')) return json({ token: 'ghp-token' });
    if (url === 'https://api.github.com/repos/acme/shop') {
      return new Response(JSON.stringify({ permissions: { admin: true } }), { headers: { 'x-oauth-scopes': 'repo' } });
    }
    if (url.startsWith('https://api.github.com/repos/acme/shop/hooks') && method === 'GET') return json([]);
    if (url === 'https://api.github.com/repos/acme/shop/hooks' && method === 'POST') return json({ id: 99 }, 201);
    if (url.endsWith('/pings')) return new Response(null, { status: 204 });
    return undefined;
  });
  try {
    const result = await h.run(REGISTER, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 200, JSON.stringify(result.body));
    const created = h.calls.find((call) => call.method === 'POST' && call.url === 'https://api.github.com/repos/acme/shop/hooks')!;
    assert.deepEqual(created.body.events, ['push', 'deployment_status']);
    assert.equal(created.body.config.url, 'https://dia.example.com/api/code-quality/github/webhook');
    assert.equal(created.body.config.content_type, 'json');
    assert.equal(h.calls.find((call) => call.url.endsWith('/webhook-secret'))!.body.secret, created.body.config.secret);
  } finally { h.restore(); }
});

// --- test delivery (T9) -------------------------------------------------------------------------------

const sqlNow = () => new Date().toISOString().slice(0, 19).replace('T', ' ');

function deliveryApi(options: { arrives: boolean; verifiedAt?: string | null }) {
  let verifiedAt: string | null = options.verifiedAt ?? null;
  const base = gitlabApi({ hooks: [{ id: 7, url: HOOK_URL }] });
  return (url: string, init: RequestInit): Response | undefined => {
    if (url.endsWith('/telemetry/git/projects/shop')) return json({ source: { ...SOURCE, webhook_verified_at: verifiedAt } });
    if (url === `${GL_PROJECT}/hooks/7/test/push_events` && init.method === 'POST') {
      // GitLab sends the event; the webhook route records it a moment later.
      if (options.arrives) setTimeout(() => { verifiedAt = sqlNow(); }, 30);
      return json({ message: '201 Created' }, 201);
    }
    return base(url, init);
  };
}
const HANDSHAKE = 'POST /api/code-quality/projects/:projectId/git-source/handshake';

test('waits for the test delivery and passes when it arrives', async () => {
  const h = routeHarness(deliveryApi({ arrives: true }));
  try {
    const result = await h.run(HANDSHAKE, { params: { projectId: 'shop' } });
    assert.equal(result.statusCode, 200, JSON.stringify(result.body));
    assert.deepEqual(result.body.steps.map((item: any) => item.state), ['passed', 'passed', 'passed', 'passed']);
    assert.ok(h.calls.some((call) => call.method === 'POST' && call.url === `${GL_PROJECT}/hooks/7/test/push_events`));
  } finally { h.restore(); }
});

test('waits for the test delivery and fails with the address when nothing arrives in time', async () => {
  const h = routeHarness(deliveryApi({ arrives: false }));
  try {
    const result = await h.run(HANDSHAKE, { params: { projectId: 'shop' } });
    const delivery = result.body.steps.find((item: any) => item.name === 'delivery');
    assert.equal(delivery.state, 'failed');
    assert.ok(delivery.reason.includes(HOOK_URL), 'the reason names the address the provider could not reach');
  } finally { h.restore(); }
});

test('waits for the test delivery only on request: reading the handshake reports the last delivery', async () => {
  const never = routeHarness(deliveryApi({ arrives: false }));
  try {
    const read = await never.run('GET /api/code-quality/projects/:projectId/git-source/handshake', { params: { projectId: 'shop' } });
    assert.equal(read.body.steps.find((item: any) => item.name === 'delivery').state, 'unknown');
    assert.ok(!never.calls.some((call) => call.url.includes('/test/push_events')), 'reading never asks for a delivery');
  } finally { never.restore(); }
  const seen = routeHarness(deliveryApi({ arrives: false, verifiedAt: '2026-12-07 09:00:00' }));
  try {
    const read = await seen.run('GET /api/code-quality/projects/:projectId/git-source/handshake', { params: { projectId: 'shop' } });
    const delivery = read.body.steps.find((item: any) => item.name === 'delivery');
    assert.equal(delivery.state, 'passed');
    assert.match(delivery.reason, /2026-12-07 09:00:00/);
  } finally { seen.restore(); }
});
