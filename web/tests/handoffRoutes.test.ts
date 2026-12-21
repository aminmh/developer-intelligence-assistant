import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import express from 'express';
import { HANDOFF_SYSTEM_USER, registerHandoffRoutes, type HandoffNotifier } from '../src/server/handoffRoutes';

type Reply = { status: number; body?: unknown };
const memberships = [{ project_id: 'shop', subject: 'alice', role: 'admin' }, { project_id: 'shop', subject: 'bob', role: 'viewer' }];

/** A stub Python API recording what reached it, and a web app with a fixed signed-in user. */
async function withServers(user: string | null, reply: Reply | ((url: string) => Reply),
  run: (webUrl: string, received: any[], notifier: HandoffNotifier, logs: string[]) => Promise<void>, pythonUp = true,
  projectRole: (user: any, projectId: string) => 'viewer' | 'operator' | 'admin' | null = (u) => (u?.sub === 'alice' ? 'admin' : 'viewer')) {
  const received: any[] = [];
  const python = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, body: raw ? JSON.parse(raw) : null });
      const answer = typeof reply === 'function' ? reply(req.url || '') : reply;
      if (answer.body === undefined) return res.writeHead(answer.status).end();
      res.writeHead(answer.status, { 'Content-Type': 'application/json' }).end(JSON.stringify(answer.body));
    });
  });
  await new Promise<void>((resolve) => python.listen(0, '127.0.0.1', resolve));
  const pythonUrl = `http://127.0.0.1:${(python.address() as AddressInfo).port}`;
  if (!pythonUp) await new Promise((resolve) => python.close(resolve));
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => { if (user) res.locals.authUser = { sub: user }; next(); });
  const logs: string[] = [];
  const notifier = registerHandoffRoutes(app, {
    apiUrl: pythonUrl,
    internalSecret: 'secret',
    getUser: (res) => res.locals.authUser,
    canReadProject: (u, projectId) => ['alice', 'bob'].includes(u?.sub || '') && projectId === 'shop',
    isProjectAdmin: (u) => u?.sub === 'alice',
    projectRole,
    memberships: () => memberships,
    reconcileIntervalMs: 0,
    log: (message) => logs.push(message),
  });
  const web = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => web.once('listening', resolve));
  try {
    await run(`http://127.0.0.1:${(web.address() as AddressInfo).port}`, received, notifier, logs);
  } finally {
    web.close();
    if (pythonUp) python.close();
  }
}

test('a membership change is reported as the system user with only the documented fields', async () => {
  await withServers(null, { status: 200, body: { action: 'opened' } }, async (_url, received, notifier) => {
    assert.equal(await notifier.membershipChanged({ project_id: 'shop', subject: 'carol', role: 'operator', extra: 1 } as any), true);
    assert.equal(await notifier.membershipChanged({ project_id: 'shop', subject: 'carol', role: null }), true);
    assert.equal(received[0].url, '/handoff/memberships/events');
    assert.deepEqual(received[0].body, { project_id: 'shop', subject: 'carol', role: 'operator' });
    assert.deepEqual(received[1].body, { project_id: 'shop', subject: 'carol', role: null });
    assert.equal(received[0].headers['x-user-id'], HANDOFF_SYSTEM_USER);
    assert.equal(received[0].headers['x-internal-secret'], 'secret');
  });
});

test('an unreachable handoff service never throws and is left to reconciliation', async () => {
  await withServers(null, { status: 200 }, async (_url, _received, notifier, logs) => {
    assert.equal(await notifier.membershipChanged({ project_id: 'shop', subject: 'carol', role: 'viewer' }), false);
    assert.match(logs[0], /reconciliation repairs it/);
  }, false);
});

test('reconciliation sends the full membership list', async () => {
  await withServers(null, { status: 200, body: { opened: 2 } }, async (_url, received, notifier) => {
    assert.equal(await notifier.reconcile(), true);
    assert.equal(received[0].url, '/handoff/memberships/reconcile');
    assert.deepEqual(received[0].body, { memberships });
  });
});

test('a sign-in reports the OIDC e-mail, and nothing without one', async () => {
  await withServers(null, { status: 200, body: { success: true } }, async (_url, received, notifier) => {
    assert.equal(await notifier.signedIn({ sub: 'alice' }), false);
    assert.equal(await notifier.signedIn({ sub: 'alice', email: 'alice@example.com' }), true);
    assert.equal(received.length, 1);
    assert.deepEqual(received[0].body, { subject: 'alice', email: 'alice@example.com' });
  });
});

test('assignments are for project admins only', async () => {
  await withServers('bob', { status: 200, body: { assignments: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/handoff/projects/shop/assignments`)).status, 403);
    assert.equal(received.length, 0);
  });
  await withServers('alice', { status: 200, body: { assignments: [] } }, async (url, received) => {
    const response = await fetch(`${url}/api/handoff/projects/shop/assignments`);
    assert.equal(response.status, 200);
    assert.equal(received[0].url, '/handoff/projects/shop/assignments');
    assert.equal(received[0].headers['x-user-id'], 'alice');
    assert.equal((await fetch(`${url}/api/handoff/projects/other/assignments`)).status, 403);
  });
});

test('a member reads and changes only their own commit addresses', async () => {
  await withServers('bob', { status: 200, body: { identities: [] } }, async (url, received) => {
    await fetch(`${url}/api/handoff/identities`, { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: 'bob@home.dev', subject: 'alice' }) });
    await fetch(`${url}/api/handoff/identities?email=bob%40home.dev`, { method: 'DELETE' });
    assert.deepEqual(received[0].body, { email: 'bob@home.dev' });
    assert.equal(received[0].headers['x-user-id'], 'bob');
    assert.equal(received[1].url, '/handoff/identities?email=bob%40home.dev');
  });
  await withServers(null, { status: 200, body: {} }, async (url) => {
    assert.equal((await fetch(`${url}/api/handoff/identities`)).status, 401);
  });
});

test('note and transfer routes forward the caller role and only documented fields', async () => {
  await withServers('alice', { status: 200, body: { note_id: 'n1' } }, async (url, received) => {
    await fetch(`${url}/api/handoff/projects/shop/notes/n1`, { method: 'PATCH', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ sections: { other: 'x' }, author_sub: 'mallory', status: 'published' }) });
    await fetch(`${url}/api/handoff/projects/shop/notes?since=2026-01-01&evil=1`);
    await fetch(`${url}/api/handoff/projects/shop/transfers`, { method: 'POST', headers: { 'Content-Type': 'application/json',
      'X-Project-Role': 'admin' }, body: JSON.stringify({ target_sub: 'bob', items: [{ kind: 'check_in', id: 'c1' }], actor: 'x' }) });
    assert.deepEqual(received[0].body, { sections: { other: 'x' } });
    assert.equal(received[0].method, 'PATCH');
    assert.equal(received[0].headers['x-project-role'], 'operator');
    assert.equal(received[1].url, '/handoff/projects/shop/notes?since=2026-01-01');
    assert.deepEqual(received[2].body, { target_sub: 'bob', items: [{ kind: 'check_in', id: 'c1' }] });
    assert.equal(received[2].headers['x-project-role'], 'operator');
  }, true, () => 'operator');
});

test('unassigned items and holds are for project admins', async () => {
  await withServers('bob', { status: 200, body: { items: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/handoff/projects/shop/unassigned`)).status, 403);
    assert.equal((await fetch(`${url}/api/handoff/projects/shop/holds`)).status, 403);
    assert.equal(received.length, 0);
  });
});

test('the brief passes only prose on, never a member to read someone else’s brief', async () => {
  await withServers('bob', { status: 200, body: { ok: true } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/handoff/projects/shop/brief?prose=true&member=alice`)).status, 200);
    assert.equal((await fetch(`${url}/api/handoff/projects/shop/context`)).status, 200);
    assert.equal(received[0].url, '/handoff/projects/shop/brief?prose=true');
    assert.equal(received[0].headers['x-user-id'], 'bob');
    assert.equal(received[1].url, '/handoff/projects/shop/context');
    assert.equal((await fetch(`${url}/api/handoff/projects/other/brief`)).status, 403);
  });
});
