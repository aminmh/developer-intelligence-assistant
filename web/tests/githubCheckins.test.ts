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
