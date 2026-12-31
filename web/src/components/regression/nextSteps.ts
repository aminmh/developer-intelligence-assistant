/**
 * Types, labels and pure helpers of a check's result and next steps
 * (@.archcore/test-bootstrapper/test-readiness.spec.md). No Vue here, so a node test covers it.
 */
import type { Tab } from './regressionView';

export type CheckResult = 'behavior_changed' | 'no_difference_found' | 'not_verified';
export type NextStep = { kind: string; who: 'agent' | 'developer'; title: string; state: 'todo' | 'done' | 'optional'; detail: string };
export type ComparedTest = { owner: string; name: string; outcome: string };
export type Comparison = { counts: Record<string, number>; tests: ComparedTest[]; more: number };

export const RESULT: Record<CheckResult, { label: string; text: string }> = {
  behavior_changed: { label: 'Behavior changed', text: 'Something differs between the two versions. If you did not intend it, it is a regression.' },
  no_difference_found: { label: 'No difference found', text: 'The tests found no difference on the changed lines. This does not prove that there is no regression.' },
  not_verified: { label: 'Not verified', text: 'The evidence is not complete, so nobody can say yet whether behavior changed.' },
};
export const STATE: Record<NextStep['state'], string> = { todo: 'To do', done: 'Done', optional: 'Optional' };
export const OUTCOME: Record<string, string> = {
  pass_fail: 'passed before, fails now', fail_pass: 'failed before, passes now', flaky: 'mixed results on one version',
  base_only: 'ran on the old version only', candidate_only: 'ran on the changed version only', fail_fail: 'fails on both versions',
  pass_pass: 'passes on both versions',
};

/** The report tab where a step is done or its evidence shows. */
export const stepTab = (kind: string): Tab => (kind === 'weakened_tests' ? 'tests' : kind === 'new_code' ? 'symbols' : 'replay');
/** Outcomes worth reading: every test that did not simply pass on both versions. */
export const notable = (comparison: Comparison): ComparedTest[] => comparison.tests.filter((row) => row.outcome !== 'pass_pass');
