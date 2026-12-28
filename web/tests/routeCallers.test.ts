/** Who calls a back-end route, as one user may see it. Spec: .archcore/linked-repositories/linked-repositories.spec.md */
import assert from 'node:assert/strict';
import test from 'node:test';
import { registerLinkedProjectRoutes } from '../src/server/linkedProjectRoutes';
import { callersOf, readableCallers } from '../src/utils/routeCallers';
import { ideApi, withPython } from './ideHarness';

const caller = (route: string, when: string, more = {}) => ({ route, request: route, when, gone_in_newest: false, possible: false, found_by: 'parser', files: [], components: [], screens: [], ...more });
const version = (sha: string, chosen_by: string) => ({ revision_id: 'r', commit_sha: sha.repeat(8), branch: 'main', chosen_by });
const web = { project_id: 'web', checked: true, reason: null, live: version('a', 'newest indexed commit on main'), live_unknown: null, newest: version('b', 'newest'), unresolved_requests: 0,
  callers: [caller('GET /cart/total', 'now', { gone_in_newest: true }), caller('GET /cart/summary', 'next_release')], callers_total: 2 };
const payroll = { ...web, project_id: 'payroll', callers: [caller('GET /salaries', 'now')], callers_total: 1 };
const body = { project_id: 'api', routes: ['GET /cart/total', 'GET /cart/summary', 'GET /salaries'], front_ends: [web, payroll] };
const at = (path: string) => ({ method: 'GET', path });

test('a front end the user cannot open is only counted, and leaves its routes unchecked', async () => {
  await withPython(() => body, async (calls) => {
    const res = await ideApi(['api', 'web']).call('POST /api/ide/projects/:projectId/route-callers', { params: { projectId: 'api' }, body: { routes: [at('/cart/total')] } });
    assert.equal(res.statusCode, 200);
    assert.ok(!JSON.stringify(res.body).includes('payroll'));
    assert.equal(res.body.hidden, 1);
    assert.deepEqual(res.body.routes.map((row: any) => row.status), ['called', 'called', 'unchecked']);
    assert.match(res.body.notes.at(-1), /^1 linked front end was not checked, because you cannot open it/);
    assert.deepEqual(calls, ['POST http://python-api/frontend/projects/api/route-callers']);
    assert.equal((await ideApi(['web']).call('POST /api/ide/projects/:projectId/route-callers', { params: { projectId: 'api' } })).statusCode, 403);
  });
});

test('the web application asks the same way', async () => {
  const handlers = new Map<string, any>();
  const add = (verb: string) => (path: string, ...chain: any[]) => handlers.set(`${verb} ${path}`, chain.at(-1));
  registerLinkedProjectRoutes({ get: add('GET'), put: add('PUT'), post: add('POST') } as any, { apiUrl: 'http://python-api', internalSecret: 's'.repeat(40), webOrigin: 'http://web',
    getUser: () => ({ sub: 'alice' }), canAccessProject: (_user, id) => id !== 'payroll', canOperateProject: () => false });
  await withPython(() => body, async () => {
    const res = { statusCode: 200, body: null as any, status(code: number) { this.statusCode = code; return this; }, json(value: any) { this.body = value; return this; } };
    await handlers.get('POST /api/projects/:projectId/route-callers')({ params: { projectId: 'api' }, body: { routes: [] } }, res);
    assert.equal(res.body.hidden, 1);
    assert.ok(!JSON.stringify(res.body).includes('payroll'));
  });
});

test('a route is said to be live, coming, unknown, unused or unchecked, never one for another', () => {
  const all = readableCallers(body, () => true);
  assert.match(callersOf(all, at('/cart/total')).text, /^Would break users now\. .*release that first/);
  assert.deepEqual([callersOf(all, at('/salaries')).text, callersOf(all, at('/cart/summary')).text], ['Would break users now', 'Would break at the next release']);
  assert.equal(callersOf(all, at('/other')).text, 'Could not check');                                  // it was not asked
  const maybe = (...callers: any[]) => callersOf(readableCallers({ ...body, front_ends: [{ ...web, callers, callers_total: callers.length }] }, () => true), at('/salaries'));
  const possible = caller('GET /salaries', 'now', { possible: true });
  assert.deepEqual([maybe(possible).text, maybe(possible).tone], ['Might break users now', 'warn']);      // a possible match is never said as certain
  assert.deepEqual([maybe(possible, caller('GET /salaries', 'now')).text, maybe(possible, caller('GET /salaries', 'now')).tone], ['Would break users now', 'bad']);
  assert.match(maybe(caller('GET /salaries', 'live_unknown', { possible: true })).text, /^Possibly called by the newest front end/);
  const none = readableCallers({ ...body, front_ends: [{ ...web, callers: [], callers_total: 0 }] }, () => true);
  assert.equal(callersOf(none, at('/salaries')).text, 'No caller found');
  for (const end of [{ ...web, callers: [], checked: false, reason: 'No parser.' }, { ...web, callers: [], callers_total: 101 },
    { ...web, callers: [], callers_total: 0, incomplete: 'Its code was read only in part: 1 file(s) were skipped.' }]) {
    assert.equal(callersOf(readableCallers({ ...body, front_ends: [end] }, () => true), at('/salaries')).text, 'Could not check');
  }
  assert.match(readableCallers({ ...body, front_ends: [{ ...web, incomplete: 'Its code was read only in part.' }] }, () => true).notes[0], /read only in part\.$/);
  const unknown = readableCallers({ ...body, front_ends: [{ ...web, live: null, live_unknown: 'No live branch was chosen.', unresolved_requests: 6, callers: [caller('GET /salaries', 'live_unknown')], callers_total: 1 }] }, () => true);
  assert.match(callersOf(unknown, at('/salaries')).text, /live version is unknown/);
  // The live front end may still call it: this is not "No caller found".
  assert.deepEqual([callersOf(unknown, at('/cart/total')).text, callersOf(unknown, at('/cart/total')).tone], ['Not called by the newest front end; the live version is unknown', 'warn']);
  assert.equal(unknown.notes[0], 'web: live is unknown: No live branch was chosen. newest = bbbbbbbb. 6 of its requests build their address at run time and could not be checked.');
});
