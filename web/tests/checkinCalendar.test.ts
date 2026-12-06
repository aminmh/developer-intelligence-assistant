import assert from 'node:assert/strict';
import test from 'node:test';
import { agenda, dayKey, groupWeek, isOverdue, weekDays, type CheckInItem } from '../src/components/checkins/calendar';

// Plan T8: .archcore/check-in-calendar/check-in-calendar-mvp.plan.md
const NOW = new Date('2026-12-09T10:00:00Z'); // a Wednesday
const item = (id: string, due_at: string | null, extra: Partial<CheckInItem> = {}): CheckInItem =>
  ({ id, title: id, status: 'open', severity: 'medium', due_at, ...extra });

test('puts overdue check-ins first', () => {
  const ordered = agenda([
    item('later', '2026-12-12T23:59:59+00:00'),
    item('today-high', '2026-12-09T23:59:59+00:00', { severity: 'high' }),
    item('today-critical', '2026-12-09T23:59:59+00:00', { severity: 'critical' }),
    item('late-new', '2026-12-08T23:59:59+00:00'),
    item('late-old', '2026-12-01T23:59:59+00:00'),
    item('undated', null),
  ], NOW);
  assert.deepEqual(ordered.map((c) => c.id), ['late-old', 'late-new', 'today-critical', 'today-high', 'later', 'undated']);
});

test('only open and in-progress check-ins can be overdue', () => {
  const past = '2026-12-01T23:59:59+00:00';
  assert.equal(isOverdue(item('a', past), NOW), true);
  assert.equal(isOverdue(item('b', past, { status: 'in_progress' }), NOW), true);
  for (const status of ['awaiting_verification', 'resolved', 'snoozed', 'dismissed']) {
    assert.equal(isOverdue(item(status, past, { status }), NOW), false, status);
  }
  assert.equal(isOverdue(item('c', '2026-12-09T23:59:59+00:00'), NOW), false);
  assert.equal(isOverdue(item('d', null), NOW), false);
});

test('weeks start on Monday and use UTC days', () => {
  assert.deepEqual(weekDays(NOW), ['2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11', '2026-12-12', '2026-12-13']);
  assert.deepEqual(weekDays(new Date('2026-12-13T23:30:00Z'))[0], '2026-12-07'); // Sunday stays in the same week
  assert.equal(dayKey('2026-12-09T23:59:59+00:00'), '2026-12-09');
  assert.equal(dayKey('2026-12-10T01:00:00+03:00'), '2026-12-09');
});

test('groups a week by due day and keeps overdue and undated items apart', () => {
  const week = groupWeek([
    item('wed', '2026-12-09T23:59:59+00:00'),
    item('sun', '2026-12-13T23:59:59+00:00'),
    item('next-week', '2026-12-15T23:59:59+00:00'),
    item('late', '2026-12-02T23:59:59+00:00'),
    item('late-but-done', '2026-12-02T23:59:59+00:00', { status: 'resolved' }),
    item('undated', null),
  ], NOW);
  assert.deepEqual(week.days.map((d) => [d.key, d.items.map((c) => c.id)]), [
    ['2026-12-07', []], ['2026-12-08', []], ['2026-12-09', ['wed']], ['2026-12-10', []],
    ['2026-12-11', []], ['2026-12-12', []], ['2026-12-13', ['sun']],
  ]);
  assert.deepEqual(week.overdue.map((c) => c.id), ['late']);
  assert.deepEqual(week.undated.map((c) => c.id), ['undated']);
  assert.equal(week.days[2].today, true);
});
