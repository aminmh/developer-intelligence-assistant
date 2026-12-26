import assert from 'node:assert/strict';
import test from 'node:test';
import { cells, suggested, type Figures } from '../src/components/planning/measuresView';

const FIGURES: Figures = { finished: 4, points: 8, commits: 1, agent_commits: null, succeeded: 4, failed: 2, failed_by: { rejected: 1, 'sent back': 1 }, failed_finished_later: 1, rework_share: 20, rewritten: 1,
  added: 5, comments: 2, threads: 1, merges: 1, lines: 30, comments_given: 0, merges_commented: 0, bugs: 1 };

test('each figure stands beside the work it belongs to, and there is no total', () => {
  const rows = Object.fromEntries(cells(FIGURES).map((cell) => [cell.label, `${cell.main} | ${cell.more}`]));
  assert.deepEqual(rows, { 'Work on the plan': '4 finished | 8 points · 1 commit naming a task', 'Task results': '4 succeeded, 2 failed | 1 rejected, 1 sent back; 1 finished later',
    Rework: '20% | 1 of 5 lines changed again within 30 days', 'Review comments': '2 received | 1 thread on 1 merge request, 30 lines · 0 given', Bugs: '1 confirmed | beside 4 finished tasks' });
  const unread = Object.fromEntries(cells({ ...FIGURES, rework_share: null, merges: 0 }).map((cell) => [cell.label, cell.main]));
  assert.deepEqual([unread.Rework, unread['Review comments']], ['No lines read', 'No merges read'], 'nothing read is not a zero');
});

test('the first setup ticks likely statuses, and a saved one stays as it is', () => {
  const statuses = [{ id: '1', name: 'To Do', category: 'new' }, { id: '4', name: 'Code Review', category: 'indeterminate' }, { id: '5', name: 'QA', category: 'indeterminate' }, { id: '6', name: 'Done', category: 'done' },
    { id: '7', name: 'Rejected', category: 'done' }];
  const settings = { enabled: false, review: [], rejected: [], bug_types: [], updated_at: null };
  assert.deepEqual(suggested({ statuses, types: ['Bug', 'Story'], settings }), { ...settings, review: ['4', '5'], rejected: ['7'], bug_types: ['Bug'] });
  assert.deepEqual(suggested({ statuses, types: ['Bug'], settings: { ...settings, updated_at: '2026-12-26' } }).review, []);
});
