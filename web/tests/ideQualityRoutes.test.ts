import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const LIST = 'GET /api/ide/projects/:projectId/quality-reports';
const ONE = 'GET /api/ide/projects/:projectId/quality-reports/:reportId';

test('quality reports are read through a project the token can read', async () => {
  const reports = { reports: [{ report_id: 'r2', created_at: '2026-12-08' }, { report_id: 'r1', created_at: '2026-12-01' }] };
  await withPython((url) => (url.endsWith('/reports') ? reports : { report_id: url.split('/').pop(), overall_score: 81 }),
    async (calls) => {
      const { call } = ideApi(['web']);
      assert.equal((await call(LIST, { params: { projectId: 'admin' } })).statusCode, 403);
      assert.equal((await call(ONE, { params: { projectId: 'web', reportId: '../x' } })).statusCode, 400);
      assert.equal(calls.length, 0);
      const listed = await call(LIST, { params: { projectId: 'web' } });
      assert.deepEqual(listed.body.reports.map((row: any) => row.report_id), ['r2', 'r1']);
      const latest = await call(ONE, { params: { projectId: 'web', reportId: 'latest' } });
      assert.equal(latest.statusCode, 200);
      assert.equal(latest.body.report_id, 'r2');                     // the newest one, fetched by id
      assert.deepEqual(calls.slice(1), ['GET http://python-api/code-quality/projects/web/reports',
        'GET http://python-api/code-quality/projects/web/reports/r2']);
      assert.equal((await call(ONE, { params: { projectId: 'web', reportId: 'r1' } })).body.report_id, 'r1');
    });
});

test('a project without a quality report answers 404', async () => {
  await withPython(() => ({ reports: [] }), async () => {
    const { call } = ideApi(['web']);
    const latest = await call(ONE, { params: { projectId: 'web', reportId: 'latest' } });
    assert.equal(latest.statusCode, 404);
    assert.match(latest.body.detail, /no code quality assessment/i);
  });
});
