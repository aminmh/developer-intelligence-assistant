import assert from 'node:assert/strict';
import test from 'node:test';
import { ideApi, withPython } from './ideHarness';

const CHANGES = 'GET /api/ide/projects/:projectId/live-setup';
const STATUS = 'GET /api/ide/projects/:projectId/screens-setup';
const changes = {
  frontend: 'web', backend: { project_id: 'api', how_found: 'contracts', kind: 'laravel' },
  projects: [{ role: 'frontend', project_id: 'web', files: ['src/main.ts'], diff: 'diff --git a/src/main.ts b/src/main.ts\n' },
             { role: 'backend', project_id: 'api', files: ['.env.example'], diff: 'diff --git a/.env.example b/.env.example\n' }],
  commands: ['composer update aminmh/developer-assistant-otel-laravel'], env: { file: '.env', lines: ['INDEXER_OTEL_BROWSER=true'] },
  manual: [], notes: [],
};

test('an agent reads the setup changes, with the back end only when its user can open it', async () => {
  await withPython(() => changes, async (calls) => {
    const both = ideApi(['web', 'api']);
    const ok = await both.call(CHANGES, { params: { projectId: 'web' }, query: { backend: 'api' } });
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(ok.body.projects.map((p: any) => p.role), ['frontend', 'backend']);
    assert.deepEqual(calls, ['GET http://python-api/frontend/projects/web/live-setup?backend=api']);

    const front = ideApi(['web']);
    const hidden = await front.call(CHANGES, { params: { projectId: 'web' } });
    assert.deepEqual(hidden.body.projects.map((p: any) => p.role), ['frontend']);
    assert.equal(hidden.body.backend_hidden, true);
    assert.ok(!JSON.stringify(hidden.body).includes('.env.example'));
    assert.equal((await front.call(CHANGES, { params: { projectId: 'other' } })).statusCode, 403);
    assert.equal((await front.call(CHANGES, { params: { projectId: 'web' }, query: { backend: 'bad id' } })).statusCode, 400);
  });
  await withPython(() => [409, { detail: 'Name the back end that serves this front end: one of api, secret-api.',
    candidates: ['api', 'secret-api'] }], async () => {
    const res = await ideApi(['web', 'api']).call(CHANGES, { params: { projectId: 'web' } });
    assert.equal(res.statusCode, 409);
    assert.deepEqual(res.body.candidates, ['api']);
    assert.ok(!JSON.stringify(res.body).includes('secret-api'));                 // not in the message either
  });
});

test('an agent reads the setup status, and CI tokens read neither', async () => {
  const status = { available: true, views: 0, named: 0, with_fcp: 0, last_seen: null,
    untagged: [{ backend_project_id: 'api', views: 4 }, { backend_project_id: 'secret-api', views: 2 }] };
  await withPython(() => status, async (calls) => {
    const res = await ideApi(['web', 'api']).call(STATUS, { params: { projectId: 'web' } });
    assert.equal(res.statusCode, 200);
    assert.deepEqual(res.body.untagged.map((row: any) => row.backend_project_id), ['api']);
    assert.deepEqual(calls, ['GET http://python-api/telemetry/runtime/projects/web/screens-setup']);
    const ci = ideApi(['web'], { tokenUser: { sub: 'ci', ci: true, projects: ['web'] } });
    assert.equal((await ci.call(STATUS, { params: { projectId: 'web' } })).statusCode, 403);
    assert.equal((await ci.call(CHANGES, { params: { projectId: 'web' } })).statusCode, 403);
  });
});
