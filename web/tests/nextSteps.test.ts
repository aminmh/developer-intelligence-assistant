import test from 'node:test';
import assert from 'node:assert/strict';
import { notable, OUTCOME, RESULT, stepTab } from '../src/components/regression/nextSteps';

test('each step opens the tab where it is done', () => {
  assert.equal(stepTab('weakened_tests'), 'tests');
  assert.equal(stepTab('new_code'), 'symbols');
  for (const kind of ['compare_versions', 'decide', 'coverage', 'mutation', 'replay']) assert.equal(stepTab(kind), 'replay');
});

test('tests that pass on both versions are counted, not listed', () => {
  const row = (outcome: string) => ({ owner: 'CartTest', name: outcome, outcome });
  const tests = Object.keys(OUTCOME).map(row);
  assert.deepEqual(notable({ counts: {}, tests, more: 0 }).map((item) => item.outcome), Object.keys(OUTCOME).filter((key) => key !== 'pass_pass'));
});

test('no result claims that a change is safe', () => {
  for (const { label, text } of Object.values(RESULT)) assert.doesNotMatch(`${label} ${text}`, /\bsafe\b/i);
  assert.match(RESULT.no_difference_found.text, /does not prove/);
});
