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

// ---- the calendar feed (spec 7-9, F3-F4; plan T38) ----------------------------------------------------------------
import { buildCalendar } from '../src/server/ics';

const FEED = `cal_${'c'.repeat(24)}.${'d'.repeat(43)}`;
const FEED_ROUTE = 'GET /api/checkin-feed/:file';
const CHECK_INS = [
  { id: 'ci_1', project_id: 'pizza', title: 'TypeError: charge', status: 'open', severity: 'high', due_at: '2026-12-09T23:59:59+00:00' },
  { id: 'ci_2', project_id: 'pizza', title: 'Done already', status: 'resolved', severity: 'low', due_at: '2026-12-08T23:59:59+00:00' },
  { id: 'ci_3', project_id: 'pizza', title: 'No date', status: 'open', severity: 'low', due_at: null },
  { id: 'ci_4', project_id: 'secret', title: 'Lost access', status: 'open', severity: 'low', due_at: '2026-12-10T23:59:59+00:00' },
  { id: 'ci_5', project_id: 'pizza', title: 'Waiting', status: 'awaiting_verification', severity: 'medium', due_at: '2026-12-11T23:59:59+00:00' },
];

test("the feed lists the user's active dated check-ins as all-day events", async () => {
  const { handlers, response } = harness({ access: (projectId) => projectId !== 'secret' });
  const mock = mockFetch(() => json({ check_ins: CHECK_INS }));
  try {
    const res = response();
    await handlers.get(FEED_ROUTE)!({ params: { file: `${FEED}.ics` } }, res);
    assert.equal(res.statusCode, 200);
    assert.equal(res.headers['content-type'], 'text/calendar; charset=utf-8');
    assert.equal(res.headers['referrer-policy'], 'no-referrer');
    assert.equal(res.headers['cache-control'], 'private, max-age=300');
    const url = new URL(mock.calls[0].url);
    assert.deepEqual([url.pathname, url.searchParams.get('owner_sub')], ['/checkins', 'alice']);
    const ics = String(res.body);
    assert.ok(ics.startsWith('BEGIN:VCALENDAR\r\n') && ics.endsWith('END:VCALENDAR\r\n'));
    assert.deepEqual([...ics.matchAll(/UID:(\S+)/g)].map((m) => m[1]), ['ci_1@developer-assistant', 'ci_5@developer-assistant']);
    assert.match(ics, /DTSTART;VALUE=DATE:20261209\r\nDTEND;VALUE=DATE:20261210\r\n/);
    assert.match(ics, /SUMMARY:\[high\] TypeError: charge\r\n/);
    assert.match(ics, /URL:https:\/\/dia\.example\.com\/\?project=pizza&checkin=ci_1\r\n/);
    assert.equal(ics.includes(FEED), false, 'the feed never echoes its token');
  } finally { mock.restore(); }
});

test('unknown feed tokens are 404 and an unavailable API is 503', async () => {
  const unknown = harness({ feedUser: null });
  const mock = mockFetch(() => json({ detail: 'down' }, 500));
  try {
    for (const file of [`${FEED}.ics`, 'cal_short.ics', `${FEED}.txt`, `evt_${'a'.repeat(24)}.${'b'.repeat(43)}.ics`]) {
      const res = unknown.response();
      await unknown.handlers.get(FEED_ROUTE)!({ params: { file } }, res);
      assert.equal(res.statusCode, 404, file);
    }
    assert.equal(mock.calls.length, 0);
    const known = harness();
    const res = known.response();
    await known.handlers.get(FEED_ROUTE)!({ params: { file: `${FEED}.ics` } }, res);
    assert.equal(res.statusCode, 503, 'an outage is not an empty calendar');
  } finally { mock.restore(); }
});

test('calendar text is escaped and folded per RFC 5545', () => {
  const ics = buildCalendar([{ id: 'ci_9', project_id: 'pizza', title: 'Comma, semicolon; back\\slash\nnew line ' + 'é'.repeat(60),
    status: 'open', severity: 'low', due_at: '2026-12-31T23:59:59+00:00' }], { appUrl: 'https://dia.example.com', now: new Date('2026-12-05T10:00:00Z') });
  assert.match(ics, /SUMMARY:\[low\] Comma\\, semicolon\\; back\\\\slash\\nnew line/);
  assert.match(ics, /DTSTAMP:20261205T100000Z\r\n/);
  assert.match(ics, /DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101\r\n/);
  for (const line of ics.split('\r\n')) assert.ok(Buffer.byteLength(line, 'utf8') <= 75, `line too long: ${line}`);
  assert.equal(ics.split('\r\n').some((line) => line.startsWith(' ')), true, 'long lines continue with a space');
});
