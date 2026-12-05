import assert from 'node:assert/strict';
import test from 'node:test';
import { registerCheckinIngress } from '../src/server/checkinIngress';

// Contract: .archcore/check-in-calendar/check-in-event-tokens-and-calendar-feed.spec.md; plan T36, T38.
const TOKEN = `evt_${'a'.repeat(24)}.${'b'.repeat(43)}`;
type Options = { operator?: boolean; feedUser?: { sub: string } | null; access?: (projectId: string) => boolean };

function harness(options: Options = {}) {
  const handlers = new Map<string, (...args: any[]) => Promise<unknown>>();
  const app = Object.fromEntries(['get', 'post'].map((method) => [method,
    (route: string, ...chain: Array<(...args: any[]) => Promise<unknown>>) => handlers.set(`${method.toUpperCase()} ${route}`, chain.at(-1)!)]));
  registerCheckinIngress(app as any, {
    apiUrl: 'http://python-api', internalSecret: 'x'.repeat(40), appUrl: 'https://dia.example.com',
    eventTokenFor: (header) => (header === `Bearer ${TOKEN}` ? { project_id: 'pizza', issuer: { sub: 'alice' }, token_id: 'a'.repeat(24) } : null),
    canOperateProject: () => options.operator ?? true,
    userForFeedToken: () => (options.feedUser === undefined ? { sub: 'alice' } : options.feedUser),
    canAccessProject: (_user, projectId) => (options.access ? options.access(projectId) : true),
  });
  const response = () => ({ statusCode: 200, body: undefined as any, headers: {} as Record<string, string>,
    status(code: number) { this.statusCode = code; return this; }, json(body: unknown) { this.body = body; return this; },
    set(name: string, value: string) { this.headers[name.toLowerCase()] = value; return this; },
    send(body: unknown) { this.body = body; return this; } });
  return { handlers, response };
}

function mockFetch(handler: (url: string, init?: RequestInit) => Response | Promise<Response>) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    return handler(String(input), init);
  }) as typeof fetch;
  return { calls, restore: () => { globalThis.fetch = original; } };
}
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const POST_EVENTS = 'POST /api/checkin-events/projects/:projectId';
const EVENT = { type: 'custom_event', key: 'backup-db1', state: 'active', title: 'Nightly backup failed', details: { name: 'backup_failed' } };

test('event tokens post custom events only for their project', async () => {
  const { handlers, response } = harness();
  const mock = mockFetch(() => json({ counts: { created: 1 } }));
  try {
    const ok = response();
    await handlers.get(POST_EVENTS)!({ params: { projectId: 'pizza' }, header: (n: string) => (n === 'authorization' ? `Bearer ${TOKEN}` : undefined),
      body: { events: [{ ...EVENT, source: 'github' }], complete_types: ['custom_event'] } }, ok);
    assert.equal(ok.statusCode, 200);
    assert.deepEqual(ok.body, { counts: { created: 1 } });
    const call = mock.calls[0];
    assert.equal(new URL(call.url).pathname, '/checkins/projects/pizza/events');
    const forwarded = JSON.parse(String(call.init?.body));
    assert.equal(forwarded.source, 'custom');
    assert.deepEqual(forwarded.events.map((e: any) => [e.source, e.type]), [['custom', 'custom_event']], 'the source is always custom');
    assert.deepEqual(forwarded.complete_types, ['custom_event']);
    assert.equal((call.init?.headers as Record<string, string>)['X-User-Id'], `system:event-token:${'a'.repeat(24)}`);
    for (const [projectId, header, status] of [['pasta', `Bearer ${TOKEN}`, 401], ['pizza', undefined, 401],
      ['pizza', 'Bearer nope', 401], ['pizza', `Bearer ide_${'a'.repeat(24)}.${'b'.repeat(43)}`, 401]] as const) {
      const res = response();
      await handlers.get(POST_EVENTS)!({ params: { projectId }, header: (n: string) => (n === 'authorization' ? header : undefined),
        body: { events: [EVENT] } }, res);
      assert.equal(res.statusCode, status, `${projectId} ${header}`);
    }
    for (const body of [{ events: [{ ...EVENT, type: 'ci_failed' }] }, { events: 'x' }, { events: Array(201).fill(EVENT) },
      { events: [EVENT], complete_types: ['dependabot_alert'] }]) {
      const res = response();
      await handlers.get(POST_EVENTS)!({ params: { projectId: 'pizza' }, header: () => `Bearer ${TOKEN}`, body }, res);
      assert.equal(res.statusCode, 400, JSON.stringify(body).slice(0, 60));
    }
    assert.equal(mock.calls.length, 1, 'refused requests never reach the API');
  } finally { mock.restore(); }
});

test('an event token stops working when its issuer is no longer an operator', async () => {
  const { handlers, response } = harness({ operator: false });
  const mock = mockFetch(() => json({}));
  try {
    const res = response();
    await handlers.get(POST_EVENTS)!({ params: { projectId: 'pizza' }, header: () => `Bearer ${TOKEN}`, body: { events: [EVENT] } }, res);
    assert.equal(res.statusCode, 403);
    assert.equal(mock.calls.length, 0);
  } finally { mock.restore(); }
});
