import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const ROUTE = 'GET /api/ide/projects/:projectId/components/impact';

test('component impact is read for a readable project and a named component', async () => {
  await withPython(() => ({ source: 'graph', screens: ['/'] }), async (calls) => {
    const { call } = ideApi(['web']);
    assert.equal((await call(ROUTE, { params: { projectId: 'admin' }, query: { component: 'OrderRow' } })).statusCode, 403);
    assert.equal((await call(ROUTE, { params: { projectId: 'web' }, query: { component: ' ' } })).statusCode, 400);
    assert.equal(calls.length, 0);
    const ok = await call(ROUTE, { params: { projectId: 'web' }, query: { component: 'src/OrderRow.vue' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, ['GET http://python-api/contracts/projects/web/component-impact?component=src%2FOrderRow.vue']);
  });
});
