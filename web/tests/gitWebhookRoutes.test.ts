import assert from 'node:assert/strict';
import test from 'node:test';
import express from 'express';
import http from 'node:http';
import { registerGitLabWebhook, GITLAB_WEBHOOK_PATH, type GitTarget } from '../src/server/gitWebhookRoutes';

const SECRET = 's'.repeat(32);

async function harness(branch = 'release.5.6.0', syncOk = true) {
  const synced: Array<{ target: GitTarget; pushedBy?: string }> = [];
  const lookups: string[] = [];
  const deploys: unknown[] = [];
  const api = http.createServer((req, res) => {
    const url = new URL(req.url || '/', 'http://api');
    if (url.pathname === '/release/deploy-events') {
      assert.equal(req.headers['x-internal-secret'], 'internal');
      let raw = '';
      req.on('data', (chunk) => { raw += chunk; });
      req.on('end', () => { deploys.push(JSON.parse(raw)); res.writeHead(201, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ recorded: true })); });
      return;
    }
    lookups.push(url.searchParams.get('repository') || '');
    assert.equal(req.headers['x-internal-secret'], 'internal');
    if (url.searchParams.get('repository') !== 'https://gitlab.example.test/skiplanner/skiplanner-api') {
      res.writeHead(404); return res.end('{}');
    }
    res.writeHead(200, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ project_id: 'skiplanner', user_id: 'u-1', credential_id: 'cred', branch }));
  });
  await new Promise<void>((resolve) => api.listen(0, '127.0.0.1', resolve));
  const app = express();
  app.use(express.json());
  registerGitLabWebhook(app, {
    apiUrl: `http://127.0.0.1:${(api.address() as any).port}`, internalSecret: 'internal', secret: () => SECRET,
    syncGitTarget: async (target, pushedBy) => { synced.push({ target, pushedBy }); return syncOk; },
  });
  const server = app.listen(0, '127.0.0.1');
  await new Promise<void>((resolve) => server.once('listening', () => resolve()));
  const base = `http://127.0.0.1:${(server.address() as any).port}`;
  const send = (body: unknown, headers: Record<string, string> = {}) => fetch(base + GITLAB_WEBHOOK_PATH, {
    method: 'POST', body: JSON.stringify(body),
    headers: { 'Content-Type': 'application/json', 'X-Gitlab-Token': SECRET, 'X-Gitlab-Event': 'Push Hook', ...headers },
  });
  return { synced, lookups, deploys, send, close: () => { server.close(); api.close(); } };
}

const PUSH = { ref: 'refs/heads/release.5.6.0', after: 'a'.repeat(40), user_name: 'Sara',
  project: { web_url: 'https://gitlab.example.test/skiplanner/skiplanner-api' } };

test('a verified push to the configured branch syncs it with the pusher', async () => {
  const h = await harness();
  try {
    const res = await h.send(PUSH);
    assert.equal(res.status, 202);
    assert.deepEqual(await res.json(), { accepted: true });
    assert.deepEqual(h.synced, [{ target: { project_id: 'skiplanner', user_id: 'u-1', credential_id: 'cred',
      branch: 'release.5.6.0' }, pushedBy: 'Sara' }]);
  } finally { h.close(); }
});

test('a wrong token is refused and other events, branches, deletions and repositories are ignored', async () => {
  const h = await harness();
  try {
    assert.equal((await h.send(PUSH, { 'X-Gitlab-Token': 'x'.repeat(32) })).status, 401);
    assert.equal((await h.send(PUSH, { 'X-Gitlab-Token': '' })).status, 401);
    for (const [body, headers] of [
      [PUSH, { 'X-Gitlab-Event': 'Merge Request Hook' }],
      [{ ...PUSH, ref: 'refs/heads/feature' }, {}],
      [{ ...PUSH, after: '0'.repeat(40) }, {}],
      [{ ...PUSH, project: { web_url: 'https://gitlab.example.test/other/repo' } }, {}],
      [{ ref: 'refs/heads/main' }, {}],
    ] as Array<[unknown, Record<string, string>]>) {
      const res = await h.send(body, headers);
      assert.equal(res.status, 202);
      assert.deepEqual(await res.json(), { accepted: true, ignored: true });
    }
    assert.deepEqual(h.synced, []);
  } finally { h.close(); }
});

test('a failed sync is reported and an unconfigured secret disables the route', async () => {
  const failing = await harness('release.5.6.0', false);
  try { assert.equal((await failing.send(PUSH)).status, 503); } finally { failing.close(); }
  const app = express();
  app.use(express.json());
  registerGitLabWebhook(app, { apiUrl: 'http://127.0.0.1:1', internalSecret: 'i', secret: () => 'short',
    syncGitTarget: async () => true });
  const server = app.listen(0, '127.0.0.1');
  await new Promise<void>((resolve) => server.once('listening', () => resolve()));
  try {
    const res = await fetch(`http://127.0.0.1:${(server.address() as any).port}${GITLAB_WEBHOOK_PATH}`, {
      method: 'POST', body: '{}', headers: { 'Content-Type': 'application/json', 'X-Gitlab-Token': 'short' } });
    assert.equal(res.status, 503);
  } finally { server.close(); }
});

test('a successful GitLab deployment records the release baseline; other deployments are ignored', async () => {
  const h = await harness();
  const sha = 'c'.repeat(40);
  const deployment = { object_kind: 'deployment', status: 'success', environment: 'production', short_sha: sha.slice(0, 8),
    commit_url: `https://gitlab.example.test/skiplanner/skiplanner-api/-/commit/${sha}`,
    project: { web_url: 'https://gitlab.example.test/skiplanner/skiplanner-api' } };
  try {
    const res = await h.send(deployment, { 'X-Gitlab-Event': 'Deployment Hook' });
    assert.equal(res.status, 202);
    assert.deepEqual(await res.json(), { accepted: true, recorded: true });
    assert.deepEqual(h.deploys, [{ repository: 'https://gitlab.example.test/skiplanner/skiplanner-api',
      environment: 'production', commit_sha: sha }]);
    const running = await h.send({ ...deployment, status: 'running' }, { 'X-Gitlab-Event': 'Deployment Hook' });
    assert.deepEqual(await running.json(), { accepted: true, ignored: true });
    assert.equal((await h.send(deployment, { 'X-Gitlab-Event': 'Deployment Hook', 'X-Gitlab-Token': 'x'.repeat(32) })).status, 401);
    assert.equal(h.deploys.length, 1);
    assert.deepEqual(h.synced, [], 'a deployment never syncs the branch');
  } finally { h.close(); }
});
