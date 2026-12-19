import assert from 'node:assert/strict';
import test from 'node:test';
import { confirmationCounts, confirmationLabel, confirmationTone, ownershipRecorded, reasonLabel, revisionLabel, revisionTone, routesReached } from '../src/code-quality/liveReport';

test('confirmation badges name the state and why a finding was not tested', () => {
  assert.equal(confirmationLabel({ state: 'confirmed' }), 'Confirmed live');
  assert.equal(confirmationLabel({ state: 'not_reproduced' }), 'Not reproduced live');
  assert.equal(confirmationLabel({ state: 'not_tested', reason: 'level_not_selected' }), 'Not tested live · needs a higher level');
  assert.equal(confirmationLabel({ state: 'not_tested', reason: 'something_new' }), 'Not tested live · something new');
  assert.equal(confirmationTone('confirmed'), 'bad');
  assert.equal(confirmationTone('not_reproduced'), 'ok');
  assert.equal(confirmationTone('not_tested'), undefined);
  assert.equal(reasonLabel(null), '');
});

test('confirmation counts and routes reached summarize the live part', () => {
  const live = { confirmations: { a: { state: 'confirmed' as const }, b: { state: 'not_tested' as const }, c: { state: 'not_tested' as const } } };
  assert.deepEqual(confirmationCounts(live), { confirmed: 1, not_reproduced: 0, not_tested: 2 });
  const routes = routesReached([
    { method: 'GET', path: '/menu?page=2', probe: 'a', status: 200 }, { method: 'GET', path: '/menu', probe: 'b', status: 304 },
    { method: 'GET', path: '/.env', probe: 'c', status: 404 }, { method: 'HEAD', path: '/menu', probe: 'd', status: null },
  ]);
  assert.deepEqual(routes.map((route) => [route.method, route.path, route.status, route.requests]),
    [['GET', '/menu', 304, 2], ['GET', '/.env', 404, 1], ['HEAD', '/menu', null, 1]]);
});

test('an ownership statement counts only for the origin it was made for', () => {
  const ownership = { recorded_by: 'u', recorded_at: '2026-12-19T10:00:00Z', origin: 'http://host.docker.internal:8080' };
  assert.equal(ownershipRecorded({ origin: 'http://host.docker.internal:8080', ownership }), true);
  assert.equal(ownershipRecorded({ origin: 'http://host.docker.internal:9090', ownership }), false);
  assert.equal(ownershipRecorded({ origin: 'http://host.docker.internal:8080', ownership: null }), false);
});

test('the running commit state and readiness reasons read as words', () => {
  assert.equal(revisionLabel('verified'), 'Runs the assessed commit');
  assert.equal(revisionLabel('mismatch'), 'Runs another commit');
  assert.equal(revisionLabel('not_declared'), 'Running commit not checked');
  assert.equal(revisionLabel(null), '');
  assert.deepEqual(['verified', 'mismatch', 'not_reported', null].map(revisionTone), ['ok', 'bad', 'warn', undefined]);
  assert.equal(confirmationLabel({ state: 'not_tested', reason: 'revision_mismatch' }), 'Not tested live · target runs another commit');
  assert.equal(reasonLabel('target_unhealthy'), 'target not ready');
});
