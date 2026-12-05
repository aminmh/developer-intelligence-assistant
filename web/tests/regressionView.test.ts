import assert from 'node:assert/strict';
import test from 'node:test';
import { attentionTarget, groupByFile, preselectBase, reviewSentence, rowsQuery } from '../src/components/regression/regressionView';

const revision = (revision_id: string, updated_at: string, extra: Record<string, unknown> = {}) =>
  ({ project_id: 'p', revision_id, commit_sha: `${revision_id}sha`, state: 'ready', updated_at, ...extra });

test('the preselected base is the newest ready revision older than the candidate', () => {
  const revisions = [
    revision('old', '2026-11-01T00:00:00Z'), revision('prev', '2026-12-01T00:00:00Z'),
    revision('cand', '2026-12-02T00:00:00Z'), revision('newer', '2026-12-03T00:00:00Z'),
    revision('busy', '2026-12-01T12:00:00Z', { state: 'indexing' }), revision('zip', '2026-12-01T13:00:00Z', { commit_sha: null }),
  ];
  assert.equal(preselectBase(revisions, 'cand'), 'prev');
  assert.equal(preselectBase(revisions, 'old'), 'newer');  // nothing older: the newest other one
  assert.equal(preselectBase([revision('cand', '2026-12-02T00:00:00Z')], 'cand'), '');
});

test('rows group by file in page order with each file’s worst verdict', () => {
  const groups = groupByFile([
    { path: 'src/A.php', verdict: 'unchanged' as const }, { path: 'src/B.php', verdict: null },
    { path: 'src/A.php', verdict: 'not_covered' as const },
  ]);
  assert.deepEqual(groups.map((g) => [g.path, g.rows.length, g.worst]), [['src/A.php', 2, 'not_covered'], ['src/B.php', 1, null]]);
});

test('attention items open their tab with a search that finds the row', () => {
  const item = { kind: 'rule_error', title: 'sqli', detail: '', section: 'rules', query: 'src/Pay.php', path: null, line: null };
  assert.deepEqual(attentionTarget(item), { tab: 'rules', query: 'src/Pay.php' });
  assert.deepEqual(attentionTarget({ ...item, section: 'other_requests', query: '/legacy' }), { tab: 'replay', query: '/legacy' });
  assert.equal(attentionTarget({ ...item, section: 'contract', query: 'POST /pay' }).query, '');
  assert.deepEqual(attentionTarget({ ...item, kind: 'boundary_violation', section: 'dependencies', query: 'src/Controller' }),
    { tab: 'packages', query: 'src/Controller' });
});

test('the review sentence states coverage and why it stopped', () => {
  assert.equal(reviewSentence({ reviewed: 15, eligible: 2452, skipped: 1537, reason: 'budget' }),
    'The model reviewed 15 of 2,452 modified production symbols; its budget ran out, so the rest are not verified.');
  assert.equal(reviewSentence({ reviewed: 3, eligible: 3, skipped: 0, reason: null }), 'The model reviewed 3 of 3 modified production symbols.');
  assert.equal(reviewSentence({ reviewed: 0, eligible: 0, skipped: 0, reason: null }), 'No modified production code needed a model review.');
});

test('rows queries leave out empty filters', () => {
  assert.equal(rowsQuery({ section: 'symbols', verdict: '', q: 'Pay', offset: 0, limit: 50, role: undefined }),
    'section=symbols&q=Pay&offset=0&limit=50');
});
