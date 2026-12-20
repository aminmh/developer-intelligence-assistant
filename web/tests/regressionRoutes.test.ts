import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import express from 'express';
import { registerRegressionRoutes } from '../src/server/regressionRoutes';

type Reply = { status: number; body?: unknown };

/** A stub Python API recording what reached it, and a web app with a fixed signed-in user. */
async function withServers(user: string, reply: Reply | ((url: string) => Reply), run: (webUrl: string, received: any[]) => Promise<void>,
  bearerToken?: (targetId: string) => Promise<{ status: number; token?: string; detail?: string }>) {
  const received: any[] = [];
  const python = http.createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      received.push({ method: req.method, url: req.url, headers: req.headers, body: raw ? JSON.parse(raw) : null });
      const answer = typeof reply === 'function' ? reply(req.url || '') : reply;
      if (answer.body instanceof Buffer) return res.writeHead(answer.status, { 'Content-Type': 'application/zip' }).end(answer.body);
      if (answer.body === undefined) return res.writeHead(answer.status).end();
      res.writeHead(answer.status, { 'Content-Type': 'application/json' }).end(JSON.stringify(answer.body));
    });
  });
  await new Promise<void>((resolve) => python.listen(0, '127.0.0.1', resolve));
  const app = express();
  app.use(express.json());
  app.use((_req, res, next) => { res.locals.authUser = { sub: user }; next(); });
  registerRegressionRoutes(app, {
    apiUrl: `http://127.0.0.1:${(python.address() as AddressInfo).port}`,
    internalSecret: 'secret',
    getUser: (res) => res.locals.authUser,
    canReadProject: (u, projectId) => ['alice', 'viewer'].includes(u?.sub || '') && projectId === 'shop',
    canOperateProject: (u) => u?.sub === 'alice',
    bearerToken,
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

test('an operator starts a check with only the documented fields and the internal headers', async () => {
  await withServers('alice', { status: 202, body: { check_id: 'rc_1', state: 'pending' } }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_revision_id: 'rev_a', candidate_revision_id: 'rev_b', extra: 'dropped' }),
    });
    assert.equal(response.status, 202);
    assert.equal((await response.json()).check_id, 'rc_1');
    assert.equal(received[0].url, '/projects/shop/regression-checks');
    assert.deepEqual(received[0].body, { base_revision_id: 'rev_a', candidate_revision_id: 'rev_b' });
    assert.equal(received[0].headers['x-internal-secret'], 'secret');
    assert.equal(received[0].headers['x-user-id'], 'alice');
  });
});

test('a viewer reads checks but cannot start or delete one', async () => {
  await withServers('viewer', { status: 200, body: { checks: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks`)).status, 200);
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks/rc_1`)).status, 200);
    assert.equal(received[1].url, '/projects/shop/regression-checks/rc_1');
    const start = await fetch(`${url}/api/regression/projects/shop/checks`, { method: 'POST' });
    assert.equal(start.status, 403);
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks/rc_1`, { method: 'DELETE' })).status, 403);
    assert.equal(received.length, 2);
  });
});

test('a viewer reads report rows with only the documented query parameters', async () => {
  await withServers('viewer', { status: 200, body: { section: 'symbols', total: 0, rows: [] } }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/rows?section=symbols&verdict=not_covered`
      + '&role=test&q=Pay&offset=50&limit=50&sort=path&coverage=none&evil=1');
    assert.equal(response.status, 200);
    const forwarded = new URL(received[0].url, 'http://x');
    assert.equal(forwarded.pathname, '/projects/shop/regression-checks/rc_1/rows');
    assert.deepEqual(Object.fromEntries(forwarded.searchParams), {
      section: 'symbols', verdict: 'not_covered', role: 'test', coverage: 'none', q: 'Pay', sort: 'path', offset: '50', limit: '50',
    });
  });
  await withServers('alice', { status: 422, body: { detail: 'limit must be between 1 and 100.' } }, async (url) => {
    const refused = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/rows?section=routes&limit=500`);
    assert.equal(refused.status, 422);
    assert.equal((await refused.json()).detail, 'limit must be between 1 and 100.');
  });
});

test('another project is refused before reaching Python', async () => {
  await withServers('alice', { status: 200, body: {} }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/other/checks`)).status, 403);
    assert.equal(received.length, 0);
  });
});

test('a busy project passes the active check id through and a delete passes 204 through', async () => {
  await withServers('alice', { status: 409, body: { detail: { detail: 'still running', active_check_id: 'rc_0' } } }, async (url) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks`, { method: 'POST' });
    assert.equal(response.status, 409);
    assert.deepEqual(await response.json(), { detail: 'still running', active_check_id: 'rc_0' });
  });
  await withServers('alice', { status: 204 }, async (url) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks/rc_1`, { method: 'DELETE' })).status, 204);
  });
});

test('a candidate replay of a Bearer target fetches the token and forwards only documented fields', async () => {
  const tokens: string[] = [];
  const reply = (url: string): Reply => {
    if (url.endsWith('/replay')) return { status: 200, body: { settings: { candidate_target_id: 't-tok' } } };
    if (url.includes('/performance/targets/t-tok')) return { status: 200, body: { target: { auth_mode: 'bearer' } } };
    return { status: 202, body: { run_id: 'r1', state: 'running' } };
  };
  await withServers('alice', reply, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/replay-runs`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: 'candidate', bearer_token: 'from-browser' }),
    });
    assert.equal(response.status, 202);
    assert.deepEqual(received.map((r) => r.url), ['/projects/shop/regression-checks/rc_1/replay',
      '/code-quality/projects/shop/performance/targets/t-tok', '/projects/shop/regression-checks/rc_1/replay-runs']);
    assert.deepEqual(received[2].body, { kind: 'candidate', target_id: 't-tok', bearer_token: 'helper-token' });
    assert.deepEqual(tokens, ['t-tok']);
  }, async (targetId) => { tokens.push(targetId); return { status: 200, token: 'helper-token' }; });
});

test('a replay without a token from the helper is refused before reaching Python', async () => {
  const reply = (url: string): Reply => url.includes('/performance/targets/')
    ? { status: 200, body: { target: { auth_mode: 'bearer' } } } : { status: 202, body: {} };
  await withServers('alice', reply, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/replay-runs`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ kind: 'baseline', target_id: 't-tok' }),
    });
    assert.equal(response.status, 404);
    assert.equal((await response.json()).detail, 'No token saved.');
    assert.equal(received.length, 1);
  }, async () => ({ status: 404, detail: 'No token saved.' }));
});

test('viewers read replay state but cannot change probes, settings or start runs', async () => {
  await withServers('viewer', { status: 200, body: { probes: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks/rc_1/replay`)).status, 200);
    for (const [method, path] of [['PUT', 'probes'], ['POST', 'probes/generate'], ['POST', 'probes/import'],
      ['PUT', 'replay-settings'], ['POST', 'replay-runs']]) {
      const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/${path}`, { method });
      assert.equal(response.status, 403, path);
    }
    assert.equal(received.length, 1);
  });
});

test('probe saves and imports forward only their documented fields', async () => {
  await withServers('alice', { status: 200, body: {} }, async (url, received) => {
    await fetch(`${url}/api/regression/projects/shop/checks/rc_1/probes`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ probes: [], extra: 1 }),
    });
    await fetch(`${url}/api/regression/projects/shop/checks/rc_1/probes/import`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: '{}', target_id: 't', mode: 'replace', other: 2 }),
    });
    assert.deepEqual(received[0].body, { probes: [] });
    assert.deepEqual(received[1].body, { text: '{}', target_id: 't', mode: 'replace' });
  });
});

test('an operator downloads the test bundle as a ZIP passed through unchanged', async () => {
  const zip = Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
  await withServers('alice', { status: 200, body: zip }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/tests?format=zip`, { method: 'POST' });
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('content-type'), 'application/zip');
    assert.match(response.headers.get('content-disposition') || '', /regression-tests-rc_1\.zip/);
    assert.deepEqual(Buffer.from(await response.arrayBuffer()), zip);
    assert.equal(received[0].url, '/projects/shop/regression-checks/rc_1/tests?format=zip');
  });
  await withServers('viewer', { status: 200, body: zip }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/checks/rc_1/tests?format=zip`, { method: 'POST' })).status, 403);
    assert.equal(received.length, 0);
  });
  await withServers('alice', { status: 422, body: { detail: 'Run the static check first' } }, async (url) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/tests?format=zip`, { method: 'POST' });
    assert.equal(response.status, 422);
    assert.equal((await response.json()).detail, 'Run the static check first');
  });
});

test('readers read boundary rules; only operators replace them, with documented fields only', async () => {
  await withServers('viewer', { status: 200, body: { rules: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/boundary-rules`)).status, 200);
    assert.equal(received[0].url, '/projects/shop/boundary-rules');
    const put = await fetch(`${url}/api/regression/projects/shop/boundary-rules`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules: [] }) });
    assert.equal(put.status, 403);
    assert.equal(received.length, 1);
  });
  await withServers('alice', { status: 200, body: { rules: [{ rule_id: 'a', version: 1 }] } }, async (url, received) => {
    const bad = await fetch(`${url}/api/regression/projects/shop/boundary-rules`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ rules: 'x' }) });
    assert.equal(bad.status, 400);
    const ok = await fetch(`${url}/api/regression/projects/shop/boundary-rules`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rules: [{ rule_id: 'a', from: 'Controller', to: 'Repository', kind: 'forbid', version: 9, extra: 1 }] }) });
    assert.equal(ok.status, 200);
    assert.deepEqual(received[0].body, { rules: [{ rule_id: 'a', from: 'Controller', to: 'Repository', kind: 'forbid' }] });
  });
});

test('viewers read upgrade baselines but cannot rank, select, edit, record or download tests', async () => {
  await withServers('viewer', { status: 200, body: { baselines: [] } }, async (url, received) => {
    assert.equal((await fetch(`${url}/api/regression/projects/shop/baselines`)).status, 200);
    assert.equal((await fetch(`${url}/api/regression/projects/shop/baselines/bl_1`)).status, 200);
    assert.equal((await fetch(`${url}/api/regression/projects/shop/baselines/bl_1/runs/r1`)).status, 200);
    assert.deepEqual(received.map((r) => r.url), ['/projects/shop/baselines', '/projects/shop/baselines/bl_1',
      '/projects/shop/baselines/bl_1/runs/r1']);
    for (const [method, path] of [['POST', ''], ['PUT', '/bl_1/selection'], ['POST', '/bl_1/probes/generate'],
      ['PUT', '/bl_1/probes'], ['PUT', '/bl_1/replay-settings'], ['POST', '/bl_1/runs'], ['POST', '/bl_1/tests']]) {
      const response = await fetch(`${url}/api/regression/projects/shop/baselines${path}`, { method });
      assert.equal(response.status, 403, path);
    }
    assert.equal(received.length, 3);
  });
});

test('baseline writes forward only their documented fields', async () => {
  await withServers('alice', { status: 200, body: {} }, async (url, received) => {
    const send = (method: string, path: string, payload: unknown) => fetch(`${url}/api/regression/projects/shop/baselines${path}`, {
      method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    await send('POST', '', { revision: 'rev_a', packages: ['guzzlehttp/guzzle'], preselect: 999 });
    await send('PUT', '/bl_1/selection', { selection: [{ method: 'GET', path: '/a', score: 9 }], other: 1 });
    await send('PUT', '/bl_1/probes', { probes: [], extra: 1 });
    await send('PUT', '/bl_1/replay-settings', { baseline_target_id: 't', candidate_target_id: 'x', disposable: true, ignore: [] });
    assert.deepEqual(received.map((r) => [r.method, r.url, r.body]), [
      ['POST', '/projects/shop/baselines', { revision: 'rev_a', packages: ['guzzlehttp/guzzle'] }],
      ['PUT', '/projects/shop/baselines/bl_1/selection', { selection: [{ method: 'GET', path: '/a' }] }],
      ['PUT', '/projects/shop/baselines/bl_1/probes', { probes: [] }],
      ['PUT', '/projects/shop/baselines/bl_1/replay-settings', { baseline_target_id: 't', disposable: true, ignore: [] }],
    ]);
  });
});

test('recording a baseline uses its saved target and the helper token, without a kind', async () => {
  const reply = (url: string): Reply => {
    if (url === '/projects/shop/baselines/bl_1') return { status: 200, body: { settings: { baseline_target_id: 't-tok' } } };
    if (url.includes('/performance/targets/t-tok')) return { status: 200, body: { target: { auth_mode: 'bearer' } } };
    return { status: 202, body: { run_id: 'r1', state: 'running' } };
  };
  await withServers('alice', reply, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/baselines/bl_1/runs`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bearer_token: 'from-browser' }) });
    assert.equal(response.status, 202);
    assert.deepEqual(received.map((r) => r.url), ['/projects/shop/baselines/bl_1',
      '/code-quality/projects/shop/performance/targets/t-tok', '/projects/shop/baselines/bl_1/runs']);
    assert.deepEqual(received[2].body, { target_id: 't-tok', bearer_token: 'helper-token' });
  }, async () => ({ status: 200, token: 'helper-token' }));
  await withServers('alice', { status: 200, body: { settings: {} } }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/baselines/bl_1/runs`, { method: 'POST' });
    assert.equal(response.status, 422);
    assert.equal((await response.json()).detail, 'Choose the baseline target first.');
    assert.equal(received.length, 1);
  });
});

test('an operator downloads a baseline test bundle as a ZIP', async () => {
  const zip = Buffer.from([0x50, 0x4b, 0x05, 0x06, ...new Array(18).fill(0)]);
  await withServers('alice', { status: 200, body: zip }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/baselines/bl_1/tests?format=zip`, { method: 'POST' });
    assert.equal(response.status, 200);
    assert.match(response.headers.get('content-disposition') || '', /baseline-tests-bl_1\.zip/);
    assert.deepEqual(Buffer.from(await response.arrayBuffer()), zip);
    assert.equal(received[0].url, '/projects/shop/baselines/bl_1/tests?format=zip');
  });
});

test('test priorities need a revision and reach the Python API for project readers', async () => {
  await withServers('viewer', { status: 200, body: { routes: [], notes: [] } }, async (url, received) => {
    const missing = await fetch(`${url}/api/regression/projects/shop/test-priorities`);
    assert.equal(missing.status, 422);
    const response = await fetch(`${url}/api/regression/projects/shop/test-priorities?revision_id=rev_a`);
    assert.equal(response.status, 200);
    assert.equal(received.length, 1);
    assert.equal(received[0].url, '/projects/shop/test-priorities?revision_id=rev_a');
  });
});

test('only operators upload or delete reports, and only the documented fields are forwarded', async () => {
  await withServers('viewer', { status: 201, body: {} }, async (url, received) => {
    const denied = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/reports`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role: 'base', content: '<x/>' }),
    });
    assert.equal(denied.status, 403);
    const read = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/verification`);
    assert.equal(read.status, 201);
    assert.equal(received[0].url, '/projects/shop/regression-checks/rc_1/verification');
  });
  await withServers('alice', { status: 201, body: { report_id: 'rr_1' } }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/reports`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ role: 'base', kind: 'junit', label: 'run 1', content: '<testsuite/>', extra: 'dropped' }),
    });
    assert.equal(response.status, 201);
    assert.deepEqual(received[0].body, { role: 'base', kind: 'junit', label: 'run 1', content: '<testsuite/>' });
    const empty = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/reports`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role: 'base' }),
    });
    assert.equal(empty.status, 422);
    const removed = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/reports/rr_1`, { method: 'DELETE' });
    assert.equal(removed.status, 201);
    assert.equal(received[1].method, 'DELETE');
    assert.equal(received[1].url, '/projects/shop/regression-checks/rc_1/reports/rr_1');
  });
});

test('test changes reach the Python API for project readers, read only', async () => {
  await withServers('viewer', { status: 200, body: { state: 'done', findings: [] } }, async (url, received) => {
    const response = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/test-changes`);
    assert.equal(response.status, 200);
    assert.equal(received[0].url, '/projects/shop/regression-checks/rc_1/test-changes');
    assert.equal(received[0].method, 'GET');
    const write = await fetch(`${url}/api/regression/projects/shop/checks/rc_1/test-changes`, { method: 'POST' });
    assert.equal(write.status, 404);
    assert.equal(received.length, 1);
  });
});
