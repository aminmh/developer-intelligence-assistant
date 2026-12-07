import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import express from 'express';
import { registerReleaseGateRoutes } from '../src/server/releaseGateRoutes';

const SHA = 'b'.repeat(40);
const FINDING = 'fnd_' + 'a'.repeat(24);

/** A stub Python API recording what reached it, and a web app with a fixed signed-in user (or none). */
async function withServers(user: string | null, run: (webUrl: string, received: any[]) => Promise<void>) {
  const received: any[] = [];
  const python = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, body: raw ? JSON.parse(raw) : null });
      res.writeHead(req.method === 'POST' ? 201 : 200, { 'Content-Type': 'application/json' })
        .end(JSON.stringify({ ok: true }));
    });
  });
  await new Promise<void>((resolve) => python.listen(0, '127.0.0.1', resolve));
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => { if (user) res.locals.authUser = { sub: user }; next(); });
  registerReleaseGateRoutes(app, {
    apiUrl: `http://127.0.0.1:${(python.address() as AddressInfo).port}`,
    internalSecret: 'secret',
    getUser: (res) => res.locals.authUser,
    canReadProject: (u, projectId) => ['alice', 'viewer'].includes(u?.sub || '') && projectId === 'shop',
    canOperateProject: (u) => u?.sub === 'alice',
  });
  const web = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => web.once('listening', resolve));
  try {
    await run(`http://127.0.0.1:${(web.address() as AddressInfo).port}`, received);
  } finally {
    web.close();
    python.close();
  }
}

const json = (method: string, body: unknown, headers: Record<string, string> = {}) =>
  ({ method, headers: { 'Content-Type': 'application/json', ...headers }, body: JSON.stringify(body) });

test('ide token reads gate but cannot accept', async () => {
  await withServers('alice', async (url, received) => {
    // F6: a request carrying an IDE token records nothing, even for an operator's own token.
    const ide = { Authorization: 'Bearer ide_secret' };
    const accept = await fetch(`${url}/api/release/projects/shop/acceptances`,
      json('POST', { check_id: 'rc_1', finding_id: FINDING, reason: 'ok' }, ide));
    assert.equal(accept.status, 403);
    const record = await fetch(`${url}/api/release/projects/shop/baselines/production`, json('PUT', { commit_sha: SHA }, ide));
    assert.equal(record.status, 403);
    assert.equal(received.length, 0);

    // Clause 16: an operator in a browser session accepts, with only the documented fields forwarded.
    const accepted = await fetch(`${url}/api/release/projects/shop/acceptances`,
      json('POST', { check_id: 'rc_1', finding_id: FINDING, reason: 'Reviewed.', days: 7, user: 'mallory' }));
    assert.equal(accepted.status, 201);
    assert.equal(received[0].url, '/projects/shop/release-gate/acceptances');
    assert.deepEqual(received[0].body, { check_id: 'rc_1', finding_id: FINDING, reason: 'Reviewed.', days: 7 });
    assert.equal(received[0].headers['x-internal-secret'], 'secret');
    assert.equal(received[0].headers['x-user-id'], 'alice');

    // Clause 20: an operator records a baseline for an environment.
    const recorded = await fetch(`${url}/api/release/projects/shop/baselines/production`, json('PUT', { commit_sha: SHA }));
    assert.equal(recorded.status, 200);
    assert.equal(received[1].url, '/projects/shop/release-baselines/production');
    assert.deepEqual(received[1].body, { commit_sha: SHA });
    assert.equal((await fetch(`${url}/api/release/projects/shop/baselines/prod%20env`, json('PUT', { commit_sha: SHA }))).status, 400);

    // An operator's gate read may start a missing check.
    const gate = await fetch(`${url}/api/release/projects/shop/gate?candidate=${SHA}&environment=production`);
    assert.equal(gate.status, 200);
    assert.equal(received[2].url, `/projects/shop/release-gate?candidate=${SHA}&environment=production`);
    assert.equal(received[2].headers['x-release-can-start'], 'true');
    assert.equal((await fetch(`${url}/api/release/projects/shop/gate?candidate=main&environment=production`)).status, 400);
    assert.equal(received.length, 3);
  });

  await withServers('viewer', async (url, received) => {
    // A reader reads the gate without starting anything, and may not accept or record.
    assert.equal((await fetch(`${url}/api/release/projects/shop/gate?candidate=${SHA}&environment=production`)).status, 200);
    assert.equal(received[0].headers['x-release-can-start'], undefined);
    const accept = await fetch(`${url}/api/release/projects/shop/acceptances`,
      json('POST', { check_id: 'rc_1', finding_id: FINDING, reason: 'ok' }));
    assert.equal(accept.status, 403);
    assert.equal((await fetch(`${url}/api/release/projects/other/gate?candidate=${SHA}&environment=production`)).status, 403);
    assert.equal(received.length, 1);
  });

  await withServers(null, async (url, received) => {
    assert.equal((await fetch(`${url}/api/release/projects/shop/gate?candidate=${SHA}&environment=production`)).status, 401);
    assert.equal(received.length, 0);
  });
});

test('accepts a branch or a commit, not both', async () => {
  await withServers('alice', async (web, received) => {
    const gate = (query: string) => fetch(`${web}/api/release/projects/shop/gate?environment=production&${query}`);
    let res = await gate('candidate_branch=feature%2Fx&baseline_branch=main');
    assert.equal(res.status, 200);
    const forwarded = new URL(received.at(-1).url, 'http://python');
    assert.equal(forwarded.searchParams.get('candidate_branch'), 'feature/x');
    assert.equal(forwarded.searchParams.get('baseline_branch'), 'main');
    assert.equal(forwarded.searchParams.get('candidate'), null);

    res = await gate(`candidate=${SHA}&baseline_branch=main`);
    assert.equal(res.status, 200, 'a commit on one side and a branch on the other is fine');

    const before = received.length;
    for (const bad of [`candidate=${SHA}&candidate_branch=main`, `candidate_branch=main&baseline=${'a'.repeat(40)}&baseline_branch=main`,
      'candidate_branch=a..b', 'candidate_branch=-x', 'baseline_branch=main', '']) {
      res = await gate(bad);
      assert.equal(res.status, 400, bad);
      assert.match((await res.json()).detail, /branch|commit/i);
    }
    assert.equal(received.length, before, 'refused requests never reach the API');
  });
});
