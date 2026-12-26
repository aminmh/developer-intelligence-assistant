import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import test from 'node:test';
import { ApiError, DeveloperAssistantApi } from '../src/api';
import { Delivery, retryUntilReachable } from '../src/delivery';
import { event, FakeApi, FAST, Recorder, until } from './fakeApi';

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
