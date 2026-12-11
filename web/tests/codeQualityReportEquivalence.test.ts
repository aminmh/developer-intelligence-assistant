import assert from 'node:assert/strict';
import test from 'node:test';
import { producerDifferences, withoutRunLocation, type ProducerRow } from '../src/code-quality/reportEquivalence';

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
