import assert from 'node:assert/strict';
import test from 'node:test';
// @ts-expect-error a plain ES module script without type declarations
import { isIdePath } from '../scripts/ide-gateway.mjs';

test('the gateway forwards only the IDE API', () => {
  for (const path of ['/api/ide/me', '/api/ide/events/stream', '/api/ide/projects/skiplanner-web/events/ce_1/ack']) {
    assert.equal(isIdePath(path), true, path);
  }
  for (const path of ['/', '/api/config', '/api/ide-tokens', '/api/ide', '/api/ide/../config', '/api/idex/me', '/api/auth/me']) {
    assert.equal(isIdePath(path), false, path);
  }
});

test('the gateway forwards the GitLab webhook as POST only, with its headers, and nothing else new', async () => {
  // @ts-expect-error a plain ES module script without type declarations
  const { createGateway, WEBHOOK_PATH } = await import('../scripts/ide-gateway.mjs');
  const http = await import('node:http');
  const seen: Array<{ method?: string; url?: string; headers: Record<string, unknown> }> = [];
  const upstream = http.createServer((req, res) => {
    seen.push({ method: req.method, url: req.url, headers: req.headers });
    res.writeHead(202, { 'Content-Type': 'application/json', 'Set-Cookie': 'session=x' });
    res.end('{"accepted":true}');
  });
  await new Promise<void>((resolve) => upstream.listen(0, '127.0.0.1', resolve));
  const target = new URL(`http://127.0.0.1:${(upstream.address() as any).port}`);
  const gateway = createGateway(target);
  await new Promise<void>((resolve) => gateway.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${(gateway.address() as any).port}`;
  try {
    const hook = await fetch(base + WEBHOOK_PATH, { method: 'POST', body: '{}', headers: {
      'Content-Type': 'application/json', 'X-Gitlab-Token': 't'.repeat(32), 'X-Gitlab-Event': 'Push Hook', Cookie: 'a=b' } });
    assert.equal(hook.status, 202);
    assert.equal(hook.headers.get('set-cookie'), null);
    assert.equal(seen[0].headers['x-gitlab-token'], 't'.repeat(32));
    assert.equal(seen[0].headers['x-gitlab-event'], 'Push Hook');
    assert.equal(seen[0].headers.cookie, undefined);
    assert.equal((await fetch(base + WEBHOOK_PATH)).status, 405);
    assert.equal((await fetch(base + '/api/git/github/webhook', { method: 'POST' })).status, 404);
    assert.equal((await fetch(base + '/api/code-quality/github/webhook', { method: 'POST' })).status, 404);
    await fetch(base + '/api/ide/me', { headers: { 'X-Gitlab-Token': 'leak' } });
    assert.equal(seen.at(-1)?.url, '/api/ide/me');
    assert.equal(seen.at(-1)?.headers['x-gitlab-token'], undefined);
  } finally {
    gateway.close();
    upstream.close();
  }
});
