import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import express from 'express';
import { browserFrames } from '../src/bugReporting';
import { safeKind } from '../src/bugReportFields';
import { registerBugReporting, serverFrames } from '../src/server/bugReportingRoutes';

test('browser report keeps only product assets on this origin and omits private URL data', () => {
  const error = new TypeError('private message');
  error.stack = 'TypeError: private message\n' + [
    'at app (https://app.example/assets/index-abcdef12.js?token=private:2:30)',
    'at third (https://third.example/assets/index-abcdef12.js:2:30)',
    'at input (https://app.example/user/private.js:1:2)',
  ].join('\n');
  assert.deepEqual(browserFrames(error, 'https://app.example'), [{path:'assets/index-abcdef12.js',line:2,column:30}]);
  error.name = 'customer-secret';
  assert.equal(safeKind(error), 'UnexpectedError');
});

test('server frames reference repository code without runtime paths or exception text', () => {
  const error = new TypeError('secret');
  error.stack = `TypeError: secret\n    at serve (${path.resolve('server.ts')}:12:9)\n    at private (/private/secret/server.ts:15:1)`;
  assert.deepEqual(serverFrames(error), [{path:'web/server.ts',line:12,column:9}]);
});

test('only a same-origin global administrator can change the installation preference', async (context) => {
  const writes: unknown[] = [];
  const backend = express();
  backend.use(express.json());
  backend.get('/bug-reporting', (_req, res) => res.status(503).end());
  backend.put('/bug-reporting', (req, res) => {
    assert.equal(req.get('X-Internal-Secret'), 'test-service-key');
    writes.push(req.body);
    res.json({ active:true, generation:4, pending:0, lastIssue:null, problem:null });
  });
  async function listen(app: express.Express) {
    const server = app.listen(0, '127.0.0.1');
    await new Promise<void>((resolve, reject) => server.once('listening', resolve).once('error', reject));
    context.after(() => new Promise<void>(resolve => server.close(() => resolve())));
    const address = server.address();
    assert.ok(address && typeof address !== 'string');
    return `http://127.0.0.1:${address.port}`;
  }
  const app = express();
  app.use(express.json());
  registerBugReporting(app, await listen(backend), 'test-service-key', res => res.req.get('X-Test-Role') === 'global-admin');
  const endpoint = `${await listen(app)}/api/bug-reporting`;
  const origin = process.env.WEB_ORIGIN || 'http://localhost:3000';
  const setActive = (role:string, from:string) => fetch(endpoint, { method:'PUT', headers:{'X-Test-Role':role,Origin:from,'Content-Type':'application/json'}, body:'{"active":true}' });
  assert.equal((await setActive('project-admin', origin)).status, 403);
  assert.equal((await setActive('global-admin', 'https://unrelated.invalid')).status, 403);
  assert.equal((await setActive('global-admin', origin)).status, 200);
  assert.deepEqual(writes, [{active:true}]);
});
