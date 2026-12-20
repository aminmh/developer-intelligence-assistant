import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const ROUTE = 'POST /api/ide/projects/:projectId/test-tools/:tool';
const COMMIT = 'a'.repeat(40);
const call = (api: ReturnType<typeof ideApi>, tool: string, body: unknown = {}, projectId = 'shop') =>
  api.call(ROUTE, { params: { projectId, tool }, body, path: `/projects/${projectId}/test-tools/${tool}` });

test('readers call the read tools; project access is re-checked on every call', async () => {
  await withPython(() => ({ state: 'done', project_id: 'shop' }), async (calls) => {
    const api = ideApi(['shop']);
    for (const tool of ['test_targets', 'test_changes', 'test_verification']) {
      const res = await call(api, tool, { commit_sha: COMMIT, arguments: { base_revision_id: 'rev_a' } });
      assert.equal(res.statusCode, 200, tool);
    }
    assert.deepEqual(calls, ['test_targets', 'test_changes', 'test_verification']
      .map((tool) => `POST http://python-api/projects/shop/test-tools/${tool}`));
    assert.equal((await call(api, 'test_targets', {}, 'other')).statusCode, 403);
    assert.equal((await call(api, 'api_keys')).statusCode, 404);
    assert.equal(calls.length, 3);
  });
});

test('the token is authenticated before any tool runs', async () => {
  await withPython(() => ({}), async (calls) => {
    const res = await ideApi(['shop']).call(ROUTE, { params: { projectId: 'shop', tool: 'test_targets' },
      headers: { authorization: 'Bearer wrong' } });
    assert.equal(res.statusCode, 401);
    assert.equal(calls.length, 0);
  });
});

test('only a personal token of a project operator uploads a report', async () => {
  const report = { arguments: { check_id: 'rc_1', role: 'base', content: '<testsuite/>' } };
  await withPython(() => ({ state: 'stored' }), async (calls) => {
    assert.equal((await call(ideApi(['shop']), 'upload_test_report', report)).statusCode, 403);
    const teammate = ideApi(['shop'], { operate: ['shop'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' } } });
    assert.equal((await call(teammate, 'upload_test_report', report)).statusCode, 403);
    const ci = ideApi(['shop'], { operate: ['shop'], tokenUser: { sub: 'ci', ci: true, issued_by: { sub: 'alice' } } });
    assert.equal((await call(ci, 'upload_test_report', report)).statusCode, 403);
    assert.equal(calls.length, 0);
    const operator = ideApi(['shop'], { operate: ['shop'] });
    assert.equal((await call(operator, 'upload_test_report', report)).statusCode, 200);
    assert.deepEqual(calls, ['POST http://python-api/projects/shop/test-tools/upload_test_report']);
  });
});

test('CI tokens do not reach the test tools', async () => {
  await withPython(() => ({}), async (calls) => {
    const ci = ideApi(['shop'], { tokenUser: { sub: 'ci', ci: true, issued_by: { sub: 'alice' } } });
    assert.equal((await call(ci, 'test_targets')).statusCode, 403);
    assert.equal(calls.length, 0);
  });
});

test('commits, revisions, arguments and report size are checked before forwarding', async () => {
  await withPython(() => ({}), async (calls) => {
    const api = ideApi(['shop'], { operate: ['shop'] });
    assert.equal((await call(api, 'test_targets', { commit_sha: 'main' })).statusCode, 400);
    assert.equal((await call(api, 'test_targets', { revision_id: 'rev_x' })).statusCode, 400);
    assert.equal((await call(api, 'test_targets', { arguments: ['x'] })).statusCode, 400);
    const big = { arguments: { check_id: 'rc_1', role: 'base', content: 'x'.repeat(10 * 1024 * 1024 + 70 * 1024) } };
    assert.equal((await call(api, 'upload_test_report', big)).statusCode, 413);
    assert.equal(calls.length, 0);
  });
});

test('recorded fixtures need read access to the back end project too', async () => {
  const fixtures = { state: 'done', project_id: 'shop', provider_project_id: 'api', files: [{ path: 'mocks/handlers.ts', content: 'x' }] };
  await withPython(() => fixtures, async (calls) => {
    const both = ideApi(['shop', 'api']);
    const ok = await call(both, 'api_fixtures', { commit_sha: COMMIT });
    assert.equal(ok.statusCode, 200);
    assert.equal((ok.body as typeof fixtures).files[0].path, 'mocks/handlers.ts');
    const frontOnly = ideApi(['shop']);
    const refused = await call(frontOnly, 'api_fixtures', { commit_sha: COMMIT });
    assert.equal(refused.statusCode, 403);
    assert.equal(JSON.stringify(refused.body).includes('handlers'), false);
    assert.equal((await call(frontOnly, 'api_fixtures', { arguments: { provider_project_id: 'api' } })).statusCode, 403);
    assert.equal(calls.length, 2);
  });
});
