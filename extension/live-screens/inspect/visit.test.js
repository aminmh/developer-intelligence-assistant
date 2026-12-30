const assert = require('node:assert/strict');
const test = require('node:test');
const { watch } = require('./visit.js');

/** A page: its clock, its address, its press listeners and what the browser reports. */
function page({ loaded = '/orders', now = '/orders', time = 1000, types = ['largest-contentful-paint', 'layout-shift', 'event'] } = {}) {
  const observers = new Map(), listeners = new Map();
  const state = { path: now, time, changes: 0 };
  class PerformanceObserver {
    constructor(callback) { this.callback = callback; }
    observe({ type }) { observers.set(type, this.callback); }
    disconnect() { for (const [type, callback] of observers) if (callback === this.callback) observers.delete(type); }
  }
  PerformanceObserver.supportedEntryTypes = types;
  const env = { PerformanceObserver, document: { readyState: 'loading' }, setInterval: (tick) => { state.tick = tick; return 1; }, clearInterval: () => { state.tick = null; }, performance: { now: () => state.time, getEntriesByType: () => [{ name: `http://app.test${loaded}` }] },
    addEventListener: (type, handler) => listeners.set(type, [...(listeners.get(type) || []), handler]),
    removeEventListener: (type, handler) => { const left = (listeners.get(type) || []).filter((item) => item !== handler); if (left.length) listeners.set(type, left); else listeners.delete(type); } };
  const visit = watch(env, { own: (event) => event.own === true, inPanel: (rect) => rect.left >= 600, path: (url) => (url ? url.pathname : state.path), changed: () => { state.changes += 1; } });
  return { visit, env, state, observers, listeners, report: (type, ...entries) => observers.get(type)?.({ getEntries: () => entries }), press: (type, timeStamp, own) => listeners.get(type).forEach((handler) => handler({ type, timeStamp, own })) };
}
const event = (interactionId, startTime, duration) => ({ interactionId, startTime, duration });
const shift = (startTime, value, more = {}) => ({ startTime, value, hadRecentInput: false, sources: [{ node: {}, currentRect: { left: 0 } }], ...more });

test('a visit since the page load has the last LCP, the slowest press and the sum of the shifts', () => {
  const { visit, report, state } = page();
  assert.deepEqual(visit.read(), { since: 'load', lcp: null, inp: null, cls: 0 });
  report('largest-contentful-paint', { startTime: 400, element: {} }, { startTime: 900, element: null });       // an element that is gone since
  report('layout-shift', shift(300, 0.1), shift(500, 0.05), shift(600, 0.7, { hadRecentInput: true }));
  report('event', event(0, 1500, 900), event(7, 2000, 40), event(7, 2050, 120), event(8, 3000, 64));
  const { lcp, inp, cls } = visit.read();
  assert.deepEqual([lcp, inp, Math.round(cls * 100) / 100, state.changes], [900, 120, 0.15, 3]);
});

test("the inspector's own text, movements and presses do not count", () => {
  const { visit, report, press } = page();
  report('largest-contentful-paint', { startTime: 400, element: {} }, { startTime: 1200, element: null });
  const panel = { node: null, currentRect: { left: 612 } };
  report('layout-shift', shift(1300, 0.2, { sources: [panel] }), shift(1400, 0.01, { sources: [panel, { node: {}, currentRect: { left: 0 } }] }), shift(1500, 0.02, { sources: [{ node: null, currentRect: { left: 0 } }] }));
  press('pointerdown', 2000, true); press('pointerup', 2080.1, true); press('pointerdown', 2500, false);
  report('event', event(3, 2080.1, 300), event(3, 2000, 380), event(4, 2500, 32));
  assert.deepEqual(visit.read(), { since: 'load', lcp: 400, inp: 32, cls: 0.03 });
});

test('another screen is another visit: LCP is for a page load, and older shifts and presses are gone', () => {
  const { visit, report, state } = page();
  report('largest-contentful-paint', { startTime: 400, element: {} });
  report('layout-shift', shift(300, 0.1));
  report('event', event(1, 1500, 200));
  visit.moved();
  assert.equal(visit.read().since, 'load');                                // the same path
  Object.assign(state, { path: '/orders/7', time: 5000 });
  visit.moved();
  report('event', event(2, 4990, 500), event(5, 5600, 48));                // the press that led here belongs to the screen before
  report('layout-shift', shift(5200, 0.04));
  assert.deepEqual(visit.read(), { since: 'moved', lcp: null, inp: 48, cls: 0.04 });
});

test('a page that changed its screen before the inspector opened is measured from then on', () => {
  const { visit, report } = page({ loaded: '/', now: '/orders' });
  report('largest-contentful-paint', { startTime: 400, element: {} });
  report('layout-shift', shift(300, 0.1), shift(1200, 0.02));
  assert.deepEqual(visit.read(), { since: 'opened', lcp: null, inp: null, cls: 0.02 });
});

test('what the browser does not report is null, and closing the inspector stops everything', () => {
  const { visit, observers, listeners } = page({ types: ['event'] });
  assert.deepEqual([visit.read().cls, visit.read().lcp, [...observers.keys()]], [null, null, ['event']]);
  visit.stop();
  assert.deepEqual([observers.size, listeners.size], [0, 0]);
});

test('the panel waits until the page has shown its largest content, a press, or 5 seconds', () => {
  const wait = () => { const it = page({ time: 0 }); it.shown = 0; it.visit.settled(() => { it.shown += 1; }); it.at = (time) => { it.state.time = time; it.state.tick?.(); return it.shown; }; return it; };
  const loaded = wait();
  assert.equal(loaded.at(1500), 0);                                        // still loading
  loaded.report('largest-contentful-paint', { startTime: 1490, element: {} });
  loaded.env.document.readyState = 'complete';
  assert.deepEqual([loaded.at(2400), loaded.at(2500), loaded.at(9000)], [0, 1, 1]);
  const slow = wait();
  assert.deepEqual([slow.at(4900), slow.at(5000)], [0, 1]);
  const pressed = wait();
  pressed.press('pointerdown', 300, false);
  assert.deepEqual([pressed.shown, pressed.at(6000)], [1, 1]);
  const closed = wait();
  closed.visit.stop();
  assert.deepEqual([closed.at(6000), closed.listeners.size], [0, 0]);
});
