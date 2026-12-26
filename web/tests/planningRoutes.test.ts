import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import express from 'express';
import { isMemberRequest, registerPlanningRoutes } from '../src/server/planningRoutes';

const ROLES: Record<string, 'viewer' | 'operator' | 'admin'> = { vera: 'viewer', olga: 'operator', ada: 'admin' };
const ID = `prq_${'a'.repeat(32)}`;

/** A stub Python API that records what reached it, and the web routes with a fixed signed-in user. */
async function withServers(user: string | null, run: (base: string, received: any[]) => Promise<void>,
  answer: (req: http.IncomingMessage) => { status: number; body?: unknown } = () => ({ status: 200, body: { ok: true } }), who: object = {}) {
  const received: any[] = [];
  const python = http.createServer((req, res) => {
    const parts: Buffer[] = [];
    req.on('data', (part) => parts.push(part)).on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, raw: Buffer.concat(parts) });
      const { status, body } = answer(req);
      if (body === undefined) res.writeHead(status).end(); else res.writeHead(status, { 'Content-Type': 'application/json' }).end(JSON.stringify(body));
    });
  }).listen(0, '127.0.0.1');
  await new Promise((resolve) => python.once('listening', resolve));
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => { if (user) res.locals.authUser = { sub: user, ...who }; next(); });
  registerPlanningRoutes(app, { apiUrl: `http://127.0.0.1:${(python.address() as AddressInfo).port}`, internalSecret: 'secret',
    getUser: (res) => res.locals.authUser, projectRole: (who, project) => (project === 'shop' ? ROLES[who?.sub ?? ''] ?? null : project === 'mine' && who?.sub === 'ada' ? 'admin' : project === 'half' ? 'operator' : null) });
  const web = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => web.once('listening', resolve));
  try { await run(`http://127.0.0.1:${(web.address() as AddressInfo).port}/api/planning/projects`, received); } finally { web.close(); python.close(); }
}

const OPERATOR: [string, string][] = [['PATCH', `/requests/${ID}`], ['DELETE', `/requests/${ID}`], ['POST', '/imports/apply'], ['POST', '/imports/preview'],
  ['DELETE', `/roadmaps/${ID}`], ['PATCH', `/items/${ID}`], ['POST', '/goals'], ['PUT', `/goals/${ID}`], ['DELETE', `/goals/${ID}`], ['POST', '/capacity'],
  ['DELETE', `/capacity/${ID}`], ['POST', '/recommendations'], ['POST', `/recommendations/${ID}/decisions`], ['PUT', `/suggestions/${ID}`],
  ['POST', '/jira/links'], ['DELETE', `/jira/links/${ID}`], ['POST', '/jira/sync'], ['GET', '/team'], ['PATCH', `/team/${ID}`], ['GET', '/assignments'],
  ['POST', '/assignments'], ['GET', '/next-tasks'], ['PUT', `/next-tasks/${ID}`], ['DELETE', `/next-tasks/${ID}`], ['PUT', `/merges/${ID}/author`]];
const MEMBER: [string, string][] = [['GET', ''], ['GET', '/decisions'], ['POST', '/requests'], ['GET', '/me'], ['POST', '/me/claim'], ['POST', `/me/tasks/${ID}/accept`], ['POST', `/me/tasks/${ID}/skip`]];
const ADMIN: [string, string][] = [['PUT', '/settings'], ['PUT', '/jira'], ['DELETE', '/jira'], ['POST', '/jira/check'], ['POST', '/repositories'], ['DELETE', `/repositories/${ID}`]];

async function statuses(base: string, project: string, routes: [string, string][]) {
  return Promise.all(routes.map(async ([method, address]) => (await fetch(`${base}/${project}${address}`, { method,
    ...(method === 'GET' || method === 'DELETE' ? {} : address.endsWith('preview') ? { headers: { 'Content-Type': 'application/octet-stream', 'X-File-Name': 'a.csv' }, body: 'x' }
      : { headers: { 'Content-Type': 'application/json' }, body: '{}' }) })).status));
}

test('each role reaches its own routes and nothing more', async () => {
  const allowed: Record<string, number> = { vera: 0, olga: 1, ada: 2 };
  for (const [user, rank] of Object.entries(allowed)) {
    await withServers(user, async (base, received) => {
      for (const [needed, routes] of [MEMBER, OPERATOR, ADMIN].entries()) {
        const before = received.length;
        const found = await statuses(base, 'shop', routes);
        assert.deepEqual([...new Set(found)], [rank >= needed ? 200 : 403], `${user} on level ${needed}`);
        assert.equal(received.length - before, rank >= needed ? routes.length : 0, 'a refused call never reaches Python');
      }
      assert.deepEqual([...new Set(await statuses(base, 'other', [...MEMBER, ...OPERATOR, ...ADMIN]))], [403]);
    });
  }
  await withServers(null, async (base) => assert.deepEqual([...new Set(await statuses(base, 'shop', [...MEMBER, ...OPERATOR]))], [401]));
});

test('the acting user is the signed-in one and the page learns its role', async () => {
  await withServers('vera', async (base, received) => {
    const body: any = await (await fetch(`${base}/shop`, { headers: { 'X-User-Id': 'ada' } })).json();
    assert.deepEqual(body, { ok: true, role: 'viewer' });
    assert.equal(received[0].headers['x-user-id'], 'vera');
    assert.equal(received[0].headers['x-internal-secret'], 'secret');
    assert.equal(received[0].url, '/planning/projects/shop');
  });
});

test('a file is passed on as it is, with its name and options', async () => {
  await withServers('olga', async (base, received) => {
    const data = Buffer.from([0, 255, 80, 75, 13, 10]);
    const headers = { 'Content-Type': 'application/octet-stream', 'X-File-Name': encodeURIComponent('Fahrplan ü.xlsx'), 'X-Import-Options': encodeURIComponent('{"suggest":true}') };
    assert.equal((await fetch(`${base}/shop/imports/preview`, { method: 'POST', headers, body: data })).status, 200);
    assert.deepEqual(received[0].raw, data);
    assert.equal(decodeURIComponent(received[0].headers['x-file-name']), 'Fahrplan ü.xlsx');
    assert.equal(received[0].headers['x-import-options'], headers['X-Import-Options']);
    const large = await fetch(`${base}/shop/imports/preview`, { method: 'POST', headers, body: Buffer.alloc(20 * 1024 * 1024 + 1) });
    assert.equal(large.status, 413);
    assert.match((await large.json() as any).detail, /larger than 20 MB/);
    assert.equal((await fetch(`${base}/shop/imports/preview`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })).status, 400);
    assert.equal(received.length, 1);
  });
});

test("another project's repository is linked only by someone who administers both", async () => {
  await withServers('ada', async (base, received) => {
    const link = (body: object) => fetch(`${base}/shop/repositories`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }).then((answer) => answer.status);
    assert.deepEqual([await link({ source_project_id: 'mine' }), await link({ url: 'https://gitlab.example.com/a/b', token: 't' })], [200, 200]);
    assert.deepEqual([await link({ source_project_id: 'half' }), await link({ source_project_id: 'other' }), await link({ source_project_id: ['mine'] })], [403, 403, 403]);
    assert.equal(received.length, 2);
  });
});

test('answers keep their status, say what is wrong with a field, and never forward an odd id', async () => {
  await withServers('olga', async (base, received) => {
    const bad = await fetch(`${base}/shop/requests`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    assert.deepEqual([bad.status, await bad.json()], [422, { detail: 'A Jira key looks like SHOP-123.' }]);
    assert.equal((await fetch(`${base}/shop/goals/${ID}`, { method: 'DELETE' })).status, 204);
    const before = received.length;
    assert.equal((await fetch(`${base}/shop/goals/..%2F..%2Fadmin`, { method: 'DELETE' })).status, 404);
    assert.equal(received.length, before);
  }, (req) => (req.method === 'DELETE' ? { status: 204 } : { status: 422, body: { detail: [{ msg: 'Value error, A Jira key looks like SHOP-123.' }] } }));
});

test('an address reaches the API only when the provider verified it, and only for the caller\'s own page', async () => {
  const about = async (who: object, address: string) => {
    let headers: any;
    await withServers('vera', async (base, received) => {
      await fetch(`${base}/shop${address}`, { headers: { 'X-User-Verified-Email': 'ann@example.com', 'X-User-Label': 'Ann' } });
      headers = received[0].headers;
    }, undefined, who);
    return [headers['x-user-verified-email'], headers['x-user-label']];
  };
  assert.deepEqual(await about({ email: 'vera@example.com', email_verified: true, name: 'Véra' }, '/me'), ['vera@example.com', 'V%C3%A9ra']);
  assert.deepEqual(await about({ email: 'vera@example.com', name: 'Vera' }, '/me'), [undefined, 'Vera']);
  assert.deepEqual(await about({ email: 'a@b.c\r\nX-User-Id: ada', email_verified: true }, '/me').then(([email]) => email), undefined);
  assert.deepEqual(await about({ email: 'vera@example.com', email_verified: true }, ''), [undefined, undefined]);
});

test('a viewer writes a request and what concerns only themselves', () => {
  assert.equal(isMemberRequest('POST', '/planning/projects/shop/requests'), true);
  assert.equal(isMemberRequest('POST', '/planning/projects/shop/me/claim'), true);
  assert.equal(isMemberRequest('POST', `/planning/projects/shop/me/tasks/${ID}/accept`), true);
  assert.equal(isMemberRequest('POST', '/planning/projects/shop/me/tasks/x/../../goals'), false);
  for (const [method, address] of [['PATCH', '/planning/projects/shop/requests'], ['POST', `/planning/projects/shop/requests/${ID}`], ['POST', '/planning/projects/shop/goals'],
    ['POST', '/x/planning/projects/shop/requests'], ['POST', '/planning/projects/a/b/requests']]) assert.equal(isMemberRequest(method, address), false, `${method} ${address}`);
});
