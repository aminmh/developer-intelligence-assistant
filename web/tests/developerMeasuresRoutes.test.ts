import assert from 'node:assert/strict';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import express from 'express';
import { registerDeveloperMeasuresRoutes } from '../src/server/developerMeasuresRoutes';

const ROUTES: [string, string][] = [['GET', ''], ['GET', '/people/ppl_1'], ['GET', '/views'], ['PUT', '/settings'], ['DELETE', '/facts'], ['POST', '/rounds'], ['PUT', '/bugs/SHOP-9'], ['PUT', '/authors'],
  ['POST', '/exclusions'], ['DELETE', '/exclusions/exc_1']];

async function as(role: 'viewer' | 'operator' | 'admin' | null, run: (ask: (method: string, path: string, project?: string) => Promise<Response>, received: http.IncomingMessage[]) => Promise<void>) {
  const received: http.IncomingMessage[] = [];
  const python = http.createServer((req, res) => { received.push(req); res.writeHead(200, { 'Content-Type': 'application/json' }).end('{"people":[{"display":"Ann"}]}'); }).listen(0, '127.0.0.1');
  await new Promise((resolve) => python.once('listening', resolve));
  const app = express();
  app.use(express.json());
  registerDeveloperMeasuresRoutes(app, { apiUrl: `http://127.0.0.1:${(python.address() as AddressInfo).port}`, internalSecret: 'secret', getUser: () => ({ sub: 'u1' }),
    projectRole: (_user, project) => (project === 'shop' ? role : null) });
  const web = app.listen(0, '127.0.0.1');
  await new Promise((resolve) => web.once('listening', resolve));
  const ask = (method: string, path: string, project = 'shop') => fetch(`http://127.0.0.1:${(web.address() as AddressInfo).port}/api/developer-measures/projects/${project}${path}`, { method,
    ...(method === 'PUT' || method === 'POST' ? { headers: { 'Content-Type': 'application/json' }, body: '{}' } : {}) });
  try { await run(ask, received); } finally { web.close(); python.close(); }
}

test('only admins of the project reach a figure, and nobody else learns whether there is one', async () => {
  for (const role of ['viewer', 'operator', null] as const) {
    await as(role, async (ask, received) => {
      for (const project of ['shop', 'elsewhere']) for (const [method, path] of ROUTES) {
        const answer = await ask(method, path, project);
        assert.deepEqual([answer.status, await answer.text()], [404, '{"detail":"Not found."}'], `${role} ${method} ${path} ${project}`);
      }
      assert.equal(received.length, 0);
    });
  }
  await as('admin', async (ask, received) => {
    for (const [method, path] of ROUTES) assert.equal((await ask(method, path)).status, 200, `${method} ${path}`);
    assert.equal(received.length, ROUTES.length);
    assert.deepEqual([...new Set(received.map((req) => `${req.headers['x-project-role']} ${req.headers['x-user-id']} ${req.headers['x-internal-secret']}`))], ['admin u1 secret']);
    assert.equal((await ask('GET', '', 'elsewhere')).status, 404, 'an admin of another project');
    assert.equal((await ask('GET', '/people/..%2Fviews')).status, 404);
    assert.equal((await ask('GET', '?days=30&x=1')).headers.get('cache-control'), 'no-store');
    assert.equal(received.at(-1)!.url, '/developer-measures/projects/shop?days=30');
  });
});

test('every member may read the notice', async () => {
  await as('viewer', async (ask, received) => {
    assert.equal((await ask('GET', '/notice')).status, 200);
    assert.equal(received[0].headers['x-project-role'], 'viewer');
    assert.equal((await ask('GET', '/notice', 'elsewhere')).status, 404);
  });
});
