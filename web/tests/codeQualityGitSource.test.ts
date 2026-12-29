import assert from 'node:assert/strict';
import test from 'node:test';
import { createHmac } from 'node:crypto';
import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';

function routeHarness(more: Record<string, unknown> = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  const routes = registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true, ...more,
  } as any);
  const response = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  return { handlers, response, routes };
}

test('Git synchronization forwards a one-use project-scoped OS token without returning it', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, init });
    if (url.endsWith('/telemetry/git/projects/pizza')) return new Response(JSON.stringify({ source: { credential_id: '12345678-1234-5678-1234-567812345678' } }));
    if (url.endsWith('/code-quality-github')) return new Response(JSON.stringify({ saved: true }));
    if (url.endsWith('/code-quality-github-use')) return new Response(JSON.stringify({ token: 'transient-github-secret' }));
    if (url.endsWith('/telemetry/git/projects/pizza/sync')) {
      assert.equal(JSON.parse(String(init?.body)).token, 'transient-github-secret');
      return new Response(JSON.stringify({ commit_sha: 'a'.repeat(40), revision_id: 'rev_123', state: 'queued' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/git-source/sync');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(JSON.stringify(response.body).includes('transient-github-secret'), false);
    const helper = calls.find((call) => call.url.endsWith('/code-quality-github-use'));
    assert.ok(helper);
    const auth = (helper.init?.headers as Record<string, string>).Authorization;
    const claims = JSON.parse(Buffer.from(auth.split('.')[1], 'base64url').toString());
    assert.equal(claims.project_id, 'pizza');
    assert.equal(claims.operation, 'code-quality-github-fetch');
    assert.equal(claims.target_id, '12345678-1234-5678-1234-567812345678');
  } finally { globalThis.fetch = originalFetch; }
});

test('public Git repositories synchronize without retrieving a stored token', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, init });
    if (url.endsWith('/telemetry/git/projects/pizza')) return new Response(JSON.stringify({ source: { credential_id: '12345678-1234-5678-1234-567812345678' } }));
    if (url.endsWith('/code-quality-github')) return new Response(JSON.stringify({ saved: false }));
    if (url.endsWith('/telemetry/git/projects/pizza/sync')) {
      assert.deepEqual(JSON.parse(String(init?.body)), {});
      return new Response(JSON.stringify({ commit_sha: 'a'.repeat(40), revision_id: 'rev_123', state: 'queued' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/git-source/sync');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(calls.some((call) => call.url.endsWith('/code-quality-github-use')), false);
  } finally { globalThis.fetch = originalFetch; }
});

test('without a saved token, sync uses the signed-in user\'s own Git token, even when the desktop helper is down', async () => {
  const originalFetch = globalThis.fetch;
  const run = async (helper: () => Response, signIn: unknown) => {
    const asked: any[] = [];
    const { handlers, response } = routeHarness({ signInToken: (sub: string, source: any) => { asked.push([sub, source.remote_url]); return signIn; } });
    let sent: any;
    globalThis.fetch = (async (input: any, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/projects/pizza')) return new Response(JSON.stringify({ source: { credential_id: 'c', remote_url: 'https://git.example.com/a/b.git' } }));
      if (url.endsWith('/code-quality-github')) return helper();
      if (url.endsWith('/code-quality-github-use')) return new Response(JSON.stringify({ token: 'saved' }));
      sent = JSON.parse(String(init?.body)); return new Response('{}');
    }) as typeof fetch;
    await handlers.get('POST /api/code-quality/projects/:projectId/git-source/sync')!({ params: { projectId: 'pizza' } }, response);
    assert.deepEqual(asked, [['alice', 'https://git.example.com/a/b.git']]);
    return { sent, status: response.statusCode };
  };
  const token = { token: 'mine', username: 'oauth2' };
  const mine = { token: 'mine', token_username: 'oauth2' };
  try {
    assert.deepEqual((await run(() => new Response('{"saved":false}'), token)).sent, mine);
    assert.deepEqual((await run(() => { throw new Error('down'); }, token)).sent, mine);
    assert.deepEqual((await run(() => new Response('{"saved":true}'), token)).sent, { token: 'saved' }, 'a saved token still comes first');
    assert.equal((await run(() => { throw new Error('down'); }, null)).sent, undefined);
  } finally { globalThis.fetch = originalFetch; }
});

test('a private project added from Git is skipped, not failed, while no token is available', async () => {
  const originalFetch = globalThis.fetch;
  const { routes } = routeHarness({ isPrivateGitProject: (id: string) => id === 'private' });
  const synced: string[] = [];
  globalThis.fetch = (async (input: any) => {
    const url = String(input);
    if (url.endsWith('/code-quality-github')) return new Response('{"saved":false}');
    synced.push(url); return new Response('{}');
  }) as typeof fetch;
  try {
    const target = { user_id: 'alice', credential_id: 'c' };
    assert.equal(await routes.syncGitTarget({ ...target, project_id: 'private' }), false);
    assert.deepEqual(synced, []);
    assert.equal(await routes.syncGitTarget({ ...target, project_id: 'public' }), true);
  } finally { globalThis.fetch = originalFetch; }
});

test('GitHub webhook rejects an invalid HMAC before making API requests', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const originalSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
  process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = 's'.repeat(40);
  let apiCalled = false;
  globalThis.fetch = (async () => { apiCalled = true; return new Response('{}'); }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/github/webhook');
    assert.ok(handler);
    await handler({ body: {}, rawBody: Buffer.from('{"ref":"refs/heads/main"}'),
      header: (name: string) => name.toLowerCase() === 'x-hub-signature-256' ? 'sha256=bad' : 'push' }, response);
    assert.equal(response.statusCode, 401);
    assert.equal(apiCalled, false);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalSecret === undefined) delete process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
    else process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = originalSecret;
  }
});

test('verified push webhook resolves configured branch and asks API to fetch it', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const originalSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
  const secret = 's'.repeat(40);
  process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = secret;
  const raw = Buffer.from(JSON.stringify({
    ref: 'refs/heads/main', after: 'b'.repeat(40), repository: { full_name: 'Owner/Repo' },
  }));
  const signature = `sha256=${createHmac('sha256', secret).update(raw).digest('hex')}`;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, init });
    if (url.includes('/telemetry/git/webhook-target?')) return new Response(JSON.stringify({
      project_id: 'pizza', user_id: 'alice', repository: 'owner/repo', branch: 'main',
      credential_id: '12345678-1234-5678-1234-567812345678',
    }));
    if (url.endsWith('/code-quality-github')) return new Response(JSON.stringify({ saved: true }));
    if (url.endsWith('/code-quality-github-use')) return new Response(JSON.stringify({ token: 'transient-token' }));
    if (url.endsWith('/telemetry/git/projects/pizza/sync')) {
      assert.equal(JSON.parse(String(init?.body)).token, 'transient-token');
      assert.equal(JSON.stringify(init?.body).includes('b'.repeat(40)), false);
      return new Response(JSON.stringify({ commit_sha: 'c'.repeat(40), state: 'queued' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/github/webhook');
    assert.ok(handler);
    await handler({ body: {}, rawBody: raw, header: (name: string) => {
      if (name.toLowerCase() === 'x-hub-signature-256') return signature;
      if (name.toLowerCase() === 'x-github-event') return 'push';
      return undefined;
    } }, response);
    assert.equal(response.statusCode, 202);
    assert.equal(calls.some((call) => call.url.endsWith('/telemetry/git/projects/pizza/sync')), true);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalSecret === undefined) delete process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
    else process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = originalSecret;
  }
});

test('repository inspection forwards the URL and a one-use token, and never reads the saved credential', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push(url);
    if (!url.endsWith('/telemetry/git/inspect')) throw new Error(`Unexpected request: ${url}`);
    assert.deepEqual(JSON.parse(String(init?.body)), { repository: 'git@github.com:o/r.git', token: 'once' });
    return new Response(JSON.stringify({ default_branch: 'main', branches: [{ name: 'main', commit: 'a'.repeat(40), is_default: true }] }));
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/git-source/inspect');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza' }, body: { repository: 'git@github.com:o/r.git', token: 'once' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(response.body.default_branch, 'main');
    assert.deepEqual(calls, ['http://python-api/telemetry/git/inspect']);
  } finally { globalThis.fetch = originalFetch; }
});

const DONOR_CREDENTIAL = '11111111-1111-4111-8111-111111111111';

test('a token saved for another project on the same host is offered without its credential id', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  // The helper answers saved:true only for the donor credential; the untokened source is not offered.
  const helperCalls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/telemetry/git/credential-sources')) {
      return new Response(JSON.stringify({ sources: [
        { project_id: 'api', repository: 'gitlab.example.com/team/api', credential_id: DONOR_CREDENTIAL },
        { project_id: 'api-2', repository: 'gitlab.example.com/team/api-2', credential_id: DONOR_CREDENTIAL },
        { project_id: 'untokened', repository: 'gitlab.example.com/team/none', credential_id: '22222222-2222-4222-8222-222222222222' }] }));
    }
    if (url.endsWith('/code-quality-github')) {
      const body = JSON.parse(String(init?.body)); helperCalls.push(body.target_id);
      return new Response(JSON.stringify({ saved: body.target_id === DONOR_CREDENTIAL }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('GET /api/code-quality/projects/:projectId/git-source/shared-credentials');
    assert.ok(handler);
    await handler({ params: { projectId: 'web' }, query: { repository: 'https://gitlab.example.com/team/web.git' } }, response);
    assert.equal(response.statusCode, 200);
    assert.deepEqual(response.body, { sources: [{ project_id: 'api', repository: 'gitlab.example.com/team/api', projects: ['api', 'api-2'] }] });
    assert.equal(JSON.stringify(response.body).includes(DONOR_CREDENTIAL), false);
  } finally { globalThis.fetch = originalFetch; }
});

test('inspecting a private repository can use the token saved for another project on that host', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/telemetry/git/credential-sources')) {
      return new Response(JSON.stringify({ sources: [{ project_id: 'api', repository: 'gitlab.example.com/team/api', credential_id: DONOR_CREDENTIAL }] }));
    }
    if (url.endsWith('/code-quality-github')) return new Response(JSON.stringify({ saved: true }));
    if (url.endsWith('/code-quality-github-use')) {
      assert.equal(JSON.parse(String(init?.body)).project_id, 'api');
      return new Response(JSON.stringify({ token: 'host-token' }));
    }
    if (url.endsWith('/telemetry/git/inspect')) {
      assert.deepEqual(JSON.parse(String(init?.body)), { repository: 'https://gitlab.example.com/team/web.git', token: 'host-token' });
      return new Response(JSON.stringify({ default_branch: 'main', branches: [] }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/git-source/inspect');
    assert.ok(handler);
    await handler({ params: { projectId: 'web' }, body: { repository: 'https://gitlab.example.com/team/web.git', use_saved_token_from: 'api' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(JSON.stringify(response.body).includes('host-token'), false);
    // A project that is not on the offered list cannot lend its token.
    await handler({ params: { projectId: 'web' }, body: { repository: 'https://gitlab.example.com/team/web.git', use_saved_token_from: 'stranger' } }, response);
    assert.equal(response.statusCode, 422);
  } finally { globalThis.fetch = originalFetch; }
});

test('removing a shared token only unlinks this project; the token stays for the others', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; method?: string; body?: any }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, method: init?.method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.endsWith('/telemetry/git/projects/web') && (init?.method ?? 'GET') === 'GET') {
      return new Response(JSON.stringify({ source: { credential_id: DONOR_CREDENTIAL, shared_with: ['api'], branch: 'main',
        repository: 'gitlab.example.com/team/web', remote_url: 'https://gitlab.example.com/team/web.git' } }));
    }
    if (url.endsWith('/telemetry/git/projects/web') && init?.method === 'PUT') return new Response(JSON.stringify({ source: {} }));
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('DELETE /api/code-quality/projects/:projectId/git-source/credential');
    assert.ok(handler);
    await handler({ params: { projectId: 'web' } }, response);
    assert.equal(response.statusCode, 200);
    assert.deepEqual(response.body, { saved: false, unlinked: true });
    assert.equal(calls.some((call) => call.url.endsWith('/code-quality-github')), false, 'the shared token must not be deleted');
    assert.deepEqual(calls.find((call) => call.method === 'PUT')?.body,
      { repository: 'https://gitlab.example.com/team/web.git', branch: 'main', fresh_credential: true });
  } finally { globalThis.fetch = originalFetch; }
});

test('re-indexing a revision needs project administrator access and forwards to the API', async () => {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  let manage = false;
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
    canManageProject: () => manage,
  } as any);
  const response = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  const handler = handlers.get('POST /api/code-quality/projects/:projectId/revisions/:revisionId/reindex');
  assert.ok(handler);
  await handler({ params: { projectId: 'pizza', revisionId: 'rev_1' } }, response);
  assert.equal(response.statusCode, 403);
  manage = true;
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; method?: string }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), method: init?.method });
    return new Response(JSON.stringify({ queued: true }));
  }) as typeof fetch;
  try {
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_1' } }, response);
    assert.equal(response.statusCode, 200);
    assert.deepEqual(calls, [{ url: 'http://python-api/code-quality/projects/pizza/revisions/rev_1/reindex', method: 'POST' }]);
  } finally { globalThis.fetch = originalFetch; }
});

test('continuing stopped indexing needs project operator access and forwards to the API', async () => {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  let operate = false;
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
    canOperateProject: () => operate,
  } as any);
  const response = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  const handler = handlers.get('POST /api/code-quality/projects/:projectId/revisions/:revisionId/continue-index')!;
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; method?: string }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), method: init?.method });
    return new Response(JSON.stringify({ continued: true }));
  }) as typeof fetch;
  try {
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_1' } }, response);
    assert.deepEqual([response.statusCode, calls.length], [403, 0]);
    operate = true;
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_1' } }, response);
    assert.equal(response.statusCode, 200);
    assert.deepEqual(calls, [{ url: 'http://python-api/code-quality/projects/pizza/revisions/rev_1/continue-index', method: 'POST' }]);
  } finally { globalThis.fetch = originalFetch; }
});

test('a verified GitHub deployment event, which older webhooks still send, is accepted and ignored', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const originalSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
  const secret = 's'.repeat(40);
  process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = secret;
  const sha = 'c'.repeat(40);
  const raw = Buffer.from(JSON.stringify({ deployment_status: { state: 'success' },
    deployment: { sha, environment: 'production' }, repository: { full_name: 'Owner/Repo' } }));
  const signature = `sha256=${createHmac('sha256', secret).update(raw).digest('hex')}`;
  const calls: Array<{ url: string; body: any }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, body: JSON.parse(String(init?.body || '{}')) });
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    await handlers.get('POST /api/code-quality/github/webhook')!({ body: {}, rawBody: raw, header: (name: string) => {
      if (name.toLowerCase() === 'x-hub-signature-256') return signature;
      if (name.toLowerCase() === 'x-github-event') return 'deployment_status';
      return undefined;
    } }, response);
    assert.equal(response.statusCode, 202);
    // The source lookup that picks the verifying secret comes first (git-source-handshake clause 6).
    assert.equal(calls[0].url, 'http://python-api/telemetry/git/webhook-target?repository=Owner%2FRepo');
    assert.equal(calls.length, 1, 'nothing is passed on');
    assert.deepEqual(response.body, { accepted: true, ignored: true });
  } finally {
    globalThis.fetch = originalFetch;
    if (originalSecret === undefined) delete process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
    else process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = originalSecret;
  }
});

test('GitHub webhook verifies with the source secret, records the delivery and answers pings', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const originalSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
  const envSecret = 's'.repeat(40);
  const sourceSecret = 'q'.repeat(43);
  process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = envSecret;
  const raw = Buffer.from(JSON.stringify({ zen: 'Keep it simple.', hook_id: 7, repository: { full_name: 'Owner/Repo' } }));
  const sign = (secret: string) => `sha256=${createHmac('sha256', secret).update(raw).digest('hex')}`;
  const verified: unknown[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/telemetry/git/webhook-target?')) return new Response(JSON.stringify({
      project_id: 'pizza', user_id: 'alice', repository: 'owner/repo', branch: 'main', provider: 'github',
      credential_id: '12345678-1234-5678-1234-567812345678', secret: sourceSecret,
    }));
    if (url.endsWith('/telemetry/git/webhook-verified')) { verified.push(JSON.parse(String(init?.body))); return new Response(null, { status: 204 }); }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  const send = async (signature: string) => {
    response.statusCode = 200;
    await handlers.get('POST /api/code-quality/github/webhook')!({ body: {}, rawBody: raw, header: (name: string) => {
      if (name.toLowerCase() === 'x-hub-signature-256') return signature;
      if (name.toLowerCase() === 'x-github-event') return 'ping';
      return undefined;
    } }, response);
    return response.statusCode;
  };
  try {
    assert.equal(await send(sign(sourceSecret)), 202);
    assert.deepEqual(verified, [{ repository: 'owner/repo' }]);
    assert.equal(await send(sign(envSecret)), 401, 'a source with its own secret does not accept the server-wide one');
    assert.equal(verified.length, 1);
  } finally {
    globalThis.fetch = originalFetch;
    if (originalSecret === undefined) delete process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
    else process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = originalSecret;
  }
});

test('the webhook secret route returns a new secret once, with the address to enter', async () => {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  let operator = true;
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'https://dia.example.com', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
    canOperateProject: () => operator,
  });
  const headers: Record<string, string> = {};
  const response = { statusCode: 200, body: undefined as any, setHeader(name: string, value: string) { headers[name] = value; },
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push(`${init?.method || 'GET'} ${url}`);
    if (url.endsWith('/telemetry/git/webhook-address')) return new Response(JSON.stringify({ url: null }));
    if (url.endsWith('/telemetry/git/projects/pizza/webhook-secret')) {
      return new Response(JSON.stringify({ secret: 'z'.repeat(43), provider: 'gitlab', set_at: '2026-12-07 10:00:00' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/git-source/webhook-secret');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(response.body.secret, 'z'.repeat(43));
    assert.equal(response.body.webhook_url, 'https://dia.example.com/api/git/gitlab/webhook');
    assert.deepEqual(response.body.events, ['Push events', 'Merge request events']);
    assert.equal(headers['Cache-Control'], 'no-store');
    assert.deepEqual(calls, ['POST http://python-api/telemetry/git/projects/pizza/webhook-secret',
      'GET http://python-api/telemetry/git/webhook-address']);

    operator = false;
    response.statusCode = 200;
    await handler({ params: { projectId: 'pizza' } }, response);
    assert.equal(response.statusCode, 403);
    assert.equal(calls.length, 2, 'a viewer never reaches the API');
  } finally { globalThis.fetch = originalFetch; }
});

test('the webhook address uses the saved setting first and only a global admin may change it', async () => {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  let admin = false;
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000/', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true,
    isGlobalAdmin: () => admin,
  } as any);
  const response = () => ({ statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } });
  let saved: string | null = null;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input).endsWith('/telemetry/git/webhook-address')) {
      if (init?.method === 'PUT') saved = JSON.parse(String(init.body)).url;
      return new Response(JSON.stringify({ url: saved }));
    }
    throw new Error(`Unexpected request: ${input}`);
  }) as typeof fetch;
  try {
    const read = response();
    await handlers.get('GET /api/code-quality/git-webhook-address')!({}, read);
    assert.deepEqual(read.body, { url: 'http://localhost:3000', source: 'origin' });
    const denied = response();
    await handlers.get('PUT /api/code-quality/git-webhook-address')!({ body: { url: 'https://dia.example.com' } }, denied);
    assert.equal(denied.statusCode, 403);
    assert.equal(saved, null);
    admin = true;
    const ok = response();
    await handlers.get('PUT /api/code-quality/git-webhook-address')!({ body: { url: 'https://dia.example.com' } }, ok);
    assert.deepEqual(ok.body, { url: 'https://dia.example.com', source: 'setting' });
  } finally { globalThis.fetch = originalFetch; }
});
