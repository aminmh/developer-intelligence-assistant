import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';

// Contract: .archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md; plan T35, T37.
const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'checkin-tokens-'));
process.env.AUTH_STORE_PATH = path.join(dir, 'auth-store.json');
const auth = await import('../src/server/oidcAuth');
const { registerCheckInRoutes } = await import('../src/server/checkinRoutes');

const alice = { sub: 'alice', name: 'Alice', email: 'alice@example.com' };
const storeText = () => fs.readFileSync(process.env.AUTH_STORE_PATH!, 'utf8');

function harness(options: { canOperate?: boolean; user?: typeof alice | null } = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post', 'put', 'delete'].map((method) => [method,
    (route: string, handler: (...args: any[]) => Promise<unknown>) => handlers.set(`${method.toUpperCase()} ${route}`, handler)]));
  registerCheckInRoutes(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40),
    getUser: () => (options.user === undefined ? alice : options.user), canAccessProject: () => true,
    canOperateProject: () => options.canOperate ?? true,
    tokens: {
      issueEventToken: auth.authIssueEventToken, listEventTokens: auth.authListEventTokens, revokeEventToken: auth.authRevokeEventToken,
      issueFeedToken: auth.authIssueFeedToken, feedTokenStatus: auth.authFeedTokenStatus, revokeFeedToken: auth.authRevokeFeedToken,
    },
  });
  const response = () => ({ statusCode: 200, body: undefined as any,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; } });
  return { handlers, response };
}
const BASE = '/api/runtime/projects/:projectId/checkins/event-tokens';

test('event tokens are shown once, hashed, capped and revocable', async () => {
  const { handlers, response } = harness();
  const created = response();
  await handlers.get(`POST ${BASE}`)!({ params: { projectId: 'pizza' }, body: { name: 'Backup script' } }, created);
  assert.equal(created.statusCode, 201);
  const { token, row } = created.body;
  assert.match(token, /^evt_[0-9a-f]{24}\.[A-Za-z0-9_-]{43}$/);
  assert.equal(storeText().includes(token), false, 'only the hash is stored');
  assert.deepEqual([row.name, row.project_id, row.issued_by], ['Backup script', 'pizza', 'Alice']);
  const listed = response();
  await handlers.get(`GET ${BASE}`)!({ params: { projectId: 'pizza' } }, listed);
  assert.deepEqual(listed.body.tokens.map((t: any) => t.token_id), [row.token_id]);
  assert.equal(JSON.stringify(listed.body).includes('token_sha256'), false);
  assert.equal(JSON.stringify(listed.body).includes(token), false);
  const found = auth.authEventTokenFor(`Bearer ${token}`);
  assert.deepEqual([found?.project_id, found?.issuer.sub], ['pizza', 'alice']);
  assert.equal(auth.authEventTokenFor(`Bearer ${token.slice(0, -1)}x`), null);
  assert.equal(auth.authEventTokenFor(`Bearer ide_${'a'.repeat(24)}.${'b'.repeat(43)}`), null, 'IDE tokens are not event tokens');
  for (let i = 1; i < 20; i++) auth.authIssueEventToken(alice, 'pizza', `t${i}`);
  const capped = response();
  await handlers.get(`POST ${BASE}`)!({ params: { projectId: 'pizza' }, body: { name: 'one too many' } }, capped);
  assert.equal(capped.statusCode, 409);
  auth.authIssueEventToken(alice, 'pasta', 'other project still has room');
  const revoked = response();
  await handlers.get(`DELETE ${BASE}/:tokenId`)!({ params: { projectId: 'pizza', tokenId: row.token_id } }, revoked);
  assert.deepEqual(revoked.body, { revoked: true });
  assert.equal(auth.authEventTokenFor(`Bearer ${token}`), null, 'a revoked token stops working at once');
  const elsewhere = response();
  const pastaToken = auth.authListEventTokens('pasta')[0];
  await handlers.get(`DELETE ${BASE}/:tokenId`)!({ params: { projectId: 'pizza', tokenId: pastaToken.token_id } }, elsewhere);
  assert.equal(elsewhere.statusCode, 404, 'a project cannot revoke another project\'s token');
});

test('only operators manage event tokens', async () => {
  const { handlers, response } = harness({ canOperate: false });
  for (const [route, req] of [[`GET ${BASE}`, { params: { projectId: 'pizza' } }],
    [`POST ${BASE}`, { params: { projectId: 'pizza' }, body: { name: 'x' } }],
    [`DELETE ${BASE}/:tokenId`, { params: { projectId: 'pizza', tokenId: 'a'.repeat(24) } }]] as const) {
    const res = response();
    await handlers.get(route)!(req, res);
    assert.equal(res.statusCode, 403, route);
  }
});
