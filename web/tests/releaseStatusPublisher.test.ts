import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createReleaseStatusPublisher, deployEventFromGitHub, deployEventFromGitLab, postError, statusRequest, type StatusItem,
} from '../src/server/releaseStatusPublisher';

// Contract: .archcore/release/release-gate-automation.spec.md (clauses 5-10, 14, F2-F3).
const SHA = 'b'.repeat(40);
const item = (overrides: Partial<StatusItem['git_source']> = {}): StatusItem => ({
  project_id: 'pizza', environment: 'production', commit_sha: SHA, outcome: 'conditional', state: 'pending',
  context: 'release-gate/production', description: 'Findings need acceptance.',
  link: `/?tab=code-quality&panel=release-gate&project=pizza&gate_candidate=${SHA}&gate_env=production`,
  git_source: { repository: 'acme/pizza', remote_url: null, credential_id: 'cred', user_id: 'u1', host: 'github.com',
    path: 'acme/pizza', ...overrides },
});

test('statuses go to GitHub or the GitLab host with an absolute link to the gate panel', () => {
  const github = statusRequest(item(), 'https://dia.example.com', 'tok');
  assert.equal(github.url, `https://api.github.com/repos/acme/pizza/statuses/${SHA}`);
  assert.equal((github.init.headers as Record<string, string>).Authorization, 'Bearer tok');
  const body = JSON.parse(String(github.init.body));
  assert.deepEqual(body, { state: 'pending', context: 'release-gate/production', description: 'Findings need acceptance.',
    target_url: `https://dia.example.com/?tab=code-quality&panel=release-gate&project=pizza&gate_candidate=${SHA}&gate_env=production` });

  const gitlab = statusRequest({ ...item({ host: 'gitlab.example.com', path: 'team/sub/pizza' }), state: 'failure' },
    'https://dia.example.com', 'tok');
  assert.equal(gitlab.url, `https://gitlab.example.com/api/v4/projects/team%2Fsub%2Fpizza/statuses/${SHA}`);
  assert.equal((gitlab.init.headers as Record<string, string>)['PRIVATE-TOKEN'], 'tok');
  assert.deepEqual([JSON.parse(String(gitlab.init.body)).state, JSON.parse(String(gitlab.init.body)).name],
    ['failed', 'release-gate/production']);
});

test('a token without access is named, other failures carry their status', () => {
  assert.deepEqual([401, 403, 404, 422, 500].map(postError),
    ['token_lacks_access', 'token_lacks_access', 'token_lacks_access', 'http_422', 'http_500']);
});

test('a round posts each queued status once per credential token and acknowledges the result', async () => {
  const calls: Array<{ url: string; body?: any }> = [];
  const tokenCalls: string[] = [];
  const queue = [item(), { ...item(), environment: 'staging', context: 'release-gate/staging' },
    { ...item({ credential_id: 'other' }), project_id: 'shop' }];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.endsWith('/release/status-queue')) {
      assert.equal((init?.headers as Record<string, string>)['X-Internal-Secret'], 'internal');
      return new Response(JSON.stringify({ items: queue }));
    }
    if (url.startsWith('https://api.github.com/')) return new Response('{}', { status: calls.length > 3 ? 403 : 201 });
    if (url.endsWith('/release/status-queue/ack')) return new Response('{}');
    throw new Error(`Unexpected request: ${url}`);
  }) as typeof fetch;
  const publisher = createReleaseStatusPublisher({
    apiUrl: 'http://api', internalSecret: 'internal', webOrigin: 'https://dia.example.com', fetchImpl,
    gitToken: async (projectId, credentialId) => { tokenCalls.push(credentialId); return projectId === 'shop' ? null : 'tok'; },
  });
  assert.deepEqual(await publisher.runOnce(), { posted: 1, failed: 2 });
  assert.deepEqual(tokenCalls, ['cred', 'other']);
  const acks = calls.filter((c) => c.url.endsWith('/ack')).map((c) => [c.body.environment, c.body.project_id, c.body.error]);
  assert.deepEqual(acks, [['production', 'pizza', undefined], ['staging', 'pizza', 'token_lacks_access'],
    ['production', 'shop', 'token_unavailable']]);
  assert.equal(calls.filter((c) => c.url.startsWith('https://')).length, 2, 'no post without a token');
});

test('only successful deploys of a full commit become deploy events', () => {
  const github = { deployment_status: { state: 'success' }, deployment: { sha: SHA, environment: 'production' },
    repository: { full_name: 'acme/pizza' } };
  assert.deepEqual(deployEventFromGitHub(github), { repository: 'acme/pizza', environment: 'production', commit_sha: SHA });
  assert.equal(deployEventFromGitHub({ ...github, deployment_status: { state: 'failure' } }), null);
  assert.equal(deployEventFromGitHub({ ...github, deployment: { sha: 'main', environment: 'production' } }), null);

  const gitlab = { object_kind: 'deployment', status: 'success', environment: 'staging', short_sha: SHA.slice(0, 8),
    commit_url: `https://gitlab.example.com/team/pizza/-/commit/${SHA}`, project: { web_url: 'https://gitlab.example.com/team/pizza' } };
  assert.deepEqual(deployEventFromGitLab(gitlab), { repository: 'https://gitlab.example.com/team/pizza', environment: 'staging', commit_sha: SHA });
  assert.equal(deployEventFromGitLab({ ...gitlab, status: 'running' }), null);
  assert.equal(deployEventFromGitLab({ ...gitlab, commit_url: 'https://gitlab.example.com/x' }), null);
});
