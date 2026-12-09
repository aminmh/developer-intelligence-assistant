import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const ROUTE = 'GET /api/ide/projects/:projectId/existing';

test('existing implementations are ranked for a readable project and a bounded description', async () => {
  await withPython(() => ({ matches: [{ kind: 'component', name: 'OrderDetail' }] }), async (calls) => {
    const { call } = ideApi(['web']);
    assert.equal((await call(ROUTE, { params: { projectId: 'admin' }, query: { query: 'orders' } })).statusCode, 403);
    for (const query of [{}, { query: '' }, { query: 'x'.repeat(501) }]) {
      assert.equal((await call(ROUTE, { params: { projectId: 'web' }, query })).statusCode, 400);
    }
    assert.equal(calls.length, 0);
    const ok = await call(ROUTE, { params: { projectId: 'web' }, query: { query: 'order detail page' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, ['GET http://python-api/frontend/projects/web/existing?query=order+detail+page']);
  });
});
