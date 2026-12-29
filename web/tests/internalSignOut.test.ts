import assert from 'node:assert/strict';
import { once } from 'node:events';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import express from 'express';

process.env.NODE_ENV = 'test';
process.env.SESSION_SECRET = 's'.repeat(32);
process.env.RAG_CALLBACK_SECRET = 'r'.repeat(32);
process.env.AUTH_STORE_PATH = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'signout-')), 'auth.json');

test('ending an account\'s sessions needs the internal secret and leaves other accounts signed in', async () => {
  const { installOidcAuth, authStartSession } = await import('../src/server/oidcAuth');
  const res = { append: () => undefined } as any;
  authStartSession(res, { sub: 'u1' });
  authStartSession(res, { sub: 'u1' });
  authStartSession(res, { sub: 'u2' });
  const app = express();
  installOidcAuth(app);
  const server = app.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const base = `http://127.0.0.1:${(server.address() as any).port}/api/auth/internal/sessions/u1`;
  try {
    assert.equal((await fetch(base, { method: 'DELETE' })).status, 401);
    const response = await fetch(base, { method: 'DELETE', headers: { 'x-internal-secret': 'r'.repeat(32) } });
    assert.deepEqual(await response.json(), { ended: 2, sign_in_required: true });
    const left = JSON.parse(fs.readFileSync(process.env.AUTH_STORE_PATH!, 'utf8')).sessions;
    assert.deepEqual(Object.values(left).map((row: any) => row.user.sub), ['u2']);
  } finally { server.close(); }
});
