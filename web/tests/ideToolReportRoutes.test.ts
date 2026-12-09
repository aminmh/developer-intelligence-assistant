import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const ROUTE = 'POST /api/ide/projects/:projectId/tool-reports';
const COMMIT = 'a'.repeat(40);
const CI_USER = { sub: 'ide-ci:' + 'd'.repeat(24), ci: true, projects: ['shop'], issued_by: { sub: 'alice' } };
const post = (body: unknown) => ({ method: 'POST', path: '/projects/shop/tool-reports', params: { projectId: 'shop' }, body });

test('a project CI token uploads a tool report for a commit', async () => {
  await withPython(() => ({ stored: true }), async (calls) => {
    const { call } = ideApi(['shop'], { tokenUser: CI_USER });
    for (const body of [{ commit: 'abc', kind: 'eslint', report: [] }, { commit: COMMIT, kind: 'jest', report: [] },
      { commit: COMMIT, kind: 'eslint' }]) {
      assert.equal((await call(ROUTE, post(body))).statusCode, 400);
    }
    assert.equal(calls.length, 0);
    const ok = await call(ROUTE, post({ commit: COMMIT, kind: 'eslint', report: [{ filePath: 'a.ts', messages: [] }] }));
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(calls, ['POST http://python-api/code-quality/projects/shop/tool-reports']);
  });
});

test('an operator may upload; a teammate token may not; reports are capped at 20 MB', async () => {
  await withPython(() => ({ stored: true }), async (calls) => {
    const operator = ideApi(['shop'], { operate: ['shop'] });
    assert.equal((await operator.call(ROUTE, post({ commit: COMMIT, kind: 'tsc', report: 'a.ts(1,1): error TS1: x' }))).statusCode, 200);
    const reader = ideApi(['shop']);
    assert.equal((await reader.call(ROUTE, post({ commit: COMMIT, kind: 'tsc', report: 'x' }))).statusCode, 403);
    const teammate = ideApi(['shop'], { operate: ['shop'], tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['shop'] } });
    assert.equal((await teammate.call(ROUTE, post({ commit: COMMIT, kind: 'tsc', report: 'x' }))).statusCode, 403);
    const huge = await operator.call(ROUTE, post({ commit: COMMIT, kind: 'tsc', report: 'x'.repeat(20 * 1024 * 1024 + 1) }));
    assert.equal(huge.statusCode, 413);
    assert.equal(calls.length, 1);
  });
});
