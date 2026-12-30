import assert from 'node:assert/strict';
import test from 'node:test';
import { isWeakened, type TestFinding } from '../src/components/regression/testChanges';

const finding = (signal: string, extra: Partial<TestFinding> = {}): TestFinding => ({ id: signal, signal, confidence: 'confirmed',
  file: 'tests/a.py', test_id: 'test_a', line: 1, before: '', after: '', reaches: [], behavior_changed: false, ...extra });

test('the same findings count as weakened here as in the API', () => {
  assert.equal(isWeakened(finding('test_skipped')), true);
  assert.equal(isWeakened(finding('mock_drift')), true);
  assert.equal(isWeakened(finding('mock_drift', { confidence: 'probable' })), false);
  assert.equal(isWeakened(finding('expectation_changed', { confidence: 'probable' })), false);
  assert.equal(isWeakened(finding('expectation_changed', { confidence: 'probable', behavior_changed: true })), true);
  assert.equal(isWeakened(finding('coverage_excluded')), false);
});
