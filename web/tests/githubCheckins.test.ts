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
  const logged: string[] = [];
  const poller = createGitHubCheckinPoller({
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), intervalMs: 0, fetchImpl,
    gitToken: async (projectId) => (projectId === 'pizza' ? 'ghp_token' : null),
    log: (message) => logged.push(message),
  });
  const report = await poller.pollOnce();
  assert.deepEqual(report.map((r) => [r.project_id, r.status]), [['pizza', 'posted'], ['pasta', 'not_github'], ['soup', 'no_token']]);
  assert.deepEqual(report[0].skipped, ['dependabot_alert']);
  assert.equal(logged.length, 2, 'the skipped signal and the unreadable token are logged');
  assert.match(logged[0], /pizza.*dependabot_alert/);
  assert.match(logged[1], /soup.*no_token/);
  assert.equal(logged.join('\n').includes('ghp_token'), false, 'logs never carry the token');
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

// ---- webhooks (spec 12; plan T34) ---------------------------------------------------------------------------------
import { createHmac } from 'node:crypto';
import { registerCodeQualityRoutes } from '../src/server/codeQualityRoutes';

const WEBHOOK_SECRET = 's'.repeat(40);

async function deliver(event: string, payload: unknown, sign = true) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete', 'patch'].map((method) => [method,
    (path: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${path}`, chain.at(-1)!)]));
  registerCodeQualityRoutes(app as any, { apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), helperUrl: 'http://127.0.0.1:47831',
    webOrigin: 'http://localhost:3000', getUser: () => ({ sub: 'alice' }), canAccessProject: () => true, gitReconcileIntervalMs: 0 } as any);
  const raw = Buffer.from(JSON.stringify(payload));
  const signature = sign ? `sha256=${createHmac('sha256', WEBHOOK_SECRET).update(raw).digest('hex')}` : 'sha256=bad';
  const posted: any[] = [];
  const original = globalThis.fetch;
  const previousSecret = process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
  process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = WEBHOOK_SECRET;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url.includes('/telemetry/git/webhook-target?')) {
      return reply({ project_id: 'pizza', user_id: 'alice', repository: 'acme/pizza', branch: 'main', credential_id: 'cred-1' });
    }
    if (url.endsWith('/checkins/projects/pizza/events')) { posted.push(JSON.parse(String(init?.body))); return reply({ counts: {} }); }
    throw new Error(`Unexpected request ${url}`);
  }) as typeof fetch;
  const res = { statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } };
  try {
    await handlers.get('POST /api/code-quality/github/webhook')!({ body: {}, rawBody: raw, header: (name: string) =>
      ({ 'x-hub-signature-256': signature, 'x-github-event': event } as Record<string, string>)[name.toLowerCase()] }, res);
  } finally {
    globalThis.fetch = original;
    if (previousSecret === undefined) delete process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET;
    else process.env.CODE_QUALITY_GITHUB_WEBHOOK_SECRET = previousSecret;
  }
  return { res, posted };
}

const repository = { full_name: 'acme/pizza' };

test('forwards verified GitHub webhook events', async () => {
  const failed = await deliver('workflow_run', { action: 'completed', repository,
    workflow_run: run(12, 10, 'CI', 'failure', '2026-12-05T12:00:00Z') });
  assert.equal(failed.res.statusCode, 202);
  assert.deepEqual(failed.posted.map((b) => [b.source, b.events.map((e: any) => [e.key, e.state]), b.complete_types]),
    [['github', [['workflow:10:main', 'active']], []]]);
  const merged = await deliver('pull_request', { action: 'closed', number: 5, repository,
    pull_request: { number: 5, title: 'Add coupons', html_url: 'https://github.com/acme/pizza/pull/5', merged: true } });
  assert.deepEqual(merged.posted[0].events.map((e: any) => [e.key, e.type, e.state]), [['pr:5', 'stale_pull_request', 'recovered']]);
  const fixed = await deliver('dependabot_alert', { action: 'fixed', repository, alert: { number: 3, state: 'fixed',
    dependency: { package: { name: 'lodash', ecosystem: 'npm' } }, security_advisory: { severity: 'high', summary: 'x' } } });
  assert.deepEqual(fixed.posted[0].events.map((e: any) => [e.key, e.state]), [['dependabot:3', 'recovered']]);
  const created = await deliver('dependabot_alert', { action: 'created', repository, alert: { number: 4, state: 'open',
    dependency: { package: { name: 'axios', ecosystem: 'npm' } }, security_advisory: { severity: 'critical', summary: 'SSRF' } } });
  assert.deepEqual(created.posted[0].events.map((e: any) => [e.key, e.state, e.severity]), [['dependabot:4', 'active', 'critical']]);
});

test('ignores other branches, unhandled actions and unsigned deliveries', async () => {
  const otherBranch = await deliver('workflow_run', { action: 'completed', repository,
    workflow_run: run(13, 10, 'CI', 'failure', '2026-12-05T12:00:00Z', 'feature/x') });
  assert.deepEqual([otherBranch.res.statusCode, otherBranch.posted.length], [202, 0]);
  const opened = await deliver('pull_request', { action: 'opened', number: 6, repository, pull_request: { number: 6 } });
  assert.deepEqual([opened.res.statusCode, opened.posted.length], [202, 0]);
  const unsigned = await deliver('workflow_run', { action: 'completed', repository,
    workflow_run: run(14, 10, 'CI', 'failure', '2026-12-05T12:00:00Z') }, false);
  assert.deepEqual([unsigned.res.statusCode, unsigned.posted.length], [401, 0]);
});
