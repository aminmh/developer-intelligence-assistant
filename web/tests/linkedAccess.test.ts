/** What someone with access to only one of two linked projects may ask and sees. Spec: .archcore/linked-repositories/linked-repositories.spec.md */
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import express from 'express';
import { renderView } from './viewHarness';

test('the sign-in guard lets a viewer ask for callers of their own project, and change nothing', async () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'dia-linked-access-'));
  const secret = 'session-secret-for-this-test-only-0123456789';
  Object.assign(process.env, { AUTH_STORE_PATH: path.join(folder, 'auth.json'), SESSION_SECRET: secret,
    OIDC_ISSUER: 'https://login.example.com/realms/dia', OIDC_INTERNAL_ISSUER: '', OIDC_CLIENT_ID: 'dia', OIDC_CLIENT_SECRET: 'c'.repeat(32),
    OIDC_REDIRECT_URI: 'https://dia.example.com/api/auth/callback', OIDC_BOOTSTRAP_ADMIN_SUB: 'owner' });
  fs.writeFileSync(process.env.AUTH_STORE_PATH!, JSON.stringify({ flows: {}, global_admins: [],
    sessions: { [crypto.createHmac('sha256', secret).update('sid').digest('hex')]: { user: { sub: 'reader' }, expires: Date.now() + 60_000 } },
    memberships: [{ project_id: 'api', subject: 'reader', role: 'viewer' }] }));
  const { installOidcAuth } = await import(`../src/server/oidcAuth?linked-access=${Date.now()}`);
  const app = express();
  installOidcAuth(app);
  app.all('/api/*', (_req, res) => { res.json({ reached: true }); });
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const status = async (method: string, route: string) => (await fetch(`http://127.0.0.1:${(server.address() as any).port}/api${route}`,
    { method, headers: { Cookie: 'devassistant_session=sid' } })).status;
  try {
    assert.equal(await status('POST', '/projects/api/route-callers'), 200);
    for (const [method, route] of [['POST', '/projects/web/route-callers'], ['POST', '/projects/api/route-callers/more'], ['PUT', '/projects/api/route-callers'],
      ['PUT', '/projects/api/live-version'], ['PUT', '/projects/api/stack'], ['POST', '/projects/api/contracts/links']]) {
      assert.equal(await status(method, route), 403, `${method} ${route}`);
    }
  } finally {
    server.close();
    fs.rmSync(folder, { recursive: true, force: true });
  }
});

test('a linked project the user cannot open is counted, not said to be missing', async () => {
  const stubs = { '/useToasts': { toastMessage: () => ({ value: '' }) } };
  const draw = (hidden: number) => renderView('components/contracts/LinkedProjects.vue', { props: { projectId: 'api' }, stubs, state: { loading: false, hidden } });
  const one = await draw(1);
  assert.match(one, /1 linked project is not shown because you cannot open it/);
  assert.doesNotMatch(one, /Nothing linked yet/);
  assert.match(await draw(0), /Nothing linked yet/);
});
