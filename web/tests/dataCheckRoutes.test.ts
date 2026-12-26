import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import test from 'node:test';
import { registerDataCheckRoutes } from '../src/server/dataCheckRoutes';

const secret = 's'.repeat(40);
const origin = 'https://app.example';
const checkId = `dc_${'1'.repeat(32)}`;
const digest = 'd'.repeat(64);
const source = { project_id: 'shop', environment: 'staging', host_id: 'a'.repeat(64), container_id: 'b'.repeat(64),
  image_id: `sha256:${'c'.repeat(64)}`, service: 'database', state: 'running', updated_at: '2026-12-24 12:00:00' };
const BASE = '/api/runtime/projects/:projectId/data-checks';
type Role = 'viewer' | 'operator' | 'admin' | null;

function harness(role: Role = 'admin', secretValue = secret) {
  const routes = new Map<string, (req: any, res: any) => Promise<any>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete'].map(method => [method,
    (path: string, ...chain: Array<(req: any, res: any) => Promise<any>>) => routes.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  const state = {
    role, user: { sub: 'alice' } as { sub: string } | null, calls: [] as { method: string; path: string; body: any; headers: any }[],
    environments: [{ environment: 'staging', enabled: true }] as unknown, sources: [source] as unknown,
    check: { digest, status: 'confirmed', version: 3 } as unknown, status: 200, down: false,
    repair: 'e'.repeat(64) as unknown, repairStatus: 200,
  };
  registerDataCheckRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: secretValue, webOrigin: origin,
    getUser: () => state.user, canAccessProject: (_user, project) => project === 'shop' && state.role !== null,
    canOperateProject: () => state.role === 'operator' || state.role === 'admin', isProjectAdmin: () => state.role === 'admin' });
  const upstream = (async (url: any, init: any) => {
    if (state.down) throw new Error('refused');
    const target = new URL(String(url));
    state.calls.push({ method: init.method, path: target.pathname + target.search,
      body: init.body ? JSON.parse(init.body) : undefined, headers: init.headers });
    if (state.status === 204) return new Response(null, { status: 204 });
    const body = target.pathname.endsWith('/environments') ? { environments: state.environments }
      : target.pathname === '/schema-drafts/runtime/sources' ? { sources: state.sources } : target.pathname.endsWith('/repair') ? { digest: state.repair } : { check: state.check };
    return Response.json(body, { status: target.pathname.endsWith('/repair') ? state.repairStatus : state.status });
  }) as typeof fetch;
  async function send(route: string, options: { params?: object; body?: unknown; query?: object; from?: string } = {}) {
    const [method, path] = route.split(' ');
    const response = { statusCode: 200, body: undefined as any, headers: {} as Record<string, string>,
      status(value: number) { this.statusCode = value; return this; }, json(value: unknown) { this.body = value; return this; },
      end() { return this; }, setHeader(key: string, value: string) { this.headers[key] = value; } };
    const original = globalThis.fetch;
    globalThis.fetch = upstream;
    try {
      await routes.get(`${method} ${BASE}${path}`)!({ method, params: { projectId: 'shop', ...options.params },
        body: options.body, query: options.query ?? {}, get: () => options.from ?? origin }, response);
    } finally { globalThis.fetch = original; }
    return response;
  }
  return { state, send, routes };
}
const run = { operation: 'check', source, database: 'app', check_id: checkId, version: 3 };
const claimsOf = (token: string) => JSON.parse(Buffer.from(token.split('.')[1], 'base64url').toString());

test('a check token is bound to the user, container, database and the saved hash', async () => {
  const { send, state } = harness('operator');
  const answer = await send('POST /authorization', { body: run });
  assert.equal(answer.statusCode, 200);
  assert.equal(answer.headers['Cache-Control'], 'no-store');
  const claims = claimsOf(answer.body.token);
  const { exp, jti, ...bound } = claims;
  assert.deepEqual(bound, { aud: 'runtime-helper', origin, sub: 'alice', operation: 'runtime-data-check-check',
    project_id: 'shop', environment: 'staging', host_id: source.host_id, container_id: source.container_id,
    image_id: source.image_id, database: 'app', schemas: [], check_sha256: digest });
  assert.ok(exp > Date.now() / 1000 && exp <= Date.now() / 1000 + 120);
  const again = claimsOf((await send('POST /authorization', { body: run })).body.token);
  assert.notEqual(again.jti, jti);
  const [head, body, signature] = answer.body.token.split('.');
  const key = crypto.createHmac('sha256', secret).update('devassistant-runtime-helper-v1').digest();
  assert.equal(signature, crypto.createHmac('sha256', key).update(`${head}.${body}`).digest('base64url'));
  assert.ok(state.calls.every(call => call.headers['X-User-Id'] === 'alice' && call.headers['X-Internal-Secret'] === secret));
});

test('the environments come with what the user may do and which ones report', async () => {
  for (const [role, operate, administer] of [['viewer', false, false], ['operator', true, false], ['admin', true, true]] as const) {
    const { send, state } = harness(role);
    state.sources = [source, { ...source, container_id: 'e'.repeat(64) }, { ...source, environment: 'prod-eu' }, { ...source, project_id: 'other', environment: 'secret' }];
    assert.deepEqual((await send('GET /environments')).body, { environments: state.environments, can_operate: operate, can_administer: administer,
      reporting: operate ? [{ environment: 'prod-eu', production_name: true }, { environment: 'staging', production_name: false }] : null });
  }
  const { send, state } = harness('operator');
  state.sources = 'unavailable';
  const answer = await send('GET /environments');
  assert.equal(answer.statusCode, 200);
  assert.equal(answer.body.reporting, null);
});

test('the query of a check is rendered by the API for a named engine and key', async () => {
  const { send, state } = harness('viewer');
  assert.equal((await send('GET /checks/:checkId/query', { params: { checkId }, query: { engine: 'mysql', key: ['id', 'a&b'] } })).statusCode, 200);
  assert.equal(state.calls[0].path, `/data-checks/projects/shop/checks/${checkId}/query?engine=mysql&key=id&key=a%26b`);
  for (const query of [{}, { engine: ['mysql'] }, { engine: 'mysql', key: { a: 'b' } }, { engine: 'mysql', key: Array(17).fill('id') }]) {
    assert.equal((await send('GET /checks/:checkId/query', { params: { checkId }, query })).statusCode, 400);
  }
  assert.equal(state.calls.length, 1);
});

test('only an operator asks for a draft, and only its own fields are passed on', async () => {
  const body = { description: 'totals are wrong', engine: 'mysql', table: 0, tables: [] };
  assert.equal((await harness('viewer').send('POST /draft', { body })).statusCode, 403);
  const { send, state } = harness('operator');
  assert.equal((await send('POST /draft', { body, from: 'https://evil.example' })).statusCode, 403);
  assert.equal((await send('POST /draft', { body: { ...body, samples: [1] } })).statusCode, 400);
  assert.equal(state.calls.length, 0);
  assert.equal((await send('POST /draft', { body })).statusCode, 200);
  assert.deepEqual([state.calls[0].path, state.calls[0].body], ['/data-checks/projects/shop/draft', body]);
});

test('a preview token is bound to the check together with its repair rule', async () => {
  const preview = { ...run, operation: 'preview', repair: { rule: 'set_null', column: 'customer_id' } };
  const { send, state } = harness('operator');
  const claims = claimsOf((await send('POST /authorization', { body: preview })).body.token);
  assert.equal(claims.operation, 'runtime-data-check-preview');
  assert.equal(claims.repair_sha256, 'e'.repeat(64));
  const asked = state.calls.at(-1)!;
  assert.deepEqual([asked.path, asked.body], [`/data-checks/projects/shop/checks/${checkId}/repair`, { repair: preview.repair, version: 3 }]);
  assert.equal('repair_sha256' in claimsOf((await send('POST /authorization', { body: run })).body.token), false);

  for (const body of [{ ...preview, repair: undefined }, { ...preview, repair: 'DROP' }, { ...run, repair: preview.repair }, { ...preview, version: undefined }]) {
    assert.equal((await send('POST /authorization', { body })).statusCode, 400);
  }
  state.repair = 'short';
  assert.equal((await send('POST /authorization', { body: preview })).statusCode, 502);
  state.repair = 'e'.repeat(64);
  // The API refuses a check that is not confirmed or a rule that does not fit it, and then there is no token.
  for (const status of [404, 409, 422]) {
    state.repairStatus = status;
    const refused = await send('POST /authorization', { body: preview });
    assert.deepEqual([refused.statusCode, refused.body.token], [status, undefined]);
  }
  assert.equal((await harness('viewer').send('POST /authorization', { body: preview })).statusCode, 403);
  const closed = harness('operator');
  closed.state.environments = [];
  assert.equal((await closed.send('POST /authorization', { body: preview })).statusCode, 403);
});

test('a repair package is asked for by an operator, with nothing but its own fields', async () => {
  const body = { repair: { rule: 'set_null', column: 'a' }, version: 1, preview: { receipt: 'x' }, row_limit: 10, cause: 'unknown' };
  const route = 'POST /checks/:checkId/package', params = { checkId };
  assert.equal((await harness('viewer').send(route, { params, body })).statusCode, 403);
  const { send, state } = harness('operator');
  assert.equal((await send(route, { params, body, from: 'https://evil.example' })).statusCode, 403);
  assert.equal((await send(route, { params, body: { ...body, samples: [1] } })).statusCode, 400);
  assert.equal((await send(route, { params: { checkId: '../x' }, body })).statusCode, 400);
  assert.equal(state.calls.length, 0);
  assert.equal((await send(route, { params, body })).statusCode, 200);
  assert.deepEqual([state.calls[0].path, state.calls[0].body], [`/data-checks/projects/shop/checks/${checkId}/package`, body]);
});

test('describe needs no check and may start without a database', async () => {
  const { send } = harness('operator');
  const first = await send('POST /authorization', { body: { operation: 'describe', source } });
  assert.equal(claimsOf(first.body.token).operation, 'runtime-data-check-describe');
  assert.equal('check_sha256' in claimsOf(first.body.token), false);
  const second = await send('POST /authorization', { body: { operation: 'describe', source, database: 'app', schemas: ['public'] } });
  assert.deepEqual(claimsOf(second.body.token).schemas, ['public']);
});

test('execution is refused without the role, the origin or the secret, before anything is looked up', async () => {
  for (const [role, status] of [['viewer', 403], [null, 403]] as const) {
    const { send, state } = harness(role);
    assert.equal((await send('POST /authorization', { body: run })).statusCode, status);
    assert.equal((await send('GET /sources')).statusCode, status);
    assert.equal(state.calls.length, 0);
  }
  const { send, state } = harness('operator');
  assert.equal((await send('POST /authorization', { body: run, from: 'https://evil.example' })).statusCode, 403);
  assert.equal((await send('POST /authorization', { body: run, params: { projectId: 'other' } })).statusCode, 403);
  state.user = null;
  assert.equal((await send('POST /authorization', { body: run })).statusCode, 401);
  assert.equal(state.calls.length, 0);
  assert.equal((await harness('operator', 'short').send('POST /authorization', { body: run })).statusCode, 503);
});

test('only an environment an admin enabled gets a token', async () => {
  const { send, state } = harness('operator');
  for (const environments of [[], [{ environment: 'staging', enabled: false }], [{ environment: 'local', enabled: true }]]) {
    state.environments = environments;
    assert.equal((await send('POST /authorization', { body: run })).statusCode, 403);
    assert.deepEqual((await send('GET /sources')).body, { sources: [] });
  }
  // A production name stays closed even if the store says it is enabled.
  const production = { ...source, environment: 'production' };
  state.environments = [{ environment: 'production', enabled: true }];
  state.sources = [production];
  assert.equal((await send('POST /authorization', { body: { ...run, source: production } })).statusCode, 403);
  assert.deepEqual((await send('GET /sources')).body, { sources: [] });
});

test('a container that changed, stopped reporting or belongs elsewhere gets no token', async () => {
  const { send, state } = harness('operator');
  for (const change of [{ host_id: 'e'.repeat(64) }, { container_id: 'e'.repeat(64) }, { image_id: 'sha256:new' }]) {
    assert.equal((await send('POST /authorization', { body: { ...run, source: { ...source, ...change } } })).statusCode, 409);
  }
  state.sources = [];
  assert.equal((await send('POST /authorization', { body: run })).statusCode, 409);
  assert.equal((await send('POST /authorization', { body: { ...run, source: { ...source, project_id: 'other' } } })).statusCode, 400);
});

test('only the confirmed version the user saw can run', async () => {
  const { send, state } = harness('operator');
  for (const check of [{ digest, status: 'draft', version: 3 }, { digest, status: 'dismissed', version: 3 },
    { digest, status: 'confirmed', version: 4 }]) {
    state.check = check;
    assert.equal((await send('POST /authorization', { body: run })).statusCode, 409);
  }
  state.check = { status: 'confirmed', version: 3, digest: 'not a hash' };
  assert.equal((await send('POST /authorization', { body: run })).statusCode, 502);
});

test('a malformed request, SQL or a hash from the browser is refused', async () => {
  const { send, state } = harness('operator');
  for (const body of [undefined, [], { ...run, operation: 'setup' }, { ...run, operation: 'preview' }, { ...run, sql: 'SELECT 1' },
    { ...run, check_sha256: digest }, { ...run, database: '' }, { ...run, database: 'app\nx' }, { ...run, version: '3' },
    { ...run, check_id: '../environments' }, { ...run, schemas: ['public'] }, { ...run, source: { ...source, container_id: 'b'.repeat(12) } },
    { operation: 'describe', source, check_id: checkId }, { operation: 'describe', source, schemas: ['a', 'a'] }]) {
    assert.equal((await send('POST /authorization', { body })).statusCode, 400, JSON.stringify(body));
  }
  assert.equal(state.calls.length, 0);
});

test('only a project admin enables an environment, and only after confirming it is not production', async () => {
  const path = 'PUT /environments/:environment';
  const params = { environment: 'staging' };
  const body = { enabled: true, not_production: true };
  assert.equal((await harness('operator').send(path, { params, body })).statusCode, 403);
  const { send, state } = harness('admin');
  assert.equal((await send(path, { params, body, from: 'https://evil.example' })).statusCode, 403);
  for (const missing of [{ enabled: true }, { enabled: true, not_production: 'yes' }]) {
    assert.equal((await send(path, { params, body: missing })).statusCode, 422);
  }
  for (const environment of ['production', 'prod', 'live', 'Prod', 'LIVE', 'prod-eu', 'production_2', 'live.shop']) {
    assert.equal((await send(path, { params: { environment }, body })).statusCode, 422, environment);
  }
  assert.equal(state.calls.length, 0);
  for (const environment of ['staging', 'livestock', 'products', 'pre-prod']) {
    assert.equal((await send(path, { params: { environment }, body })).statusCode, 200, environment);
  }
  assert.equal((await send(path, { params: { environment: 'prod' }, body: { enabled: false } })).statusCode, 200);
  assert.deepEqual(state.calls.at(-1)?.body, { enabled: false });
  assert.equal(state.calls[0].path, '/data-checks/projects/shop/environments/staging');
});

test('members read checks, and only operators change them', async () => {
  const params = { checkId };
  const writes: [string, object][] = [['POST /checks', { definition: {}, origin: 'manual' }], ['PUT /checks/:checkId', { definition: {}, version: 1 }],
    ['PUT /checks/:checkId/status', { status: 'confirmed', version: 1 }], ['DELETE /checks/:checkId', {}],
    ['POST /checks/:checkId/runs', { receipt: 'x' }], ['POST /suggestions', { receipt: 'x' }]];
  const viewer = harness('viewer');
  for (const [route, body] of writes) assert.equal((await viewer.send(route, { params, body })).statusCode, 403, route);
  assert.equal(viewer.state.calls.length, 0);
  assert.equal((await viewer.send('GET /checks', { query: { namespace: 'shop', table: 'order items' } })).statusCode, 200);
  assert.equal(viewer.state.calls[0].path, '/data-checks/projects/shop/checks?namespace=shop&table=order+items');
  assert.equal((await viewer.send('GET /checks/:checkId', { params })).statusCode, 200);
  const operator = harness('operator');
  for (const [route, body] of writes) {
    assert.equal((await operator.send(route, { params, body, from: 'https://evil.example' })).statusCode, 403, route);
    assert.equal((await operator.send(route, { params, body })).statusCode, 200, route);
  }
  assert.equal(operator.state.calls.at(-1)?.headers['X-Application-Origin'], origin);
  operator.state.status = 204;
  assert.equal((await operator.send('DELETE /checks/:checkId', { params })).statusCode, 204);
});

test('sample rows sent with a result never reach the API', async () => {
  const { send, state } = harness('operator');
  const answer = await send('POST /checks/:checkId/runs', { params: { checkId }, body: { receipt: 'x', samples: [{ id: '1' }] } });
  assert.equal(answer.statusCode, 400);
  const large = await send('POST /checks', { body: { definition: { table: 'x'.repeat(300_000) }, origin: 'manual' } });
  assert.equal(large.statusCode, 413);
  assert.equal(state.calls.length, 0);
});

test('an unreachable or malformed API is an outage, not an empty list', async () => {
  const { send, state } = harness('operator');
  state.sources = 'bad';
  assert.equal((await send('GET /sources')).statusCode, 502);
  state.sources = [source]; state.environments = undefined;
  assert.equal((await send('POST /authorization', { body: run })).statusCode, 502);
  state.down = true;
  assert.equal((await send('GET /checks')).statusCode, 502);
});

test('suggestions take the signed catalog of a large database and nothing else', async () => {
  const { send, state } = harness('operator');
  const signed = { operation: 'describe', summary: { schema: 'x'.repeat(2 * 1024 * 1024) }, receipt: 'x' };
  assert.equal((await send('POST /suggestions', { body: signed })).statusCode, 200);
  assert.equal(state.calls[0].path, '/data-checks/projects/shop/suggestions');
  assert.deepEqual(state.calls[0].body, signed);
  assert.equal((await send('POST /suggestions', { body: { ...signed, samples: [] } })).statusCode, 400);
  assert.equal((await send('POST /checks', { body: { definition: signed } })).statusCode, 413);
});
