import assert from 'node:assert/strict';
import test from 'node:test';
import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';

function routeHarness(extra: Record<string, unknown> = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  registerCodeQualityRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true, ...extra,
  } as any);
  const response = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  return { handlers, response };
}

test('assessment retrieves the SonarQube token once and forwards it only to the authorized assessment API', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const credentialId = '12345678-1234-5678-1234-567812345678';
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input); calls.push({ url, init });
    if (url.endsWith('/code-quality/projects/pizza/outline')) return new Response(JSON.stringify({ connection: null }));
    if (url.endsWith('/code-quality/projects/pizza/external-analyzers')) return new Response(JSON.stringify({
      settings: { sonarqube: { enabled: true, credential_id: credentialId } },
    }));
    if (url.endsWith('/code-quality-sonarqube-use')) return new Response(JSON.stringify({ token: 'transient-sonar-token' }));
    if (url.endsWith('/code-quality/projects/pizza/revisions/rev_123/assess')) {
      assert.deepEqual(JSON.parse(String(init?.body)), { sonarqube_token: 'transient-sonar-token' });
      return new Response(JSON.stringify({ report_id: 'qa_123' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/revisions/:revisionId/assess');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_123' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(JSON.stringify(response.body).includes('transient-sonar-token'), false);
    const helper = calls.find((call) => call.url.endsWith('/code-quality-sonarqube-use'));
    assert.ok(helper);
    const auth = (helper.init?.headers as Record<string, string>).Authorization;
    const claims = JSON.parse(Buffer.from(auth.split('.')[1], 'base64url').toString());
    assert.equal(claims.project_id, 'pizza');
    assert.equal(claims.operation, 'code-quality-sonarqube-fetch');
    assert.equal(claims.target_id, credentialId);
  } finally { globalThis.fetch = originalFetch; }
});

test('worker connection checks forward only the selected project worker settings through the authenticated API', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return new Response(JSON.stringify({ status: 'ready', analyzers: { sonarqube: { status: 'ready' } } }));
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/external-analyzers/worker/check');
    assert.ok(handler);
    const worker = { endpoint: 'https://worker.example.test', certificate_sha256: 'a'.repeat(64), source_transfer_consent: true };
    await handler({ params: { projectId: 'pizza' }, body: { worker } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(calls.length, 1);
    assert.ok(calls[0].url.endsWith('/code-quality/projects/pizza/external-analyzers/worker/check'));
    assert.deepEqual(JSON.parse(String(calls[0].init?.body)), { worker });
    assert.equal((calls[0].init?.headers as Record<string, string>)['X-User-Id'], 'alice');
  } finally { globalThis.fetch = originalFetch; }
});

test('a background assessment is forwarded with the background flag and answers with the run, not the report', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input); urls.push(url);
    if (url.includes('/assess?background=true')) return new Response(JSON.stringify({ run_id: 'asr_1', status: 'running' }), { status: 202 });
    return new Response(JSON.stringify({ connection: null, settings: {} }));
  }) as typeof fetch;
  try {
    const handler = handlers.get('POST /api/code-quality/projects/:projectId/revisions/:revisionId/assess');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_123' }, query: { background: 'true' } }, response);
    assert.equal(response.statusCode, 202);
    assert.deepEqual(response.body, { run_id: 'asr_1', status: 'running' });
    assert.ok(urls.some((url) => url.endsWith('/revisions/rev_123/assess?background=true')));
  } finally { globalThis.fetch = originalFetch; }
});

test('the latest assessment run of a revision is read through the authenticated API', async () => {
  const { handlers, response } = routeHarness();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    assert.ok(String(input).endsWith('/code-quality/projects/pizza/revisions/rev_123/assessment-run'));
    return new Response(JSON.stringify({ run: { id: 'asr_1', status: 'running' } }));
  }) as typeof fetch;
  try {
    const handler = handlers.get('GET /api/code-quality/projects/:projectId/revisions/:revisionId/assessment-run');
    assert.ok(handler);
    await handler({ params: { projectId: 'pizza', revisionId: 'rev_123' } }, response);
    assert.equal(response.statusCode, 200);
    assert.equal(response.body.run.status, 'running');
  } finally { globalThis.fetch = originalFetch; }
});

test('a false-positive mark is forwarded with its reason, and a mark for all projects needs the global administrator', async () => {
  const originalFetch = globalThis.fetch;
  const bodies: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.ok(String(input).endsWith('/code-quality/projects/pizza/false-positives'));
    bodies.push(String(init?.body));
    return new Response(JSON.stringify({ mark: { mark_id: 'fp_1' } }));
  }) as typeof fetch;
  try {
    const member = routeHarness({ isGlobalAdmin: () => false });
    const post = member.handlers.get('POST /api/code-quality/projects/:projectId/false-positives');
    assert.ok(post);
    const body = { rule: 'php:S1523', category: 'security', reason: 'Generated code.', scope: 'project' };
    await post({ params: { projectId: 'pizza' }, body }, member.response);
    assert.equal(member.response.statusCode, 200);
    assert.deepEqual(JSON.parse(bodies[0]), body);

    const everywhere = routeHarness({ isGlobalAdmin: () => false });
    await post({ params: { projectId: 'pizza' }, body: { ...body, scope: 'global' } }, everywhere.response);
    assert.equal(everywhere.response.statusCode, 403);
    assert.equal(bodies.length, 1);   // nothing was forwarded

    const admin = routeHarness({ isGlobalAdmin: () => true });
    await admin.handlers.get('POST /api/code-quality/projects/:projectId/false-positives')!({ params: { projectId: 'pizza' }, body: { ...body, scope: 'global' } }, admin.response);
    assert.equal(admin.response.statusCode, 200);
    assert.equal(bodies.length, 2);
  } finally { globalThis.fetch = originalFetch; }
});

test('AI suggestions are read with project access and started only by an operator', async () => {
  const originalFetch = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push(`${init?.method ?? 'GET'} ${String(input)}`);
    return new Response(JSON.stringify({ outputs: [], running: [], failed: [] }));
  }) as typeof fetch;
  const reportId = 'qa_' + 'a'.repeat(32);
  try {
    const viewer = routeHarness({ canOperateProject: () => false });
    const read = viewer.handlers.get('GET /api/code-quality/projects/:projectId/reports/:reportId/suggestions');
    const start = viewer.handlers.get('POST /api/code-quality/projects/:projectId/reports/:reportId/suggestions');
    assert.ok(read && start);
    await read({ params: { projectId: 'pizza', reportId } }, viewer.response);
    assert.equal(viewer.response.statusCode, 200);
    const denied = routeHarness({ canOperateProject: () => false });
    await denied.handlers.get('POST /api/code-quality/projects/:projectId/reports/:reportId/suggestions')!({ params: { projectId: 'pizza', reportId }, body: { kind: 'plan' } }, denied.response);
    assert.equal(denied.response.statusCode, 403);
    assert.equal(calls.filter((call) => call.startsWith('POST')).length, 0);   // nothing reached the API, so nothing was sent to the model

    const operator = routeHarness({ canOperateProject: () => true });
    await operator.handlers.get('POST /api/code-quality/projects/:projectId/reports/:reportId/suggestions')!({ params: { projectId: 'pizza', reportId }, body: { kind: 'plan' } }, operator.response);
    assert.equal(operator.response.statusCode, 200);
    assert.ok(calls.some((call) => call.startsWith('POST') && call.endsWith(`/reports/${reportId}/suggestions`)));
  } finally { globalThis.fetch = originalFetch; }
});
