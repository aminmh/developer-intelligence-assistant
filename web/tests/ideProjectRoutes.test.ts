import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const LIST = 'GET /api/ide/projects';

test('a token lists the indexed projects its owner can open, and no others', async () => {
  const indexed = { projects: [{ project_id: 'web', revisions: [{}] }, { project_id: 'secret', revisions: [{}] }, { project_id: 'api', revisions: [{}] }] };
  await withPython(() => indexed, async (calls) => {
    assert.deepEqual((await ideApi(['web', 'api']).call(LIST)).body, { projects: ['api', 'web'] });
    assert.deepEqual(calls, ['GET http://python-api/telemetry/chat/revisions']);
    const ci = await ideApi(['web'], { tokenUser: { sub: 'ci', ci: true, issued_by: { sub: 'alice' } } }).call(LIST);
    const nobody = await ideApi(['web']).call(LIST, { headers: { authorization: 'Bearer bad' } });
    assert.deepEqual([ci.statusCode, nobody.statusCode, calls.length], [403, 401, 1]);
  });
  await withPython(() => [500, {}], async () => { assert.equal((await ideApi(['web']).call(LIST)).statusCode, 502); });
});
