import assert from 'node:assert/strict';
import test from 'node:test';
import { liveDifferences, producerDifferences, withoutRunLocation, type ProducerRow } from '../src/code-quality/reportEquivalence';

const row = (overrides: Partial<ProducerRow> = {}): ProducerRow => ({
  language: 'php', category: 'clean_code', producer: 'php-cli', version: 'php-cli-3', kind: 'native-process',
  tier: 'semantic', ran_on: 'api', ...overrides,
});

test('where a producer ran never makes reports non-equivalent', () => {
  const left = { analyzers: [{ name: 'psalm', worker_identity: 'worker-abc' }], producers: [row()] };
  const right = { analyzers: [{ name: 'psalm', worker_identity: null }], producers: [row({ ran_on: 'worker' })] };
  assert.equal(JSON.stringify(withoutRunLocation(left)), JSON.stringify(withoutRunLocation(right)));
  assert.deepEqual(producerDifferences([row()], [row({ ran_on: 'worker' })]), {});
});

test('a changed producer version or tier marks only that category', () => {
  const left = [row(), row({ category: 'security', producer: 'scip', kind: 'symbol-graph' })];
  const right = [row({ version: 'php-cli-4' }), row({ category: 'security', producer: 'scip', kind: 'symbol-graph' })];
  const diff = producerDifferences(left, right);
  assert.deepEqual(Object.keys(diff), ['clean_code']);
  assert.match(diff.clean_code, /php-cli-3/);
  assert.match(diff.clean_code, /php-cli-4/);
});

test('a language added to a category is a difference', () => {
  const diff = producerDifferences([row()], [row(), row({ language: 'python', producer: 'python-ast', tier: 'syntax' })]);
  assert.match(diff.clean_code, /python: python-ast/);
});

test('reports from before producer provenance', () => {
  assert.deepEqual(producerDifferences(undefined, undefined), {});
  const diff = producerDifferences(undefined, [row()]);
  assert.match(diff.clean_code, /older report does not record/);
});

const live = (overrides: Record<string, unknown> = {}) => ({
  outcome: 'completed', target_id: 't1', target_name: 'local', origin: 'http://host.docker.internal:8080', level: 1,
  auth_mode: 'public', workload: { executor: 'constant_vus', virtual_users: 2 }, budgets: {}, tool_versions: { live_probes: 'live-probes-1' },
  audited_pages: [], lighthouse: null, request_log: [{ method: 'GET', path: '/' }], seconds: 3.2, run_id: 'a', ...overrides,
});

test('static-only reports stay equivalent to each other', () => {
  assert.deepEqual(liveDifferences(undefined, undefined), []);
  assert.deepEqual(liveDifferences(null, undefined), []);
});

test('live evidence in only one report is non-equivalent', () => {
  assert.deepEqual(liveDifferences(undefined, live()), ['Only one of the reports has live evidence.']);
});

test('the run itself is not compared, its settings are', () => {
  assert.deepEqual(liveDifferences(live(), live({ run_id: 'b', seconds: 9, request_log: [] })), []);
  assert.deepEqual(liveDifferences(live(), live({ level: 2, outcome: 'partial' })),
    ['The live outcome differs.', 'The level differs.']);
  assert.deepEqual(liveDifferences(live(), live({ origin: 'https://staging.example.com' })), ['The target differs.']);
  assert.deepEqual(liveDifferences(live({ revision: { state: 'verified', running: 'abc1234' } }),
    live({ revision: { state: 'not_declared', running: null } })), ['The revision verification differs.']);
  assert.deepEqual(liveDifferences(live({ revision: { state: 'verified', running: 'abc1234' } }),
    live({ revision: { state: 'verified', running: 'def5678' } })), []);
  assert.deepEqual(liveDifferences(live({ lighthouse: { form_factor: 'mobile', throttling: {}, runs: 3 } }),
    live({ lighthouse: { form_factor: 'desktop', throttling: {}, runs: 3 } })), ['The Lighthouse form factor or throttling differs.']);
});
