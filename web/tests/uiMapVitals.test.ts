import assert from 'node:assert/strict';
import test from 'node:test';
import { COLUMN_HELP, screenLine, vitalTone, type ScreenSummary } from '../src/utils/uiMap';

// frontend-tests-and-vitals clause 8: FCP and TTFB shown with web.dev's good / poor thresholds.
test('FCP and TTFB tones follow the published thresholds', () => {
  assert.deepEqual([1800, 1801, 3000, 3001].map((v) => vitalTone('fcp', v)), ['ok', 'warn', 'warn', 'bad']);
  assert.deepEqual([800, 801, 1800, 1801].map((v) => vitalTone('ttfb', v)), ['ok', 'warn', 'warn', 'bad']);
  assert.equal(vitalTone('ttfb', null), 'dim');
});

test('a screen line names LCP, INP, FCP and TTFB at p75', () => {
  const screen: ScreenSummary = { route: 'Orders', views: 2, lcp_p75_ms: 2100, inp_p75_ms: null, cls_p75: null,
    fcp_p75_ms: 1900, ttfb_p75_ms: 120, errors: 2, slow_interactions: 0, requests_per_view: 1.5 };
  assert.equal(screenLine(screen), '2 views · LCP 2.1 s · INP – · FCP 1.9 s · TTFB 120 ms · 2 errors');
  assert.equal(screenLine({ ...screen, views: 1, errors: 0, inp_p75_ms: 240, fcp_p75_ms: null, ttfb_p75_ms: undefined }),
    '1 view · LCP 2.1 s · INP 240 ms · FCP – · TTFB –');
});

test('every column of the screen-view table explains itself', () => {
  assert.deepEqual(Object.keys(COLUMN_HELP).sort(), ['cls', 'errors', 'fcp', 'inp', 'lcp', 'requests', 'screen', 'time', 'ttfb']);
  for (const text of Object.values(COLUMN_HELP)) assert.ok(text.length > 30);
});
