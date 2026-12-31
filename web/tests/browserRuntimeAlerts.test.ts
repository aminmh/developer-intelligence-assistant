import assert from 'node:assert/strict';
import test from 'node:test';

// Contract: .archcore/runtime-telemetry/runtime-performance-alerts.spec.md
class FakeSource extends EventTarget {
  static all: FakeSource[] = [];
  readyState = 1;
  constructor(readonly url: string) { super(); FakeSource.all.push(this); }
  close() { this.readyState = 2; }
}
class FakeNotification {
  static permission = 'default';
  static shown: FakeNotification[] = [];
  static requestPermission = async () => (FakeNotification.permission = 'granted');
  onclick: (() => void) | null = null;
  constructor(readonly title: string, readonly options: any) { FakeNotification.shown.push(this); }
  close() {}
}
const stored = new Map<string, string>();
const page = Object.assign(new EventTarget(), { Notification: FakeNotification, isSecureContext: true, focus() {},
  location: { href: 'http://localhost:3000/?tab=chat' }, history: { state: null, pushState(_state: unknown, _title: string, url: URL) { page.location.href = String(url); } } });
Object.assign(globalThis, { window: page, Notification: FakeNotification, EventSource: FakeSource,
  PopStateEvent: class extends Event { constructor(name: string) { super(name); } },
  localStorage: { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => stored.set(key, value) } });
const settle = () => new Promise((resolve) => setTimeout(resolve, 20));

test('listeners share one connection, which closes with the last of them', async () => {
  const { subscribeRuntimeEvents, subscribeRuntimeUpdates } = await import('../src/ui/runtimeEvents');
  const heard: string[] = [];
  const first = subscribeRuntimeUpdates(() => heard.push('view'));
  const second = subscribeRuntimeEvents({ alert: () => heard.push('alert') });
  assert.equal(FakeSource.all.length, 1);
  FakeSource.all[0].dispatchEvent(new Event('runtime.alert'));
  assert.deepEqual(heard, ['alert'], 'an alert does not refresh the Runtime view');
  FakeSource.all[0].dispatchEvent(new Event('runtime.updated'));
  assert.deepEqual(heard, ['alert', 'view']);
  first();
  assert.equal(FakeSource.all[0].readyState, 1);
  second();
  assert.equal(FakeSource.all[0].readyState, 2);
});

test('a browser shows the alerts it claims and a click opens the request', async () => {
  const { useRuntimeAlerts } = await import('../src/composables/useRuntimeAlerts');
  const now = Date.now() / 1000;
  const alert = (id: string, created_at = now) => ({ seq: 5, id, project_id: 'shop', revision_id: 'rev_1', trace_id: 'a'.repeat(32), title: id, body: 'b', panel: 'database', created_at });
  const asked: string[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (url: any) => {
    const path = String(url); asked.push(path);
    if (path.endsWith('/claim')) return Response.json({ claimed: path.includes('/mine/') });
    return Response.json(path.includes('after=') ? { cursor: 5, alerts: [alert('mine'), alert('other-tab'), alert('old', now - 3600)] } : { cursor: 4, alerts: [] });
  }) as typeof fetch;
  try {
    const alerts = useRuntimeAlerts();
    const before = FakeSource.all.length;
    alerts.setAvailable(true);
    assert.equal(FakeSource.all.length, before, 'no connection until the user turns alerts on');
    await alerts.choose(true);
    assert.equal(alerts.state.value, 'on');
    const source = FakeSource.all.at(-1)!;
    source.dispatchEvent(new Event('connected')); await settle();
    source.dispatchEvent(new Event('runtime.alert')); await settle();
    assert.deepEqual(FakeNotification.shown.map((item) => item.title), ['mine']);
    assert.ok(!asked.some((path) => path.includes('/old/')));
    FakeNotification.shown[0].onclick!();
    assert.equal(page.location.href, `http://localhost:3000/?tab=runtime&project=shop&revision=rev_1&request=${'a'.repeat(32)}&panel=database`);
    await alerts.choose(false);
    assert.equal(source.readyState, 2);
    assert.equal(alerts.state.value, 'off');
  } finally { globalThis.fetch = original; }
});
