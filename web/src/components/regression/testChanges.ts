/**
 * Types, labels and pure helpers of the weakened-test findings
 * (@.archcore/agent-test-checks/agent-written-test-checks.spec.md, clauses 5-19). No Vue here, so a node test covers it.
 */
export type TestFinding = { id: string; signal: string; confidence: 'confirmed' | 'probable'; file: string; test_id: string; line: number;
  before: string; after: string; reaches: string[]; behavior_changed: boolean; behavior_routes?: string[]; runner?: string;
  other_side?: { project_id?: string; revision_id?: string; operation?: string; components?: string[]; pages?: string[] } | null };
export type TestGap = { language: string; file: string; reason: string };
export type TestChangesSection = { state: string; reason?: string; findings: TestFinding[]; gaps: TestGap[]; counts: Record<string, number>;
  tests?: { base: number; candidate: number } };

export const SIGNAL_LABEL: Record<string, string> = {
  test_removed: 'Test removed', test_skipped: 'Test skipped', test_focused: 'Test focused (others stop running)',
  assertions_dropped: 'Assertions dropped', assertion_loosened: 'Assertion loosened', threshold_lowered: 'Threshold lowered',
  expectation_changed: 'Expected value rewritten', mock_added: 'Mock of changed code', snapshot_rewritten: 'Snapshot rewritten',
  coverage_excluded: 'Excluded from coverage', mock_drift: 'Mock differs from the back end',
};

// Mirrors regression/findings.py test_integrity_effect: which findings a person must look at.
const CERTAIN = new Set(['test_removed', 'test_skipped', 'test_focused', 'assertions_dropped', 'assertion_loosened', 'threshold_lowered']);
export const isWeakened = (row: Pick<TestFinding, 'signal' | 'confidence' | 'behavior_changed'>): boolean => CERTAIN.has(row.signal)
  || (row.signal === 'mock_drift' && row.confidence === 'confirmed')
  || (row.signal === 'expectation_changed' && (row.behavior_changed || row.confidence === 'confirmed'));
