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

test('reads each named branch head with the Git source token before the gate is read', async () => {
  const { withBranchHeads } = await import('../src/server/releaseGateRoutes');
  const originalFetch = globalThis.fetch;
  const calls: Array<{ url: string; headers: Record<string, string>; body?: any }> = [];
  const heads: Record<string, unknown> = {
    'feature/x': { branch: 'feature/x', head: 'e'.repeat(40), state: 'fetching', reason: '' },
    main: { branch: 'main', head: null, state: 'unreachable', reason: 'GitHub could not be reached.' },
  };
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    calls.push({ url, headers: init.headers as Record<string, string>, body: init.body ? JSON.parse(String(init.body)) : undefined });
    if (url.endsWith('/telemetry/git/sources')) return new Response(JSON.stringify({ sources: [
      { project_id: 'other', user_id: 'x', credential_id: 'c-x' },
      { project_id: 'shop', user_id: 'owner-1', credential_id: 'cred-1', repository: 'acme/shop', branch: 'main' }] }));
    if (url.endsWith('/telemetry/git/projects/shop/branch-head')) {
      return new Response(JSON.stringify(heads[JSON.parse(String(init.body)).branch]));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  try {
    const tokens: string[] = [];
    const query = new URLSearchParams({ candidate_branch: 'feature/x', environment: 'production', baseline_branch: 'main' });
    const result = await withBranchHeads({ apiUrl: 'http://python-api', internalSecret: 'secret',
      gitToken: async (projectId, credentialId) => { tokens.push(`${projectId}:${credentialId}`); return 'git-token'; } }, 'shop', query);
    assert.equal(result.get('candidate_head'), 'e'.repeat(40));
    assert.equal(result.get('baseline_head'), null);
    assert.equal(result.get('remote_note'), 'GitHub could not be reached.');
    assert.deepEqual(tokens, ['shop:cred-1']);
    const asked = calls.filter((call) => call.url.endsWith('/branch-head'));
    assert.deepEqual(asked.map((call) => call.body), [{ branch: 'feature/x', token: 'git-token' }, { branch: 'main', token: 'git-token' }]);
    assert.ok(asked.every((call) => call.headers['X-User-Id'] === 'owner-1' && call.headers['X-Internal-Secret'] === 'secret'));

    calls.length = 0;
    const plain = new URLSearchParams({ candidate: 'b'.repeat(40), environment: 'production' });
    assert.equal(await withBranchHeads({ apiUrl: 'http://python-api', internalSecret: 'secret' }, 'shop', plain), plain);
    assert.equal(calls.length, 0, 'a commit-only read asks nothing');
  } finally { globalThis.fetch = originalFetch; }
});

test('lists remote and indexed branches, marking which heads are indexed', async () => {
  const { listBranches } = await import('../src/server/releaseGateRoutes');
  const originalFetch = globalThis.fetch;
  const A = 'a'.repeat(40), B = 'b'.repeat(40), C = 'c'.repeat(40);
  let remoteOk = true;
  const inspected: any[] = [];
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    if (url.endsWith('/projects/shop/release-branches')) return new Response(JSON.stringify({ branches: [
      { name: 'main', indexed_commit: A, committed_at: '2026-12-01T10:00:00Z' },
      { name: 'feature/x', indexed_commit: B, committed_at: '2026-12-02T10:00:00Z' },
      { name: 'hotfix', indexed_commit: C, committed_at: '2026-12-03T10:00:00Z' }] }));
    if (url.endsWith('/telemetry/git/sources')) return new Response(JSON.stringify({ sources: [
      { project_id: 'shop', user_id: 'owner-1', credential_id: 'cred-1', repository: 'acme/shop', branch: 'main' }] }));
    if (url.endsWith('/telemetry/git/inspect')) {
      inspected.push({ body: JSON.parse(String(init.body)), user: (init.headers as any)['X-User-Id'] });
      if (!remoteOk) return new Response(JSON.stringify({ detail: 'GitHub rejected the request.' }), { status: 422 });
      return new Response(JSON.stringify({ default_branch: 'main', truncated: false, branches: [
        { name: 'main', commit: A, is_default: true }, { name: 'feature/x', commit: 'e'.repeat(40), is_default: false },
        { name: 'new', commit: 'f'.repeat(40), is_default: false }] }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  const deps = { apiUrl: 'http://python-api', internalSecret: 'secret', gitToken: async () => 'git-token' };
  try {
    const listed = await listBranches(deps, 'shop', 'alice');
    assert.equal(listed.source, 'remote');
    assert.deepEqual(listed.branches.map((row) => [row.name, row.indexed, row.is_default]),
      [['main', true, true], ['feature/x', false, false], ['new', false, false], ['hotfix', true, false]]);
    assert.equal(listed.branches[1].commit, 'e'.repeat(40));
    assert.equal(listed.branches[1].indexed_commit, B, 'an older indexed commit is kept beside the newer head');
    assert.equal(listed.branches[3].commit, null, 'a branch gone from the remote keeps its indexed commit');
    assert.deepEqual(inspected, [{ body: { repository: 'acme/shop', token: 'git-token' }, user: 'owner-1' }]);

    remoteOk = false;
    const fallback = await listBranches(deps, 'shop', 'alice');
    assert.equal(fallback.source, 'indexed_only');
    assert.match(fallback.reason, /rejected/);
    assert.deepEqual(fallback.branches.map((row) => row.name), ['feature/x', 'hotfix', 'main']);
    assert.ok(fallback.branches.every((row) => row.indexed));
  } finally { globalThis.fetch = originalFetch; }
});

test('fetches only when the read may: ask mode reports heads, auto mode fetches, no source is named', async () => {
  const { withBranchHeads, fetchBranches } = await import('../src/server/releaseGateRoutes');
  const originalFetch = globalThis.fetch;
  const asked: any[] = [];
  let sources: any[] = [{ project_id: 'shop', user_id: 'owner-1', credential_id: 'cred-1', repository: 'acme/shop', branch: 'main' }];
  globalThis.fetch = (async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    if (url.endsWith('/telemetry/git/sources')) return new Response(JSON.stringify({ sources }));
    if (url.endsWith('/branch-head')) {
      const body = JSON.parse(String(init.body));
      asked.push(body);
      const state = body.fetch === false ? 'not_indexed' : 'fetching';
      return new Response(JSON.stringify({ branch: body.branch, head: 'e'.repeat(40), state, reason: '' }));
    }
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  const deps = { apiUrl: 'http://python-api', internalSecret: 'secret', gitToken: async () => 'git-token' };
  const query = () => new URLSearchParams({ candidate_branch: 'release/5.6.1', environment: 'production', baseline_branch: 'main' });
  try {
    const ask = await withBranchHeads(deps, 'shop', query(), 'ask');
    assert.ok(asked.every((body) => body.fetch === false), 'ask mode fetches nothing');
    assert.equal(ask.get('candidate_head'), 'e'.repeat(40));
    assert.equal(ask.get('fetching'), null);

    asked.length = 0;
    const auto = await withBranchHeads(deps, 'shop', query(), 'auto');
    assert.ok(asked.every((body) => body.fetch !== false));
    assert.equal(auto.get('fetching'), 'candidate,baseline', 'heads being fetched are named so the gate says indexing');

    asked.length = 0;
    const fetched = await fetchBranches(deps, 'shop', ['release/5.6.1', 'main']);
    assert.deepEqual(fetched.map((row) => [row.branch, row.state]), [['release/5.6.1', 'fetching'], ['main', 'fetching']]);
    assert.deepEqual(asked.map((body) => body.branch), ['release/5.6.1', 'main']);

    sources = [];
    const none = await withBranchHeads(deps, 'shop', query(), 'auto');
    assert.equal(none.get('git_source'), 'none');
    await assert.rejects(fetchBranches(deps, 'shop', ['main']), /Git source/);
  } finally { globalThis.fetch = originalFetch; }
});
