import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const LIST = 'GET /api/ide/next-tasks';
const task = (project_id: string) => ({ project_id, next_id: `nxt_${project_id}`, issue_key: 'SHOP-1', title: 'Cart', reason: '', merge: null, created_at: '' });

test('next tasks are listed for the owner of a personal token, in the projects they can open', async () => {
  await withPython(() => ({ tasks: [task('web'), task('left')] }), async (calls) => {
    const listed = await ideApi(['web']).call(LIST);
    assert.deepEqual(listed.body.tasks.map((row: any) => row.project_id), ['web']);
    assert.deepEqual(calls, ['GET http://python-api/planning/next-tasks/mine']);
    const teammate = await ideApi(['web'], { tokenUser: { sub: 'bob', issued_by: { sub: 'alice' }, projects: ['web'] } }).call(LIST);
    const ci = await ideApi(['web'], { tokenUser: { sub: 'ci', ci: true, issued_by: { sub: 'alice' } } }).call(LIST);
    assert.deepEqual([teammate.statusCode, ci.statusCode, calls.length], [403, 403, 1]);
  });
  await withPython(() => [500, {}], async () => { assert.equal((await ideApi(['web']).call(LIST)).statusCode, 502); });
});
