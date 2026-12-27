import assert from 'node:assert/strict';
import test from 'node:test';
import { isWeakened, testChangesSentence, type TestFinding } from '../src/components/regression/testChanges';

const finding = (signal: string, extra: Partial<TestFinding> = {}): TestFinding => ({ id: signal, signal, confidence: 'confirmed',
  file: 'tests/a.py', test_id: 'test_a', line: 1, before: '', after: '', reaches: [], behavior_changed: false, ...extra });
const section = (findings: TestFinding[], extra = {}) => ({ state: 'done', findings, gaps: [], counts: {}, ...extra });

test('the same findings count as weakened here as in the API', () => {
  assert.equal(isWeakened(finding('test_skipped')), true);
  assert.equal(isWeakened(finding('mock_drift')), true);
  assert.equal(isWeakened(finding('mock_drift', { confidence: 'probable' })), false);
  assert.equal(isWeakened(finding('expectation_changed', { confidence: 'probable' })), false);
  assert.equal(isWeakened(finding('expectation_changed', { confidence: 'probable', behavior_changed: true })), true);
  assert.equal(isWeakened(finding('coverage_excluded')), false);
});

test('the summary line never reads as clean when the tests were not compared', () => {
  assert.equal(testChangesSentence(section([])), 'no weakened tests found');
  assert.equal(testChangesSentence(section([finding('test_skipped'), finding('coverage_excluded')])), '1 weakened, 1 to review');
  assert.equal(testChangesSentence(section([], { gaps: [{ language: 'go', file: '', reason: 'no parser' }] })), 'no weakened tests found; 1 not compared');
  assert.equal(testChangesSentence(section([], { state: 'unavailable', reason: 'The check predates it.' })), 'The check predates it.');
  assert.equal(testChangesSentence(section([], { state: 'unavailable' })), 'The tests of the two versions were not compared.');
});
