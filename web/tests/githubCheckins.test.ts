import assert from 'node:assert/strict';
import test from 'node:test';
import { mapDependabotAlerts, mapPullRequests, mapWorkflowRuns } from '../src/server/githubCheckins';

// Contract: .archcore/check-in-calendar/check-in-source-events.spec.md; plan T32-T34.
const run = (id: number, workflowId: number, name: string, conclusion: string | null, createdAt: string, branch = 'main', status = 'completed') =>
  ({ id, workflow_id: workflowId, name, head_branch: branch, status, conclusion, created_at: createdAt, run_number: id,
    head_sha: 'a'.repeat(40), html_url: `https://github.com/acme/pizza/actions/runs/${id}` });

test('maps the latest run per workflow on the tracked branch', () => {
  const events = mapWorkflowRuns([
    run(1, 10, 'CI', 'failure', '2026-12-05T08:00:00Z'),
    run(2, 10, 'CI', 'success', '2026-12-05T09:00:00Z'),      // CI recovered: the newest CI run passed
    run(3, 20, 'Deploy', 'success', '2026-12-05T08:00:00Z'),
    run(4, 20, 'Deploy', 'timed_out', '2026-12-05T10:00:00Z'), // Deploy failing now
    run(5, 30, 'Lint', 'failure', '2026-12-05T10:00:00Z', 'feature/x'), // another branch
    run(6, 40, 'Nightly', null, '2026-12-05T11:00:00Z', 'main', 'in_progress'), // still running
    run(7, 50, 'Docs', 'cancelled', '2026-12-05T11:00:00Z'),   // neither failed nor passed
  ], 'main');
  assert.deepEqual(events.map((e) => [e.key, e.state]), [['workflow:10:main', 'recovered'], ['workflow:20:main', 'active']]);
  const failing = events[1];
  assert.equal(failing.type, 'ci_failed');
  assert.equal(failing.source, 'github');
  assert.equal(failing.title, 'Deploy failed on main (timed_out)');
  assert.equal(failing.url, 'https://github.com/acme/pizza/actions/runs/4');
  assert.deepEqual(failing.details, { branch: 'main', workflow: 'Deploy', run_number: 4, conclusion: 'timed_out', head_sha: 'aaaaaaa' });
});

test('maps open, non-draft pull requests with their days since the last update', () => {
  const now = new Date('2026-12-10T12:00:00Z');
  const events = mapPullRequests([
    { number: 5, title: 'Add coupons', updated_at: '2026-12-01T12:00:00Z', html_url: 'https://github.com/acme/pizza/pull/5', draft: false, user: { login: 'bob' } },
    { number: 6, title: 'WIP', updated_at: '2026-11-01T12:00:00Z', html_url: 'https://github.com/acme/pizza/pull/6', draft: true, user: { login: 'eve' } },
  ], now);
  assert.equal(events.length, 1);
  assert.deepEqual([events[0].key, events[0].type, events[0].state], ['pr:5', 'stale_pull_request', 'active']);
  assert.equal(events[0].title, 'PR #5 “Add coupons” has had no update for 9 days');
  assert.deepEqual(events[0].details, { age_days: 9, author: 'bob' });
});

test('maps open Dependabot alerts with their advisory severity', () => {
  const events = mapDependabotAlerts([
    { number: 3, state: 'open', html_url: 'https://github.com/acme/pizza/security/dependabot/3',
      dependency: { package: { name: 'lodash', ecosystem: 'npm' }, manifest_path: 'web/package.json' },
      security_advisory: { ghsa_id: 'GHSA-xxxx', severity: 'moderate', summary: 'Prototype pollution' } },
    { number: 4, state: 'fixed', dependency: { package: { name: 'x', ecosystem: 'npm' } }, security_advisory: { severity: 'high' } },
  ]);
  assert.equal(events.length, 1);
  assert.deepEqual([events[0].key, events[0].severity, events[0].state], ['dependabot:3', 'medium', 'active']);
  assert.equal(events[0].title, 'lodash (npm): Prototype pollution');
  assert.deepEqual(events[0].details, { package: 'lodash', ecosystem: 'npm', manifest: 'web/package.json', ghsa: 'GHSA-xxxx' });
});

// ---- polling (spec 11, F1-F2; plan T33) ---------------------------------------------------------------------------
import { createGitHubCheckinPoller } from '../src/server/githubCheckins';

const SOURCES = [
  { project_id: 'pizza', repository: 'acme/pizza', branch: 'main', credential_id: 'cred-1' },
  { project_id: 'pasta', repository: 'gitlab.example.com/acme/pasta', branch: 'main', credential_id: 'cred-2' },
  { project_id: 'soup', repository: 'acme/soup', branch: 'main', credential_id: 'cred-3' },
];
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

test('polls each GitHub source and skips signals the token cannot read', async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url === 'http://python-api/telemetry/git/sources') return reply({ sources: SOURCES });
    if (url.startsWith('https://api.github.com/repos/acme/pizza/actions/runs')) {
      return reply({ workflow_runs: [run(9, 10, 'CI', 'failure', '2026-12-05T08:00:00Z')] });
    }
    if (url.startsWith('https://api.github.com/repos/acme/pizza/pulls')) return reply([]);
    if (url.startsWith('https://api.github.com/repos/acme/pizza/dependabot/alerts')) return reply({ message: 'Resource not accessible' }, 403);
    if (url.endsWith('/checkins/projects/pizza/events')) return reply({ counts: { created: 1 } });
    throw new Error(`Unexpected request ${url}`);
  }) as typeof fetch;
  const poller = createGitHubCheckinPoller({
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), intervalMs: 0, fetchImpl,
    gitToken: async (projectId) => (projectId === 'pizza' ? 'ghp_token' : null),
  });
  const report = await poller.pollOnce();
  assert.deepEqual(report.map((r) => [r.project_id, r.status]), [['pizza', 'posted'], ['pasta', 'not_github'], ['soup', 'no_token']]);
  assert.deepEqual(report[0].skipped, ['dependabot_alert']);
  const runs = calls.find((c) => c.url.includes('/actions/runs'))!;
  assert.equal(new URL(runs.url).searchParams.get('branch'), 'main');
  const headers = runs.init?.headers as Record<string, string>;
  assert.equal(headers.Authorization, 'Bearer ghp_token');
  assert.equal(headers['X-GitHub-Api-Version'], '2022-11-28');
  const post = calls.find((c) => c.url.endsWith('/events'))!;
  const body = JSON.parse(String(post.init?.body));
  assert.equal(body.source, 'github');
  assert.deepEqual(body.complete_types, ['stale_pull_request'], 'Dependabot was unreadable, so its batch is not complete');
  assert.deepEqual(body.events.map((e: any) => e.key), ['workflow:10:main']);
  assert.equal((post.init?.headers as Record<string, string>)['X-User-Id'], 'system:github-sync');
  assert.equal(calls.some((c) => c.url.includes('acme/soup') || c.url.includes('gitlab')), false);
  assert.equal(JSON.stringify(calls.map((c) => c.init?.body ?? '')).includes('ghp_token'), false, 'the token only goes to GitHub');
});

test('a full first page is never treated as complete', async () => {
  const full = Array.from({ length: 100 }, (_, i) => ({ number: i + 1, title: 't', updated_at: '2026-12-01T00:00:00Z', draft: false }));
  let posted: any = null;
  const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.endsWith('/telemetry/git/sources')) return reply({ sources: [SOURCES[0]] });
    if (url.includes('/actions/runs')) return reply({ workflow_runs: [] });
    if (url.includes('/pulls')) return reply(full);
    if (url.includes('/dependabot/alerts')) return reply([]);
    posted = JSON.parse(String(init?.body));
    return reply({ counts: {} });
  }) as typeof fetch;
  const poller = createGitHubCheckinPoller({ apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), intervalMs: 0,
    fetchImpl, gitToken: async () => 'ghp_token' });
  await poller.pollOnce();
  assert.deepEqual(posted.complete_types, ['dependabot_alert']);
  assert.equal(posted.events.length, 100);
});
