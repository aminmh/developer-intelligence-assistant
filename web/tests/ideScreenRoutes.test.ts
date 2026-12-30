import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const SCREENS = 'GET /api/ide/projects/:projectId/screens';
const figures = { route: '/orders/:id', views: 3, last_view: '2026-12-30 10:00:00.000', poor_share: 0.333, lcp_p75_ms: 4800, inp_p75_ms: null, cls_p75: 0.01 };

test('a token reads the figures per screen, without single views or the back end that served them', async () => {
  const live = { available: true, reason: null, window_hours: 24, truncated: true, revisions: [{ revision_id: 'rev_1' }],
    views: [{ trace_id: 'a'.repeat(32), backend_project_id: 'secret-api' }], screens: [{ ...figures, errors: 2, requests_per_view: 4 }] };
  await withPython(() => live, async (calls) => {
    const res = await ideApi(['web']).call(SCREENS, { params: { projectId: 'web' } });
    assert.deepEqual([res.statusCode, res.body], [200, { available: true, reason: null, window_hours: 24, truncated: true, screens: [figures] }]);
    assert.deepEqual(calls, ['GET http://python-api/telemetry/runtime/projects/web/screens']);
    const teammate = await ideApi(['web'], { tokenUser: { sub: 'ide-teammate:1', issued_by: { sub: 'alice' } } }).call(SCREENS, { params: { projectId: 'web' } });
    assert.equal(teammate.statusCode, 200);
  });
});

test('screen figures need access to the project, and a CI token cannot read them', async () => {
  await withPython(() => ({}), async (calls) => {
    const status = async (projectId: string, options = {}) => (await ideApi(['web'], options).call(SCREENS, { params: { projectId } })).statusCode;
    assert.deepEqual([await status('other'), await status('../x'), await status('web', { tokenUser: { sub: 'ci', ci: true, issued_by: { sub: 'alice' } } })], [403, 400, 403]);
    assert.equal(calls.length, 0);
  });
});

test('an unavailable Runtime keeps its reason, and a failed read its status', async () => {
  await withPython(() => ({ available: false, reason: 'Runtime telemetry is not configured.', views: [], screens: [] }), async () => {
    assert.deepEqual((await ideApi(['web']).call(SCREENS, { params: { projectId: 'web' } })).body,
      { available: false, reason: 'Runtime telemetry is not configured.', window_hours: null, truncated: false, screens: [] });
  });
  await withPython(() => [422, { detail: 'Invalid project identity' }], async () => {
    assert.equal((await ideApi(['web']).call(SCREENS, { params: { projectId: 'web' } })).statusCode, 422);
  });
});
