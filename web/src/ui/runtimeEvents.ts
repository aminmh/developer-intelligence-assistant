type Handlers = { updated?: () => void; alert?: () => void; connected?: () => void };

const RETRY_MS = 10_000;
// One connection for the whole page: a browser allows only a few open ones per address.
const subscribers = new Set<Handlers>();
let source: EventSource | null = null;
let retry: ReturnType<typeof setTimeout> | undefined;

const tell = (kind: keyof Handlers) => { for (const handlers of [...subscribers]) handlers[kind]?.(); };

function open() {
  if (source || !subscribers.size) return;
  const base = (import.meta.env?.VITE_API_URL || '').replace(/\/+$/, '');
  const opened = source = new EventSource(`${base}/api/runtime/events`, { withCredentials: true });
  opened.addEventListener('connected', () => tell('connected'));
  opened.addEventListener('runtime.updated', () => tell('updated'));
  opened.addEventListener('runtime.alert', () => tell('alert'));
  opened.addEventListener('error', () => {
    // The browser reconnects by itself, except after an error answer, which it takes as final (the API restarting gives one).
    if (opened.readyState !== 2 || source !== opened) return;
    source = null;
    clearTimeout(retry);
    retry = setTimeout(open, RETRY_MS);
  });
}

/** Listen to the Runtime event stream. The events hold no data; each listener fetches what its user may see. */
export function subscribeRuntimeEvents(handlers: Handlers): () => void {
  subscribers.add(handlers);
  open();
  return () => {
    subscribers.delete(handlers);
    if (subscribers.size) return;
    clearTimeout(retry);
    source?.close();
    source = null;
  };
}

/** Subscribe to backend invalidations; each view fetches its own authorized data. */
export function subscribeRuntimeUpdates(callback: () => void): () => void {
  return subscribeRuntimeEvents({ updated: callback });
}
