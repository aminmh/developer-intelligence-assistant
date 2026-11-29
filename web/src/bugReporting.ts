import type { App } from 'vue';
import {assetPath, safeKind} from './bugReportFields';

export type Frame = { path: string; line: number; column?: number };

export function browserFrames(error: unknown, origin: string): Frame[] {
  if (!(error instanceof Error) || typeof error.stack !== 'string') return [];
  const frames: Frame[] = [];
  for (const entry of error.stack.split('\n').slice(1, 32)) {
    const match = entry.match(/(?:^|[(@\s])(https?:\/\/[^\s()]+):(\d+):(\d+)\)?$/);
    if (!match) continue;
    try {
      const url = new URL(match[1]);
      const path = url.pathname.slice(1);
      if (url.origin === origin && assetPath.test(path) && +match[2] > 0 && +match[3] > 0)
        frames.push({ path, line: +match[2], column: +match[3] });
    } catch { /* A non-product stack frame has no diagnostic value here. */ }
    if (frames.length === 6) break;
  }
  return frames;
}

export const consentChanged = 'developer-assistant:bug-reporting-changed';

export function installBrowserReporting(app: App) {
  let active = false;
  let epoch = 0;
  let version = 0;
  let nextReport = 0;
  async function refresh() {
    const read = ++version;
    try {
      const response = await fetch('/api/bug-reporting/consent', { cache: 'no-store' });
      const state = response.ok ? await response.json() : {};
      if (read === version) { active = state.active === true; epoch = state.generation; }
    } catch { if (read === version) active = false; }
  }
  void refresh();
  window.addEventListener('focus', refresh);
  window.addEventListener(consentChanged, () => { active = false; void refresh(); });
  window.addEventListener('storage', event => {
    if (event.key === consentChanged) { active = false; void refresh(); }
  });
  const seen = new WeakSet<Error>();
  function report(error: unknown, operation: 'render' | 'interaction') {
    try {
      if (!active || !(error instanceof Error) || seen.has(error) || Date.now() < nextReport) return;
      const frames = browserFrames(error, window.location.origin);
      if (!frames.length) return;
      seen.add(error);
      nextReport = Date.now() + 1000;
      void fetch('/api/bug-reporting/events', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ operation, kind: safeKind(error), frames, generation: epoch }), keepalive: true }).catch(() => {});
    } catch { /* Reporting cannot prevent Vue or the browser from handling the failure. */ }
  }
  window.addEventListener('error', event => report(event.error, 'interaction'));
  window.addEventListener('unhandledrejection', event => report(event.reason, 'interaction'));
  const previous = app.config.errorHandler;
  app.config.errorHandler = (error, instance, info) => {
    report(error, 'render');
    if (previous) return previous(error, instance, info);
    if (import.meta.env.DEV) throw error;
    console.error(error);
  };
}
