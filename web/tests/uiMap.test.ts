import assert from 'node:assert/strict';
import test from 'node:test';
import { registerFrontendRoutes } from '../src/server/frontendRoutes';
import { appLabel, appsOf, frameworkLabel, matches, requestsOf, routesOf, usedBy, type UiMap } from '../src/utils/uiMap';

const map = {
  framework: 'vue', meta_framework: 'nuxt', version: '^3.4.0',
  routes: [{ path: '/orders', component_id: 'a.vue#Orders' }, { path: '/', component_id: 'h.vue#Home' }],
  components: [
    { id: 'a.vue#Orders', name: 'Orders', uses: ['c.vue#Card'], http_calls: [1], via_imports: [0, 1] },
    { id: 'c.vue#Card', name: 'Card', uses: [], http_calls: [], via_imports: [] },
  ],
  http_calls: [{ id: 0, method: 'GET', url: '/api/orders' }, { id: 1, method: 'POST', url: null }],
} as unknown as UiMap;

test('ui map lookups', () => {
  assert.equal(frameworkLabel(map), 'Nuxt 3.4.0');
  assert.deepEqual(usedBy(map, 'c.vue#Card').map((c) => c.name), ['Orders']);
  assert.deepEqual(routesOf(map, 'a.vue#Orders').map((r) => r.path), ['/orders']);
  assert.deepEqual(requestsOf(map, map.components[0]).map((r) => [r.id, r.direct]), [[1, true], [0, false]]);
  assert.ok(matches(' ORD ', null, '/orders')); assert.ok(matches('', 'x')); assert.ok(!matches('zzz', 'x', undefined));
});

test('the application picker names a workspace and its applications', () => {
  const app = { framework: 'angular', meta_framework: null, version: null };
  const apps = [{ root: '', ...app }, { root: 'apps/tenant', name: 'tenant', workspace: '', ...app }, { root: 'tools/ui', ...app }];
  assert.deepEqual(apps.map((item) => appLabel({ apps }, item)), ['All applications', 'tenant', 'tools/ui · angular']);
  assert.equal(appLabel({ apps: [apps[0]] }, apps[0]), '(project root) · angular');
  assert.deepEqual(appsOf({ apps, app_root: '' }, { apps: ['apps/tenant', 'apps/gone'] }), ['tenant', 'apps/gone']);
  assert.deepEqual(appsOf({ apps, app_root: '' }, {}), []);
});

test('ui map route checks access and validates its query', async () => {
  let handler: (req: any, res: any) => Promise<any> = async () => undefined;
  const app = { get: (_path: string, ...chain: Array<typeof handler>) => { handler = chain.at(-1)!; } };
  registerFrontendRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: 'secret',
    getUser: () => ({ sub: 'alice' }), canAccessProject: (_user, projectId) => projectId === 'web' });
  const response = () => ({ statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } });
  const original = globalThis.fetch;
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => { urls.push(url); return new Response('{"framework":"vue"}'); }) as typeof fetch;
  try {
    const run = async (projectId: string, query: Record<string, string> = {}) => {
      const res = response(); await handler({ params: { projectId }, query }, res); return res;
    };
    assert.equal((await run('backend')).statusCode, 403);
    assert.equal((await run('web', { revision_id: 'latest' })).statusCode, 400);
    assert.equal((await run('web', { app: '../x' })).statusCode, 400);
    assert.equal(urls.length, 0);
    const ok = await run('web', { revision_id: 'rev_' + 'a'.repeat(32), app: 'apps/web' });
    assert.equal(ok.body.framework, 'vue');
    assert.equal(urls[0], `http://python-api/frontend/projects/web/ui-map?revision_id=rev_${'a'.repeat(32)}&app=apps%2Fweb`);
  } finally { globalThis.fetch = original; }
});

test('check findings group by file and the checks route validates access', async () => {
  const { findingsByFile } = await import('../src/utils/uiMap');
  const finding = (file: string, area: string, line: number) => ({ file, area, line, rule: 'r', severity: 'WARNING', message: `m ${file}` });
  const checks = { findings: [finding('a.vue', 'accessibility', 1), finding('b.vue', 'accessibility', 2), finding('b.vue', 'accessibility', 3), finding('b.vue', 'security', 4)] } as any;
  assert.deepEqual(findingsByFile(checks, 'accessibility').map((group) => [group.file, group.findings.length]), [['b.vue', 2], ['a.vue', 1]]);
  assert.deepEqual(findingsByFile(checks, 'accessibility', 'A.VUE').map((group) => group.file), ['a.vue']);

  const handlers = new Map<string, (req: any, res: any) => Promise<any>>();
  registerFrontendRoutes({ get: (path: string, ...chain: any[]) => handlers.set(path, chain.at(-1)) } as any, { apiUrl: 'http://python-api', internalSecret: 'secret',
    getUser: () => ({ sub: 'alice' }), canAccessProject: (_user, projectId) => projectId === 'web' });
  const run = async (projectId: string, query: Record<string, string> = {}) => {
    const res = { statusCode: 200, body: undefined as any, status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await handlers.get('/api/projects/:projectId/frontend-checks')!({ params: { projectId }, query }, res); return res;
  };
  const original = globalThis.fetch; const urls: string[] = [];
  globalThis.fetch = (async (url: string) => { urls.push(url); return new Response('{"findings":[]}'); }) as typeof fetch;
  try {
    assert.equal((await run('other')).statusCode, 403);
    assert.equal((await run('web', { revision_id: 'x' })).statusCode, 400);
    assert.equal((await run('web', { revision_id: 'rev_' + 'b'.repeat(32) })).statusCode, 200);
    assert.deepEqual(urls, [`http://python-api/frontend/projects/web/checks?revision_id=rev_${'b'.repeat(32)}`]);
  } finally { globalThis.fetch = original; }
});

test('screen helpers grade vitals and find the component behind a screen name', async () => {
  const { vitalTone, milliseconds, componentForScreen } = await import('../src/utils/uiMap');
  assert.deepEqual([vitalTone('lcp', 2332), vitalTone('lcp', 3000), vitalTone('inp', 600), vitalTone('cls', null)], ['ok', 'warn', 'bad', 'dim']);
  assert.deepEqual([milliseconds(182), milliseconds(2332), milliseconds(null)], ['182 ms', '2.3 s', '–']);
  const ui = { routes: [{ path: '/orders/:id', component_id: 'a#OrderDetail' }, { path: '/x', component_id: null }],
    components: [{ id: 'a#OrderDetail', name: 'OrderDetail', file: 'src/views/OrderDetail.vue' },
      { id: 'b#Orders', name: 'Orders', file: 'resources/js/pages/Admin/Orders.vue' }] } as any;
  assert.equal(componentForScreen(ui, '/orders/:id')?.name, 'OrderDetail');   // a client route
  assert.equal(componentForScreen(ui, 'Admin/Orders')?.name, 'Orders');       // an Inertia page name
  assert.equal(componentForScreen(ui, 'Orders'), null); assert.equal(componentForScreen(null, 'x'), null);
});

test('profiling helpers describe interaction phases and comparison verdicts', async () => {
  const { interactionPhases, verdictLabel, verdictTone, shortRevision, percent } = await import('../src/utils/uiMap');
  assert.equal(interactionPhases({ timestamp: 't', duration_ms: 320, type: 'pointer', input_delay_ms: 40, processing_ms: 230, presentation_ms: 50 }),
    'Tap or click 320 ms (input delay 40 ms, processing 230 ms, paint 50 ms)');
  assert.equal(interactionPhases({ timestamp: 't', duration_ms: 240 }), 'Interaction 240 ms');   // spans from before the phases existed
  const value = (verdict: any, change_pct: number | null) => ({ base: 1, head: 2, base_n: 30, head_n: 30, change_pct, verdict });
  assert.deepEqual([verdictLabel(value('regressed', 30)), verdictLabel(value('improved', -86.7)), verdictLabel(value('unchanged', 4.2)),
    verdictLabel(value('too_few', null))], ['+30% regressed', '-86.7% improved', '+4.2%', 'too few views']);
  assert.deepEqual([verdictTone('regressed'), verdictTone('improved'), verdictTone('too_few'), verdictTone('unchanged')], ['bad', 'ok', 'dim', undefined]);
  assert.equal(shortRevision('rev_0123456789abcdef0123456789abcdef'), '01234567');
  assert.deepEqual([percent(0.333), percent(null)], ['33%', '–']);
});

test('the screen comparison route checks access and both revisions', async () => {
  const handlers = new Map<string, (req: any, res: any) => Promise<any>>();
  registerFrontendRoutes({ get: (path: string, ...chain: any[]) => handlers.set(path, chain.at(-1)) } as any, { apiUrl: 'http://python-api', internalSecret: 'secret',
    getUser: () => ({ sub: 'alice' }), canAccessProject: (_user, projectId) => projectId === 'web' });
  const run = async (projectId: string, query: Record<string, string> = {}) => {
    const res = { statusCode: 200, body: undefined as any, status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await handlers.get('/api/projects/:projectId/screen-comparison')!({ params: { projectId }, query }, res); return res;
  };
  const base = 'rev_' + '1'.repeat(32); const head = 'rev_' + '2'.repeat(32);
  const original = globalThis.fetch; const urls: string[] = [];
  globalThis.fetch = (async (url: string) => { urls.push(url); return new Response('{"available":true,"screens":[],"measures":[]}'); }) as typeof fetch;
  try {
    assert.equal((await run('other', { base, head })).statusCode, 403);
    assert.equal((await run('web', { base, head: base })).statusCode, 400);
    assert.equal((await run('web', { base, head: 'latest' })).statusCode, 400);
    assert.equal(urls.length, 0);
    assert.equal((await run('web', { base, head })).body.available, true);
    assert.deepEqual(urls, [`http://python-api/telemetry/runtime/projects/web/screen-comparison?base=${base}&head=${head}`]);
  } finally { globalThis.fetch = original; }
});
