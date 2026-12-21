import assert from 'node:assert/strict';
import test from 'node:test';
import { baselineSentence, canEdit, entryByline, verificationBadge, coverageSentence, groupItems, noteIsEmpty, sourceLabel, transferSummary,
  type Note } from '../src/components/handoff/handoffView';

test('coverage is never silent about what the brief could not see', () => {
  assert.equal(coverageSentence('Impact', { status: 'complete', reasons: [] }), 'Impact: complete.');
  assert.match(coverageSentence('Impact', { status: 'partial', reasons: ['baseline_moved'] }),
    /^Impact: partial because the revision you last saw was removed, so impact starts from the next newer kept revision\.$/);
  assert.equal(coverageSentence('Commits', { status: 'unavailable', reasons: ['no_history'] }),
    'Commits: unavailable because the newest revision was uploaded without git history.');
  assert.equal(coverageSentence('Impact', undefined), 'Impact: not reported.');
});

test('the baseline sentence says where the brief starts from', () => {
  assert.equal(baselineSentence({ kind: 'revision', source: 'assignment_end', at: '2026-11-05T10:00:00Z' }),
    'Changes since you left the project (2026-11-05).');
  assert.match(baselineSentence({ kind: 'revision', source: 'note', at: null }), /handoff note addressed to you/);
  assert.match(baselineSentence({ kind: 'none', source: null, at: null }), /last 90 days/);
});

test('a draft is edited by its author, or by an admin once the author has left', () => {
  const note = { note_id: 'n', author_sub: 'bob', status: 'draft' } as Note;
  assert.equal(canEdit(note, 'bob', false, true), true);
  assert.equal(canEdit(note, 'alice', true, true), false);
  assert.equal(canEdit(note, 'alice', true, false), true);
  assert.equal(canEdit({ ...note, status: 'published' }, 'bob', false, true), false);
  assert.equal(noteIsEmpty({ in_progress: '  ' }), true);
  assert.equal(noteIsEmpty({ next_steps: 'ship it' }), false);
});

test('transfer items group by kind and outcomes are all reported', () => {
  const groups = groupItems([
    { kind: 'plan_task', id: 't', title: 'T', owner_sub: 'bob' }, { kind: 'check_in', id: 'c', title: 'C', owner_sub: 'bob' }]);
  assert.deepEqual(groups.map((group) => group.label), ['Check-in', 'Plan task']);
  assert.equal(transferSummary({ moved: 2, skipped: 1, failed: 0 }), '2 moved, 1 skipped because they no longer belong to the member.');
  assert.equal(transferSummary({ moved: 0, skipped: 0, failed: 3 }), '0 moved, 3 failed.');
  assert.equal(sourceLabel({ kind: 'commit', id: 'a'.repeat(40) }), 'Commit aaaaaaaaaaaa…');
});

test('a work-log entry shows who and how, and each verification with its current verdict', () => {
  assert.deepEqual(verificationBadge({ verdict: 'attention', tests: 'not_run' }), { label: 'attention · tests not run', tone: 'warn' });
  assert.deepEqual(verificationBadge({ verdict: 'pass', tests: 'passed' }), { label: 'pass · tests passed', tone: 'good' });
  assert.equal(verificationBadge({ verdict: 'unknown', tests: 'not_run' }).tone, undefined);
  const entry = { entry_id: 'wl', author_sub: 'alice', client_name: 'claude-code', branch: 'fix/cart', goal: 'g', done: 'd',
    decisions: [], dropped: [], open: [], commits: [], created_at: '2026-12-20T10:00:00Z', edited_at: 'x', deleted: false };
  assert.equal(entryByline(entry), 'alice · 2026-12-20 · via claude-code · fix/cart · edited');
});
