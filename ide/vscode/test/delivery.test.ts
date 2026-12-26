import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import { ApiError, DeveloperAssistantApi } from '../src/api';
import { Delivery, retryUntilReachable, type DeliveryApi, type DeliveryHost } from '../src/delivery';
import type { ChangeEvent } from '../src/model';

const FAST = { watchdogMs: 5, pollMs: 15, backoffMs: () => 5 };

function event(seq: number, project: string): ChangeEvent {
  return { seq, event_id: `ce_${project}_${seq}`, source_id: 'cs_1', provider_project_id: 'api', consumer_project_id: project,
    kind: 'contract', from_version_id: 'cv_a', to_version_id: 'cv_b', from_revision_id: null, to_revision_id: null,
    max_severity: 'breaking', summary: { breaking: 1, risky: 0, safe: 0 }, headline: [], created_at: '2026-12-25T10:00:00Z' };
}

async function until(condition: () => boolean, message: string): Promise<void> {
  for (let waited = 0; waited < 2000; waited += 2) {
    if (condition()) return;
    await new Promise((resolve) => setTimeout(resolve, 2));
  }
  assert.fail(`timed out: ${message}`);
}

/** A server whose stream is held back (or works), and whose long polls wait until `push`, `fail` or `allow`. */
class FakeApi implements DeliveryApi {
  readonly stored = new Map<string, ChangeEvent[]>();
  readonly errors = new Map<string, Error>();
  readonly requests: Array<{ project: string; after: number; wait: number }> = [];
  readonly streams: string[][] = [];
  streamWorks = false;
  streamError: Error | undefined;
  private held: Array<{ project: string; settle: () => void }> = [];
  private sink: ((event: ChangeEvent) => void) | undefined;
  private closeStream: (() => void) | undefined;

  holding(project: string): boolean { return this.held.some((row) => row.project === project); }

  push(row: ChangeEvent): void {
    const project = row.consumer_project_id;
    this.stored.set(project, [...this.stored.get(project) ?? [], row]);
    this.sink?.(row);
    this.release(project);
  }

  fail(project: string, error: Error): void { this.errors.set(project, error); this.release(project); }

  endStream(): void { this.closeStream?.(); }

  private release(project: string): void {
    const ready = this.held.filter((row) => row.project === project);
    this.held = this.held.filter((row) => row.project !== project);
    for (const row of ready) row.settle();
  }

  events(project: string, after: number, wait: number, cancel: AbortSignal): Promise<{ events: ChangeEvent[] }> {
    this.requests.push({ project, after, wait });
    const answer = () => {
      const error = this.errors.get(project);
      if (error) throw error;
      return { events: (this.stored.get(project) ?? []).filter((row) => row.seq > after).reverse() };
    };
    return new Promise((resolve, reject) => {
      const settle = () => { try { resolve(answer()); } catch (error) { reject(error); } };
      cancel.addEventListener('abort', () => reject(new Error('aborted')));
      if (!wait || this.errors.has(project) || (this.stored.get(project) ?? []).some((row) => row.seq > after)) settle();
      else this.held.push({ project, settle });
    });
  }

  stream(projects: string[], signal: AbortSignal, onEvent: (event: ChangeEvent) => void, onOpen: () => void): Promise<void> {
    this.streams.push(projects);
    if (this.streamError) return Promise.reject(this.streamError);
    return new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(new Error('aborted')));
      if (!this.streamWorks) return;
      this.sink = onEvent;
      this.closeStream = () => { this.sink = undefined; resolve(); };
      onOpen();
    });
  }
}

class Recorder implements DeliveryHost {
  readonly shown: Array<{ id: string; notify: boolean }> = [];
  readonly lost: string[] = [];
  rejected = 0;
  onEvents(events: ChangeEvent[], notify: boolean): void { for (const row of events) this.shown.push({ id: row.event_id, notify }); }
  onChange(): void { /* the tests read the state itself */ }
  onAccessLost(project: string): void { this.lost.push(project); }
  onTokenRejected(): void { this.rejected += 1; }
  ids(): string[] { return this.shown.map((row) => row.id); }
}

async function running(api: FakeApi, projects: string[], body: (delivery: Delivery, host: Recorder) => Promise<void>): Promise<void> {
  const host = new Recorder();
  const delivery = new Delivery(api, host, projects, FAST);
  try {
    await delivery.start();
    await body(delivery, host);
  } finally { delivery.stop(); }
}

test('an event of one project is shown while another project still holds its request', async () => {
  const api = new FakeApi();
  await running(api, ['a', 'b'], async (delivery, host) => {
    await until(() => api.holding('a') && api.holding('b'), 'both projects long-poll');
    assert.equal(delivery.mode, 'longpoll');
    api.push(event(7, 'a'));
    await until(() => host.shown.length === 1, 'the event of a');
    assert.deepEqual(host.shown, [{ id: 'ce_a_7', notify: true }]);
    assert.ok(api.holding('b'), 'b still waits');
    await until(() => api.requests.some((row) => row.project === 'a' && row.after === 7), 'a asks again from its own cursor');
    assert.ok(!api.requests.some((row) => row.project === 'b' && row.after !== 0), "b's cursor did not move");
  });
});

test('a project that answers 403 stops alone, and is named once', async () => {
  const api = new FakeApi();
  await running(api, ['a', 'b'], async (delivery, host) => {
    await until(() => api.holding('a') && api.holding('b'), 'both projects long-poll');
    api.fail('b', new ApiError(403, 'Project access denied.'));
    await until(() => host.lost.length === 1, 'b is reported');
    const asked = api.requests.filter((row) => row.project === 'b').length;
    api.push(event(3, 'a'));
    await until(() => host.ids().includes('ce_a_3'), 'a still delivers');
    await new Promise((resolve) => setTimeout(resolve, 40));
    assert.deepEqual(host.lost, ['b']);
    assert.equal(api.requests.filter((row) => row.project === 'b').length, asked, 'b is not asked again');
    assert.deepEqual(delivery.inState('forbidden'), ['b']);
    assert.ok(delivery.live);
  });
});

test('a rejected token stops every loop', async () => {
  const api = new FakeApi();
  await running(api, ['a', 'b'], async (_delivery, host) => {
    await until(() => api.holding('a') && api.holding('b'), 'both projects long-poll');
    api.fail('a', new ApiError(401, 'The token was revoked.'));
    await until(() => host.rejected === 1, 'the token is reported');
    const asked = api.requests.length;
    await new Promise((resolve) => setTimeout(resolve, 40));
    assert.equal(api.requests.length, asked);
    assert.equal(host.rejected, 1);
  });
});

test('an unreachable project is named, does not disconnect the others, and recovers', async () => {
  const api = new FakeApi();
  await running(api, ['a', 'b'], async (delivery, host) => {
    await until(() => api.holding('a') && api.holding('b'), 'both projects long-poll');
    api.fail('b', new ApiError(502, 'Contract changes are unavailable.'));
    await until(() => delivery.inState('unreachable').length === 1, 'b is unreachable');
    assert.deepEqual(delivery.inState('live'), ['a']);
    assert.ok(delivery.live);
    api.errors.clear();
    api.push(event(4, 'b'));
    await until(() => host.ids().includes('ce_b_4'), 'b recovers by itself');
    assert.deepEqual(delivery.inState('unreachable'), []);
  });
});

test('history is listed without notifying, also for a project that answers late', async () => {
  const api = new FakeApi();
  api.push(event(1, 'a'));
  api.push(event(2, 'b'));
  api.fail('b', new ApiError(502, 'down'));
  await running(api, ['a', 'b'], async (_delivery, host) => {
    assert.deepEqual(host.shown, [{ id: 'ce_a_1', notify: false }]);
    api.errors.clear();
    await until(() => host.shown.length === 2, "b's history");
    assert.deepEqual(host.shown[1], { id: 'ce_b_2', notify: false });
  });
});

test('the live stream delivers, and events missed while it was down are fetched', async () => {
  const api = new FakeApi();
  api.streamWorks = true;
  await running(api, ['a'], async (delivery, host) => {
    await until(() => delivery.live, 'the stream opens');
    assert.equal(delivery.mode, 'stream');
    api.push(event(1, 'a'));
    assert.deepEqual(host.shown, [{ id: 'ce_a_1', notify: true }]);
    api.endStream();
    api.push(event(2, 'a'));
    await until(() => host.ids().includes('ce_a_2'), 'the missed event');
    await until(() => api.streams.length === 2 && delivery.live, 'the stream is back');
  });
});

test('a stream refused for one project goes on with the others', async () => {
  const api = new FakeApi();
  await running(api, ['a', 'b'], async (delivery, host) => {
    // Access is lost after the first listing, and the server refuses the whole stream because of it.
    api.errors.set('b', new ApiError(403, 'Project access denied.'));
    api.streamError = new ApiError(403, 'Project access denied.');
    delivery['stream']?.abort();
    delivery['connect'](0);
    await until(() => host.lost.length === 1, 'b is reported');
    api.streamError = undefined;
    api.streamWorks = true;
    await until(() => delivery.live, 'the stream opens for the rest');
    assert.deepEqual(api.streams.at(-1), ['a']);
  });
});

test('the first connection is retried until the server appears', async () => {
  // A real refused connection: take a free port, close it, and only later start the server on it.
  const probe = createServer().listen(0, '127.0.0.1');
  await new Promise((resolve) => probe.once('listening', resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise((resolve) => probe.close(resolve));
  const api = new DeveloperAssistantApi(`http://127.0.0.1:${port}`, 'ide_test');
  const server = createServer((_request, response) => {
    response.setHeader('Content-Type', 'application/json');
    response.end(JSON.stringify({ user: { sub: 'u' }, projects: ['a'] }));
  });
  let failures = 0;
  const signal = new AbortController().signal;
  try {
    const me = await retryUntilReachable(() => api.me(), signal, () => {
      failures += 1;
      if (failures === 2) server.listen(port, '127.0.0.1');
    }, () => 5);
    assert.deepEqual(me?.projects, ['a']);
    assert.ok(failures >= 2);
  } finally { server.closeAllConnections(); server.close(); }
});

test('the first connection gives up only for a rejected token or when stopped', async () => {
  const stop = new AbortController();
  await assert.rejects(retryUntilReachable(async () => { throw new ApiError(401, 'revoked'); }, stop.signal, () => undefined, () => 1),
    (error: unknown) => error instanceof ApiError && error.status === 401);
  let failures = 0;
  const result = await retryUntilReachable(async () => { throw new Error('refused'); }, stop.signal, () => {
    failures += 1;
    if (failures === 3) stop.abort();
  }, () => 1);
  assert.equal(result, undefined);
  assert.equal(failures, 3);
});
