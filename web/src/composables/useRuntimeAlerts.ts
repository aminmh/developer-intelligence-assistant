import { ref } from 'vue';
import { makeRequest } from '../ui/makeRequest';
import { openAddress } from '../ui/openAddress';
import { subscribeRuntimeEvents } from '../ui/runtimeEvents';

export interface RuntimeAlert {
  seq: number;
  id: string;
  project_id: string;
  revision_id: string;
  trace_id: string | null;
  title: string;
  body: string;
  panel: string | null;
  created_at: number;
}

export type BrowserAlertState = 'on' | 'off' | 'blocked' | 'unsupported';

const STORAGE_KEY = 'dev-assistant-runtime-alerts';
/** Older alerts, for example from before the computer slept, are not shown any more. */
const MAX_AGE_SECONDS = 600;

// Notifications need a secure page: localhost or HTTPS.
const supported = () => typeof window !== 'undefined' && 'Notification' in window && window.isSecureContext;
const chosen = () => { try { return localStorage.getItem(STORAGE_KEY) === 'on'; } catch { return false; } };
const read = (): BrowserAlertState => !supported() ? 'unsupported'
  : Notification.permission === 'denied' ? 'blocked'
    : chosen() && Notification.permission === 'granted' ? 'on' : 'off';

const state = ref<BrowserAlertState>(read());
let available = false;
let stop: (() => void) | undefined;
let cursor: number | null = null;
let queue: Promise<void> = Promise.resolve();

/** The address parameters that open an alert's request in Runtime. */
export function alertAddress(alert: Pick<RuntimeAlert, 'project_id' | 'revision_id' | 'trace_id' | 'panel'>): Record<string, string> {
  return { tab: 'runtime', project: alert.project_id, revision: alert.revision_id,
    ...(alert.trace_id ? { request: alert.trace_id, panel: alert.panel || 'overview' } : {}) };
}

function show(title: string, body: string, tag: string, open?: () => void) {
  const notification = new Notification(title, { body, tag, icon: '/favicon.svg' });
  notification.onclick = () => { window.focus(); notification.close(); open?.(); };
}

async function showNew() {
  const response = await makeRequest(`/api/runtime/alerts${cursor === null ? '' : `?after=${cursor}`}`);
  if (!response.ok) return;
  const data = await response.json() as { alerts: RuntimeAlert[]; cursor: number };
  cursor = data.cursor;
  for (const alert of data.alerts) {
    if (Date.now() / 1000 - alert.created_at > MAX_AGE_SECONDS) continue;
    // Several tabs hear the same event; the one whose claim succeeds shows it.
    const claim = await makeRequest(`/api/runtime/alerts/${encodeURIComponent(alert.id)}/claim`, { method: 'POST' });
    if (claim.ok && (await claim.json()).claimed) show(alert.title, alert.body, alert.id, () => openAddress(alertAddress(alert)));
  }
}
const check = () => { queue = queue.then(showNew).catch(() => undefined); };

function sync() {
  state.value = read();
  const listen = available && state.value === 'on';
  if (listen && !stop) stop = subscribeRuntimeEvents({ connected: check, alert: check });
  else if (!listen && stop) { stop(); stop = undefined; cursor = null; }
}

export function useRuntimeAlerts() {
  return {
    /** Whether this browser shows Runtime alerts. */
    state,
    /** Called by the app when a user is signed in and Runtime is on, or no longer. */
    setAvailable: (value: boolean) => { available = value; sync(); },
    /** Turn alerts on or off in this browser. Asks for permission, so call it from a click. */
    choose: async (on: boolean) => {
      if (on && supported() && Notification.permission === 'default') await Notification.requestPermission();
      try { localStorage.setItem(STORAGE_KEY, on ? 'on' : 'off'); } catch { /* private mode: the choice cannot be kept */ }
      sync();
    },
    showTest: () => show('Test alert', 'Runtime alerts reach this browser.', 'runtime-alert-test'),
  };
}
