import assert from 'node:assert/strict';
import test from 'node:test';
import { readableLinkedProjects, registerLinkedProjectRoutes } from '../src/server/linkedProjectRoutes';
import { applicationSentence, liveSentence, matchSentence } from '../src/utils/linkedProjects';
import { mountView } from './viewHarness';

const LIST = 'GET /api/projects/:projectId/linked-projects';
const MATCHES = 'GET /api/projects/:projectId/linked-projects/:otherId/matches';

function api(readable: string[], operated: string[] = []) {
  const routes = new Map<string, (...args: any[]) => Promise<any>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
    (path: string, ...handlers: Array<(...args: any[]) => Promise<any>>) => routes.set(`${method.toUpperCase()} ${path}`, handlers.at(-1)!)]));
  registerLinkedProjectRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: 'secret', getUser: () => ({ sub: 'alice' }),
    canAccessProject: (_user, projectId) => readable.includes(projectId), canOperateProject: (_user, projectId) => operated.includes(projectId), webOrigin: 'http://web' });
  return async (route: string, params: Record<string, string>, query: Record<string, unknown> = {}, body: unknown = {}, origin = 'http://web') => {
    const res = { statusCode: 200, body: undefined as any, status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
    await routes.get(route)!({ params, query, body, get: () => origin }, res);
    return res;
  };
}

async function withPython(answer: unknown, run: (calls: string[]) => Promise<void>) {
  const original = globalThis.fetch;
  const calls: string[] = [];
  globalThis.fetch = (async (url: string, init?: RequestInit) => { calls.push(init?.body ? `${url} ${init.body}` : url); return Response.json(answer); }) as typeof fetch;
  try { await run(calls); } finally { globalThis.fetch = original; }
}

test('linked projects the user cannot open are only counted', async () => {
  const row = (project_id: string) => ({ project_id, role: 'provider', matched_by: 'contract', removable: false });
  await withPython({ projects: [row('api'), row('payroll')] }, async () => {
    const call = api(['web', 'api']);
    const answer = (await call(LIST, { projectId: 'web' })).body;
    assert.deepEqual([answer.projects.map((item: any) => item.project_id), answer.hidden], [['api'], 1]);
    assert.ok(!JSON.stringify(answer).includes('payroll'));
    assert.equal((await call(LIST, { projectId: 'payroll' })).statusCode, 403);
  });
});

test('a match is always asked of the front end, and needs access to both projects', async () => {
  await withPython({ available: true }, async (calls) => {
    const call = api(['web', 'api']);
    await call(MATCHES, { projectId: 'web', otherId: 'api' }, { role: 'provider' });
    await call(MATCHES, { projectId: 'api', otherId: 'web' }, { role: 'consumer' });
    assert.deepEqual(calls, Array(2).fill('http://python-api/frontend/projects/web/linked-projects/api/matches'));
    assert.equal((await call(MATCHES, { projectId: 'web', otherId: 'payroll' }, { role: 'provider' })).statusCode, 403);
    assert.equal((await call(MATCHES, { projectId: 'web', otherId: 'api' }, { role: 'owner' })).statusCode, 400);
    assert.equal((await call(MATCHES, { projectId: 'web', otherId: '../x' }, { role: 'provider' })).statusCode, 400);
    assert.equal(calls.length, 2);
  });
});

test('the match sentence says what matched, what may, and what could not be checked', () => {
  assert.deepEqual(matchSentence({ available: true, requests: 230, matched: 212, possible: 3, unresolved_requests: 0 }),
    { text: '212 of 230 requests matched a back-end route, and 3 may match.', tone: 'ok' });
  assert.match(matchSentence({ available: true, requests: 1, matched: 0, possible: 0, unresolved_requests: 2 }).text,
    /^0 of 1 request matched a back-end route\. 2 more requests have an address built at run time, so they could not be checked\.$/);
  assert.deepEqual(matchSentence({ available: false, reason: 'It has no indexed revision yet.', requests: 5, unresolved_requests: 0 }),
    { text: 'Could not check: It has no indexed revision yet.', tone: 'warn' });
  assert.match(matchSentence({ available: false, reason: 'x', unread_project_id: 'api' }).text, /^Could not check \(api\)/);
  assert.match(matchSentence({ available: true, requests: 1, matched: 1, found_by_ai: true }).text, /found by AI/);
});

test('a link is stored on the front end, from either side', async () => {
  const stubs = { '/composables/useProjectScope': { useProjectScope: () => ({ projects: { value: [{ project_id: 'api' }, { project_id: 'web' }] } }) } };
  const respond = ({ url }: { url: string }) => url.endsWith('/linked-projects') ? { projects: [], hidden: 0 } : {};
  for (const [projectId, role, other] of [['web', 'provider', 'api'], ['api', 'consumer', 'web']]) {
    const { state, requests, settle } = mountView('components/contracts/LinkedProjects.vue', { props: { projectId }, respond, stubs });
    await settle();
    state.role.value = role; await settle();
    assert.deepEqual([...state.choices.value], [other]);
    state.other.value = other;
    await state.add(); await settle();
    const saved = requests.find((item) => item.init?.method === 'POST')!;
    assert.deepEqual([saved.url, JSON.parse(String(saved.init!.body))], ['/api/projects/web/contracts/links', { provider_project_id: 'api' }]);
  }
});

test('the stack is changed by an operator from the application only', async () => {
  const PUT = 'PUT /api/projects/:projectId/stack';
  const body = { applications: [{ root: 'web', role: 'frontend' }], user_id: 'mallory' };
  await withPython({ status: 'decided' }, async (calls) => {
    const call = api(['web', 'api'], ['web']);
    assert.equal((await call(PUT, { projectId: 'api' }, {}, body)).statusCode, 403);
    assert.equal((await call(PUT, { projectId: 'web' }, {}, body, 'http://evil')).statusCode, 403);
    assert.equal((await call(PUT, { projectId: 'web' }, {}, {})).statusCode, 400);
    assert.equal(calls.length, 0);
    assert.equal((await call(PUT, { projectId: 'web' }, {}, body)).statusCode, 200);
    assert.deepEqual(JSON.parse(calls[0].split(' ').slice(1).join(' ')), { applications: body.applications, user_id: 'alice' });
    const READ = 'GET /api/projects/:projectId/stack';
    assert.equal((await call(READ, { projectId: 'api' })).body.can_change, false);
    assert.equal((await call(READ, { projectId: 'web' }, { detect: '1' })).body.can_change, true);
    assert.deepEqual(calls.slice(1), ['http://python-api/frontend/projects/api/stack', 'http://python-api/frontend/projects/web/stack?detect=true']);
    assert.equal((await call(READ, { projectId: 'payroll' })).statusCode, 403);
  });
});

test('an application is described with its parser, or says that AI reads it', () => {
  assert.equal(applicationSentence({ root: 'web', role: 'frontend', framework: 'Vue', requests_reader: 'vue', confidence: 0.94 }),
    'Front end in Vue · folder web · read by the vue parser · 94% sure');
  assert.equal(applicationSentence({ root: '', role: 'backend', framework: 'Rails' }), 'Back end in Rails · whole repository · no parser, so AI finds its addresses');
});

test('a correction sends only the parser its role uses', async () => {
  const stack = { project_id: 'web', status: 'unsure', decided_by: 'ai', can_change: true, folders: ['', 'web'], readers: { routes: ['laravel'], requests: ['vue'] },
    applications: [{ root: 'web', role: 'both', routes_reader: 'laravel', requests_reader: 'vue', confidence: 0.4 }] };
  const { state, requests, emitted, settle } = mountView('components/contracts/StackCard.vue', { props: { projectId: 'web' }, respond: () => stack });
  await settle();
  state.edit();
  state.draft.value[0].role = 'frontend';
  await state.save(state.draft.value); await settle();
  const [saved] = JSON.parse(String(requests.find((item) => item.init?.method === 'PUT')!.init!.body)).applications;
  assert.deepEqual([saved.role, saved.routes_reader, saved.requests_reader, 'confidence' in saved], ['frontend', null, 'vue', false]);
  assert.deepEqual(emitted.map(([event]) => event), ['changed']);
});

test('the live version is chosen by an operator from the application only', async () => {
  const PUT = 'PUT /api/projects/:projectId/live-version';
  await withPython({ live: null }, async (calls) => {
    const call = api(['web', 'api'], ['web']);
    assert.equal((await call(PUT, { projectId: 'api' }, {}, { branch: 'main' })).statusCode, 403);
    assert.equal((await call(PUT, { projectId: 'web' }, {}, { branch: 'main' }, 'http://evil')).statusCode, 403);
    assert.equal(calls.length, 0);
    assert.equal((await call(PUT, { projectId: 'web' }, {}, { branch: 'main', user_id: 'mallory' })).body.can_change, true);
    assert.deepEqual(JSON.parse(calls[0].split(' ').slice(1).join(' ')), { branch: 'main', environment: null, user_id: 'alice' });
    assert.equal((await call('GET /api/projects/:projectId/live-version', { projectId: 'api' })).body.can_change, false);
    assert.equal((await call('GET /api/projects/:projectId/live-version', { projectId: 'payroll' })).statusCode, 403);
  });
});

test('the live version is never shown as known when it is not', () => {
  const base = { project_id: 'web', choice: { branch: 'main', environment: null }, branches: [], environments: [], newest: { revision_id: 'r2', commit_sha: 'bbbbbbbbbb', branch: 'develop', chosen_by: '' } };
  assert.equal(liveSentence({ ...base, live: null, live_unknown: 'No commit of main is indexed.' }), 'Live version unknown. No commit of main is indexed.');
  assert.equal(liveSentence({ ...base, live_unknown: null, live: { revision_id: 'r1', commit_sha: 'aaaaaaaaaa', branch: 'main', chosen_by: 'newest indexed commit on main' } }), 'Live = newest indexed commit on main (aaaaaaaa).');
});

test('a chat is told only of the linked projects its user can read', async () => {
  const deps = { apiUrl: 'http://python-api', internalSecret: 'secret', canAccessProject: (_user: unknown, id: string) => id !== 'payroll' };
  await withPython({ projects: [{ project_id: 'web' }, { project_id: 'web' }, { project_id: 'payroll' }] }, async (calls) => {
    assert.deepEqual(await readableLinkedProjects(deps, { sub: 'alice' }, 'api'), ['web']);
    for (const [user, id] of [[null, 'api'], [{ sub: 'alice' }, 'payroll'], [{ sub: 'alice' }, undefined], [{ sub: 'alice' }, '../x']] as const) {
      assert.deepEqual(await readableLinkedProjects(deps, user, id), []);
    }
    assert.equal(calls.length, 1);
  });
  await withPython(null, async () => assert.deepEqual(await readableLinkedProjects(deps, { sub: 'alice' }, 'api'), []));
});
